"""Fixed provider-worker protocol and data release fields; never graph configuration."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings


class ProviderAppSettings(BaseSettings):
    """Explicit operator-installed UI/source and immutable isolated worker deployment."""

    model_config = SettingsConfigDict(frozen=True, strict=True, extra="forbid")
    components: Path = Field(
        description="Explicit trusted component installation root, never graph-supplied code."
    )
    frontend: Path = Field(
        description="Explicit directory containing the compiled local frontend."
    )
    worker: GraphWorkerSettings = Field(
        description="Host-selected immutable worker image and sandbox deployment limits."
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """Admit explicit deployment arguments only; never discover environment or secrets."""
        return (init_settings,)


PROVIDER_WORKER_MODULE = "laomedo.integrations.langflow.execution.providers"
PROVIDER_EVENT_BYTES = 256 * 1024
PROVIDER_PROGRESS_QUEUE_SIZE = 64
PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS = 30.0
PROVIDER_GITHUB_APPROVAL_HEADER = "X-Laomedo-GitHub-Plan"
PROVIDER_GRAPH_BODY_BYTES = 16 * 1024 * 1024
PROVIDER_STATUS_FIELDS = frozenset(
    {
        "run_id",
        "status",
        "answer",
        "client_request_id",
        "request_hash",
        "provider",
        "requested_model",
        "requested_effort",
        "thread_id",
        "post_run_hash",
        "raw_event_ref",
        "output_ref",
        "snapshot_ready",
        "attempt_finished",
        "cancel_requested",
        "cancel_confirmed",
        "error_category",
        "precheck",
        "evidence_complete",
        "completion_basis",
        "requirements_revision",
        "usage",
        "skills",
        "skill",
        "activity_initial_attempt_id",
    }
)
