#!/usr/bin/env bash
# Provision the Linux build environment used by deployment/deploy.py.
# Usage: setup_build_env.sh <absolute-base-dir>
# Tool versions follow release-candidate/build/setup_env.sh.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="${1:-}"
case "$BASE" in
  /?*) ;;
  *) echo "usage: $0 <absolute-base-dir>   (then set [build] linux_python and wheelhouse in deploy_config.toml)" >&2; exit 2;;
esac
NUITKA="${DF_NUITKA:-4.4.4}"
PIP="${DF_PIP:-26.3.1}"

SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo"
if [ -z "${DF_SKIP_APT:-}" ]; then
  export DEBIAN_FRONTEND=noninteractive
  $SUDO apt-get update -q
  $SUDO apt-get install -y -q --no-install-recommends \
    python3.12 python3.12-dev python3.12-venv gcc make libc6-dev binutils ccache ca-certificates
fi

mkdir -p "$BASE/wheelhouse"
tr -d '\r' < "$HERE/backend/server-a-freeze.txt" > "$BASE/freeze.txt"
tr -d '\r' < "$HERE/backend/encoder-pins.txt" >> "$BASE/freeze.txt"
[ -x "$BASE/buildenv/bin/python" ] || "${DF_PYTHON:-python3.12}" -m venv "$BASE/buildenv"
"$BASE/buildenv/bin/pip" install -q "pip==$PIP"
"$BASE/buildenv/bin/pip" download --no-deps --only-binary=:all: -r "$BASE/freeze.txt" -d "$BASE/wheelhouse"
"$BASE/buildenv/bin/pip" install -q --no-index --no-deps --find-links "$BASE/wheelhouse" -r "$BASE/freeze.txt"
"$BASE/buildenv/bin/pip" install -q --no-deps "Nuitka==$NUITKA"
"$BASE/buildenv/bin/pip" check
rm -f "$BASE/freeze.txt"
echo "Build environment ready. Set these in deploy_config.toml:"
echo "[build]"
echo "linux_python = \"$BASE/buildenv/bin/python\""
echo "wheelhouse = \"$BASE/wheelhouse\""
