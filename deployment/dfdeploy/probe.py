"""Validation probe executed by the application's Python interpreter.

Used in the build environment and on the servers. It never starts a server or a Celery worker,
never consumes tasks and never prints environment values. Results go to stdout on a line prefixed
with DFPROBE. Failures in the "advisory" and "model" groups are warnings for the client.
"""

import contextlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import socket
import sys
from urllib.parse import unquote, urlsplit

SENSITIVE = re.compile(r"(PASS|PWD|SECRET|TOKEN|KEY|URL|BACKEND|DSN|CREDENTIAL|AUTH)", re.I)
STORAGE_FIELDS = ["storage_root", "originals_dir", "derivatives_dir", "thumbnails_dir",
                  "transcripts_dir", "reports_dir", "manifests_dir"]  # fmt: skip
WORKER_EXCLUDED = ["app.main", "app.api.v1.router", "app.core.security"]


def scrub(text):
    """Mask secrets in a message."""
    text = str(text)
    for key, value in sorted(os.environ.items(), key=lambda item: -len(item[1])):
        if value and len(value) >= 4 and SENSITIVE.search(key):
            text = text.replace(value, f"<{key}>")
            with contextlib.suppress(ValueError):
                password = urlsplit(value).password
                if password:
                    text = text.replace(password, "***").replace(unquote(password), "***")
    text = re.sub(r"(://[^\s:/@]*):[^\s/]+@", r"\1:***@", text)
    pattern = r"""(?i)((?:password|passwd|secret|token)[\w-]*["']?\s*[=:]\s*)\S+"""
    return re.sub(pattern, r"\1***", text)[:400]


def need(condition, message):
    """Fail the current check unless ``condition`` holds."""
    if not condition:
        raise RuntimeError(message)


def block_network():
    """Make every outgoing connection fail."""

    def blocked(*_args, **_kwargs):
        raise ConnectionRefusedError("network disabled during build validation")

    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = blocked


def normalize(name):
    """Canonical Python package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def check_dependencies(lock):
    """Confirm that every locked package is installed at the locked version."""
    have = {
        normalize(d.metadata["Name"]): d.version
        for d in importlib.metadata.distributions()
        if d.metadata["Name"]
    }
    bad = [f"{n}=={v} (found {have.get(n, 'none')})" for n, v in lock.items() if have.get(n) != v]
    need(not bad, "runtime does not match requirements.lock: " + ", ".join(bad[:8]))
    return f"{len(lock)} locked packages present"


def check_imports(code_dir, modules):
    """Import every module and confirm it is Nuitka-compiled."""
    need(sys.version_info[:2] == (3, 12), "Python 3.12 required")
    app = importlib.import_module("app")
    origin = os.path.abspath(app.__file__)
    need(origin.startswith(os.path.abspath(code_dir) + os.sep), "app was imported from elsewhere")
    for name in modules:
        loader = type(importlib.import_module(name).__spec__.loader).__name__
        need(loader == "nuitka_module_loader", f"{name} is not Nuitka-compiled")
    return f"{len(modules)} compiled modules imported"


def check_api():
    """Confirm that the API exposes routes."""
    count = len(importlib.import_module("app.main").app.openapi().get("paths", {}))
    need(count > 0, "no API routes")
    return f"{count} API paths"


def check_migrations(head):
    """Confirm the compiled migration head."""
    need(
        importlib.import_module("app.migrate").heads() == [head], "compiled migration head mismatch"
    )
    return head


def check_database(head):
    """Compare the database revision with the release. Nothing is migrated."""
    migrate = importlib.import_module("app.migrate")
    current = ",".join(migrate.current())
    need(
        current == head,
        f"database is at '{current or 'base'}' and this release expects '{head}'. "
        "A database migration is needed before this release is activated",
    )
    return f"database revision {current}"


def check_exclusions():
    """Confirm that API modules are absent from the worker."""
    for name in WORKER_EXCLUDED:
        try:
            importlib.import_module(name)
        except ImportError:
            continue
        raise RuntimeError(f"{name} must not be in the worker build")
    return "API modules excluded"


def check_tasks(expected, worker_tasks=()):
    """Confirm Celery registration and routing to the worker queue."""
    from app.core.config import get_settings
    from app.workers.celery_app import celery_app

    celery_app.loader.import_default_modules()
    found = sorted(n for n in celery_app.tasks if not n.startswith("celery."))
    need(found == sorted(expected), f"task mismatch: {sorted(set(found) ^ set(expected))}")
    queue = get_settings().celery_multimodal_queue
    for name in worker_tasks:
        need(name in found, f"{name} is missing from this build")
        routed = celery_app.amqp.router.route({}, name)["queue"].name
        need(routed == queue, f"{name} is not routed to CELERY_MULTIMODAL_QUEUE")
    return f"{len(found)} Celery tasks registered"


def check_messaging(settings, component):
    """Confirm that the shared configuration can connect this component to its peer."""
    for name in ("celery_broker_url", "celery_result_backend"):
        scheme = urlsplit(str(getattr(settings, name))).scheme
        need(scheme in ("redis", "rediss", "unix"), f"{name.upper()} does not point to Redis")
    if component == "backend":
        need(not getattr(settings, "evidence_transfer_enabled", False),
             "EVIDENCE_TRANSFER_ENABLED must be off on the backend, which holds the evidence")  # fmt: skip
    return "Redis messaging settings are usable"


def check_storage(settings, component, storage):
    """Confirm that every storage setting resolves inside the configured storage."""
    want = os.path.normpath(storage)
    fields = list(STORAGE_FIELDS)
    if component == "worker" or getattr(settings, "evidence_transfer_enabled", False):
        fields.append("evidence_transfer_temp_dir")  # unused while transfer is disabled
    for name in fields:
        if hasattr(settings, name):
            path = os.path.normpath(os.path.abspath(str(getattr(settings, name))))
            need(
                path == want or path.startswith(want + "/"), f"{name.upper()} is outside {storage}"
            )
    return f"storage resolves under {want}"


def check_models(models):
    """Confirm that the configured model directories exist and are readable."""
    absent = [f"'{k}' ({p})" for k, p in models.items() if not os.access(p, os.R_OK | os.X_OK)]
    need(not absent, "model directory missing or unreadable: " + ", ".join(absent))
    return f"{len(models)} model directories readable"


def check_embedding(settings):
    """Inspect the embedding model that this component would load in-process."""
    service = importlib.import_module("app.services.ai.embedding_service")
    if not hasattr(service, "verified_model_required") or not service.verified_model_required():
        return "this environment does not require a verified embedding model"
    need(
        importlib.util.find_spec("sentence_transformers") is not None,
        "sentence_transformers missing",
    )
    need(
        os.path.isabs(str(settings.embedding_model)),
        "EMBEDDING_MODEL must be an absolute path to an installed E5 model; generating "
        "embeddings will fail until it is provided",
    )
    service.verify_model_directory(settings.embedding_model, settings.embedding_model_revision)
    return "pinned E5 model verified"


def check_whisper(name):
    """Look up the Whisper weights in the local Hugging Face cache without downloading."""
    from faster_whisper.utils import download_model

    try:
        download_model(name, local_files_only=True)
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError(f"Whisper '{name}' was not found under HF_HOME") from None
    return f"Whisper '{name}' found in the model cache"


def check_model_dependencies(check, args, settings):
    """Report models used here. A library absent from the runtime means the model is unused here."""
    used = args.get("runtime_models", {})
    if args.get("model_dirs"):
        check("models", check_models, args["model_dirs"], group="model")
    if "embedding" in used:
        check("embedding-model", check_embedding, settings, group="model")
    if "whisper" in used and importlib.util.find_spec("faster_whisper") is not None:
        check("whisper-model", check_whisper, used["whisper"]["name"], group="model")


def main(args):
    """Run the checks for one component and print the results."""
    results = []

    def check(name, func, *func_args, group="runtime"):
        result = {"name": name, "ok": True, "group": group}
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                result["detail"] = scrub(func(*func_args))
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - reported to the caller
            result.update(ok=False, detail=f"{type(exc).__name__}: {scrub(exc)}")
        results.append(result)
        return result["ok"]

    component, remote = args["component"], args.get("mode") == "remote"
    sys.path.insert(0, args["code_dir"])
    if not remote:
        block_network()
    if args.get("lock"):
        check("dependencies", check_dependencies, args["lock"])

    if check("imports", check_imports, args["code_dir"], args["modules"]):
        if component == "backend":
            check("api", check_api)
            check("migrations", check_migrations, args["migration_head"])
        else:
            check("exclusions", check_exclusions)
        check("celery", check_tasks, args["tasks"], args.get("worker_tasks", []))

        if remote:
            settings = importlib.import_module("app.core.config").get_settings()
            check("storage", check_storage, settings, component, args["storage"])
            check("messaging", check_messaging, settings, component, group="compatibility")
            if args.get("check_models"):
                check_model_dependencies(check, args, settings)
            if component == "backend":
                check("database", check_database, args["migration_head"], group="advisory")

    print("DFPROBE " + json.dumps(results), flush=True)
