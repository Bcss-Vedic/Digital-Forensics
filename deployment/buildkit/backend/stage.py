"""Prepare the backend staging tree and the migration revision manifest."""

import ast
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

src, stage, overlay, manifest_out = (Path(a) for a in sys.argv[1:5])
app = stage / "app"
shutil.copytree(src / "backend" / "app", app)

# Remove placeholder credentials and require external configuration.
cfg = app / "core" / "config.py"
text = cfg.read_text(encoding="utf-8")
replacements = [
    ('extra="ignore",', 'extra="ignore",\n        hide_input_in_errors=True,'),
    (
        'secret_key: str = "change-me-in-production-use-openssl-rand-hex-32"',
        "secret_key: str = Field(..., min_length=1)",
    ),
    ('postgres_password: str = "change-me-postgres-password"', 'postgres_password: str = ""'),
]
for old, new in replacements:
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

# Fold Alembic revisions into the compiled package.
mig = app / "_migrations"
mig.mkdir()
revisions = []
for path in sorted((src / "backend" / "migrations" / "versions").glob("*.py")):
    data = path.read_bytes()
    tree = ast.parse(data)
    values = {}
    for node in tree.body:
        target = (
            node.target
            if isinstance(node, ast.AnnAssign)
            else (node.targets[0] if isinstance(node, ast.Assign) else None)
        )
        if isinstance(target, ast.Name) and target.id in (
            "revision",
            "down_revision",
            "branch_labels",
            "depends_on",
        ):
            values[target.id] = ast.literal_eval(node.value)
    name = "r" + re.sub(r"\W", "_", path.stem)
    (mig / f"{name}.py").write_bytes(data)
    revisions.append(
        {
            "revision": values["revision"],
            "down_revision": values.get("down_revision"),
            "branch_labels": values.get("branch_labels"),
            "depends_on": values.get("depends_on"),
            "module": f"app._migrations.{name}",
            "source_sha256": hashlib.sha256(data).hexdigest(),
        }
    )

ids = {r["revision"] for r in revisions}
parents = {r["down_revision"] for r in revisions if r["down_revision"]}
heads = sorted(ids - parents)
if len(heads) != 1:
    raise SystemExit(f"expected a single migration head, found {heads}")

(mig / "__init__.py").write_text(
    "REVISIONS = " + repr(tuple(revisions)) + "\n", encoding="utf-8", newline="\n"
)
shutil.copyfile(overlay / "migrate.py", app / "migrate.py")

for d in [app, *[p for p in app.rglob("*") if p.is_dir()]]:
    init = d / "__init__.py"
    if not init.exists():
        init.write_bytes(b"")

manifest = {"format": 1, "runner": "app.migrate", "head": heads[0], "revisions": revisions}
manifest_out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")

modules = []
for p in app.rglob("*.py"):
    parts = list(p.relative_to(stage).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    modules.append(".".join(parts))
(stage / "modules.txt").write_text(
    "\n".join(sorted(modules)) + "\n", encoding="utf-8", newline="\n"
)
print(f"staged {len(modules)} modules, {len(revisions)} revisions, head {heads[0]}")
