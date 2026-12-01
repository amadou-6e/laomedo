"""Bind app inspection and recovery to the same trusted local runner."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)


class AppLauncher:
    """Configure one local app; runner startup remains an explicit recovery action."""

    def __init__(self, settings: Settings):
        """Retain validated caller arguments; construction starts no services."""
        self.settings = settings

    def environment(self) -> dict[str, str]:
        """Derive token, endpoint and registry from the existing host service file.

        Returns process environment updates without reading any token contents.
        Raises ValueError before launch if paths or host configuration are invalid.
        """
        settings = self.settings
        if settings.private_connections:
            raise ValueError(
                "Use the private broker environment for saved connections."
            )
        settings.validate_paths()
        from laomedo.host.runner.service import RunnerService

        try:
            config = RunnerService(settings.runner_config).config()
        except (ValueError, KeyError, OSError) as exc:
            raise ValueError("The local runner configuration is invalid.") from exc
        if config["provider"] != "codex":
            raise ValueError(
                "This app launch command currently requires a Codex runner."
            )
        if not Path(config["source"]).is_dir():
            raise ValueError("The configured Codex source directory does not exist.")
        if settings.port == config["port"]:
            raise ValueError("Choose different ports for the app and Codex runner.")
        state = settings.state.resolve()
        environment = {
            "LAOMEDO_RUNNER_SERVICE_FILE": str(settings.runner_config.resolve()),
            "LAOMEDO_RUNNER_TOKEN_FILE": str(Path(config["state"]) / "api-token"),
            "LAOMEDO_SKILL_STORE": config["skill_store"],
            "LAOMEDO_AGENT_ACTIVITY_DB": str(
                settings.activity_db.resolve()
                if settings.activity_db is not None
                else state / "activity.db"
            ),
            "LANGFLOW_CONFIG_DIR": str(state),
            "LFX_CONFIG_DIR": str(state),
            "LANGFLOW_DATABASE_URL": "sqlite:///" + (state / "flow.db").as_posix(),
            "LANGFLOW_FRONTEND_PATH": str(settings.frontend.resolve()),
            "LANGFLOW_COMPONENTS_PATH": str(settings.components.resolve()),
            "LANGFLOW_AUTO_LOGIN": "true",
            "LANGFLOW_DO_NOT_TRACK": "true",
            "LAOMEDO_ASSISTANT_APP_URL": f"http://127.0.0.1:{settings.port}",
        }
        environment["LAOMEDO_CODEX_RUNNER_URL"] = f"http://127.0.0.1:{config['port']}"
        return environment

    def private_environment(self) -> dict[str, str]:
        """Project explicit broker configuration without ambient authentication."""
        settings = self.settings
        if not settings.private_connections:
            raise ValueError("Private connections must be selected explicitly.")
        settings.validate_paths()
        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "TEMP",
            "TMP",
            "DOCKER_CONFIG",
            "DOCKER_CERT_PATH",
        }
        host_settings = {
            "LAOMEDO_GITHUB_ISSUE_URL",
            "LAOMEDO_GITHUB_ISSUE_TOKEN_FILE",
            "LAOMEDO_GITHUB_PR_URL",
            "LAOMEDO_GITHUB_PR_TOKEN_FILE",
        }
        environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in allowed or key in host_settings
        }
        state = settings.state.absolute()
        config = state / "langflow"
        environment.update(
            {
                "PYTHON_DOTENV_DISABLED": "1",
                "LAOMEDO_LOCAL_PROFILE_RUNTIME": str(state),
                "LANGFLOW_CONFIG_DIR": str(config),
                "LFX_CONFIG_DIR": str(config),
                "LANGFLOW_DATABASE_URL": "sqlite:///" + (config / "flow.db").as_posix(),
                "LANGFLOW_FRONTEND_PATH": str(settings.frontend.absolute()),
                "LANGFLOW_COMPONENTS_PATH": str(settings.components.absolute()),
                "LANGFLOW_AUTO_LOGIN": "false",
                "LANGFLOW_SKIP_AUTH_AUTO_LOGIN": "false",
                "LANGFLOW_ENABLE_SIGNUP": "false",
                "LANGFLOW_NEW_USER_IS_ACTIVE": "true",
                "LANGFLOW_EXTERNAL_AUTH_ENABLED": "false",
                "LANGFLOW_API_KEY_SOURCE": "db",
                "LANGFLOW_DO_NOT_TRACK": "true",
                "LAOMEDO_SKILL_STORE": str(state / "registry"),
                "LAOMEDO_AGENT_ACTIVITY_DB": str(
                    settings.activity_db.absolute()
                    if settings.activity_db is not None
                    else state / "activity.db"
                ),
                "LAOMEDO_ASSISTANT_APP_URL": f"http://127.0.0.1:{settings.port}",
            }
        )
        return environment

    def run_private(self) -> None:
        """Wait for the exact isolated broker; interruption never kills its tree."""
        assert_startable(self.settings.state)
        if sys.platform != "win32" or sys.version_info < (3, 11):
            raise ValueError(
                "Saved connections require Windows and Python 3.11 or newer."
            )
        environment = self.private_environment()
        settings = Settings(**self.settings.to_config())
        interrupt = getattr(signal, "SIGBREAK", None)
        previous = (
            signal.signal(interrupt, signal.default_int_handler)
            if interrupt is not None
            else None
        )
        process = None
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "laomedo.integrations.langflow.launch.broker_cli",
                ],
                stdin=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                cwd=tempfile.gettempdir(),
                env=environment,
            )
            try:
                process.communicate(input=settings.model_dump_json())
            except KeyboardInterrupt:
                try:
                    result = process.wait(timeout=30)
                except (KeyboardInterrupt, subprocess.TimeoutExpired):
                    raise ValueError(
                        "The private application is still stopping; shutdown is unconfirmed."
                    ) from None
                print(
                    f"Private application stopped after interruption (exit code {result})."
                )
                return
            if process.returncode:
                raise ValueError(
                    "The private application could not start or stopped unexpectedly."
                )
        finally:
            if process is not None and process.stdin is not None:
                process.stdin.close()
            if interrupt is not None:
                signal.signal(interrupt, previous)

    def run(self) -> None:
        """Start only the loopback app with persistent data and managed recovery.

        Imports optional Langflow dependencies only after validation. The app's
        existing recovery action starts the runner; no task or graph is submitted.
        """
        assert_startable(self.settings.state)
        if self.settings.private_connections:
            self.run_private()
            return
        environment = self.environment()
        self.settings.state.mkdir(parents=True, exist_ok=True)
        os.environ.update(environment)
        import laomedo
        import uvicorn

        component_namespace = str(self.settings.components.resolve() / "laomedo")
        if component_namespace not in laomedo.__path__:
            laomedo.__path__.append(component_namespace)
        uvicorn.run(
            "laomedo.integrations.langflow.viewer:create_app",
            factory=True,
            host="127.0.0.1",
            port=self.settings.port,
        )
