"""Pinned native schema and field-level offline admission."""

from hashlib import sha256
from importlib.resources import files

from pydantic import ValidationError

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.inspection import (
    InstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    InstallationCatalog,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    NATIVE_CATALOG_BYTES,
    NATIVE_CATALOG_SHA256,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)


class NativeInstallationInspection(InstallationInspection):
    """Bind the inspector to installed schema metadata and explicit field rules."""

    # Every name is accounted for. A schema upgrade must revisit these policies.
    # Secret values in the identity store are never selected by these checks.
    _FIELDS = {
        "apikey": (
            "name last_used_at total_uses is_active expires_at id created_at "
            "api_key api_key_hash user_id"
        ),
        "user": (
            "id username password profile_image is_active is_superuser create_at "
            "updated_at last_login_at store_api_key optins"
        ),
        "variable": (
            "name value type id created_at updated_at is_environment_managed "
            "default_fields user_id"
        ),
        "deployment_provider_account": (
            "id user_id provider_tenant_id name provider_url api_key created_at "
            "updated_at provider_key"
        ),
        "authz_role": (
            "id name description is_system permissions parent_role_id workspace_id "
            "created_at updated_at created_by"
        ),
        "model_provider_policy": "id approved_provider_ids version",
        "policy_bundle_active": "id revision initialized updated_at",
        "policy_bundle_revision": (
            "revision initialized approved_provider_ids blocked_component_keys "
            "blocked_template_keys blocked_model_keys content_hash source created_by "
            "created_at reason rollback_of_revision"
        ),
        "sso_settings": "id enforce_sso",
        "folder": "name description auth_settings id parent_id user_id workspace_id",
        "flow": (
            "name description icon_bg_color gradient is_component updated_at webhook "
            "endpoint_name data mcp_enabled action_name action_description access_type "
            "flow_type a2a_enabled a2a_card_overrides id user_id icon tags locked "
            "folder_id workspace_id fs_path"
        ),
        "trace": (
            "name status start_time end_time total_latency_ms total_tokens flow_id "
            "session_id id"
        ),
        "message": (
            "timestamp sender sender_name session_id text id flow_id files error "
            "edit properties category content_blocks context_id session_metadata "
            "run_id is_output user_id"
        ),
    }

    _STRING_LISTS = {
        "authz_role": ("permissions",),
        "model_provider_policy": ("approved_provider_ids",),
        "policy_bundle_revision": (
            "approved_provider_ids",
            "blocked_component_keys",
            "blocked_template_keys",
            "blocked_model_keys",
        ),
        "variable": ("default_fields",),
        "flow": ("tags",),
        "message": ("files",),
    }

    def __init__(self) -> None:
        """Read only the installed public resource and verify its pinned identity."""
        try:
            with (
                files(__package__).joinpath("native_catalog.json").open("rb") as source
            ):
                data = source.read(NATIVE_CATALOG_BYTES + 1)
            if (
                len(data) != NATIVE_CATALOG_BYTES
                or sha256(data).hexdigest() != NATIVE_CATALOG_SHA256
            ):
                raise MaintenanceError()
            catalog = InstallationCatalog.model_validate_json(data)
        except (OSError, ValidationError):
            raise MaintenanceError() from None
        if (
            catalog.operational_tables != OPERATIONAL_TABLES
            or catalog.identity_tables != IDENTITY_TABLES
            or catalog.classified_tables
        ):
            raise MaintenanceError()
        super().__init__(catalog)

    def _configuration_classified(self, connection, tables: set[str]) -> bool:
        """Check column coverage and structured values using aggregate SQL only."""
        if not tables <= self._FIELDS.keys():
            return False
        for table in sorted(tables):
            rows = self._rows(
                connection, "SELECT name FROM pragma_table_xinfo(?)", (table,)
            )
            if {row for row in rows} != {
                (name,) for name in self._FIELDS[table].split()
            }:
                return False
            refusal = self._unclassified_fields(table)
            if refusal and self._count(
                connection, f"SELECT count(*) FROM {self._quote(table)} WHERE {refusal}"
            ):
                return False
        return True

    def _unclassified_fields(self, table: str) -> str:
        """Return fixed predicates for unrecognized structured configuration."""
        guards = [
            self._invalid_json(
                column,
                "json_type({field}) = 'array' AND NOT EXISTS "
                "(SELECT 1 FROM json_each({field}) WHERE type <> 'text')",
            )
            for column in self._STRING_LISTS.get(table, ())
        ]
        if table == "user":
            guards.append(
                self._invalid_json(
                    "optins",
                    "json_type({field}) = 'object' AND NOT EXISTS ("
                    "SELECT 1 FROM json_each({field}) GROUP BY key "
                    "HAVING key NOT IN ('github_starred','dialog_dismissed','discord_clicked') "
                    "OR count(*) <> 1 OR min(type) NOT IN ('true','false'))",
                )
            )
        if table == "variable":
            guards.append("type IS NOT NULL AND type NOT IN ('Generic','Credential')")
        if table == "message":
            guards.extend(
                (
                    self._invalid_json("properties", "json({field}) = '{{}}'"),
                    self._invalid_json("session_metadata", "json({field}) = '{{}}'"),
                    self._invalid_json("content_blocks", "json({field}) = '[]'"),
                )
            )
        if table == "flow":
            guards.extend(
                (
                    "fs_path IS NOT NULL OR endpoint_name IS NOT NULL "
                    "OR COALESCE(webhook, 0) <> 0 OR COALESCE(mcp_enabled, 0) <> 0 "
                    "OR COALESCE(a2a_enabled, 0) <> 0 OR COALESCE(is_component, 0) <> 0 "
                    "OR access_type <> 'PRIVATE' OR flow_type <> 'workflow'",
                    self._invalid_json("a2a_card_overrides", "json({field}) = '{{}}'"),
                    self._invalid_json(
                        "data",
                        "json_type({field}) = 'object' "
                        "AND (SELECT count(*) FROM json_each({field})) = 2 "
                        "AND json_type({field}, '$.nodes') = 'array' "
                        "AND json_array_length({field}, '$.nodes') = 0 "
                        "AND json_type({field}, '$.edges') = 'array' "
                        "AND json_array_length({field}, '$.edges') = 0",
                    ),
                )
            )
        return " OR ".join(f"({guard})" for guard in guards)

    def _invalid_json(self, column: str, valid_shape: str) -> str:
        """Allow absent values and evaluate JSON predicates only on valid TEXT."""
        field = self._quote(column)
        return (
            f"CASE WHEN {field} IS NULL THEN 0 "
            f"WHEN typeof({field}) <> 'text' OR NOT json_valid({field}) THEN 1 "
            f"WHEN json_type({field}) = 'null' OR ({valid_shape.format(field=field)}) "
            "THEN 0 ELSE 1 END"
        )
