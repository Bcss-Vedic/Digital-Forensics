# Digital Forensics deployment

`deployment/deploy.py` builds protected application artifacts from the current local checkout and places them on one server.

```bash
python deployment/deploy.py --server-a    # compiled backend and prebuilt frontend
python deployment/deploy.py --server-c    # compiled Celery worker
```

Each command works alone and contacts only its own server. Both run the whole workflow: configuration, local source, build, packaging, transfer, verification and reporting.

> **Limits.** The commands deploy files only. They never start, stop, restart, enable or disable a service, never edit systemd units, users, environment or ports, and never migrate databases or install models.

Two outcomes are reported separately:

- **Artifact deployment:** the new files are installed and verified.
- **Runtime activation:** a running process uses them. This needs an administrator and is always reported as pending or not active.

## 1. Prerequisites

| Requirement | Details |
| --- | --- |
| Python | 3.11 or newer to run the tool; 3.12 recommended |
| Git | A local Git checkout of the project. The command reads the code currently in that checkout |
| Node.js and npm | For `--server-a`. Vite 6 supports Node.js 18, 20 or 22+ |
| OpenSSH or Paramiko | Key and agent authentication use the system SSH client. Passwords need `pip install -r deployment/requirements.txt` |
| Linux build environment | x86_64 Ubuntu 24.04 with Nuitka, used natively, through WSL 2 or through Docker |
| Local disk | About 15 GiB for the build environment and 8 GiB for temporary files and artifacts |
| Server access | An SSH account that can write to the releases, incoming and backups directories, or to the parent of a new `production_root`. No sudo |

## 2. Initial setup

### Nuitka build environment

The servers load `app.cpython-312-x86_64-linux-gnu.so`, which must be compiled on x86_64 Linux with Python 3.12 and glibc 2.39 or older. `buildkit/setup_build_env.sh <absolute-base-dir>` installs gcc, the Python 3.12 headers, ccache, Nuitka and the pinned runtime dependencies. It prints the values for `linux_python` and `wheelhouse`. `DF_PYTHON`, `DF_NUITKA`, `DF_PIP` and `DF_SKIP_APT` override its defaults.

Choose `[build] runner` explicitly.

**WSL (Windows)**

```powershell
wsl --install -d <distro>
wsl -d <distro> -u <user> -- bash deployment/buildkit/setup_build_env.sh <absolute-base-dir>
```

Set `runner = "wsl"`, `wsl_distro`, `wsl_user` and `wsl_mount_root` (the automount root in `wsl.conf`).

**Linux (Ubuntu 24.04)**

```bash
bash deployment/buildkit/setup_build_env.sh <absolute-base-dir>
```

Set `runner = "native"`.

**Docker (macOS, or Linux distributions newer than Ubuntu 24.04)**

```bash
docker build --platform linux/amd64 --build-arg BUILD_HOME=<absolute-base-dir> -t <image-tag> deployment/buildkit
```

Set `runner = "docker"`, `docker_image`, `docker_volume`, `docker_cache_dir` and `docker_mount_root`, plus `linux_python = "<absolute-base-dir>/buildenv/bin/python"` and `wheelhouse = "<absolute-base-dir>/wheelhouse"`. On Apple Silicon the build runs under emulation and is much slower.

To reuse an existing environment, set `linux_python` and `wheelhouse` to its paths inside Linux.


### Configuration file

```bash
python deployment/deploy.py --init-config
```

This creates `deployment/deploy_config.toml` from [`deploy_config.example.toml`](deploy_config.example.toml). Git ignores your copy. Each developer keeps their own. Replace every `<placeholder>` that your commands need, and paste each server password in `password`. Ports are plain integers. Clear unused optional keys with `""` or `[]`.

The tool has no built-in locations. Before doing any work, it lists all missing keys for the requested command together with the file in which to set them. Use `--config other.toml` to load a different file and `--dry-run` to check it.

**Path rules** for `[local]`, `ssh_key_path`, `known_hosts` and `password_file`:

- `~` and `~/...` (also `~\...` on Windows) expand to your home directory.
- `$VAR` and `${VAR}`, and `%VAR%` on Windows, are expanded. An undefined variable is an error.
- **Relative paths start from the folder that contains the configuration file**, normally `deployment/`.
- Put Windows paths in single quotes. A Windows path on Linux or macOS, or a POSIX path on Windows, is rejected.
- Executables accept a path, a command name or `"auto"`. Only `"auto"` looks up the conventional name on `PATH`.

Paths in `[build]` are absolute paths inside the Linux build environment. On servers, `production_root` is absolute and its children may be relative to it.

### Authentication and identity

- `auth = "key"` with `ssh_key_path`, `auth = "agent"`, or `auth = "password"`. Paste the password in `password`. `password_env`, `password_file`, or a hidden prompt are optional alternatives.
- Host keys must already be in `known_hosts`. Connect once with plain `ssh` and verify the fingerprint with the infrastructure owner. Only `strict_host_key_checking = "yes"` is accepted.
- `expected_hostname` is required and must equal the output of `hostname` on that server.
- `[safety] forbidden_hosts` lists addresses or host names that must never be used. Server A and Server C cannot share an address or host name.

### AI models

Models are installed and managed separately. Deployment never bundles, downloads, copies or changes them, and never edits model settings. The application keeps loading them through its existing configuration.

| Model | Where it runs | How it is located |
| --- | --- | --- |
| Embedding (`multilingual-e5-base`) | In-process on both servers: the backend for search, indexing and the AI check; the worker for final indexing | `EMBEDDING_MODEL`, an absolute directory in production |
| Transcription (Whisper `large-v3`, fixed in `audio_agent`) | In-process in the worker | Hugging Face cache under `HF_HOME` |
| Language and vision | Remote Ollama or vLLM endpoint, chosen by `LLM_PROVIDER` | `OLLAMA_BASE_URL`, `LLM_DEFAULT_MODEL`, `LLM_VISION_MODEL` |

A missing or invalid local model is reported as a **runtime dependency issue**. Deployment still succeeds, with a warning. List existing model directories in `[server_x.model_dirs]` to have them checked and protected. `check_model_dependencies = false` skips the checks.

## 3. Commands

Add one of these to `--server-a` or `--server-c`:

| Option | Effect |
| --- | --- |
| none | Build and deploy |
| `--dry-run` | Check configuration and source, print the plan. Contacts Git only |
| `--preflight` | Check configuration, source, server and compatibility without building or changing anything |
| `--build-only` | Build and validate artifacts without contacting a server |
| `--rollback` | Select the previous release again, restoring its files from the backup if needed |

| Modifier | Effect |
| --- | --- |
| `--version 0.2.0-rc1` | Version for this run |
| `--accept-contract DIGEST` | Accept one specific contract change (section 5) |
| `-c FILE`, `--no-color`, `-v` | Other configuration, plain output, detailed output |

## 4. Source and versioning

Every run reads the current local checkout named by `local.repo_path`. Tracked files, local edits and untracked build files are included. Ignored files are left out. Before transferring, it checks that those local build files have not changed during the build.

The working tree is read and never modified. `VITE_*` variables from your shell are ignored; use `[build.frontend_env]` instead.

The copy of the tool you run (`deploy.py`, `dfdeploy/`, `buildkit/`) must match the one in that local checkout. If it differs, run the command from the same checkout.

IDs look like `<prefix>-<version>[-<type>]-<commit>`. If the local build files differ from that commit, the ID also includes a short hash of those files. The worker uses `worker_prefix`. Both `RELEASE.json` files share `deployment_id`, the full commit and the contract digest. Use the same `[release]` values across the team so the IDs match.

Existing releases are never overwritten. To deploy the same commit again, pass another `--version`. Every run builds fresh into `<output_dir>/<release>/<timestamp>/`. Earlier artifacts are kept for reference and never deployed.

## 5. Backend and worker compatibility

The contract is derived from the source before any build:

- Celery task names and parameters, and statically visible dispatch calls
- queues, routing and serializers
- pinned `celery`, `kombu` and `redis` versions
- transfer API routes and the endpoints the worker calls
- orchestration, transfer manifest, vector and embedding interface code, database columns and migration head

Because the commands are independent, the other server is not contacted. The new contract is compared with the release selected on this server and with any release its services use. Inconsistencies inside one commit are always rejected.

An installed release from before this tool has no compatibility metadata. That is a normal previous deployment: the run warns and continues, then records the new contract. A later release whose recorded contract actually differs still stops the run. If every difference is expected and you will deploy the same commit to **both** servers before either is activated, rerun with the printed `--accept-contract DIGEST`. As long as a service still uses the older comparable release, later runs ask again.

On the server, Redis URLs and task routing are validated, and evidence transfer must be off on the backend. Keeping the settings of both servers aligned (queue, Qdrant prefix, transfer token) remains an administrator's task.

## 6. Deployment behaviour

1. Check configuration, source, contract and build environment.
2. Connect and inspect identity, layout, permissions, disk space, lock, shared configuration and backup capacity. Nothing is written yet.
3. Build in a temporary directory. Packages with source code, secrets or model weights are rejected.
4. Take the lock and, for an existing installation, save the current release to `<backups_dir>/<release>`.
5. Upload to a private staging folder in `incoming_dir` and compare SHA-256.
6. Extract and verify in staging, then move the complete tree into `releases_dir`.
7. On Server A create `backend/.venv` offline from the bundled wheels and link `backend/.env` to `env_file`. On Server C reuse `venv_dir`.
8. Validate the runtime as the SSH user, with model downloads disabled.
9. Verify all files and metadata again, confirm that shared resources and service configuration are unchanged, and record the selection in `<releases_dir>/.deployment.json`.

| Target | Behaviour |
| --- | --- |
| Fresh (missing or empty layout) | Creates the directories. Missing shared configuration or runtime only produces a warning |
| Existing | Identifies the current release, backs it up, keeps all releases |
| Different from the path a service uses | Treated as a new target. The old installation is untouched and the difference is reported |
| Unrecognized content | Refused |

```text
<releases_dir>/<prefix>-<id>/
  RELEASE.json  MANIFEST.sha256
  backend/   app.cpython-312-x86_64-linux-gnu.so  MIGRATIONS.json  requirements.lock  wheels/  .venv/  .env
  frontend/  serve_frontend.py  dist/

<releases_dir>/<worker_prefix>-<id>/
  RELEASE.json  MANIFEST.sha256  MODULES.txt  requirements.lock
  worker/app.cpython-312-x86_64-linux-gnu.so  bin/run-worker.sh  deploy/INSTALL.md
```

Releases are readable by their group. Set `release_group` when the service account needs access through a group. A pending database migration is only reported; an administrator applies it with `.venv/bin/python -c "from app.migrate import main; main()" upgrade` from `backend/`.

## 7. Recovery

A failure removes that run's staging and any incomplete release, and leaves earlier releases alone. The summary names the failed stage, the state of both servers and the recovery step. Rerun the same command after fixing the cause.

| Situation | Action |
| --- | --- |
| Wrong release deployed | `--rollback`. This restores the selection and the files. Services are not switched |
| Exit code 3 (`UNKNOWN`) | When the server is reachable and nothing is running, remove the named `.dfdeploy.lock` and `.dfdeploy-<token>`, then run `--preflight` |
| Rollback refuses a damaged release in use by a service | An administrator repairs it from the backup that is named |
| Disk fills up | Old releases and backups are never deleted automatically. Prune them under your own policy. Each backend release takes roughly 9 GiB |

Roll back the matching side as well if the two contracts differ.

## 8. Exit codes and troubleshooting

Logs are JSON lines in `<log_dir>/deploy-<timestamp>.jsonl`.

| Code | Meaning |
| --- | --- |
| 0 | Success, possibly with warnings |
| 1 | Unexpected error |
| 2 | Usage or configuration |
| 3 | Manual recovery needed |
| 4 | Build or package |
| 5 | SSH connection |
| 6 | Authentication |
| 7 | Server preflight |
| 8 | Transfer |
| 9 | Checksum or metadata |
| 10 | Operation on the server |
| 11 | Git source |
| 12 | Compatibility |
| 130 | Interrupted |

| Message | Fix |
| --- | --- |
| `does not contain the deployment utility` | Run the command from a checkout that contains `deployment/` |
| `is not in the Server A freeze` | Add pins to `buildkit/backend/server-a-freeze.txt` or `encoder-pins.txt` and rerun `setup_build_env.sh` |
| `Worker imports new third-party modules` | Update `buildkit/worker/requirements.lock` and `external-modules.txt`, and upgrade the shared runtime |
| `runtime does not match requirements.lock` | Align `venv_dir` with the lock |
| `config patch target not found` | Align the staging scripts with `backend/app/core/config.py` |
| `Build glibc ... is newer` | Use `runner = "docker"` |
