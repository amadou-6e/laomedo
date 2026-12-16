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
    NATIVE_GRAPH_SQL_BYTES,
    NATIVE_GRAPH_SQL_SHA256,
    NATIVE_GRAPH_TEMPLATES_BYTES,
    NATIVE_GRAPH_TEMPLATES_SHA256,
    NATIVE_MESSAGE_SQL_BYTES,
    NATIVE_MESSAGE_SQL_SHA256,
)
from laomedo.integrations.langflow.operational_storage.maintenance.text_build import (
    NativeTextBuild,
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
        "span": (
            "name span_type status start_time end_time latency_ms inputs outputs "
            "error span_kind attributes id trace_id parent_span_id"
        ),
        "vertex_build": (
            "timestamp id data artifacts params build_id flow_id valid job_id"
        ),
        "job": (
            "job_id flow_id status created_timestamp finished_timestamp type user_id "
            "asset_id asset_type dedupe_key job_metadata result error"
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
            data = self._pinned_resource(
                "native_catalog.json", NATIVE_CATALOG_BYTES, NATIVE_CATALOG_SHA256
            )
            catalog = InstallationCatalog.model_validate_json(data)
            templates = self._pinned_resource(
                "native_graph_templates.json",
                NATIVE_GRAPH_TEMPLATES_BYTES,
                NATIVE_GRAPH_TEMPLATES_SHA256,
            )
            self._graph_templates = templates.decode()
            self._graph_sql = self._pinned_resource(
                "native_graph.sql", NATIVE_GRAPH_SQL_BYTES, NATIVE_GRAPH_SQL_SHA256
            ).decode()
            self._message_sql = self._pinned_resource(
                "native_message.sql",
                NATIVE_MESSAGE_SQL_BYTES,
                NATIVE_MESSAGE_SQL_SHA256,
            ).decode()
        except (OSError, UnicodeError, ValidationError):
            raise MaintenanceError() from None
        if (
            catalog.operational_tables != OPERATIONAL_TABLES
            or catalog.identity_tables != IDENTITY_TABLES
            or catalog.classified_tables
        ):
            raise MaintenanceError()
        super().__init__(catalog)

    @staticmethod
    def _pinned_resource(name: str, size: int, digest: str) -> bytes:
        """Bound reads of public policy data and enforce exact bytes."""
        with files(__package__).joinpath(name).open("rb") as source:
            data = source.read(size + 1)
        if len(data) != size or sha256(data).hexdigest() != digest:
            raise MaintenanceError()
        return data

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
            if refusal and self._count_unclassified(connection, table, refusal):
                return False
        if "message" in tables and self._count(connection, self._message_sql):
            return False
        return "flow" not in tables or not self._count(
            connection, self._graph_sql, (self._graph_templates,)
        )

    def _count_unclassified(self, connection, table, refusal):
        """Bind the native display predicate only while counting build refusals."""
        query = f"SELECT count(*) FROM {self._quote(table)} WHERE {refusal}"
        if table != "vertex_build":
            return self._count(connection, query)
        name = "laomedo_verified_text_build"
        connection.create_function(
            name, 6, NativeTextBuild().accepts, deterministic=True
        )
        try:
            return self._count(connection, query)
        finally:
            connection.create_function(name, 6, None)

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
            guards.append(
                self._invalid_json("session_metadata", "json({field}) = '{{}}'")
            )
        if table == "flow":
            guards.extend(
                (
                    "fs_path IS NOT NULL OR endpoint_name IS NOT NULL "
                    "OR COALESCE(webhook, 0) <> 0 OR COALESCE(mcp_enabled, 0) <> 0 "
                    "OR COALESCE(a2a_enabled, 0) <> 0 OR COALESCE(is_component, 0) <> 0 "
                    "OR access_type <> 'PRIVATE' OR flow_type <> 'workflow'",
                    self._invalid_json("a2a_card_overrides", "json({field}) = '{{}}'"),
                )
            )
        guards.extend(self._history_guards(table))
        return " OR ".join(f"({guard})" for guard in guards)

    def _history_guards(self, table: str) -> tuple[str, ...]:
        """Validate native terminal history without selecting any content."""
        empty_object = "json({field}) = '{{}}'"
        text_only = (
            "json_type({field}) = 'object' AND NOT EXISTS ("
            "SELECT 1 FROM json_each({field}) GROUP BY key "
            "HAVING key NOT IN ('input','input_value','output','text','text_input','text_output') "
            "OR count(*) <> 1 OR min(type) <> 'text')"
        )
        if table == "span":
            return (
                "error IS NOT NULL",
                "NOT EXISTS (SELECT 1 FROM trace JOIN flow ON flow.id = trace.flow_id "
                "WHERE trace.id = span.trace_id AND flow.user_id IS NOT NULL)",
                "parent_span_id IS NOT NULL AND NOT EXISTS ("
                "SELECT 1 FROM span AS parent WHERE parent.id = span.parent_span_id "
                "AND parent.trace_id = span.trace_id AND parent.id <> span.id)",
                self._invalid_json("inputs", text_only),
                self._invalid_json("outputs", text_only),
                self._invalid_json(
                    "attributes",
                    "json_type({field}) = 'object' AND NOT EXISTS ("
                    "SELECT 1 FROM json_each({field}) GROUP BY key "
                    "HAVING key NOT IN ('gen_ai.usage.input_tokens','gen_ai.usage.output_tokens') "
                    "OR count(*) <> 1 OR min(type) <> 'integer' OR min(atom) < 0)",
                ),
            )
        if table == "vertex_build":
            inline_data = self._invalid_json("data", text_only)
            inline_artifacts = self._invalid_json("artifacts", empty_object)
            return (
                "NOT EXISTS (SELECT 1 FROM flow WHERE flow.id = vertex_build.flow_id "
                "AND flow.user_id IS NOT NULL)",
                "job_id IS NOT NULL AND NOT EXISTS ("
                "SELECT 1 FROM job WHERE job.job_id = vertex_build.job_id "
                "AND job.flow_id = vertex_build.flow_id)",
                f"CASE WHEN params IS NULL THEN {inline_data} OR {inline_artifacts} "
                "ELSE valid IS NOT 1 OR NOT laomedo_verified_text_build("
                "vertex_build.id, vertex_build.flow_id, "
                "(SELECT node.value ->> '$.data.type' FROM flow, "
                "json_each(CASE WHEN json_valid(flow.data) THEN flow.data ELSE '{}' END, '$.nodes') node "
                "WHERE flow.id = vertex_build.flow_id AND "
                "(CASE WHEN node.type = 'object' THEN node.value ELSE '{}' END) "
                "->> '$.id' = vertex_build.id), data, artifacts, params) END",
            )
        if table == "job":
            return (
                "type IS NOT 'workflow' OR status NOT IN "
                "('completed','cancelled','failed','timed_out')",
                "asset_id IS NOT NULL OR asset_type IS NOT NULL OR dedupe_key IS NOT NULL",
                "NOT EXISTS (SELECT 1 FROM flow WHERE flow.id = job.flow_id "
                "AND flow.user_id = job.user_id)",
                self._invalid_json("job_metadata", self._job_trace_metadata()),
                self._invalid_json("error", empty_object),
                self._invalid_json("result", self._completed_text_outputs()),
            )
        return ()

    @staticmethod
    def _job_trace_metadata() -> str:
        """Recognize the pinned writer's W3C trace context without arbitrary headers."""
        return (
            "json_type({field}) = 'object' AND NOT EXISTS ("
            "SELECT 1 FROM json_each({field}) GROUP BY key "
            "HAVING key <> 'otel_traceparent' OR count(*) <> 1 OR min(type) <> 'text' "
            "OR length(min(atom)) <> 55 OR substr(min(atom),1,3) <> '00-' "
            "OR substr(min(atom),36,1) <> '-' OR substr(min(atom),53,1) <> '-' "
            "OR length(replace(min(atom),'-','')) <> 52 "
            "OR min(atom) GLOB '*[^0-9a-f-]*')"
        )

    @staticmethod
    def _completed_text_outputs() -> str:
        """Match durable native text events, never arbitrary job request metadata."""
        return """
            job.status = 'completed' AND json_type({field}) = 'object'
            AND json_type({field}, '$.outputs') = 'array'
            AND NOT EXISTS (
                SELECT 1 FROM json_each({field}) GROUP BY key
                HAVING key NOT IN ('status', 'outputs') OR count(*) <> 1
                    OR (key = 'status' AND (min(type) <> 'text' OR min(atom) <> 'completed'))
            )
            AND NOT EXISTS (
                SELECT 1 FROM json_each({field}, '$.outputs') AS event
                WHERE CASE WHEN event.type <> 'object' THEN 1 ELSE
                    json_type(event.value, '$.component_id') IS NOT 'text'
                    OR length(json_extract(event.value, '$.component_id')) = 0
                    OR json_extract(event.value, '$.type') IS NOT 'text'
                        AND json_extract(event.value, '$.type') IS NOT 'message'
                    OR json_extract(event.value, '$.status') IS NOT 'completed'
                    OR json_type(event.value, '$.content') IS NOT 'text'
                    OR EXISTS (
                        SELECT 1 FROM json_each(event.value) GROUP BY key
                        HAVING key NOT IN ('component_id','type','status','display_name','content','metadata')
                            OR count(*) <> 1
                            OR (key = 'display_name' AND min(type) NOT IN ('text','null'))
                            OR (key = 'metadata' AND CASE min(type)
                                WHEN 'null' THEN 0
                                WHEN 'object' THEN json(min(value)) <> '{{}}' AND (
                                    json_type(min(value), '$.component_type') IS NOT 'text'
                                    OR json_extract(min(value), '$.component_type')
                                        NOT IN ('TextOutput','ChatOutput')
                                    OR json(min(value)) <> json_object(
                                        'component_type', json_extract(min(value), '$.component_type')
                                    )
                                )
                                ELSE 1 END)
                    )
                END
            )
        """

    def _invalid_json(self, column: str, valid_shape: str) -> str:
        """Allow absent values and evaluate JSON predicates only on valid TEXT."""
        field = self._quote(column)
        return (
            f"CASE WHEN {field} IS NULL THEN 0 "
            f"WHEN typeof({field}) <> 'text' OR NOT json_valid({field}) THEN 1 "
            f"WHEN instr({field}, char(0)) OR instr({field}, '\\u0000') THEN 1 "
            f"WHEN json_type({field}) = 'null' OR ({valid_shape.format(field=field)}) "
            "THEN 0 ELSE 1 END"
        )
