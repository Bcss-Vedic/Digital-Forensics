"""Artifact deployment to one server: inspect, back up, transfer, install, verify and record."""

from __future__ import annotations

import secrets
import time
from pathlib import Path

from . import package
from .agent import CHECKSUM_FAILED
from .config import ServerConfig
from .contract import comparable, require_compatible
from .errors import (
    ChecksumError,
    CompatibilityError,
    ConnectionLostError,
    DeployError,
    PreflightError,
    RecoveryError,
    RemoteError,
    TransferError,
)
from .remote import HERE, Remote
from .reporting import Reporter, human_size

STAGE_BACKUP = "Preparing destination and backing up"
STAGE_TRANSFER = "Transferring artifacts"
STAGE_VERIFY = "Verifying SHA-256 checksums"
STAGE_INSTALL = "Deploying the release"
STAGE_RECORD = "Verifying deployment"
DEPLOY_STAGES = [STAGE_BACKUP, STAGE_TRANSFER, STAGE_VERIFY, STAGE_INSTALL, STAGE_RECORD]
MODEL_NOTE = "Models are managed separately; this tool never installs or changes them."

REQUIRED_ENV = {
    "backend": ("SECRET_KEY", "DATABASE_URL"),
    "worker": ("SECRET_KEY", "DATABASE_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND",
               "STORAGE_ROOT", "EVIDENCE_TRANSFER_TOKEN"),
}  # fmt: skip
DISK_FACTOR = {"backend": 3.5, "worker": 1.5}  # the backend also unpacks wheels into a virtualenv
PENDING = "Artifacts deployed successfully, but services were not restarted. Runtime activation remains pending."
RUNTIME_PENDING = (
    "PENDING - services were not restarted; running processes may keep using older code"
)


class Deployer:
    """Drives the remote side of one deployment or rollback."""

    sleep = staticmethod(time.sleep)

    def __init__(self, cfg: ServerConfig, release: str, remote: Remote, rep: Reporter):
        self.cfg, self.release, self.remote, self.rep = cfg, release, remote, rep
        self.component = cfg.components[0]
        self.token = secrets.token_hex(6)
        self.pre: dict = {}
        self.staged = False
        self.checksum = "not performed"
        self.backup = "none"
        self.detection = "not inspected"
        self.status = "NOT DEPLOYED - nothing was changed on the server"
        self.runtime = "UNCHANGED - this tool does not control services"
        self.stage_dir = ""
        self.model_issues: list[str] = []
        self.model_status = "not checked"
        self.preserved = False
        self.moved = False  # an existing service uses a different installation
        self.remote.ctx = {
            "server": cfg.name, "section": cfg.section, "components": list(cfg.components),
            "root": cfg.production_root, "releases": cfg.releases_dir,
            "incoming": cfg.incoming_dir, "backups": cfg.backups_dir, "shared": cfg.shared_dir,
            "storage": cfg.storage_dir, "env": cfg.env_file, "venv": cfg.venv_dir,
            "models": cfg.model_dirs, "model_env": cfg.model_env, "services": cfg.services,
            "python": cfg.remote_python, "deps": cfg.required_dependencies,
            "hostname": cfg.expected_hostname, "group": cfg.release_group,
            "required_env": sorted({*REQUIRED_ENV[self.component], *cfg.required_env}),
            "keep_archives": cfg.keep_archives, "release": release, "token": self.token,
        }  # fmt: skip

    def _retrying(self, op: str, **args) -> dict:
        """Repeat an idempotent operation while the connection is interrupted."""
        for attempt in range(1, 4):
            try:
                return self.remote.call(op, **args)
            except ConnectionLostError as exc:
                self.rep.warning(f"{exc.message} Reconnecting to retry '{op}' ({attempt}/3).")
                self.sleep(3 * attempt)
        return self.remote.call(op, **args)

    def _warn(self, messages: list[str]) -> None:
        for message in messages:
            self.rep.warning(message)

    # ------------------------------------------------------------ inspection

    def inspect(self) -> None:
        """Connect and examine the target without changing it."""
        c = self.cfg
        self.rep.info(f"Connecting to {c.username}@{c.host}:{c.port}")
        self.remote.transport.connect()
        self.rep.success("SSH connection established")
        try:
            self.pre = self.remote.call("preflight", need_bytes=c.min_free_mb << 20)
        except RemoteError as exc:
            raise PreflightError(exc.message, exc.action, exc.detail, c.name) from None
        self.rep.success(f"Verified host identity: {self.pre['host']}")
        self.rep.success(f"Server checks passed ({human_size(self.pre['free'])} free)")
        self._describe_target()
        self._describe_services()
        self._warn(self.pre["warnings"])
        for label, path in self.pre["missing_models"].items():
            self._model_issue(f"{path} ({c.key('model_dirs.' + label)}) does not exist")

    def _model_issue(self, text: str) -> None:
        self.model_issues.append(text)
        self.model_status = f"{len(self.model_issues)} issue(s) to resolve before use"
        self.rep.warning(f"Runtime dependency issue: {text}. {MODEL_NOTE}")

    def check_compatibility(self, contract: dict, accepted: str) -> None:
        """Reject a release whose contract differs from the pair now in use on this host."""
        installed = self.pre["contracts"]
        legacy = [name for name, old in installed.items() if name and not comparable(old, contract)]
        if legacy:
            self.rep.warning(
                "Earlier release(s) "
                + ", ".join(legacy)
                + " have no compatibility metadata from this tool. "
                "That is expected for a previous deployment. Continuing; "
                f"the new release will record contract {contract['digest']}."
            )
        differences = require_compatible(installed, contract, accepted)
        if differences:
            self.rep.warning(
                f"Accepted contract change {contract['digest']}. Deploy the same contract to the "
                "other server before activating either release.",
                differences="\n".join(differences),
            )
        elif installed and not legacy:
            self.rep.success(
                f"Contract {contract['digest']} is compatible with {', '.join(installed)}"
            )
        elif not installed:
            self.rep.info(f"No earlier release to compare with contract {contract['digest']}")

    def _describe_target(self) -> None:
        target = self.pre["target"]
        if target["mode"] == "fresh":
            self.detection = f"fresh deployment ({target['reason']})"
            self.backup = "none (fresh deployment)"
            self.rep.info(f"Fresh deployment: {target['reason']}", mode="fresh")
            return
        self.detection = f"existing deployment, current release {target['current']}"
        self.rep.info(
            f"Existing deployment detected: {len(target['releases'])} release(s) in "
            f"{self.cfg.releases_dir}",
            mode="existing",
            current=target["current"],
        )
        self.rep.info(f"Current release: {target['current']} (from {target['source']})")
        self.rep.info("Layout: " + ", ".join(target["layout"]))
        if self.pre["unrelated"]:
            self.rep.info("Left untouched: " + ", ".join(self.pre["unrelated"]))

    def _describe_services(self) -> None:
        c = self.cfg
        if not self.pre["services"]:
            self.rep.warning(
                f"No services are listed in [{c.key('services')}], so the service path is unknown."
            )
        for comp, info in self.pre["services"].items():
            unit = info["unit"]
            if not info["found"]:
                self.rep.warning(
                    f"Service {unit} was not found. Check {c.key('services.' + comp)}."
                )
                continue
            path = info["path"] or "an unknown path"
            self.rep.info(f"Service {unit} is {info['active']} and uses {path} (read-only check)")
            if not info["inside"]:
                self.rep.warning(
                    f"The new deployment path {c.production_root} ({c.key('production_root')}) is "
                    f"different from the path used by service {unit}: {path}. "
                    "That installation and its service are left unchanged."
                )
                self.moved = True

    # ------------------------------------------------------------ deployment

    def deploy(self, artifacts: dict[str, dict]) -> None:
        """Deploy one release. On failure, remove what this run created."""
        target = self.pre["target"]
        try:
            self.rep.stage(STAGE_BACKUP)
            self._begin(self._needed_bytes(artifacts))
            if target["mode"] == "existing":
                current = target["current"]
                self.rep.info(f"Backing up {current} to {self.cfg.backups_dir}/{current}")
                with self.rep.heartbeat("Backing up"):
                    saved = self.remote.call("backup")
                self.backup = saved["path"]
                how = "reused" if saved["reused"] else "created"
                self.rep.success(
                    f"Backup {how} and verified ({saved['files']} files): {self.backup}"
                )
            else:
                self.rep.info("No backup needed for a fresh deployment")

            self.rep.stage(STAGE_TRANSFER)
            for art in artifacts.values():
                self._upload(art)

            self.rep.stage(STAGE_VERIFY)
            for art in artifacts.values():
                self._verify(art)
            self.checksum = f"PASSED (SHA-256 of {len(artifacts)} archive(s) matched)"

            self.rep.stage(STAGE_INSTALL)
            self._install(artifacts)

            self.rep.stage(STAGE_RECORD)
            self._commit(artifacts[self.component]["meta"])
        except BaseException as exc:
            if isinstance(exc, ChecksumError):
                self.checksum = f"FAILED ({exc.detail or exc.message})"
            self._abandon()
            raise
        self._finish()

    def _needed_bytes(self, artifacts: dict[str, dict]) -> int:
        size = sum(a["size"] for a in artifacts.values())
        unpacked = sum(a["unpacked_size"] for a in artifacts.values())
        return max(self.cfg.min_free_mb << 20, size + int(unpacked * DISK_FACTOR[self.component]))

    def _guard(self) -> dict:
        return {k: self.pre[k] for k in ("fingerprint", "unrelated", "services")}

    def _begin(self, needed: int = 0) -> None:
        target = self.pre["target"]
        self.staged = True
        res = self.remote.call(
            "begin", mode=target["mode"], current=target.get("current", ""), need_bytes=needed
        )
        self.stage_dir = res["stage"]
        for path in res["created"]:
            self.rep.info(f"Created {path}")

    def _upload(self, art: dict) -> None:
        attempts = self.cfg.transfer_retries + 1
        for n in range(1, attempts + 1):
            self.rep.info(f"Uploading {art['file']} ({human_size(art['size'])})")
            try:
                progress = self.rep.progress(art["file"], art["size"])
                self.remote.transport.upload(Path(art["path"]), f"{self.stage_dir}/in-{art['file']}",
                                             progress.update)  # fmt: skip
            except TransferError as exc:
                if n == attempts:
                    raise
                self.rep.warning(f"{exc.message} {exc.detail} Retrying ({n}/{attempts - 1}).")
                self.sleep(2 * n)
                continue
            return

    def _verify(self, art: dict) -> None:
        attempts = self.cfg.transfer_retries
        for n in range(attempts + 1):
            with self.rep.heartbeat("Hashing upload"):
                got = self.remote.call("verify_upload", name=art["file"])["sha256"]
            if got == art["sha256"]:
                self.rep.success(f"SHA-256 verified for {art['file']}: {got}", sha256=got)
                return
            detail = f"{art['file']}: local {art['sha256']}, remote {got}"
            if n == attempts:
                raise ChecksumError(CHECKSUM_FAILED, detail=detail, server=self.cfg.name)
            self.rep.warning(f"SHA-256 mismatch ({detail}). Sending again ({n + 1}/{attempts}).")
            self._upload(art)

    def _install(self, artifacts: dict[str, dict]) -> None:
        archives = [{"name": a["file"], "top": a["top"], "component": comp, "sha256": a["sha256"]}
                    for comp, a in artifacts.items()]  # fmt: skip
        with self.rep.heartbeat("Installing release"):
            res = self.remote.call("install", archives=archives)
        self.rep.success(f"Installed {res['files']} verified files at {res['path']}")
        if self.component == "backend":
            self.rep.info("Creating backend/.venv from the bundled wheels (offline, hash-checked)")
        with self.rep.heartbeat("Preparing release"):
            res = self.remote.call("prepare", cmd_timeout=max(self.cfg.command_timeout, 3900))
        if self.component == "backend":
            self.rep.success(
                f"backend/.venv created and backend/.env linked to {self.cfg.env_file}"
            )
        self._warn(res["warnings"])
        self._validate(artifacts[self.component])

    def _validate(self, art: dict) -> None:
        if not self.cfg.validate_runtime:
            return  # already reported as a configuration warning
        if not self.pre["target"]["validate"]:
            self.rep.warning("Runtime validation was skipped because the shared runtime or "
                             "configuration is not available.")  # fmt: skip
            return
        meta = art["meta"].get(self.component, {})
        if "modules" not in meta:
            raise RemoteError("The artifact lacks validation metadata.", "Build a new release.")
        args = {"component": self.component, "modules": meta["modules"], "tasks": meta["tasks"],
                "lock": package.parse_lock(art["lock"]), "migration_head": meta.get("migration_head"),
                "check_models": self.cfg.check_model_dependencies,
                "runtime_models": meta.get("runtime_models", {}),
                "worker_tasks": sorted(art["meta"]["compatibility"]["worker_tasks"])}  # fmt: skip
        probe = (HERE / "probe.py").read_text(encoding="utf-8")
        with self.rep.heartbeat("Validating runtime"):
            res = self.remote.call("probe", component=self.component, args=args, probe=probe,
                                   cmd_timeout=max(self.cfg.command_timeout, 1000))  # fmt: skip
        failed: list[str] = []
        incompatible: list[str] = []
        if self.cfg.check_model_dependencies and not self.model_issues:
            self.model_status = "no issues found"
        for r in res["results"]:
            text = f"{r['name']}: {r['detail']}"
            if r["ok"]:
                self.rep.success(text)
            elif r["group"] == "advisory":
                self.rep.warning(text)
            elif r["group"] == "model":
                self._model_issue(text)
            else:
                self.rep.failed(text)
                (incompatible if r["group"] == "compatibility" else failed).append(text)
        if incompatible:
            raise CompatibilityError(
                f"The shared configuration on {self.cfg.name} is incompatible with this release.",
                f"Have an administrator correct {self.cfg.env_file} ({self.cfg.key('env_file')}).",
                "\n".join(incompatible + failed),
            )
        if failed:
            where = " and ".join(filter(None, (self.cfg.venv_dir, self.cfg.env_file)))
            raise RemoteError(
                f"Runtime validation failed on {self.cfg.name}. The release was not deployed.",
                f"Resolve the failed checks for {where}. "
                f"{self.cfg.key('validate_runtime')} = false skips this step.",
                "\n".join(failed),
            )

    def _commit(self, meta: dict) -> None:
        expected = {"release_id": self.release, "deployment_id": meta["deployment_id"],
                    "git_commit": meta["source"]["git_commit"],
                    "contract": meta["compatibility"]["digest"]}  # fmt: skip
        with self.rep.heartbeat("Verifying release"):
            res = self._retrying("commit", expected=expected, **self._guard())
        self.preserved = True
        place = f"{self.cfg.releases_dir}/{self.release}"
        self.rep.success(f"Deployed metadata verified (commit {expected['git_commit']})")
        self.rep.success(f"{res['files']} files verified against MANIFEST.sha256")
        self.rep.success(
            "Shared configuration, storage, models and service configuration are unchanged"
        )
        if res["previous"]:
            flag = "--" + self.cfg.section.replace("_", "-")
            self.rep.info(
                f"Previous release kept for recovery: {self.cfg.releases_dir}/{res['previous']}. "
                f"To select it again: python deployment/deploy.py {flag} --rollback"
            )
        self.checksum += f"; {res['files']} installed files verified"
        self.status = f"DEPLOYED to {place}"
        self._assess_runtime(self.release, res["services"])

    def _assess_runtime(self, release: str, services: dict[str, dict]) -> None:
        target = f"{self.cfg.releases_dir}/{release}"
        for comp, before in self.pre["services"].items():
            after = services.get(comp, {})
            if before.get("invocation") != after.get("invocation") or before.get(
                "active"
            ) != after.get("active"):
                self.rep.warning(
                    f"{before['unit']} changed state on its own or through another operator "
                    "during the deployment."
                )
        users = [info["unit"] for info in services.values() if info.get("release") == release]
        self.runtime = RUNTIME_PENDING
        if self.moved and not users:
            self.runtime = "NOT ACTIVE - the existing service uses a different path"
            self.rep.warning(
                f"This release is not live because the service does not reference {target}."
            )
        elif users:
            self.rep.info(f"{', '.join(users)} already references {target}.")
        elif services:
            self.rep.info(
                f"To run this release, an administrator must point the service at {target}."
            )

    def _abandon(self) -> None:
        c = self.cfg
        if not self.staged:
            return
        leftover = f"{c.incoming_dir}/.dfdeploy.lock and {c.incoming_dir}/.dfdeploy-{self.token}"
        try:
            res = self._retrying("cleanup", success=False)
        except DeployError as exc:
            unknown = " A release directory may remain." if self.release else ""
            self.status = f"UNKNOWN - cleanup did not complete. Remove {leftover}.{unknown}"
            raise RecoveryError(
                f"Cleanup on {c.name} did not complete.",
                f"When {c.name} is reachable, remove {leftover} and run --preflight.",
                f"{exc.message} {exc.detail}".strip(),
            ) from None
        self.staged = False
        if res.get("committed"):
            self.status = f"UNKNOWN - {self.release} was recorded; inspect with --preflight"
        elif res.get("removed"):
            self.rep.info(f"Withdrew the incomplete release {res['removed']}")
            self.status = "NOT DEPLOYED - the incomplete release was removed"

    def _finish(self) -> None:
        self.staged = False
        try:
            self._retrying("cleanup", success=True)
        except DeployError as exc:
            self.rep.warning(
                f"Cleanup did not finish ({exc.message}). Remove {self.cfg.incoming_dir}/"
                f".dfdeploy.lock and {self.stage_dir} before the next deployment."
            )

    # ------------------------------------------------------------ rollback

    def rollback(self) -> None:
        """Reselect the release recorded before the current one."""
        state = self.remote.call("history")
        if not state.get("history"):
            raise PreflightError(
                f"There is no earlier release to roll back to on {self.cfg.name}.",
                "Rollback works after this tool has replaced an existing release.",
            )
        current, target = state["selected"], state["history"][-1]
        self.release = target
        saved = f"{self.cfg.backups_dir}/{target}"
        self.rep.info(f"Rolling back {current} -> {target}")
        try:
            self._begin()
            with self.rep.heartbeat("Rolling back"):
                res = self._retrying("rollback", target=target,
                                     cmd_timeout=max(self.cfg.command_timeout, 3900),
                                     **self._guard())  # fmt: skip
        except BaseException:
            self._abandon()
            raise
        self._finish()
        self.backup = saved
        self._warn(res["warnings"])
        if res["restored"]:
            self.rep.success(f"Restored {target} from {saved}")
        self.checksum = "PASSED (MANIFEST.sha256 of the restored release matched)"
        self.status = f"SELECTED {self.cfg.releases_dir}/{target} (rolled back from {current})"
        self.rep.success(self.status)
        self._assess_runtime(target, res["services"])
