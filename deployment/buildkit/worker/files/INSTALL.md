# Compiled Digital Forensics Worker

`deployment/deploy.py --server-c` builds this release and places it in `releases_dir`. The tool deploys artifacts only. It does not install, edit, start, stop or enable any service.

## What the release expects

These locations come from the `[server_c]` section of the operator's `deploy_config.toml`:

- `releases_dir/<release>`: this immutable release
- `venv_dir`: a shared Python 3.12 runtime matching `requirements.lock`
- `env_file`: runtime configuration
- `storage_dir`: writable runtime area
- `model_dirs`: model weights, kept outside the release

## Activation by an administrator

The service that runs this release should:

- set `WorkingDirectory` to `<release>/worker`;
- start `<release>/bin/run-worker.sh`;
- load the environment file and set `Environment=DF_WORKER_VENV=<venv_dir>`;
- run as an account that can read the release, the runtime and the models, and write to storage.
