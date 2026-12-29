"""Stage the worker-only application package from a source snapshot."""

import ast
import re
import shutil
import sys
from pathlib import Path

src, stage = (Path(a) for a in sys.argv[1:3])
base = src / "backend"
ROOTS = ["app.workers.celery_app", "app.workers.ingestion_tasks", "app.workers.multimodal_tasks"]


def modname(p) -> str:
    """Dotted module name of a source file."""
    parts = list(p.relative_to(base).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


mods = {modname(p): p for p in (base / "app").rglob("*.py")}
external = set()


def deps(name) -> set[str]:
    """Modules imported by ``name``."""
    p = mods[name]
    pkg = name if p.name == "__init__.py" else name.rpartition(".")[0]
    out = set()
    for node in ast.walk(ast.parse(p.read_bytes())):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                anchor = pkg.split(".")
                anchor = anchor[: len(anchor) - node.level + 1]
                target = ".".join(anchor + ([node.module] if node.module else []))
            else:
                target = node.module
            out.add(target)
            for a in node.names:
                out.add(f"{target}.{a.name}")
        elif isinstance(node, ast.Call) and getattr(
            node.func, "attr", getattr(node.func, "id", "")
        ) in ("import_module", "__import__"):
            raise SystemExit(f"dynamic import in {name}")
    return out


seen = set()
todo = list(ROOTS)
while todo:
    n = todo.pop()
    if n in seen:
        continue
    seen.add(n)
    for d in deps(n):
        if d == "app" or d.startswith("app."):
            if d in mods:
                todo.append(d)
            parent = d.rpartition(".")[0]
            while parent:
                if parent in mods:
                    todo.append(parent)
                parent = parent.rpartition(".")[0]
        elif d:
            external.add(d.split(".")[0])
    parent = n.rpartition(".")[0]
    while parent:
        if parent in mods:
            todo.append(parent)
        parent = parent.rpartition(".")[0]

app = stage / "app"
for n in sorted(seen):
    rel = mods[n].relative_to(base)
    (stage / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(mods[n], stage / rel)

cfg = app / "core" / "config.py"
text = cfg.read_text(encoding="utf-8")
for old, new in [
    ('extra="ignore",', 'extra="ignore",\n        hide_input_in_errors=True,'),
    (
        'secret_key: str = "change-me-in-production-use-openssl-rand-hex-32"',
        "secret_key: str = Field(..., min_length=1)",
    ),
    ('postgres_password: str = "change-me-postgres-password"', 'postgres_password: str = ""'),
]:
    if text.count(old) != 1:
        raise SystemExit(f"config patch target not found: {old!r}")
    text = text.replace(old, new)
# Any default database URL is dropped, whatever placeholder credentials it carries.
text, n = re.subn(
    r'database_url: str = (?:\(\s*)?"[^"\n]*"(?:\s*\))?(?=\n)',
    "database_url: str = Field(..., min_length=1)",
    text,
)
if n != 1:
    raise SystemExit("config patch target not found: database_url default")
cfg.write_text(text, encoding="utf-8", newline="\n")

for d in [app, *[p for p in app.rglob("*") if p.is_dir()]]:
    init = d / "__init__.py"
    if not init.exists():
        init.write_bytes(b"")

modules = []
for p in app.rglob("*.py"):
    parts = list(p.relative_to(stage).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    modules.append(".".join(parts))
(stage / "modules.txt").write_text("\n".join(sorted(modules)) + "\n", newline="\n")
(stage / "excluded.txt").write_text("\n".join(sorted(set(mods) - seen)) + "\n", newline="\n")
third = sorted(e for e in external if e not in sys.stdlib_module_names and e != "__future__")
(stage / "external.txt").write_text("\n".join(third) + "\n", newline="\n")
print(f"staged {len(seen)} of {len(mods)} source modules ({len(modules)} compiled units)")
print("excluded:", " ".join(sorted(set(mods) - seen)))
print("external:", " ".join(third))
