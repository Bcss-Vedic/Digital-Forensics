#!/usr/bin/env bash
# Launch the compiled Digital Forensics worker. Configuration comes from the environment.
set -euo pipefail
REL="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${DF_WORKER_VENV:?DF_WORKER_VENV must be set in the service unit}"
VENV="$(cd "$VENV" && pwd)"
SP="$VENV/lib/python3.12/site-packages"
CONCURRENCY="${DF_WORKER_CONCURRENCY:-1}"
# The build inserts the application default for this setting.
QUEUE="${CELERY_MULTIMODAL_QUEUE:-@DEFAULT_QUEUE@}"

for v in SECRET_KEY DATABASE_URL CELERY_BROKER_URL CELERY_RESULT_BACKEND STORAGE_ROOT EVIDENCE_TRANSFER_TOKEN; do
  if [ -z "${!v:-}" ]; then echo "missing required setting: $v" >&2; exit 78; fi
done

# CTranslate2 loads CUDA 12 cuBLAS at runtime.
export LD_LIBRARY_PATH="$SP/nvidia/cublas/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONPATH="$REL/worker"
export PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export HF_HUB_DISABLE_TELEMETRY=1
cd "$REL/worker"
exec "$VENV/bin/celery" -A app.workers.celery_app.celery_app worker \
  --queues "$QUEUE" \
  --hostname "@WORKER_NAME@@%h" \
  --pool prefork \
  --concurrency "$CONCURRENCY" \
  --prefetch-multiplier 1 \
  --max-memory-per-child "${DF_WORKER_MAX_MEMORY_KB:-12582912}" \
  --loglevel "${LOG_LEVEL:-INFO}" \
  --without-mingle --without-gossip \
  "$@"
