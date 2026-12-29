"""Compatibility contract between the backend and the worker.

The contract is derived statically from the isolated sources and stored in RELEASE.json. Both
commands derive it from the whole commit, so a backend and a worker built from the same commit
carry identical contracts even though neither command contacts the other server.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase

from .errors import BuildError, CompatibilityError
from .package import parse_lock
from .versioning import Release

FORMAT = 1
APP = "backend/app/"
CELERY_KEYS = (
    "task_serializer", "accept_content", "result_serializer", "task_default_queue",
    "task_protocol", "task_routes", "result_backend_transport_options",
)  # fmt: skip
# Code whose meaning must be the same on both servers.
SHARED_CODE = {
    "orchestration": APP + "services/orchestration/",
    "transfer manifest": APP + "services/transfer/manifest.py",
    "vectors": APP + "services/search/vector_store.py",
}
EMBEDDING = APP + "services/ai/embedding_service.py"
EMBEDDING_CONSTANTS = ("EMBEDDING_DIMENSION", "ENCODER_MODEL", "E5_REVISION", "E5_FILES")
SHARED_SETTINGS = ("qdrant_collection_prefix", "embedding_model_revision", "api_v1_prefix")
MESSAGE_PACKAGES = ("celery", "kombu", "redis")
ROUTE_METHODS = {"get", "put", "post", "delete", "patch"}
ROUTE_INPUTS = ("Query", "Header", "File", "Form")
DISPATCHERS = ("delay", "apply_async", "s", "si")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def _dump(node: object) -> str:
    """Serialize syntax independently of the differing ast.dump() defaults of Python versions."""
    if isinstance(node, ast.AST):
        parts = []
        for name in node._fields:
            value = getattr(node, name, None)
            if value is None or value == [] or name in ("type_comment", "ctx", "kind"):
                continue
            parts.append(f"{name}={_dump(value)}")
        return f"{type(node).__name__}({','.join(parts)})"
    if isinstance(node, list):
        return "[" + ",".join(map(_dump, node)) + "]"
    return repr(node)


def _value(node: ast.AST) -> object:
    try:
        return json.loads(json.dumps(ast.literal_eval(node), default=str))
    except (ValueError, SyntaxError, TypeError):
        return _dump(node)


def _assignments(body: list[ast.stmt]) -> Iterator[tuple[str, ast.AST]]:
    for node in body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            if isinstance(node.targets[0], ast.Name):
                yield node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                yield node.target.id, node.value


def _tree(source: bytes, where: str) -> ast.Module:
    try:
        return ast.parse(source)
    except SyntaxError as exc:
        raise BuildError(
            f"Cannot parse {where}: {exc.msg} (line {exc.lineno}).",
            "Fix that file on the release branch, or use a newer Python.",
        ) from None


def settings_defaults(files: dict[str, bytes]) -> dict:
    """Return the literal defaults of the application's settings classes."""
    path = APP + "core/config.py"
    return {
        key: value.value
        for node in _tree(files.get(path, b""), path).body
        if isinstance(node, ast.ClassDef)
        for key, value in _assignments(node.body)
        if isinstance(value, ast.Constant)
    }


# ---------------------------------------------------------------- Celery tasks


def _decorator(dec: ast.AST) -> dict | None:
    target = dec.func if isinstance(dec, ast.Call) else dec
    attr = getattr(target, "attr", getattr(target, "id", ""))
    if attr not in ("task", "shared_task"):
        return None
    if isinstance(dec, ast.Call):
        return {k.arg: k.value for k in dec.keywords if k.arg}
    owner = getattr(getattr(target, "value", None), "id", "")
    return {} if attr == "shared_task" or "celery" in owner else None


def _signature(func: ast.FunctionDef, bound: bool) -> dict[str, list[str]]:
    a = func.args
    positional = [p.arg for p in (a.posonlyargs + a.args)[1 if bound else 0 :]]
    split = len(positional) - len(a.defaults)
    required, optional = positional[:split], positional[split:]
    for param, default in zip(a.kwonlyargs, a.kw_defaults, strict=True):
        (required if default is None else optional).append(param.arg)
    optional += ["*"] * bool(a.vararg) + ["**"] * bool(a.kwarg)
    return {"required": required, "optional": optional}


def celery_tasks(source: bytes, where: str) -> dict[str, tuple[str, dict]]:
    """Map each declared task name to its function name and parameter lists."""
    tasks = {}
    for func in ast.walk(_tree(source, where)):
        for dec in getattr(func, "decorator_list", []):
            options = _decorator(dec)
            if options is None:
                continue
            name = options.get("name")
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
                raise BuildError(
                    f"Celery task {func.name} in {where} has no literal name.",
                    'Declare the task with name="...".',
                )
            bound = "bind" in options and _value(options["bind"]) is True
            tasks[name.value] = (func.name, _signature(func, bound))
    return tasks


def _sent_arguments(call: ast.Call) -> tuple[int, list[str]] | None:
    """Return what a dispatch call sends: the positional count and keyword names, if static."""
    if call.func.attr == "apply_async":
        options = {k.arg: k.value for k in call.keywords}
        args = options.get("args", ast.List(elts=[]))
        mapping = options.get("kwargs", ast.Dict(keys=[], values=[]))
        if not isinstance(args, (ast.List, ast.Tuple)) or not isinstance(mapping, ast.Dict):
            return None
        if not all(isinstance(k, ast.Constant) for k in mapping.keys):
            return None
        values, names = args.elts, [k.value for k in mapping.keys]
    else:
        values, names = call.args, [k.arg for k in call.keywords]
    if None in names or any(isinstance(v, ast.Starred) for v in values):
        return None
    return len(values), names


def _dispatch_problem(call: ast.Call, signature: dict) -> str:
    sent = _sent_arguments(call)
    if sent is None:
        return ""
    count, names = sent
    params = signature["required"] + [p for p in signature["optional"] if "*" not in p]
    if count > len(params) and "*" not in signature["optional"]:
        return f"sends {count} positional arguments"
    unknown = [n for n in names if n not in params]
    if unknown and "**" not in signature["optional"]:
        return f"sends unknown argument '{unknown[0]}'"
    if call.func.attr != "s":  # '.s' may receive its first argument from a preceding canvas task
        absent = [p for p in signature["required"] if p not in {*params[:count], *names}]
        if absent:
            return f"omits required argument '{absent[0]}'"
    return ""


def _call_problem(call: ast.Call, declared: dict, by_function: dict[str, str]) -> str:
    target = call.func
    if not isinstance(target, ast.Attribute):
        return ""
    if target.attr == "send_task" and call.args and isinstance(call.args[0], ast.Constant):
        sent = call.args[0].value
        return "" if sent in declared else f"sends undeclared task '{sent}'"
    name = by_function.get(getattr(target.value, "id", ""))
    if name and target.attr in DISPATCHERS:
        if problem := _dispatch_problem(call, declared[name][1]):
            return f"{problem} for task {name}"
    return ""


def _check_dispatch(trees: dict[str, ast.Module], declared: dict) -> list[str]:
    by_function = {func: name for name, (func, _) in declared.items()}
    return [
        f"{path}:{call.lineno} {problem}"
        for path, tree in trees.items()
        for call in ast.walk(tree)
        if isinstance(call, ast.Call) and (problem := _call_problem(call, declared, by_function))
    ]


def _worker_routes(routes: ast.AST) -> list[str]:
    """Task patterns that are routed to the worker queue."""
    if not isinstance(routes, ast.Dict):
        return []
    return [
        key.value
        for key, route in zip(routes.keys, routes.values, strict=True)
        if isinstance(key, ast.Constant) and "celery_multimodal_queue" in ast.unparse(route)
    ]


def _celery(tree: ast.Module, defaults: dict) -> tuple[dict, list[str]]:
    scheme = re.split(r"[+:]", str(defaults.get("celery_broker_url", "redis://")))[0]
    settings: dict = {"queue": defaults.get("celery_multimodal_queue", ""), "broker": scheme}
    routed: list[str] = []
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "update":
            for option in call.keywords:
                if option.arg in CELERY_KEYS:
                    settings[option.arg] = _value(option.value)
                if option.arg == "task_routes":
                    routed = _worker_routes(option.value)
    return settings, routed


# ---------------------------------------------------------------- remaining contract parts


def _text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return ""


def _route(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path).rstrip("/")


def _routes(tree: ast.Module) -> dict[str, list[str]]:
    prefix = next(
        (_text(o.value) for _, v in _assignments(tree.body)
         for o in getattr(v, "keywords", []) if o.arg == "prefix"), "",
    )  # fmt: skip
    routes = {}
    for func in ast.walk(tree):
        for dec in getattr(func, "decorator_list", []):
            method = getattr(getattr(dec, "func", None), "attr", "")
            if method in ROUTE_METHODS and dec.args:
                inputs = sorted(
                    param.arg
                    for param, default in zip(
                        reversed(func.args.args), reversed(func.args.defaults), strict=False
                    )
                    if getattr(getattr(default, "func", None), "id", "") in ROUTE_INPUTS
                )
                routes[f"{method.upper()} {_route(prefix + _text(dec.args[0]))}"] = inputs
    return dict(sorted(routes.items()))


def _endpoints(tree: ast.Module) -> set[str]:
    fragments = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    texts = (_text(n) for n in ast.walk(tree) if id(n) not in fragments)
    matches = (re.search(r"/transfer/[A-Za-z0-9_{}/-]+", text) for text in texts)
    return {_route(m.group()) for m in matches if m}


def _code(tree: ast.Module) -> str:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if ast.get_docstring(node) is not None and len(node.body) > 1:
                node.body = node.body[1:]
    return _dump(tree)


def _migration_head(files: dict[str, bytes]) -> str:
    revisions: set = set()
    parents: set = set()
    for path, data in files.items():
        if path.startswith("backend/migrations/versions/") and path.endswith(".py"):
            values = {k: _value(v) for k, v in _assignments(_tree(data, path).body)}
            revisions.add(values.get("revision"))
            down = values.get("down_revision")
            parents.update(down if isinstance(down, list) else [down])
    return ",".join(sorted(str(r) for r in revisions - parents if r))


def _shared(trees: dict[str, ast.Module], empty: ast.Module) -> dict[str, str]:
    columns = [
        f"{cls.name}:{_dump(item)}"
        for path, tree in trees.items()
        if path.startswith(APP + "models/")
        for cls in tree.body
        if isinstance(cls, ast.ClassDef)
        for item in cls.body
        if isinstance(item, ast.AnnAssign)
    ]
    shared = {"database schema": _digest(columns)}
    for label, prefix in SHARED_CODE.items():
        parts = {p: _code(t) for p, t in trees.items() if p.startswith(prefix)}
        if parts:
            shared[label] = _digest(parts)
    constants = dict(_assignments(trees.get(EMBEDDING, empty).body))
    shared["embeddings"] = _digest(
        {k: _dump(constants[k]) for k in EMBEDDING_CONSTANTS if k in constants}
    )
    return shared


def messaging_packages(backend_pins: str, worker_pins: str) -> dict[str, str]:
    """Require the same messaging libraries on both sides and return their versions."""
    backend, worker = parse_lock(backend_pins), parse_lock(worker_pins)
    differ = [
        f"{p}: backend {backend.get(p, 'absent')}, worker {worker.get(p, 'absent')}"
        for p in MESSAGE_PACKAGES
        if backend.get(p) != worker.get(p)
    ]
    if differ:
        raise CompatibilityError(
            "The backend and worker pin different messaging libraries.",
            "Align deployment/buildkit/backend/server-a-freeze.txt and "
            "deployment/buildkit/worker/requirements.lock.",
            "\n".join(differ),
        )
    return {p: backend[p] for p in MESSAGE_PACKAGES if p in backend}


def _celery_problems(celery: dict, declared: dict) -> list[str]:
    problems = [] if declared else ["no named Celery tasks were found"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(celery["queue"])):
        problems.append(f"no usable celery_multimodal_queue in {APP}core/config.py")
    if celery["broker"] not in ("redis", "rediss"):
        problems.append("the default Celery broker is not Redis")
    content = celery.get("accept_content")
    if isinstance(content, list) and celery.get("task_serializer", "json") not in content:
        problems.append("task_serializer is not in accept_content")
    return problems


def build_contract(files: dict[str, bytes], packages: dict[str, str]) -> dict:
    """Derive the contract from one commit and reject inconsistencies inside it."""
    trees = {
        p: _tree(d, p) for p, d in sorted(files.items()) if p.startswith(APP) and p.endswith(".py")
    }
    empty = ast.Module(body=[], type_ignores=[])
    declared: dict = {}
    owners: dict[str, str] = {}
    for path in (p for p in trees if b"task" in files[p]):
        for name, task in celery_tasks(files[path], path).items():
            declared[name] = task
            owners[name] = path[len("backend/") : -3].replace("/", ".")
    defaults = settings_defaults(files)
    celery, routed = _celery(trees.get(APP + "workers/celery_app.py", empty), defaults)
    routes = _routes(trees.get(APP + "api/v1/transfer.py", empty))

    served = {r.split(" ", 1)[1] for r in routes}
    missing = sorted(_endpoints(trees.get(APP + "services/transfer/client.py", empty)) - served)
    problems = _celery_problems(celery, declared) + _check_dispatch(trees, declared)
    problems += [f"the worker calls {e}, which the backend does not serve" for e in missing]
    if problems:
        raise CompatibilityError(
            "The backend/worker contract of this commit is inconsistent.",
            detail="\n".join(problems),
        )

    contract = {
        "format": FORMAT,
        "tasks": {n: t[1] for n, t in sorted(declared.items())},
        # Task -> module for every task routed to the worker queue.
        "worker_tasks": {
            n: owners[n] for n in sorted(declared) if any(fnmatchcase(n, r) for r in routed)
        },
        "celery": celery,
        "api": routes,
        "settings": {k: defaults[k] for k in SHARED_SETTINGS if k in defaults},
        "messaging": packages,
        "schema_head": _migration_head(files),
        "shared": _shared(trees, empty),
    }
    contract["digest"] = _digest(contract)
    return contract


# ---------------------------------------------------------------- comparisons


def comparable(old: dict | None, new: dict) -> bool:
    """Return whether an installed release carries this tool's compatibility metadata."""
    return bool(old) and old.get("format") == new.get("format")


def compare(old: dict | None, new: dict) -> list[str]:
    """List the differences between two contracts that can break a mixed pair."""
    if not comparable(old, new):
        return []
    labels = {"tasks": "task", "celery": "Celery setting", "api": "API route",
              "settings": "shared setting", "messaging": "library", "shared": "shared code"}  # fmt: skip
    found = []
    for part, label in labels.items():
        before, after = old.get(part, {}), new.get(part, {})
        for key in sorted(before.keys() | after.keys()):
            if key not in before:
                found.append(f"{label} '{key}' is new")
            elif key not in after:
                found.append(f"{label} '{key}' was removed")
            elif before[key] != after[key]:
                found.append(f"{label} '{key}' changed")
    if old.get("schema_head") != new.get("schema_head"):
        found.append(
            f"database revision moves from {old.get('schema_head')} to {new['schema_head']}"
        )
    return found


def require_compatible(installed: dict[str, dict | None], new: dict, accepted: str) -> list[str]:
    """Reject a contract change unless exactly this contract was accepted.

    Returns the differences that were accepted.
    """
    found = [
        f"{name}: {text}"
        for name, old in installed.items()
        if comparable(old, new)
        for text in compare(old, new)
    ]
    if found and accepted != new["digest"]:
        raise CompatibilityError(
            "This release may be incompatible with the backend/worker pair now in use.",
            f"Review the differences. If both servers will receive contract {new['digest']} "
            f"before either is activated, run again with --accept-contract {new['digest']}. "
            "Nothing was deployed.",
            "\n".join(found),
        )
    return found


def _mismatches(comp: str, art: dict, contract: dict) -> dict[str, bool]:
    if comp == "frontend":
        return {}
    lock = parse_lock(art.get("lock", ""))
    checks = {
        "messaging libraries": all(lock.get(p) == v for p, v in contract["messaging"].items())
    }
    if comp == "worker":
        body = art["meta"].get("worker", {})
        checks["worker queue"] = body.get("queue") == contract["celery"]["queue"]
        checks["worker tasks"] = set(contract["worker_tasks"]) <= set(body.get("tasks", []))
    return checks


def verify_metadata(artifacts: dict[str, dict], release: Release, contract: dict, top: str) -> None:
    """Require every artifact to describe the selected commit and contract."""
    for comp, art in artifacts.items():
        meta = art["meta"]
        source = meta.get("source", {})
        checks = {
            "release_id": meta.get("release_id") == art["top"] == top,
            "deployment_id": meta.get("deployment_id") == release.release_id,
            "component": meta.get("component") == comp,
            "app_version": meta.get("app_version") == release.app_version,
            "git_commit": source.get("git_commit") == release.git_commit,
            "snapshot_sha256": source.get("snapshot_sha256") == release.snapshot_sha256,
            "compatibility": meta.get("compatibility") == contract,
            **_mismatches(comp, art, contract),
        }
        wrong = [name for name, ok in checks.items() if not ok]
        if wrong:
            raise CompatibilityError(
                f"The {comp} artifact does not match release {release.release_id}.",
                "Build again. If this repeats, report it to the maintainer of this tool.",
                "Mismatched metadata: " + ", ".join(wrong),
            )
