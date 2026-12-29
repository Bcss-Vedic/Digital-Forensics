"""Compiled database migration runner.

Usage from the backend directory:
    python -c "from app.migrate import main; main()" <command> [target]
"""

import argparse
import importlib
import json
import logging
import sys

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import create_engine, pool

from app._migrations import REVISIONS
from app.core.config import get_settings
from app.database.base import Base
import app.models  # noqa: F401


class CompiledScriptDirectory(ScriptDirectory):
    def __init__(self):
        super().__init__(".")

    def _load_revisions(self):
        for entry in REVISIONS:
            module = importlib.import_module(entry["module"])
            if module.revision != entry["revision"] or module.down_revision != entry["down_revision"]:
                raise CommandError(f"Revision manifest mismatch for {entry['revision']}")
            yield Script(module, module.revision, entry["module"])


def _engine():
    return create_engine(get_settings().database_url, poolclass=pool.NullPool)


def current():
    engine = _engine()
    try:
        with engine.connect() as connection:
            return list(MigrationContext.configure(connection).get_current_heads())
    finally:
        engine.dispose()


def heads():
    return list(CompiledScriptDirectory().get_heads())


def history():
    script = CompiledScriptDirectory()
    return [rev.revision for rev in script.walk_revisions()]


def _run(direction, target):
    script = CompiledScriptDirectory()
    if direction == "upgrade":
        fn = lambda rev, context: script._upgrade_revs(target, rev)  # noqa: E731
    else:
        fn = lambda rev, context: script._downgrade_revs(target, rev)  # noqa: E731
    config = Config()
    engine = _engine()
    try:
        with EnvironmentContext(config, script, fn=fn, as_sql=False, destination_rev=target) as env:
            with engine.connect() as connection:
                env.configure(connection=connection, target_metadata=Base.metadata)
                with env.begin_transaction():
                    env.run_migrations()
    finally:
        engine.dispose()
    return current()


def upgrade(target="head"):
    return _run("upgrade", target)


def downgrade(target):
    return _run("downgrade", target)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="migrate", description="Database migrations")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("current")
    sub.add_parser("heads")
    sub.add_parser("history")
    sub.add_parser("manifest")
    up = sub.add_parser("upgrade")
    up.add_argument("target", nargs="?", default="head")
    down = sub.add_parser("downgrade")
    down.add_argument("target")
    down.add_argument("--yes", action="store_true", help="confirm destructive downgrade")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s", stream=sys.stderr)
    try:
        if args.command == "current":
            result = current()
        elif args.command == "heads":
            result = heads()
        elif args.command == "history":
            result = history()
        elif args.command == "manifest":
            result = [dict(entry) for entry in REVISIONS]
        elif args.command == "upgrade":
            result = upgrade(args.target)
        else:
            if not args.yes:
                print("Downgrade can delete data. Re-run with --yes to confirm.", file=sys.stderr)
                raise SystemExit(2)
            result = downgrade(args.target)
    except CommandError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, indent=2))
