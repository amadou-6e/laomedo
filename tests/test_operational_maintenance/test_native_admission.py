"""Verify packaged native schema admission with synthetic SQLite rows."""

from copy import deepcopy
from importlib.resources import files
import json
import sqlite3
import unittest
from unittest.mock import patch

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObjectType,
    InspectionRefusal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.text_build import (
    NativeTextBuild,
)
from test_operational_maintenance.fixtures import (
    insert_native_history,
    insert_native_text_builds,
)


class NativeInstallationInspectionTests(unittest.TestCase):
    """Test the production resource and policies without user data."""

    def setUp(self):
        self.inspector = NativeInstallationInspection()
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        objects = self.inspector.catalog.objects
        for item in objects:
            if item.type is CatalogObjectType.TABLE and item.name != "sqlite_sequence":
                self.connection.execute(item.sql)
        for item in objects:
            if item.type is not CatalogObjectType.TABLE and item.sql is not None:
                self.connection.execute(item.sql)
        self.connection.execute(
            "INSERT INTO alembic_version VALUES (?)",
            (self.inspector.catalog.native_revision,),
        )
        self.connection.execute(
            "INSERT INTO user(id,username,password,store_api_key,is_active,"
            "is_superuser,create_at,updated_at,optins) "
            "VALUES ('owner','fixture-user','fixture-password','fixture-key',"
            "1,0,'2026-01-01','2026-01-01','{\"github_starred\":false}')"
        )
        self.connection.execute(
            "INSERT INTO apikey(id,api_key,api_key_hash,user_id,total_uses,is_active) "
            "VALUES ('key','fixture-api-value','fixture-api-hash','owner',0,1)"
        )
        self.connection.execute(
            "INSERT INTO variable(id,name,value,type,default_fields,user_id) "
            "VALUES ('var','placeholder','fixture-value','Credential','[]','owner')"
        )
        self.connection.execute(
            "INSERT INTO deployment_provider_account "
            "(id,user_id,name,provider_url,api_key,provider_key) "
            "VALUES ('provider','owner','fixture-provider','https://fixture.invalid',"
            "'fixture-provider-key','watsonx-orchestrate')"
        )
        self.connection.execute(
            "INSERT INTO folder(id,name,auth_settings,user_id) "
            "VALUES ('p','example','{}','owner')"
        )
        self.connection.execute(
            "INSERT INTO flow(id,name,data,folder_id,user_id) "
            "VALUES ('flow','example','{\"nodes\":[],\"edges\":[]}','p','owner')"
        )
        self.connection.execute(
            "INSERT INTO message(id,timestamp,sender,sender_name,session_id,text,flow_id) "
            "VALUES ('message','2026-01-01','User','Fixture','session',?,'flow')",
            ("fixture-message: ordinary history mentions an API token",),
        )

    def test_classifies_known_identity_and_empty_configuration(self):
        reads = []
        self.connection.set_trace_callback(reads.append)
        self.connection.execute("PRAGMA query_only=ON")
        report = self.inspector.inspect(self.connection)
        self.assertEqual(report.status, "admitted")
        counts = {table.name: table.rows for table in report.tables}
        self.assertEqual(
            {
                name: counts[name]
                for name in (
                    "user",
                    "apikey",
                    "variable",
                    "deployment_provider_account",
                    "flow",
                    "message",
                )
            },
            {
                "user": 1,
                "apikey": 1,
                "variable": 1,
                "deployment_provider_account": 1,
                "flow": 1,
                "message": 1,
            },
        )
        self.assertFalse(any("fixture-" in statement for statement in reads))
        self.assertNotIn("fixture-", report.model_dump_json())

    def test_refuses_unclassified_configuration(self):
        cases = (
            ("flow", "data", '{"nodes":[{"type":"unknown"}],"edges":[]}'),
            ("flow", "data", '{"nodes":[],"edges":[],"nodes":[{}]}'),
            ("flow", "data", '{"nodes":[],"edges":[],"provider":{"opaque":1}}'),
            ("flow", "a2a_card_overrides", '{"extensions":[{}]}'),
            ("flow", "fs_path", "unclassified-path"),
            ("user", "optins", '{"github_starred":false,"github_starred":true}'),
            ("user", "optins", '{"unknown":false}'),
            ("variable", "default_fields", b'["field"]'),
            ("variable", "type", "unclassified"),
            ("message", "session_metadata", '{"unclassified":{}}'),
        )
        for table, field, value in cases:
            with self.subTest(table=table, field=field):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(f"UPDATE {table} SET {field} = ?", (value,))
                    report = self.inspector.inspect(self.connection)
                    self.assertEqual(
                        report.refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_refuses_modified_packaged_catalog(self):
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.native.NATIVE_CATALOG_SHA256",
            "0" * 64,
        ):
            with self.assertRaises(MaintenanceError):
                NativeInstallationInspection()

    def test_refuses_modified_packaged_graph_policy(self):
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.native.NATIVE_GRAPH_SQL_SHA256",
            "0" * 64,
        ):
            with self.assertRaises(MaintenanceError):
                NativeInstallationInspection()

    def test_refuses_populated_table_outside_both_stores(self):
        self.connection.execute(
            "INSERT INTO file(id,user_id,name,path,size,created_at,updated_at) "
            "VALUES ('file','owner','fixture-file','fixture-path',0,'2026-01-01','2026-01-01')"
        )
        self.assertEqual(
            self.inspector.inspect(self.connection).refusal,
            InspectionRefusal.UNSUPPORTED_POPULATED_TABLE,
        )

    @staticmethod
    def _saved_github_flow():
        templates = json.loads(
            files("laomedo.integrations.langflow.operational_storage.maintenance")
            .joinpath("native_graph_templates.json")
            .read_bytes()
        )
        nodes = []
        for node_id, kind in (
            ("issue", "LaomedoGitHubIssue"),
            ("pr", "LaomedoGitHubPR"),
            ("pr-target", "LaomedoGitHubPR"),
        ):
            template = deepcopy(templates[kind])
            template["template"]["github_connection"][
                "value"
            ] = "12345678-9abc-4def-8012-3456789abcde"
            template["template"]["repository_url"][
                "value"
            ] = "https://github.com/owner/example"
            nodes.append(
                {
                    "id": node_id,
                    "type": "genericNode",
                    "position": {"x": 20, "y": 10},
                    "data": {"id": node_id, "type": kind, "node": template},
                }
            )
        template = nodes[1]["data"]["node"]["template"]
        template["repository_url"]["value"] = "https://GITHUB.COM/owner/example"
        template["labels"].update(value=["example"], options=["example", "history"])
        template["pr_choice"].update(
            value="#42 Example",
            options=["#42 Example"],
            options_metadata=[
                {
                    "id": "#42 Example",
                    "laomedo_pr_search": True,
                    "state": "open",
                    "labels": ["example"],
                }
            ],
        )
        outgoing = {
            "id": "pr",
            "dataType": "LaomedoGitHubPR",
            "name": "pr",
            "output_types": ["JSON"],
        }
        incoming = {
            "id": "pr-target",
            "fieldName": "pr_context",
            "inputTypes": ["Data", "Message"],
            "type": "other",
        }
        return {
            "nodes": nodes,
            "viewport": {"x": 0, "y": 0, "zoom": 1},
            "edges": [
                {
                    "id": "pr-pr-target",
                    "source": "pr",
                    "target": "pr-target",
                    "sourceHandle": json.dumps(outgoing),
                    "targetHandle": json.dumps(incoming),
                    "data": {"sourceHandle": outgoing, "targetHandle": incoming},
                }
            ],
        }

    def test_admits_canonical_saved_github_nodes_and_routing(self):
        stored = json.dumps(self._saved_github_flow(), indent=2)
        self.connection.execute("UPDATE flow SET data = ?", (stored,))
        self.connection.execute("PRAGMA query_only=ON")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        self.assertEqual(
            self.connection.execute("SELECT data FROM flow").fetchone(), (stored,)
        )

    def test_refuses_node_or_routing_config_outside_the_pinned_shape(self):
        for path, replacement in (
            (("nodes", 0, "data", "node", "template", "unknown"), {"value": "fixture"}),
            (("nodes", 0, "data", "node", "flow"), {"data": {}}),
            (
                ("nodes", 0, "data", "node", "template", "code", "value"),
                "different code",
            ),
            (
                ("nodes", 0, "data", "node", "template", "repository_url", "value"),
                "https://fixture-key@github.com/owner/example",
            ),
            (
                ("nodes", 0, "data", "node", "template", "repository_url", "value"),
                "https://github.com/owner/example\x00fixture",
            ),
            (
                ("nodes", 0, "data", "node", "template", "repository_url", "value"),
                "https://github.com/owner/..",
            ),
            (
                ("nodes", 0, "data", "node", "template", "operation", "value"),
                {"action": "modify", "token": "fixture"},
            ),
            (("edges", 0, "targetHandle"), '{"opaque":"fixture"}'),
            (("edges", 0, "target"), "missing"),
            (
                (
                    "nodes",
                    1,
                    "data",
                    "node",
                    "template",
                    "pr_choice",
                    "options_metadata",
                ),
                [
                    {
                        "id": "fixture",
                        "laomedo_pr_search": True,
                        "state": "open",
                        "labels": [{"unknown": "fixture"}],
                    }
                ],
            ),
        ):
            with self.subTest(path=path):
                graph = self._saved_github_flow()
                owner = graph
                for key in path[:-1]:
                    owner = owner[key]
                owner[path[-1]] = replacement
                self.connection.execute(
                    "UPDATE flow SET data = ?", (json.dumps(graph),)
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).refusal,
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                )

    def test_refuses_raw_nul_json5_escapes_and_duplicate_edge_ids(self):
        graph = self._saved_github_flow()
        stored = json.dumps(graph)
        graph["edges"].append(deepcopy(graph["edges"][0]))
        for invalid in (
            stored + "\x00",
            stored.replace("owner/example", r"owner/example\x00", 1),
            json.dumps(graph),
        ):
            self.connection.execute("UPDATE flow SET data = ?", (invalid,))
            self.assertEqual(
                self.inspector.inspect(self.connection).refusal,
                InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
            )

    @classmethod
    def _saved_mixed_flow(cls):
        graph = cls._saved_github_flow()
        templates = json.loads(
            files("laomedo.integrations.langflow.operational_storage.maintenance")
            .joinpath("native_graph_templates.json")
            .read_bytes()
        )
        account_id = "12345678-9abc-4def-8012-3456789abcde"
        revision = "sha256:" + "a" * 64
        for node_id, kind in (
            ("codex", "LaomedoCodexAgent"),
            ("claude", "LaomedoClaudeAgent"),
            ("opencode", "LaomedoOpenCodeAgent"),
            ("skill", "LaomedoLocalSkill"),
        ):
            component = templates[kind]
            template = component["template"]
            if node_id == "skill":
                template["skill_id"]["value"] = "review-notes"
                template["revision_id"]["value"] = revision
                binding = {
                    "connection_id": None,
                    "generation": None,
                    "resources": [
                        {"kind": "skill", "id": "review-notes", "version": revision}
                    ],
                }
            else:
                template["task"]["value"] = "Summarize the selected issue."
                template["model"].update(value="default", options=["default"])
                template["effort"].update(value="low", options=["low"])
                template["provider_connection"].update(
                    value=account_id,
                    show=True,
                    options=[account_id],
                    options_metadata=[
                        {
                            "id": account_id,
                            "display_name": "Fixture account",
                            "laomedo_connection": True,
                        }
                    ],
                )
                template["runner_url"]["show"] = False
                binding = {
                    "connection_id": account_id,
                    "generation": 1,
                    "resources": [],
                }
            graph["nodes"].append(
                {
                    "id": node_id,
                    "type": "genericNode",
                    "position": {"x": 400, "y": 120},
                    "data": {
                        "id": node_id,
                        "type": kind,
                        "node": component,
                        "laomedo_authoring_bindings": binding,
                    },
                }
            )
        for source, kind, output, target, port, types in (
            ("issue", "LaomedoGitHubIssue", "task", "codex", "task", ["Message"]),
            (
                "skill",
                "LaomedoLocalSkill",
                "skill",
                "codex",
                "skill_reference",
                ["JSON"],
            ),
            (
                "codex",
                "LaomedoCodexAgent",
                "run",
                "claude",
                "verified_changes",
                ["JSON"],
            ),
        ):
            outgoing = {
                "id": source,
                "dataType": kind,
                "name": output,
                "output_types": types,
            }
            incoming = {
                "id": target,
                "fieldName": port,
                "type": "other",
                "inputTypes": types,
            }
            graph["edges"].append(
                {
                    "id": f"{source}-{target}-{port}",
                    "source": source,
                    "target": target,
                    "sourceHandle": json.dumps(outgoing),
                    "targetHandle": json.dumps(incoming),
                    "data": {"sourceHandle": outgoing, "targetHandle": incoming},
                }
            )
        return graph

    def test_preserves_saved_mixed_agent_and_skill_graph(self):
        stored = json.dumps(self._saved_mixed_flow(), indent=2)
        self.connection.execute("UPDATE flow SET data = ?", (stored,))
        self.connection.execute("PRAGMA query_only=ON")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        self.assertEqual(
            self.connection.execute("SELECT data FROM flow").fetchone(), (stored,)
        )

    def test_refuses_unclassified_mixed_graph_authority(self):
        for path, replacement in (
            (
                (
                    "nodes",
                    3,
                    "data",
                    "node",
                    "template",
                    "provider_connection",
                    "value",
                ),
                "literal-secret",
            ),
            (
                ("nodes", 3, "data", "node", "template", "runner_url", "value"),
                "https://fixture.invalid",
            ),
            (
                (
                    "nodes",
                    3,
                    "data",
                    "node",
                    "template",
                    "provider_connection",
                    "options",
                ),
                {"fixture-secret": ""},
            ),
            (
                ("nodes", 3, "data", "node", "template", "run_reference_json", "value"),
                '{"secret":"fixture"}',
            ),
            (("nodes", 3, "data", "laomedo_authoring_bindings", "generation"), "1"),
            (
                ("nodes", 6, "data", "node", "template", "revision_id", "value"),
                "latest",
            ),
            (
                ("nodes", 6, "data", "node", "template", "source", "value"),
                "/fixture/skill",
            ),
        ):
            with self.subTest(path=path):
                graph = self._saved_mixed_flow()
                owner = graph
                for key in path[:-1]:
                    owner = owner[key]
                owner[path[-1]] = replacement
                self.connection.execute(
                    "UPDATE flow SET data = ?", (json.dumps(graph),)
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).refusal,
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                )

    def test_only_claude_graphs_admit_a_valid_run_timeout(self):
        for name, value, admitted in (
            ("codex", 60, False),
            ("opencode", 60, False),
            ("claude", {"unclassified": "fixture"}, False),
            ("claude", 60, True),
        ):
            with self.subTest(agent=name, admitted=admitted):
                graph = self._saved_mixed_flow()
                node = next(node for node in graph["nodes"] if node["id"] == name)
                template = node["data"]["node"]["template"]
                template.setdefault("run_timeout_seconds", {})["value"] = value
                self.connection.execute(
                    "UPDATE flow SET data = ?", (json.dumps(graph),)
                )
                report = self.inspector.inspect(self.connection)
                self.assertEqual(
                    report.refusal,
                    (
                        None
                        if admitted
                        else InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED
                    ),
                )

    def test_preserves_native_display_and_grouped_history(self):
        properties = json.dumps(
            {
                "allow_markdown": True,
                "edited": False,
                "state": "complete",
                "source": {"id": "agent", "display_name": "Fixture", "source": "model"},
                "usage": {"input_tokens": 12, "output_tokens": 7, "total_tokens": 19},
                "targets": [],
                "build_duration": None,
            },
            indent=2,
        )
        contents = json.dumps(
            [
                {
                    "type": "group",
                    "title": "Past run",
                    "header": {"title": "Past run", "icon": "MessageSquare"},
                    "allow_markdown": True,
                    "contents": [
                        {
                            "type": "text",
                            "text": "Historical discussion of API tokens.",
                        },
                        {"type": "reasoning", "text": "Past reasoning."},
                        {"type": "usage", "input_tokens": 12, "output_tokens": 7},
                    ],
                    "media_url": None,
                }
            ],
            indent=2,
        )
        self.connection.execute(
            "UPDATE message SET properties = ?, content_blocks = ?",
            (properties, contents),
        )
        self.connection.execute("PRAGMA query_only=ON")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        self.assertEqual(
            self.connection.execute(
                "SELECT properties, content_blocks FROM message"
            ).fetchone(),
            (properties, contents),
        )

    def test_refuses_unclassified_history_payloads(self):
        for properties, contents in (
            ('{"source":{"new_config":"fixture"}}', "[]"),
            ('{"edited":true,"edited":false}', "[]"),
            ('{"usage":{"input_tokens":-1}}', "[]"),
            (None, '[{"type":"tool_use","tool_input":{"argument":"fixture"}}]'),
            (None, '[{"type":"group","title":"Run","contents":[{"type":"unknown"}]}]'),
            (None, '[{"type":"text\\u0000unknown","text":"fixture"}]'),
            (None, '[{"type":"usage","input_tokens":-1}]'),
            (
                None,
                '[{"type":"group","title":"Run","media_url":["https://fixture.invalid"]}]',
            ),
        ):
            with self.subTest(properties=properties, contents=contents):
                self.connection.execute(
                    "UPDATE message SET properties = ?, content_blocks = ?",
                    (properties, contents),
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).refusal,
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                )

    def _insert_terminal_history(self):
        self.connection.executescript(
            """INSERT INTO trace (id,name,flow_id,status,start_time,total_latency_ms,total_tokens)
                VALUES ('trace','Fixture','flow','ok','2026-01-01',7,2);
            INSERT INTO span (id,name,trace_id,span_type,status,start_time,latency_ms,
                              span_kind,inputs,outputs,attributes)
                VALUES ('span','Text','trace','chain','ok','2026-01-01',7,'INTERNAL',
                        '{"input_value":"past input"}','{"text":"past output"}',
                        '{"gen_ai.usage.output_tokens":2}');
            INSERT INTO job (job_id,flow_id,user_id,type,status,created_timestamp,
                             job_metadata,result)
                VALUES ('job','flow','owner','workflow','completed','2026-01-01',
                        '{"otel_traceparent":"00-1234567890abcdef1234567890abcdef-1234567890abcdef-01"}',
                        '{"status":"completed","outputs":[{"component_id":"text","type":"text",
                          "status":"completed","content":"past output","display_name":"Text Output",
                          "metadata":{"component_type":"TextOutput"}}]}');
            INSERT INTO vertex_build (build_id,id,flow_id,job_id,timestamp,valid,data)
                VALUES ('build','text','flow','job','2026-01-01',1,'{"text":"past output"}');"""
        )

    def test_admits_data_only_terminal_history(self):
        self._insert_terminal_history()
        self.connection.execute("PRAGMA query_only=ON")
        report = self.inspector.inspect(self.connection)
        self.assertEqual(report.status, "admitted")
        counts = {table.name: table.rows for table in report.tables}
        self.assertEqual(
            [counts[name] for name in ("job", "span", "vertex_build")], [1, 1, 1]
        )
        self.assertNotIn("past output", report.model_dump_json())

    def test_native_text_graph_admission_pins_code_and_variable_lookup(self):
        flow_id, graph, _ = insert_native_text_builds(self.connection, "owner")
        self.connection.execute(
            "DELETE FROM vertex_build WHERE flow_id = ?", (flow_id,)
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        template = graph["nodes"][0]["data"]["node"]["template"]
        template["input_value"]["load_from_db"] = True
        self.connection.execute(
            "UPDATE flow SET data = ? WHERE id = ?", (json.dumps(graph), flow_id)
        )
        self.assertEqual(
            self.inspector.inspect(self.connection).refusal,
            InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
        )

    def test_native_text_builds_require_an_exact_data_and_display_record(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        _, _, builds = insert_native_text_builds(self.connection, "owner")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        _, _, data, artifacts, params = builds[0]
        for field, value in (
            ("params", params + "provider_token: fixture\n"),
            (
                "data",
                data.replace(
                    '"text_key": "text"', '"text_key": "text", "token": "fixture"'
                ),
            ),
            (
                "data",
                data.replace('"used_frozen_result": false', '"used_frozen_result": 0'),
            ),
            ("data", data.replace('"outputs": {', '"outputs": {}, "outputs": {')),
            (
                "data",
                data.replace('"component_id":', '"component_id\u0000unrecognized":', 1),
            ),
            ("artifacts", artifacts.replace('"raw":', '"secret":', 1)),
            ("id", "other-vertex"),
            ("valid", 0),
        ):
            with self.subTest(field=field):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(
                        f"UPDATE vertex_build SET {field} = ? WHERE build_id = 'native-0'",
                        (value,),
                    )
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_native_chat_workflow_pins_code_files_and_handle_metadata(self):
        catalog = json.loads(
            files("laomedo.integrations.langflow.operational_storage.maintenance")
            .joinpath("native_graph_templates.json")
            .read_bytes()
        )
        catalog["ChatInput"]["template"]["input_value"]["value"] = "Synthetic chat"
        types = catalog["ChatOutput"]["template"]["input_value"]["input_types"]
        outgoing = {
            "id": "chat-in",
            "dataType": "ChatInput",
            "name": "message",
            "output_types": ["Message"],
        }
        incoming = {
            "id": "chat-out",
            "fieldName": "input_value",
            "inputTypes": types,
            "type": "other",
        }
        graph = {
            "nodes": [
                {
                    "id": vertex,
                    "type": "genericNode",
                    "position": {"x": x, "y": 0},
                    "data": {"id": vertex, "type": kind, "node": catalog[kind]},
                }
                for vertex, kind, x in [
                    ("chat-in", "ChatInput", 0),
                    ("chat-out", "ChatOutput", 350),
                ]
            ],
            "edges": [
                {
                    "id": "chat-edge",
                    "source": "chat-in",
                    "target": "chat-out",
                    "sourceHandle": json.dumps(outgoing),
                    "targetHandle": json.dumps(incoming),
                    "data": {"sourceHandle": outgoing, "targetHandle": incoming},
                }
            ],
        }
        self.connection.execute("UPDATE flow SET data = ?", (json.dumps(graph),))
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for field in ("files", "code"):
            modified = deepcopy(graph)
            modified["nodes"][0]["data"]["node"]["template"][field][
                "value"
            ] = "Unknown value"
            self.connection.execute("UPDATE flow SET data = ?", (json.dumps(modified),))
            self.assertEqual(
                self.inspector.inspect(self.connection).refusal,
                InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
            )
        altered = {**incoming, "inputTypes": ["DataFrame"]}
        graph["edges"][0]["data"]["targetHandle"] = altered
        graph["edges"][0]["targetHandle"] = json.dumps(altered)
        self.connection.execute("UPDATE flow SET data = ?", (json.dumps(graph),))
        self.assertEqual(
            self.inspector.inspect(self.connection).refusal,
            InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
        )

    def test_native_message_run_metadata_requires_its_completed_owning_job(self):
        run = "7c796f86-a237-4fa2-a42a-ec05be8fa437"
        run_id = run.replace("-", "")
        self.connection.execute(
            "INSERT INTO job(job_id,flow_id,user_id,type,status,created_timestamp,finished_timestamp) "
            "VALUES (?, 'flow', 'owner', 'workflow', 'completed', '2026-01-01', '2026-01-01')",
            (run_id,),
        )
        self.connection.execute(
            "UPDATE message SET session_metadata = ?, run_id = ?, user_id = 'owner'",
            (json.dumps({"graph_run_id": run}), run_id),
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for field, value in (
            (
                "session_metadata",
                json.dumps({"graph_run_id": run, "unclassified": "fixture"}),
            ),
            ("session_metadata", json.dumps({"graph_run_id": run_id})),
            ("run_id", None),
            ("flow_id", None),
            ("user_id", "another-owner"),
        ):
            with self.subTest(field=field):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(f"UPDATE message SET {field} = ?", (value,))
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_admits_native_api_builds_with_consistent_artifacts_and_duration(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        _, _, builds = insert_native_text_builds(
            self.connection, "owner", api_response=True
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        actual = json.loads(builds[0][2])
        for field, value in (
            ("message", {"text": {"raw": "mismatched value"}}),
            ("duration", "999 ms"),
            ("timedelta", True),
            ("timedelta", -1),
            ("token_usage", {"unknown": "fixture"}),
        ):
            with self.subTest(field=field, value=value):
                self.connection.execute(
                    "UPDATE vertex_build SET data = ? WHERE build_id = 'native-0'",
                    (json.dumps({**actual, field: value}),),
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).refusal,
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                )

    def test_classifies_successful_transactions_for_native_text_vertices(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        flow_id, _, builds = insert_native_text_builds(self.connection, "owner")
        (source, _, data, _, _), (sink, _, _, _, _) = builds
        output = json.loads(data)["outputs"]
        source_inputs = {
            "input_value": output["text"]["message"],
            "use_global_variable": False,
        }
        self.connection.executemany(
            'INSERT INTO "transaction"(id, timestamp, vertex_id, inputs, outputs, status, flow_id) '
            "VALUES (?, '2026-01-01', ?, ?, ?, 'success', ?)",
            [
                (
                    "source",
                    source,
                    json.dumps(source_inputs),
                    json.dumps(output),
                    flow_id,
                ),
                ("sink", sink, "{}", json.dumps(output), flow_id),
            ],
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for field, value in (
            ("inputs", json.dumps({**source_inputs, "use_global_variable": True})),
            ("inputs", json.dumps({**source_inputs, "provider_token": "fixture"})),
            ("outputs", '{"text":{"message":"x","type":"text","type":"text"}}'),
            ("outputs", "null"),
            ("flow_id", "flow"),
            ("vertex_id", "unknown"),
            ("status", "error"),
            ("target_id", sink),
        ):
            with self.subTest(field=field, value=value):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(
                        f"UPDATE \"transaction\" SET {field} = ? WHERE id = 'source'",
                        (value,),
                    )
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_links_structured_native_text_spans_to_the_owning_flows_build(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        flow_id, _, builds = insert_native_text_builds(
            self.connection, "owner", api_response=True
        )
        source_result = json.loads(builds[0][2])["results"]
        sink_result = json.loads(builds[1][2])["results"]
        text = source_result["text"]["text"]
        self.connection.execute(
            "INSERT INTO trace (id,name,flow_id,status,start_time,total_latency_ms,total_tokens) "
            "VALUES ('native-trace','Fixture',?,'ok','2026-01-01',7,0)",
            (flow_id,),
        )
        self.connection.executemany(
            "INSERT INTO span (id,name,trace_id,span_type,status,start_time,latency_ms,"
            "span_kind,inputs,outputs,attributes) "
            "VALUES (?,?,'native-trace','chain','ok','2026-01-01',7,'INTERNAL',?,?,'{}')",
            [
                (
                    "input-span",
                    "Text Input",
                    json.dumps({"input_value": text, "use_global_variable": False}),
                    json.dumps(source_result),
                ),
                (
                    "output-span",
                    "Text Output",
                    json.dumps({"input_value": text}),
                    json.dumps(sink_result),
                ),
            ],
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for field, value in (
            ("inputs", json.dumps({"input_value": text, "use_global_variable": True})),
            (
                "outputs",
                json.dumps({"text": {**source_result["text"], "token": "fixture"}}),
            ),
            (
                "outputs",
                json.dumps(
                    {"text": {**source_result["text"], "flow_id": "other-flow"}}
                ),
            ),
            ("name", "Other node"),
            ("status", "error"),
        ):
            with self.subTest(field=field, value=value):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(
                        f"UPDATE span SET {field} = ? WHERE id = 'input-span'", (value,)
                    )
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_classifies_completed_default_background_request(self):
        self._insert_terminal_history()
        request = {
            "flow_id": "5f53bdad-da16-45d2-8e88-672be953918c",
            "mode": "background",
            "stream_protocol": "langflow",
            "input_value": "ordinary historical text",
            "session_id": None,
            "output_ids": None,
            "data": None,
            "files": None,
            "start_component_id": None,
            "stop_component_id": None,
            "expose_graph_state": True,
            "idempotency_key": None,
            "persist_messages": True,
            "end_user_id": None,
            "component_substitution_warning": None,
        }
        flow_id = request["flow_id"].replace("-", "")
        metadata = {
            "request": request,
            "owner": "api:18210:0123abcd",
            "heartbeat_at": "2026-01-01T12:00:00.123456+00:00",
        }
        with self.connection:
            self.connection.execute(
                "UPDATE flow SET id = ? WHERE id = 'flow'", (flow_id,)
            )
            self.connection.execute("UPDATE trace SET flow_id = ?", (flow_id,))
            self.connection.execute("UPDATE vertex_build SET flow_id = ?", (flow_id,))
            self.connection.execute("UPDATE message SET flow_id = ?", (flow_id,))
            self.connection.execute(
                "UPDATE job SET flow_id = ?, finished_timestamp = '2026-01-01', job_metadata = ?",
                (flow_id, json.dumps(metadata)),
            )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for candidate in (
            {"request": request},
            {
                **metadata,
                "owner": "api:3:0123abcd",
                "heartbeat_at": "2026-01-01T12:00:00+00:00",
            },
        ):
            self.connection.execute(
                "UPDATE job SET job_metadata = ?", (json.dumps(candidate),)
            )
            self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        for candidate in (
            {**metadata, "owner": "api:1:0123zzzz"},
            {**metadata, "heartbeat_at": None},
            {**metadata, "request_overrides_encrypted": "synthetic envelope"},
            {**metadata, "request": {**request, "files": ["attachment.txt"]}},
            {**metadata, "request": {**request, "data": {"nodes": []}}},
            {**metadata, "request": {**request, "flow_id": "other-flow"}},
        ):
            with self.subTest(candidate=candidate):
                self.connection.execute(
                    "UPDATE job SET job_metadata = ?", (json.dumps(candidate),)
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).refusal,
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                )

    def test_requires_exact_owner_bound_native_text_job_events(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        history = insert_native_history(self.connection, "owner")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        event = json.loads(history["job_events"][2]["payload"])
        event["data"]["build_data"]["params"] += "unknown: fixture\n"
        modified_output = json.loads(history["job_events"][4]["payload"])
        modified_output["data"]["content"] = "Different text"
        for sql, values in (
            ("DELETE FROM job_events WHERE seq = 2", ()),
            ("UPDATE job_events SET seq = 7 WHERE seq = 6", ()),
            ("UPDATE job_events SET job_id = 'other' WHERE seq = 2", ()),
            ("UPDATE job_events SET event_type = 'warning' WHERE seq = 2", ()),
            ("UPDATE job_events SET payload = ? WHERE seq = 3", (json.dumps(event),)),
            (
                "UPDATE job_events SET payload = ? WHERE seq = 5",
                (json.dumps(modified_output),),
            ),
        ):
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(sql, values)
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_requires_consistent_native_chat_messages_builds_and_events(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        history = insert_native_history(self.connection, "owner", variant="chat")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        event = json.loads(history["job_events"][2]["payload"])
        event["data"]["id"] = "different-message"
        build = json.loads(history["vertex_build"][0]["data"])
        build["results"]["message"]["data"]["session_metadata"][
            "provider_token"
        ] = "fixture"
        for sql, values in (
            ("UPDATE job_events SET payload = ? WHERE seq = 3", (json.dumps(event),)),
            (
                "UPDATE vertex_build SET data = ? WHERE id = 'ChatInput-native-proof'",
                (json.dumps(build),),
            ),
            ("UPDATE message SET text = 'Different history' WHERE sender = 'User'", ()),
            ("UPDATE message SET user_id = 'another-owner' WHERE sender = 'User'", ()),
            (
                "UPDATE message SET files = '[\"attachment.txt\"]' WHERE sender = 'User'",
                (),
            ),
            ("UPDATE span SET inputs = '{}' WHERE name = 'Chat Output'", ()),
        ):
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(sql, values)
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_native_stream_spans_require_the_exact_two_messages_of_the_completed_run(
        self,
    ):
        history = insert_native_history(
            self.connection, "owner", variant="streamed-chat"
        )
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        span = next(row for row in history["span"] if row["name"] == "Chat Output")
        inputs = json.loads(span["inputs"])
        inputs["input_value"]["data"]["id"] = "different-message"
        outputs = json.loads(span["outputs"])
        outputs["message"]["data"]["files"] = ["attachment.txt"]
        for sql, args in (
            (
                "UPDATE span SET inputs = ? WHERE id = ?",
                (json.dumps(inputs), span["id"]),
            ),
            (
                "UPDATE span SET outputs = ? WHERE id = ?",
                (json.dumps(outputs), span["id"]),
            ),
            ("UPDATE message SET text = 'Different history' WHERE sender = 'User'", ()),
            ("UPDATE message SET user_id = 'another-owner' WHERE sender = 'User'", ()),
            ("DELETE FROM message WHERE sender = 'User'", ()),
            ("UPDATE job SET status = 'suspended'", ()),
        ):
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(sql, args)
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_admits_pruned_chat_builds_using_exact_retained_agui_output(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        rows = insert_native_history(
            self.connection, "owner", variant="agui-chat-pruned"
        )
        job_id = rows["job"][0]["job_id"]
        self.assertNotIn(job_id, {build["job_id"] for build in rows["vertex_build"]})
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")

        for field in (
            "output",
            "output.unclassified",
            "output.results.message.data.id",
        ):
            with self.subTest(field=field):
                self.connection.execute("SAVEPOINT retained_event")
                try:
                    self.connection.execute(
                        "UPDATE job_events SET payload = json_set(payload, ?, 'unlinked') "
                        "WHERE job_id = ? AND seq = 6",
                        (f"$.delta[0].value.{field}", job_id),
                    )
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO retained_event")
                    self.connection.execute("RELEASE retained_event")

    def test_pruned_langflow_chat_requires_exact_retained_display_payload(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        rows = insert_native_history(self.connection, "owner", variant="chat-pruned")
        job_id = rows["job"][0]["job_id"]
        self.assertNotIn(job_id, {build["job_id"] for build in rows["vertex_build"]})
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        self.connection.execute(
            "UPDATE job_events SET payload = json_set(payload, '$.data.build_data.params', 'other') "
            "WHERE job_id = ? AND seq = 4",
            (job_id,),
        )
        self.assertEqual(
            self.inspector.inspect(self.connection).refusal,
            InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
        )

    def test_admits_pruned_text_builds_only_when_they_match_the_terminal_result(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        for variant in ("agui-text-pruned", "text-pruned"):
            with self.subTest(variant=variant):
                rows = insert_native_history(self.connection, "owner", variant=variant)
                job_id = rows["job"][0]["job_id"]
                self.assertNotIn(
                    job_id, {build["job_id"] for build in rows["vertex_build"]}
                )
                self.assertEqual(
                    self.inspector.inspect(self.connection).status, "admitted"
                )
                self.connection.execute("SAVEPOINT terminal_result")
                try:
                    self.connection.execute(
                        "UPDATE job SET result = json_set(result, '$.outputs[0].content', 'another run') "
                        "WHERE job_id = ?",
                        (job_id,),
                    )
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO terminal_result")
                    self.connection.execute("RELEASE terminal_result")

    def test_requires_consistent_explicit_background_chat_session(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        insert_native_history(self.connection, "owner", variant="agui-chat-session")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")

        other_session = "c132334c-b658-4266-aa77-c919f9b00361"
        mutations = (
            "UPDATE job SET job_metadata = json_set(job_metadata, '$.request.session_id', ?)",
            "UPDATE trace SET session_id = ?",
            "UPDATE message SET session_id = ? WHERE sender = 'Machine'",
            "UPDATE job_events SET payload = json_set(payload, '$.threadId', ?) WHERE seq = 1",
            """UPDATE "transaction" SET inputs = json_set(inputs, '$.session_id', ?)""",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.connection.execute("SAVEPOINT session_check")
                try:
                    self.connection.execute(mutation, (other_session,))
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO session_check")
                    self.connection.execute("RELEASE session_check")

    def test_requires_consistent_explicit_streamed_chat_session(self):
        insert_native_history(self.connection, "owner", variant="streamed-chat-session")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")

        other_session = "c132334c-b658-4266-aa77-c919f9b00361"
        for mutation in (
            "UPDATE trace SET session_id = ?",
            "UPDATE message SET session_id = ? WHERE sender = 'Machine'",
            """UPDATE "transaction" SET inputs = json_set(inputs, '$.session_id', ?)""",
        ):
            with self.subTest(mutation=mutation):
                self.connection.execute("SAVEPOINT session_check")
                try:
                    self.connection.execute(mutation, (other_session,))
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO session_check")
                    self.connection.execute("RELEASE session_check")

    def test_native_agui_background_events_match_the_flow_job_messages_and_builds(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        records = insert_native_history(self.connection, "owner", variant="agui-chat")
        self.assertEqual(self.inspector.inspect(self.connection).status, "admitted")
        payloads = {
            row["seq"]: json.loads(row["payload"]) for row in records["job_events"]
        }
        start = {**payloads[1], "runId": "another-run"}
        snapshot = deepcopy(payloads[3])
        snapshot["snapshot"]["nodes"]["another-vertex"] = {
            "status": "pending",
            "output": None,
        }
        delta = deepcopy(payloads[6])
        delta["delta"][0]["value"]["output"]["results"]["unknown"] = "fixture"
        message = {**payloads[8], "messageId": "different-message"}
        for sql, args in (
            ("UPDATE job_events SET payload = ? WHERE seq = 1", (json.dumps(start),)),
            (
                "UPDATE job_events SET payload = ? WHERE seq = 3",
                (json.dumps(snapshot),),
            ),
            ("UPDATE job_events SET payload = ? WHERE seq = 6", (json.dumps(delta),)),
            ("UPDATE job_events SET payload = ? WHERE seq = 8", (json.dumps(message),)),
            ("DELETE FROM job_events WHERE seq = 13", ()),
        ):
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(sql, args)
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_refuses_ambiguous_or_unclassified_terminal_history(self):
        self._insert_terminal_history()
        for table, field, value in (
            ("job", "status", "suspended"),
            ("job", "user_id", None),
            ("job", "user_id", "foreign-owner"),
            ("job", "job_metadata", '{"request":{"globals":{"fixture":"secret"}}}'),
            ("job", "job_metadata", '{"otel_traceparent":"unrecognized"}'),
            ("job", "result", '{"outputs":[42]}'),
            (
                "job",
                "result",
                '{"outputs":[{"component_id":"n","type":"text","status":"completed","content":"a","metadata":"bad"}]}',
            ),
            (
                "job",
                "result",
                '{"outputs":[{"component_id":"n","type":"text","status":"completed","content":"a","content":"b"}]}',
            ),
            (
                "job",
                "result",
                '{"outputs":[{"component_id":"n","type":"text","status":"completed","content":"a","metadata":{"token":"fixture"}}]}',
            ),
            (
                "job",
                "result",
                '{"outputs":[{"component_id":"n","type":"text","status":"completed","content":"a","content\u0000extra":"b"}]}',
            ),
            ("span", "inputs", '{"provider_config":{"token":"fixture"}}'),
            ("span", "outputs", '{"text":{"secret":"fixture"}}'),
            ("span", "attributes", '{"gen_ai.usage.output_tokens":-1}'),
            ("vertex_build", "params", "{'credential': 'fixture'}"),
            ("vertex_build", "flow_id", "different-flow"),
            ("vertex_build", "job_id", "missing-job"),
        ):
            with self.subTest(table=table, field=field):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(f"UPDATE {table} SET {field} = ?", (value,))
                    self.assertEqual(
                        self.inspector.inspect(self.connection).refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")
