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
from laomedo.integrations.langflow.operational_storage.maintenance.text_events import (
    NativeTextEvents,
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
        "transaction": "timestamp vertex_id target_id inputs outputs status id flow_id error",
        "job": (
            "job_id flow_id status created_timestamp finished_timestamp type user_id "
            "asset_id asset_type dedupe_key job_metadata result error"
        ),
        "job_events": "id job_id seq event_type payload created_at",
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

    _TRACEPARENT = (
        "min(type) = 'text' AND length(min(atom)) = 55 "
        "AND substr(min(atom),1,3) = '00-' AND substr(min(atom),36,1) = '-' "
        "AND substr(min(atom),53,1) = '-' AND length(replace(min(atom),'-','')) = 52 "
        "AND min(atom) NOT GLOB '*[^0-9a-f-]*'"
    )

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
        """Bind native record predicates only while counting their table's refusals."""
        query = f"SELECT count(*) FROM {self._quote(table)} WHERE {refusal}"
        if table not in ("vertex_build", "span", "job_events", "transaction"):
            return self._count(connection, query)
        build = NativeTextBuild()
        if table == "vertex_build":
            functions = (
                ("laomedo_verified_text_build", 6, build.accepts),
                ("laomedo_verified_chat_build", 8, build.accepts_chat),
            )
        else:
            query = f"WITH background_build_evidence AS MATERIALIZED ({self._background_build_evidence()}) {query}"
            functions = (
                (
                    "laomedo_verified_chat_event_build",
                    6,
                    build.accepts_chat_event_build,
                ),
                ("laomedo_verified_chat_build", 8, build.accepts_chat),
                (
                    "laomedo_verified_text_event_build",
                    4,
                    build.accepts_text_event_build,
                ),
                ("laomedo_verified_text_build", 6, build.accepts),
            )
            if table == "span":
                functions += (
                    ("laomedo_verified_chat_message", 6, build.accepts_chat_message),
                )
        for name, arity, verify in functions:
            connection.create_function(name, arity, verify, deterministic=True)
        try:
            return self._count(connection, query)
        finally:
            for name, arity, _ in functions:
                connection.create_function(name, arity, None)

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
            run = self._canonical_uuid("message.run_id")
            guards.append(
                self._invalid_json(
                    "session_metadata",
                    "json({field}) = '{{}}' OR (json_type({field}) = 'object' "
                    "AND (SELECT count(*) FROM json_each({field})) = 1 "
                    "AND json_type({field}, '$.graph_run_id') = 'text' "
                    f"AND json_extract({{field}}, '$.graph_run_id') = ({run}) "
                    "AND EXISTS (SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id "
                    "AND flow.user_id = job.user_id WHERE job.job_id = message.run_id "
                    "AND job.status = 'completed' AND job.type = 'workflow' "
                    "AND message.flow_id = job.flow_id AND message.user_id = job.user_id))",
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
            scalar_inputs = self._invalid_json("inputs", text_only)
            scalar_outputs = self._invalid_json("outputs", text_only)
            return (
                "error IS NOT NULL",
                "NOT EXISTS (SELECT 1 FROM trace JOIN flow ON flow.id = trace.flow_id "
                "WHERE trace.id = span.trace_id AND flow.user_id IS NOT NULL)",
                "parent_span_id IS NOT NULL AND NOT EXISTS ("
                "SELECT 1 FROM span AS parent WHERE parent.id = span.parent_span_id "
                "AND parent.trace_id = span.trace_id AND parent.id <> span.id)",
                f"({scalar_inputs} OR {scalar_outputs}) AND ({self._native_text_span_refusal()}) "
                f"AND ({self._native_chat_span_refusal()})",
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
            kind = self._saved_vertex_kind("vertex_build.id", "vertex_build.flow_id")
            return (
                "NOT EXISTS (SELECT 1 FROM flow WHERE flow.id = vertex_build.flow_id "
                "AND flow.user_id IS NOT NULL)",
                "job_id IS NOT NULL AND NOT EXISTS ("
                "SELECT 1 FROM job WHERE job.job_id = vertex_build.job_id "
                "AND job.flow_id = vertex_build.flow_id)",
                f"CASE WHEN params IS NULL THEN {inline_data} OR {inline_artifacts} "
                f"WHEN ({kind}) IN ('ChatInput','ChatOutput') THEN {self._native_chat_build_refusal(kind)} "
                "ELSE valid IS NOT 1 OR NOT laomedo_verified_text_build("
                f"vertex_build.id, vertex_build.flow_id, ({kind}), data, artifacts, params) END",
            )
        if table == "transaction":
            kind = self._saved_vertex_kind(
                '"transaction".vertex_id', '"transaction".flow_id'
            )
            chat = self._chat_record_inputs(kind)
            output = f"CASE WHEN ({kind}) IN ('ChatInput','ChatOutput') THEN '$.message' ELSE '$.text' END"
            return (
                "status IS NOT 'success' OR target_id IS NOT NULL OR error IS NOT NULL",
                self._invalid_json(
                    "inputs",
                    f"CASE ({kind}) "
                    "WHEN 'TextInput' THEN json_type({field}) = 'object' "
                    "AND json_type({field}, '$.input_value') = 'text' "
                    "AND json_type({field}, '$.use_global_variable') = 'false' "
                    "AND (SELECT count(*) FROM json_each({field})) = 2 "
                    f"WHEN 'TextOutput' THEN json({{field}}) = '{{{{}}}}' "
                    f"ELSE ({chat}) AND ({self._chat_transaction_session()}) END",
                    required=True,
                ),
                self._invalid_json(
                    "outputs",
                    "json_type({field}) = 'object' "
                    "AND (SELECT count(*) FROM json_each({field})) = 1 "
                    f"AND json_type({{field}}, ({output})) = 'object' "
                    f"AND (SELECT count(*) FROM json_each({{field}}, ({output}))) = 2 "
                    f"AND json_type({{field}}, ({output}) || '.message') = 'text' "
                    f"AND json_extract({{field}}, ({output}) || '.type') = 'text'",
                    required=True,
                ),
            )
        if table == "job":
            return (
                "type IS NOT 'workflow' OR status NOT IN "
                "('completed','cancelled','failed','timed_out')",
                "asset_id IS NOT NULL OR asset_type IS NOT NULL OR dedupe_key IS NOT NULL",
                "NOT EXISTS (SELECT 1 FROM flow WHERE flow.id = job.flow_id "
                "AND flow.user_id = job.user_id)",
                self._invalid_json(
                    "job_metadata",
                    f"({self._job_trace_metadata()}) OR ({self._background_job_metadata()})",
                ),
                self._invalid_json("error", empty_object),
                self._invalid_json("result", self._completed_text_outputs()),
            )
        if table == "job_events":
            source_kind = self._saved_vertex_kind("source.id", "source.flow_id")
            sink_kind = self._saved_vertex_kind("sink.id", "sink.flow_id")
            return (
                self._invalid_json(
                    "payload",
                    NativeTextEvents.shape(
                        source_kind,
                        sink_kind,
                        run_id=self._canonical_uuid("job.job_id"),
                        thread_id=self._background_session(),
                    ),
                    required=True,
                ),
            )
        return ()

    @staticmethod
    def _canonical_uuid(column: str) -> str:
        """Project a native SQLite UUID to its exact dashed spelling."""
        return (
            f"CASE WHEN length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*' THEN "
            f"substr({column},1,8) || '-' || substr({column},9,4) || '-' || "
            f"substr({column},13,4) || '-' || substr({column},17,4) || '-' || substr({column},21,12) END"
        )

    @classmethod
    def _background_session(cls) -> str:
        """Resolve the effective session from the completed job's saved request."""
        request = "CASE WHEN json_valid(job.job_metadata) THEN job.job_metadata ELSE 'null' END"
        return (
            f"COALESCE(json_extract({request}, '$.request.session_id'), "
            f"{cls._canonical_uuid('job.flow_id')})"
        )

    @staticmethod
    def _background_event_builds() -> str:
        """Project only native build events from the pinned background sequences."""
        payload = (
            "CASE WHEN json_valid(record.payload) THEN record.payload ELSE 'null' END"
        )
        return f"""
            WITH rule(protocol, family, event_type, source_seq, sink_seq, output_path) AS (
                VALUES ('agui', 'chat', 'STATE_DELTA', 6, 11, '$.delta[0].value.output'),
                       ('agui', 'text', 'STATE_DELTA', 5, 7, '$.delta[0].value.output'),
                       ('langflow', 'chat', 'end_vertex', 4, 6, '$.data.build_data.data'),
                       ('langflow', 'text', 'end_vertex', 3, 4, '$.data.build_data.data')
            )
            SELECT record.job_id, rule.protocol, rule.family,
                   record.seq = rule.source_seq AS source, {payload} AS payload,
                   CASE WHEN json_type({payload}, rule.output_path) = 'object'
                        THEN json_extract({payload}, rule.output_path) END AS data,
                   json_extract({payload}, '$.data.build_data.params') AS params
            FROM job_events AS record JOIN rule ON rule.event_type = record.event_type
            AND record.seq IN (rule.source_seq, rule.sink_seq)
            WHERE json_type({payload}, rule.output_path) = 'object'
        """

    def _background_build_evidence(self) -> str:
        """Use retained rows, or validate complete native events when builds are absent."""
        metadata = "CASE WHEN json_valid(job.job_metadata) THEN job.job_metadata ELSE 'null' END"
        graph = "CASE WHEN json_valid(flow.data) THEN flow.data ELSE 'null' END"
        result = "CASE WHEN json_valid(job.result) THEN job.result ELSE 'null' END"
        source = self._native_pair_edge("source")
        sink = self._native_pair_edge("target")
        vertex = f"CASE WHEN event.source THEN {source} ELSE {sink} END"
        kind = f"CASE WHEN event.source THEN ({self._saved_vertex_kind(source, 'job.flow_id')}) ELSE ({self._saved_vertex_kind(sink, 'job.flow_id')}) END"
        session = self._background_session()
        message = "event.data -> '$.results.message.data'"
        return f"""
            SELECT id, flow_id, job_id, valid, data, params,
                   params IS NOT NULL AS display_record
            FROM vertex_build
            UNION ALL
            SELECT ({vertex}), flow.id, job.job_id, 1, event.data, event.params, 1
            FROM ({self._background_event_builds()}) AS event JOIN job ON job.job_id = event.job_id
            JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
            WHERE job.type = 'workflow' AND job.status = 'completed' AND job.finished_timestamp IS NOT NULL
            AND json_extract({metadata}, '$.request.stream_protocol') = event.protocol
            AND json_array_length({graph}, '$.nodes') = 2 AND json_array_length({graph}, '$.edges') = 1
            AND NOT EXISTS (SELECT 1 FROM vertex_build AS existing
                WHERE existing.job_id = job.job_id AND existing.flow_id = flow.id AND existing.id = ({vertex}))
            AND CASE event.protocol WHEN 'agui' THEN
                json(event.payload) = json_object('type', 'STATE_DELTA', 'delta', json_array(json_object(
                    'op', 'add', 'path', '/nodes/' || ({vertex}),
                    'value', json_object('status', 'success', 'output', json(event.data))
                )))
                WHEN 'langflow' THEN
                    json_extract(event.payload, '$.event') = 'end_vertex'
                    AND json_extract(event.payload, '$.data.build_data.id') = ({vertex})
                    AND json_type(event.payload, '$.data.build_data.valid') = 'true'
                ELSE 0 END
            AND CASE event.family WHEN 'chat' THEN
                ({self._saved_vertex_kind(source, "job.flow_id")}) = 'ChatInput'
                AND ({self._saved_vertex_kind(sink, "job.flow_id")}) = 'ChatOutput'
                AND json_type({metadata}, '$.request.persist_messages') = 'true'
                AND EXISTS (SELECT 1 FROM message AS saved WHERE saved.run_id = job.job_id
                    AND saved.flow_id = flow.id AND saved.user_id = job.user_id
                    AND ({self._chat_message_matches_row(message, "saved")}))
                AND CASE event.protocol WHEN 'agui' THEN laomedo_verified_chat_event_build(
                    ({kind}), flow.id, job.job_id, ({session}), {source}, event.data)
                    ELSE laomedo_verified_chat_build(
                        ({kind}), flow.id, job.job_id, ({session}), {source},
                        event.data, event.data -> '$.artifacts', event.params) END
            WHEN 'text' THEN
                ({self._saved_vertex_kind(source, "job.flow_id")}) = 'TextInput'
                AND ({self._saved_vertex_kind(sink, "job.flow_id")}) = 'TextOutput'
                AND json_extract({result}, '$.outputs[0].component_id') = ({sink})
                AND json_array_length({result}, '$.outputs') = 1
                AND json_extract({result}, '$.outputs[0].type') = 'message'
                AND json_extract({result}, '$.outputs[0].metadata.component_type') = 'TextOutput'
                AND json_extract({result}, '$.outputs[0].content') = json_extract(event.data, '$.results.text.text')
                AND CASE event.protocol WHEN 'agui' THEN laomedo_verified_text_event_build(
                    ({vertex}), flow.id, ({kind}), event.data)
                    ELSE laomedo_verified_text_build(
                        ({vertex}), flow.id, ({kind}), event.data, event.data -> '$.artifacts', event.params) END
            ELSE 0 END
        """

    def _chat_transaction_session(self) -> str:
        """Match a nondefault transaction session to its owning chat history."""
        flow_id = '"transaction".flow_id'
        session = "json_extract({field}, '$.session_id')"
        output = """CASE WHEN json_valid("transaction".outputs)
                         THEN "transaction".outputs ELSE 'null' END"""
        build = "CASE WHEN json_valid(build.data) THEN build.data ELSE 'null' END"
        return f"""
            {session} = ({self._canonical_uuid(flow_id)})
            OR EXISTS (
                SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
                JOIN background_build_evidence AS build ON build.job_id = job.job_id AND build.flow_id = flow.id
                WHERE flow.id = {flow_id} AND job.type = 'workflow' AND job.status = 'completed'
                AND job.finished_timestamp IS NOT NULL AND build.valid = 1 AND build.display_record
                AND build.id = "transaction".vertex_id AND ({self._background_session()}) = {session}
                AND json_extract({build}, '$.results.message.data.session_id') = {session}
                AND json_extract({build}, '$.results.message.text')
                    = json_extract({output}, '$.message.message')
            )
            OR EXISTS (
                SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
                JOIN message AS saved ON saved.flow_id = flow.id AND saved.run_id = job.job_id
                    AND saved.user_id = job.user_id
                WHERE flow.id = {flow_id} AND saved.session_id = {session}
                AND saved.text = json_extract({output}, '$.message.message')
                AND EXISTS (SELECT 1 FROM trace WHERE trace.flow_id = flow.id
                    AND trace.session_id = saved.session_id AND trace.status = 'ok')
                AND CASE saved.sender
                    WHEN 'User' THEN "transaction".vertex_id = {self._native_pair_edge("source")}
                    WHEN 'Machine' THEN "transaction".vertex_id = {self._native_pair_edge("target")}
                    ELSE 0 END
                AND ({self._streamed_chat_job()})
            )
        """

    @staticmethod
    def _saved_vertex_kind(vertex_id: str, flow_id: str) -> str:
        """Resolve a record's vertex against its owner-bound saved flow."""
        return (
            "SELECT node.value ->> '$.data.type' FROM flow, "
            "json_each(CASE WHEN json_valid(flow.data) THEN flow.data ELSE json_object() END, '$.nodes') node "
            f"WHERE flow.id = {flow_id} AND flow.user_id IS NOT NULL AND "
            "(CASE WHEN node.type = 'object' THEN node.value ELSE json_object() END) "
            f"->> '$.id' = {vertex_id}"
        )

    def _native_text_span_refusal(self) -> str:
        """Recognize a native text message matching a checked build in the trace's flow."""
        kind = self._saved_vertex_kind("build.id", "build.flow_id")
        inputs = self._invalid_json(
            "inputs",
            "json_type({field}) = 'object' AND json_type({field}, '$.input_value') = 'text' "
            "AND CASE span.name WHEN 'Text Input' THEN "
            "json_type({field}, '$.use_global_variable') = 'false' "
            "AND (SELECT count(*) FROM json_each({field})) = 2 "
            "WHEN 'Text Output' THEN (SELECT count(*) FROM json_each({field})) = 1 ELSE 0 END",
            required=True,
        )
        outputs = self._invalid_json(
            "outputs",
            "json_type({field}) = 'object' AND json_type({field}, '$.text') = 'object' "
            "AND (SELECT count(*) FROM json_each({field})) = 1 "
            "AND json_extract(CASE WHEN json_valid(span.inputs) THEN span.inputs ELSE 'null' END, "
            "'$.input_value') = json_extract({field}, '$.text.text') "
            "AND EXISTS (SELECT 1 FROM trace JOIN background_build_evidence AS build ON build.flow_id = trace.flow_id "
            "WHERE trace.id = span.trace_id AND build.valid = 1 AND build.display_record "
            f"AND CASE ({kind}) WHEN 'TextInput' THEN 'Text Input' "
            "WHEN 'TextOutput' THEN 'Text Output' END = span.name "
            "AND json_extract(CASE WHEN json_valid(build.data) THEN build.data ELSE 'null' END, "
            "'$.results.text') = json_extract({field}, '$.text'))",
            required=True,
        )
        return f"span.span_type IS NOT 'chain' OR span.status IS NOT 'ok' OR ({inputs}) OR ({outputs})"

    def _native_chat_build_refusal(self, kind: str) -> str:
        """Require both a verified display and its row in the owning chat history."""
        message = "(CASE WHEN result.type = 'object' THEN result.value ELSE json_object() END) -> '$.data'"
        matches = self._chat_message_matches_row(message, "message")
        source_id = (
            "SELECT edge.value ->> '$.source' FROM flow, "
            "json_each(CASE WHEN json_valid(flow.data) THEN flow.data ELSE json_object() END, '$.edges') edge "
            "WHERE flow.id = vertex_build.flow_id AND edge.type = 'object' "
            "AND edge.value ->> '$.target' = vertex_build.id"
        )
        return f"""
            vertex_build.valid IS NOT 1 OR NOT EXISTS (
                SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
                JOIN message ON message.run_id = job.job_id AND message.flow_id = job.flow_id
                    AND message.user_id = job.user_id
                JOIN json_each(CASE WHEN json_valid(vertex_build.data) THEN vertex_build.data
                                    ELSE json_object() END, '$.results') result
                WHERE job.job_id = vertex_build.job_id AND job.flow_id = vertex_build.flow_id
                AND job.status = 'completed' AND job.type = 'workflow' AND result.key = 'message'
                AND result.type = 'object' AND ({matches})
                AND laomedo_verified_chat_build(
                    ({kind}), vertex_build.flow_id, vertex_build.job_id,
                    ({self._background_session()}), ({source_id}),
                    vertex_build.data, vertex_build.artifacts, vertex_build.params
                )
            )
        """

    def _chat_message_matches_row(self, message: str, alias: str) -> str:
        """Compare a validated native Message with its preserved storage fields."""
        message_id = self._canonical_uuid(f"{alias}.id")
        return f"""
                ({message}) ->> '$.id' = ({message_id})
                AND ({message}) ->> '$.text' = {alias}.text
                AND ({message}) ->> '$.sender' = {alias}.sender
                AND ({message}) ->> '$.sender_name' = {alias}.sender_name
                AND ({message}) ->> '$.timestamp' = {alias}.timestamp || ' UTC'
                AND ({message}) ->> '$.session_id' = {alias}.session_id
                AND {alias}.category = 'message' AND {alias}.context_id = ''
                AND {alias}.error = 0 AND {alias}.edit = 0 AND {alias}.is_output = 0
                AND CASE WHEN json_valid({alias}.properties) THEN json({alias}.properties) END
                    = ({message}) -> '$.properties'
                AND CASE WHEN json_valid({alias}.session_metadata) THEN json({alias}.session_metadata) END
                    = ({message}) -> '$.session_metadata'
                AND CASE WHEN json_valid({alias}.files) THEN json({alias}.files) END = json_array()
                AND CASE WHEN json_valid({alias}.content_blocks) THEN json({alias}.content_blocks) END = json_array()
        """

    def _chat_record_inputs(
        self, kind: str, *, session: str | None = None, span=False
    ) -> str:
        """Recognize the pinned fields supplied to a native chat component."""
        session_matches = (
            f"AND json_extract({{field}}, '$.session_id') = ({session})"
            if session is not None
            else ""
        )
        source_extra = "AND json_extract({field}, '$.files') IS ''" if span else ""
        sink_extra = (
            "AND json_type({field}, '$.input_value') IS 'object'" if span else ""
        )
        return f"""
            json_type({{field}}) = 'object'
            AND json_type({{field}}, '$.session_id') = 'text'
            {session_matches}
            AND json_extract({{field}}, '$.context_id') IS ''
            AND json_type({{field}}, '$.should_store_message') IS 'true'
            AND CASE ({kind})
                WHEN 'ChatInput' THEN (SELECT count(*) FROM json_each({{field}})) = {6 + int(span)}
                    AND json_type({{field}}, '$.input_value') IS 'text'
                    AND json_extract({{field}}, '$.sender') IS 'User'
                    AND json_extract({{field}}, '$.sender_name') IS 'User' {source_extra}
                WHEN 'ChatOutput' THEN (SELECT count(*) FROM json_each({{field}})) = {7 + int(span)}
                    AND json_extract({{field}}, '$.sender') IS 'Machine'
                    AND json_extract({{field}}, '$.sender_name') IS 'AI'
                    AND json_type({{field}}, '$.clean_data') IS 'true'
                    AND json_extract({{field}}, '$.data_template') IS '{{{{text}}}}' {sink_extra}
                ELSE 0 END
        """

    def _native_chat_span_refusal(self) -> str:
        """Link native chat span messages to stored builds or to a completed stream."""
        session = "SELECT trace.session_id FROM trace WHERE trace.id = span.trace_id"
        kind = "CASE span.name WHEN 'Chat Input' THEN 'ChatInput' WHEN 'Chat Output' THEN 'ChatOutput' END"
        inputs = self._invalid_json(
            "inputs",
            self._chat_record_inputs(kind, session=session, span=True),
            required=True,
        )
        source_kind = self._saved_vertex_kind("source.id", "source.flow_id")
        output_kind = self._saved_vertex_kind("output.id", "output.flow_id")
        build = (
            "CASE WHEN json_valid(output.data) THEN output.data ELSE json_object() END"
        )
        source = (
            "CASE WHEN json_valid(source.data) THEN source.data ELSE json_object() END"
        )
        recorded = (
            "CASE WHEN json_valid(span.inputs) THEN span.inputs ELSE json_object() END"
        )
        streamed = self._native_streamed_chat_span(kind, recorded)
        outputs = self._invalid_json(
            "outputs",
            f"""
            json_type({{field}}) = 'object' AND json_type({{field}}, '$.message') = 'object'
            AND (SELECT count(*) FROM json_each({{field}})) = 1
            AND (EXISTS (
                SELECT 1 FROM trace JOIN background_build_evidence AS output ON output.flow_id = trace.flow_id
                JOIN job ON job.job_id = output.job_id
                WHERE trace.id = span.trace_id AND output.valid = 1 AND output.display_record
                AND output.job_id IS NOT NULL AND ({output_kind}) = ({kind})
                AND ({self._background_session()}) = trace.session_id
                AND json_extract({{field}}, '$.message') = json_extract({build}, '$.results.message')
                AND CASE span.name WHEN 'Chat Input' THEN
                    json_extract({recorded}, '$.input_value') = json_extract({{field}}, '$.message.text')
                    WHEN 'Chat Output' THEN EXISTS (
                        SELECT 1 FROM background_build_evidence AS source WHERE source.job_id = output.job_id
                        AND source.flow_id = output.flow_id AND source.valid = 1 AND source.display_record
                        AND ({source_kind}) = 'ChatInput'
                        AND json_extract({recorded}, '$.input_value') = json_extract({source}, '$.results.message')
                    ) ELSE 0 END
            ) OR ({streamed}))
        """,
            required=True,
        )
        return f"span.span_type IS NOT 'chain' OR span.status IS NOT 'ok' OR ({inputs}) OR ({outputs})"

    def _native_streamed_chat_span(self, kind: str, recorded: str) -> str:
        """Classify the two persisted Messages of a live stream without build rows."""
        source_id = self._native_pair_edge("source")
        result = "{field} -> '$.message'"
        incoming = f"({recorded}) -> '$.input_value'"
        matched_result = self._chat_message_matches_row(
            f"{result} -> '$.data'", "saved"
        )
        matched_input = self._chat_message_matches_row(
            f"{incoming} -> '$.data'", "incoming"
        )
        return f"""
            EXISTS (
                SELECT 1 FROM trace JOIN flow ON flow.id = trace.flow_id
                JOIN job ON job.flow_id = flow.id AND job.user_id = flow.user_id
                JOIN message AS saved ON saved.flow_id = flow.id AND saved.run_id = job.job_id
                    AND saved.user_id = job.user_id AND saved.session_id = trace.session_id
                WHERE trace.id = span.trace_id AND ({self._streamed_chat_job()})
                AND laomedo_verified_chat_message(
                    ({kind}), flow.id, job.job_id, saved.session_id, {source_id}, {result}
                )
                AND ({matched_result})
                AND CASE span.name WHEN 'Chat Input' THEN
                    json_extract({recorded}, '$.input_value') = json_extract({{field}}, '$.message.text')
                    WHEN 'Chat Output' THEN EXISTS (
                        SELECT 1 FROM message AS incoming WHERE incoming.flow_id = flow.id
                        AND incoming.run_id = job.job_id AND incoming.user_id = job.user_id
                        AND incoming.session_id = saved.session_id
                        AND laomedo_verified_chat_message(
                            'ChatInput', flow.id, job.job_id, saved.session_id, {source_id}, {incoming}
                        )
                        AND ({matched_input})
                    ) ELSE 0 END
            )
        """

    @staticmethod
    def _native_pair_edge(endpoint: str) -> str:
        """Resolve the input or output vertex of the pinned two-node graph."""
        graph = "CASE WHEN json_valid(flow.data) THEN flow.data ELSE 'null' END"
        return f"json_extract({graph}, '$.edges[0].{endpoint}')"

    def _streamed_chat_job(self) -> str:
        """Bind a native live stream to a completed job and its two saved messages."""
        graph = "CASE WHEN json_valid(flow.data) THEN flow.data ELSE 'null' END"
        source_kind = self._saved_vertex_kind(
            self._native_pair_edge("source"), "job.flow_id"
        )
        sink_kind = self._saved_vertex_kind(
            self._native_pair_edge("target"), "job.flow_id"
        )
        session = self._canonical_uuid("replace(saved.session_id, '-', '')")
        return f"""
            job.type = 'workflow' AND job.status = 'completed'
            AND job.finished_timestamp IS NOT NULL AND COALESCE(job.job_metadata, 'null') = 'null'
            AND COALESCE(job.result, 'null') = 'null'
            AND json_array_length({graph}, '$.nodes') = 2 AND json_array_length({graph}, '$.edges') = 1
            AND ({source_kind}) = 'ChatInput' AND ({sink_kind}) = 'ChatOutput'
            AND saved.session_id = ({session})
            AND NOT EXISTS (SELECT 1 FROM vertex_build WHERE vertex_build.job_id = job.job_id)
            AND NOT EXISTS (SELECT 1 FROM job_events WHERE job_events.job_id = job.job_id)
            AND EXISTS (
                SELECT pair.run_id FROM message AS pair WHERE pair.run_id = job.job_id
                AND pair.flow_id = flow.id AND pair.user_id = job.user_id
                GROUP BY pair.run_id
                HAVING count(*) = 2 AND count(DISTINCT pair.sender) = 2
                AND min(pair.sender) = 'Machine' AND max(pair.sender) = 'User'
                AND min(pair.session_id) = saved.session_id AND max(pair.session_id) = saved.session_id
            )
        """

    @classmethod
    def _job_trace_metadata(cls) -> str:
        """Recognize the pinned writer's W3C trace context without arbitrary headers."""
        return (
            "json_type({field}) = 'object' AND NOT EXISTS ("
            "SELECT 1 FROM json_each({field}) GROUP BY key "
            f"HAVING key <> 'otel_traceparent' OR count(*) <> 1 OR NOT ({cls._TRACEPARENT}))"
        )

    @classmethod
    def _background_job_metadata(cls) -> str:
        """Match one complete pinned request without overrides or continuation state."""
        flow = cls._canonical_uuid("job.flow_id")
        session = cls._canonical_uuid("replace(min(atom), '-', '')")
        return f"""
            job.status = 'completed' AND job.finished_timestamp IS NOT NULL
            AND json_type({{field}}) = 'object'
            AND json_type({{field}}, '$.request') = 'object'
            AND (json_type({{field}}, '$.owner') IS NULL) = (json_type({{field}}, '$.heartbeat_at') IS NULL)
            AND NOT EXISTS (
                SELECT 1 FROM json_each({{field}}) GROUP BY key
                HAVING count(*) <> 1 OR CASE key
                    WHEN 'request' THEN 0
                    WHEN 'owner' THEN min(type) <> 'text' OR min(atom) NOT GLOB 'api:[0-9]*'
                        OR substr(min(atom),-9,1) <> ':'
                        OR substr(min(atom),5,length(min(atom))-13) GLOB '*[^0-9]*'
                        OR substr(min(atom),-8) GLOB '*[^0-9a-f]*'
                    WHEN 'heartbeat_at' THEN min(type) <> 'text'
                        OR length(min(atom)) NOT IN (25,32)
                        OR substr(min(atom),11,1) <> 'T'
                        OR substr(min(atom),-6) <> '+00:00'
                        OR julianday(min(atom)) IS NULL
                    WHEN 'otel_traceparent' THEN NOT ({cls._TRACEPARENT})
                    ELSE 1 END
            )
            AND (SELECT count(*) FROM json_each({{field}}, '$.request')) = 15
            AND NOT EXISTS (
                SELECT 1 FROM json_each({{field}}, '$.request') GROUP BY key
                HAVING count(*) <> 1 OR CASE
                    WHEN key = 'flow_id' THEN min(type) <> 'text' OR min(atom) IS NOT ({flow})
                    WHEN key = 'mode' THEN min(type) <> 'text' OR min(atom) <> 'background'
                    WHEN key = 'stream_protocol' THEN min(type) <> 'text' OR min(atom) NOT IN ('langflow','agui')
                    WHEN key = 'input_value' THEN min(type) <> 'text'
                    WHEN key IN ('expose_graph_state','persist_messages') THEN min(type) NOT IN ('true','false')
                    WHEN key = 'session_id' THEN min(type) <> 'null'
                        AND (min(type) <> 'text' OR min(atom) IS NOT ({session}))
                    WHEN key IN ('output_ids','data','files','start_component_id',
                                 'stop_component_id','idempotency_key','end_user_id',
                                 'component_substitution_warning') THEN min(type) <> 'null'
                    ELSE 1 END
            )
            AND (json_type({{field}}, '$.request.session_id') = 'null' OR EXISTS (
                SELECT message.run_id FROM message
                WHERE message.run_id = job.job_id AND message.flow_id = job.flow_id
                AND message.user_id = job.user_id
                AND message.session_id = json_extract({{field}}, '$.request.session_id')
                AND message.sender IN ('User', 'Machine')
                GROUP BY message.run_id
                HAVING count(*) = 2 AND count(DISTINCT message.sender) = 2
            ))
        """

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

    def _invalid_json(self, column: str, valid_shape: str, *, required=False) -> str:
        """Evaluate JSON predicates only on valid TEXT."""
        field = self._quote(column)
        absent = int(required)
        null_allowed = "" if required else f"json_type({field}) = 'null' OR "
        return (
            f"CASE WHEN {field} IS NULL THEN {absent} "
            f"WHEN typeof({field}) <> 'text' OR NOT json_valid({field}) THEN 1 "
            f"WHEN instr({field}, char(0)) OR instr({field}, '\\u0000') THEN 1 "
            f"WHEN {null_allowed}({valid_shape.format(field=field)}) "
            "THEN 0 ELSE 1 END"
        )
