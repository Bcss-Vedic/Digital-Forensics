"""Expected failures, each carrying an exit code and corrective guidance."""

from __future__ import annotations


class DeployError(Exception):
    """An expected failure shown to the operator.

    ``message`` says what failed. ``action`` says what to do next. ``detail`` holds
    supporting output that is shortened in the terminal and kept whole in the log.
    """

    exit_code = 1
    default_action = "Resolve the problem described above, then run the command again."

    def __init__(self, message: str, action: str = "", detail: str = "", server: str = ""):
        super().__init__(message)
        self.message = message
        self.action = action or self.default_action
        self.detail = detail
        self.server = server


class UsageError(DeployError):
    """Invalid command-line arguments."""

    exit_code = 2
    default_action = "Run 'python deployment/deploy.py --help' to see the supported options."


class ConfigError(DeployError):
    """Missing or invalid configuration."""

    exit_code = 2
    default_action = "Correct the setting in deploy_config.toml, then check it with --dry-run."


class BuildError(DeployError):
    """A build or packaging step failed."""

    exit_code = 4
    default_action = (
        "See the detailed build log, fix the cause and run the command again. Nothing was deployed."
    )


class PackageError(BuildError):
    """A built artifact failed validation."""

    default_action = "Inspect the reported files in the sources or build inputs and merge a fix."


class SSHError(DeployError):
    """The SSH connection failed or dropped."""

    exit_code = 5
    default_action = (
        "Check the network and the server's host and port settings, then run the command again."
    )


class AuthError(SSHError):
    """The server rejected the credentials."""

    exit_code = 6
    default_action = "Verify the username and credentials for this server in deploy_config.toml."


class PreflightError(DeployError):
    """The target server is not in a state that can be deployed to."""

    exit_code = 7
    default_action = (
        "Inspect the target on the server and verify its settings in deploy_config.toml. "
        "Nothing was changed."
    )


class TransferError(DeployError):
    """An upload did not complete."""

    exit_code = 8
    default_action = (
        "Check the network connection and free disk space on the server, then run the same "
        "command again."
    )


class ChecksumError(DeployError):
    """Content does not match its SHA-256 checksum."""

    exit_code = 9
    default_action = (
        "Check the network connection and the server's disk, then run the same command again."
    )


class RemoteError(DeployError):
    """An operation on the server failed."""

    exit_code = 10
    default_action = "Fix the reported problem on the server, then run the command again."


class ConnectionLostError(SSHError):
    """A remote operation returned no result, so its outcome is unknown."""

    default_action = "Reconnect and run the command again with --preflight to inspect the target."


class SourceError(DeployError):
    """The isolated source commit cannot be obtained or trusted."""

    exit_code = 11
    default_action = (
        "Check that 'git fetch origin main' works in the repository and verify "
        "local.repo_path. Nothing was deployed."
    )


class CompatibilityError(DeployError):
    """The backend and worker would not work together."""

    exit_code = 12
    default_action = (
        "Fix the mismatch in the application sources and merge it. Nothing was deployed."
    )


class RecoveryError(DeployError):
    """The target could not be returned to a known state."""

    exit_code = 3
    default_action = "Inspect the target manually before deploying again."
