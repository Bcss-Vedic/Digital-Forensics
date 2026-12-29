#!/usr/bin/env python3
"""Digital Forensics deployment utility. Run with --help for options."""

import sys
from pathlib import Path

if sys.version_info < (3, 11):  # noqa: UP036 - explains the requirement to older interpreters
    sys.exit("deploy.py requires Python 3.11 or newer")

sys.dont_write_bytecode = True  # keep the working tree clean
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfdeploy.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
