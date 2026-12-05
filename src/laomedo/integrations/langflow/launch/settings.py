"""Validate the caller-selected paths for a local Langflow installation."""

from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Hold explicit launch arguments without loading dotenv or secret files."""

    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=None,
        secrets_dir=None,
        enable_decoding=False,
        frozen=True,
        hide_input_in_errors=True,
    )

    runner_config: Path | None = Field(
        default=None, description="Private host-owned runner service JSON file."
    )
    frontend: Path = Field(description="Built matching Langflow frontend directory.")
    components: Path = Field(description="This installation's custom component root.")
    state: Path = Field(description="Persistent Langflow state directory outside Git.")
    activity_db: Path | None = Field(
        default=None,
        description="Existing activity database to retain, or state/activity.db by default.",
    )
    port: int = Field(
        default=7860, ge=1, le=65535, description="Loopback app HTTP port."
    )
    private_connections: bool = Field(
        default=False,
        strict=True,
        description="Explicit catalog-only saved-account mode, separate from legacy runner launch.",
    )
    worker_image: str | None = Field(
        default=None,
        strict=True,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Installed immutable worker image ID required by private mode.",
    )
    worker_lease_state: Path | None = Field(
        default=None,
        description="Existing independently supervised worker lease directory in private mode.",
    )
    provider_source: Path | None = Field(
        default=None,
        description="Optional clean explicit source export for saved-account Agents in private mode.",
    )

    @model_validator(mode="after")
    def selected_mode(self):
        """Require one explicit deployment mode; credentials never select a fallback."""
        if self.private_connections:
            if (
                self.runner_config is not None
                or self.worker_image is None
                or self.worker_lease_state is None
                or self.port < 1024
            ):
                raise ValueError(
                    "Private mode needs an image, independent lease and local profile port, without a runner config."
                )
        elif self.runner_config is None or any(
            value is not None
            for value in (
                self.worker_image,
                self.worker_lease_state,
                self.provider_source,
            )
        ):
            raise ValueError(
                "Legacy mode requires a runner config and cannot accept private deployment options."
            )
        return self

    def to_config(self) -> dict:
        """Project nonsecret explicit paths once before changing the child's cwd."""
        values = self.model_dump(mode="json")
        for field in (
            "runner_config",
            "frontend",
            "components",
            "state",
            "activity_db",
            "worker_lease_state",
            "provider_source",
        ):
            value = getattr(self, field)
            if value is not None:
                values[field] = str(value.absolute())
        return values

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Use CLI arguments only; unrelated app environment cannot retarget paths."""
        return (init_settings,)

    def validate_paths(self) -> None:
        """Reject incomplete installations and runtime state inside Git before launch.

        Raises ValueError for missing assets, unsafe state, or a missing host file.
        No files or services are created by this check.
        """
        if not self.private_connections and not self.runner_config.is_file():
            raise ValueError("The local runner configuration file does not exist.")
        if not (self.frontend / "index.html").is_file():
            raise ValueError(
                "Build the matching Langflow frontend before starting the app."
            )
        if not (self.components / "laomedo" / "codex_agent.py").is_file():
            raise ValueError("Select this installation's components directory.")
        private_paths = [self.state.resolve()]
        if self.runner_config is not None:
            private_paths.append(self.runner_config.resolve().parent)
        if self.activity_db is not None:
            private_paths.append(self.activity_db.resolve().parent)
        for path in private_paths:
            if any((parent / ".git").exists() for parent in (path, *path.parents)):
                raise ValueError("Keep app state and runner configuration outside Git.")
        if self.private_connections:
            from laomedo.integrations.langflow.execution.utils import private_state_path

            for path in (self.state, self.worker_lease_state):
                private_state_path(path)
            if self.state.is_file() or not self.worker_lease_state.is_dir():
                raise ValueError(
                    "Select private state and an existing independent lease directory."
                )
            private_roots = (self.state.resolve(), self.worker_lease_state.resolve())
            public_roots = (self.frontend.resolve(), self.components.resolve())
            if self.provider_source is not None:
                if not self.provider_source.is_dir():
                    raise ValueError(
                        "The selected clean provider source does not exist."
                    )
                public_roots += (self.provider_source.resolve(),)
            if any(
                public.is_relative_to(private) or private.is_relative_to(public)
                for private in private_roots
                for public in public_roots
            ):
                raise ValueError(
                    "Keep public and Agent sources separate from private state."
                )
            if self.activity_db is not None:
                private_state_path(self.activity_db)
                if any(
                    self.activity_db.resolve().is_relative_to(public)
                    for public in public_roots
                ):
                    raise ValueError(
                        "Keep activity history outside public and Agent sources."
                    )
