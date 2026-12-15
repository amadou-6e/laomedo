"""Explicit database paths and fixed native table ownership; no secret source."""

from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from laomedo.integrations.langflow.execution.utils import private_state_path

# Any added table must be checked against native share targets, including the
# semantic references inspected by InstallationInspection._incoming_references.
OPERATIONAL_TABLES = frozenset(
    {
        "flow",
        "folder",
        "job",
        "job_events",
        "job_checkpoints",
        "execution_signals",
        "message",
        "transaction",
        "vertex_build",
        "trace",
        "span",
    }
)
IDENTITY_TABLES = frozenset(
    {
        "user",
        "apikey",
        "variable",
        "mcp_server",
        "deployment_provider_account",
        "catalog_policy_rule",
        "model_provider_policy",
        "policy_bundle_revision",
        "policy_bundle_active",
        "sso_user_profile",
        "sso_config",
        "sso_settings",
        "casbin_rule",
        "authz_role",
        "authz_role_assignment",
        "authz_role_assignment_grant",
        "authz_team",
        "authz_team_member",
        "authz_share",
        "authz_edit_lock",
        "authz_audit_log",
    }
)


# The native move guard reads these together before assigning a flow to a project.
FLOW_MOVE_GUARD_TABLES = frozenset(
    {"deployment", "flow_version", "flow_version_deployment_attachment"}
)


class OperationalStorageSettings(BaseSettings):
    """Host-selected local SQLite files; neither is graph- or environment-selected."""

    model_config = SettingsConfigDict(
        frozen=True,
        extra="forbid",
        env_file=None,
        secrets_dir=None,
        hide_input_in_errors=True,
    )
    identity_database: Path = Field(
        description="Existing broker identity database file outside Git/public/Agent roots."
    )
    database: Path = Field(
        description="Separate broker-only flow and run-history SQLite file outside Git."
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
        """Admit explicit constructor arguments only, never process or dotenv input."""
        return (init_settings,)

    @field_validator("identity_database", "database")
    @classmethod
    def private_file(cls, value):
        """Admit absolute unlinked private file paths, not directories or Git state."""
        private_state_path(value)
        if value.is_dir():
            raise ValueError("operational_storage_path_invalid")
        return value

    @model_validator(mode="after")
    def validate_files(self):
        """Reject path aliases and existing hard links before any connection opens."""
        for value in (self.identity_database, self.database):
            self.private_file(value)
        if self.identity_database.resolve() == self.database.resolve() or (
            self.identity_database.exists()
            and self.database.exists()
            and self.identity_database.samefile(self.database)
        ):
            raise ValueError("operational_storage_path_invalid")
        return self
