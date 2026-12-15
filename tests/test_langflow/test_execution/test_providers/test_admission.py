"""Pure-data plan admission; synthetic source is deliberately never executable."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from laomedo.agents.connections.models import ConnectionRecord
from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.connections.service import ProviderConnections
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.authority import GitHubRunAuthority
from test_github.test_node_runs.fixtures import NodeConnectionFixture
from laomedo.integrations.langflow.graph_admission.catalog import GitHubGraphCatalog
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderGraphAdmission,
)


class ProviderAdmissionTests(unittest.TestCase):
    """Only effective pinned graph selections become native run authority."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = ProviderConnections(Path(directory.name))
        self.addCleanup(self.service.close)
        self.owner, self.flow, self.job = uuid4(), uuid4(), uuid4()
        self.records = tuple(
            ConnectionRecord(
                provider=provider,
                connection_id=uuid4(),
                credential_id=uuid4(),
                client_id="fixture",
                subject_hash=provider,
                generation=1,
                label="Fixture",
            )
            for provider in ("codex", "claude")
        )
        self.service._save(self.owner, list(self.records))
        self.source = (
            "raise AssertionError('admission must not execute component source')"
        )
        kinds = (
            "LaomedoCodexAgent",
            "LaomedoClaudeAgent",
            "LaomedoGitHubIssue",
            "LaomedoGitHubPR",
            "TextInput",
        )
        catalog = GitHubGraphCatalog.capture(
            {
                "fixture": {
                    kind: {"template": {"code": {"value": self.source}}}
                    for kind in kinds
                }
            }
        )
        self.admission = ProviderGraphAdmission(self.service, catalog)
        self.graph = {
            "nodes": [
                self.node("codex", kinds[0], self.records[0]),
                self.node("claude", kinds[1], self.records[1]),
            ],
            "edges": [self.edge("codex", "claude", "run", "verified_changes")],
        }

    def node(self, identifier, kind, record):
        values = {
            "code": self.source,
            "model": "model",
            "effort": "low",
            "task": "Approved task",
            "operation": "fresh",
            "provider_connection": str(record.connection_id),
        }
        return {
            "id": identifier,
            "data": {
                "id": identifier,
                "type": kind,
                "node": {
                    "template": {
                        name: {"value": value} for name, value in values.items()
                    }
                },
                "laomedo_authoring_bindings": {
                    "connection_id": str(record.connection_id),
                    "generation": 1,
                },
            },
        }

    def edge(self, source, target, output, field):
        return {
            "source": source,
            "target": target,
            "data": {
                "sourceHandle": {"name": output},
                "targetHandle": {"fieldName": field},
            },
        }

    def prepare(self, graph=None, owner=None):
        return self.admission.prepare(
            owner or self.owner, "lease", self.flow, self.job, graph or self.graph
        )

    def test_host_plan_derives_review_edge_and_strips_worker_account_metadata(self):
        prepared = self.prepare()
        self.assertEqual(prepared.plan.nodes[1].review_source, "codex")
        self.assertEqual(
            prepared.plan.nodes[0].connection_id, self.records[0].connection_id
        )
        serialized = prepared.job.model_dump_json()
        for record in self.records:
            self.assertNotIn(str(record.connection_id), serialized)
        self.assertNotIn("laomedo_authoring_bindings", serialized)
        self.assertEqual(
            prepared.plan.graph_digest, "sha256:" + prepared.job.graph_digest
        )
        self.assertEqual(
            self.graph["nodes"][0]["data"]["node"]["template"]["provider_connection"][
                "value"
            ],
            str(self.records[0].connection_id),
        )

    def test_private_nodes_use_canonical_selection_and_strip_worker_accounts(self):
        connections = NodeConnectionFixture()
        connections.owner = self.owner
        self.admission.github_authority = GitHubRunAuthority(connections)
        for kind, choice in (
            ("LaomedoGitHubPR", "pr_choice"),
            ("LaomedoGitHubIssue", "issue_choice"),
        ):
            graph = deepcopy(self.graph)
            node = self.node("private", kind, self.records[0])
            node["data"]["node"]["template"] = {
                name: {"value": value}
                for name, value in {
                    "code": self.source,
                    "github_connection": str(connections.connection),
                    "repository_url": "https://github.com/synthetic/private",
                    choice: "#12",
                }.items()
            }
            graph["nodes"].append(node)
            graph["edges"].append(
                self.edge(
                    "private", "codex", "pr" if kind.endswith("PR") else "task", "task"
                )
            )
            prepared = self.prepare(graph)
            self.assertEqual(
                prepared.github_nodes[0].connection_id, connections.connection
            )
            self.assertEqual(prepared.github_nodes[0].number, 12)
            self.assertEqual(prepared.job.private_github, ("private",))
            self.assertNotIn(
                str(connections.connection), prepared.job.model_dump_json()
            )
            self.assertNotIn(
                "laomedo_authoring_bindings", prepared.job.model_dump_json()
            )
            self.assertEqual(connections.reads, 0)
            with self.assertRaises(GitHubNodeAuthorizationError):
                self.prepare(graph, owner=uuid4())

    def test_text_only_graph_has_no_saved_account_or_native_start_authority(self):
        graph = {
            "nodes": [self.node("text", "TextInput", self.records[0])],
            "edges": [],
        }
        graph["nodes"][0]["data"]["node"]["template"] = {
            "code": {"value": self.source},
            "input_value": {"value": "Text only"},
        }
        prepared = self.prepare(graph)
        self.assertEqual(prepared.plan.nodes, ())
        self.assertEqual(prepared.job.providers, ())

    def test_private_pr_intents_reach_approval_without_host_grants(self):
        connections = NodeConnectionFixture()
        connections.owner = self.owner
        self.admission.github_authority = GitHubRunAuthority(connections)
        graph = deepcopy(self.graph)
        node = {
            "id": "private",
            "data": {
                "type": "LaomedoGitHubPR",
                "node": {
                    "template": {
                        name: {"value": value}
                        for name, value in {
                            "code": self.source,
                            "github_connection": str(connections.connection),
                            "repository_url": "https://github.com/synthetic/private",
                            "pr_choice": "#12",
                            "pr_context": {"action": "close", "request_id": "intent"},
                        }.items()
                    }
                },
            },
        }
        graph["nodes"].append(node)
        prepared = self.prepare(graph)
        self.assertEqual(prepared.github_nodes[0].operations, ("close",))
        self.assertEqual(prepared.job.private_github, ("private",))
        self.assertNotIn(str(connections.connection), prepared.job.model_dump_json())
        self.assertNotIn("grant_ref", prepared.job.model_dump_json())

        text = self.node("text", "TextInput", self.records[0])
        literal = {
            "code": {"value": self.source},
            "input_value": {
                "value": '{"action":"modify","request_id":"intent","changes":{"title":"Fixed title"}}'
            },
        }
        text["data"]["node"]["template"] = literal
        graph["nodes"].append(text)
        graph["edges"].append(self.edge("text", "private", "text", "pr_context"))
        selected = self.prepare(graph).github_nodes[0]
        self.assertEqual(selected.operations, ("modify",))
        self.assertEqual(selected.modify_fields, ("title",))
        self.assertEqual(selected.fixed_operation.changes, {"title": "Fixed title"})
        self.assertNotIn("Fixed title", selected.model_dump_json())
        literal["input_value"]["value"] = "Runtime-dependent input"
        selected = self.prepare(graph).github_nodes[0]
        self.assertEqual(selected.operations, ("modify", "close"))
        self.assertIsNone(selected.fixed_operation)

    def private_feedback_graph(self):
        connections = NodeConnectionFixture()
        connections.owner = self.owner
        self.admission.github_authority = GitHubRunAuthority(connections)
        pr = {
            "id": "private",
            "data": {
                "type": "LaomedoGitHubPR",
                "node": {
                    "template": {
                        name: {"value": value}
                        for name, value in {
                            "code": self.source,
                            "github_connection": str(connections.connection),
                            "repository_url": "https://github.com/synthetic/private",
                            "pr_choice": "#12",
                        }.items()
                    }
                },
            },
        }
        return {
            "nodes": [deepcopy(self.graph["nodes"][0]), pr],
            "edges": [
                self.edge("private", "codex", "pr", "task"),
                self.edge("codex", "private", "answer", "pr_context"),
            ],
        }

    def test_private_feedback_keeps_original_agent_account_and_host_only_binding(self):
        prepared = self.prepare(self.private_feedback_graph())
        self.assertEqual(len(prepared.feedbacks), 1)
        self.assertEqual(prepared.feedbacks[0].pr_vertex, "private")
        self.assertEqual(prepared.feedbacks[0].agent_vertex, "codex")
        self.assertEqual(prepared.feedbacks[0].agent_output, "answer")
        self.assertEqual(prepared.plan.nodes[0].vertex_id, "codex")
        self.assertEqual(
            prepared.plan.nodes[0].connection_id, self.records[0].connection_id
        )
        self.assertTrue(prepared.plan.nodes[0].policy.task_from_input)
        self.assertEqual(prepared.github_nodes[0].operations, ("modify", "close"))
        self.assertNotIn("feedbacks", prepared.model_dump())
        self.assertEqual(len(prepared.job.graph["edges"]), 2)

    def test_private_feedback_refuses_extra_consumer_static_context_and_nonanswer_return(
        self,
    ):
        graph = self.private_feedback_graph()
        graph["nodes"].append(deepcopy(self.graph["nodes"][1]))
        graph["edges"].append(self.edge("codex", "claude", "run", "verified_changes"))
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)

        graph = self.private_feedback_graph()
        graph["nodes"][1]["data"]["node"]["template"]["pr_context"] = {
            "value": {"action": "close", "request_id": "literal"}
        }
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)
        graph = self.private_feedback_graph()
        graph["edges"][1]["data"]["sourceHandle"]["name"] = "run"
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)

    def test_private_feedback_does_not_approve_multiple_native_controllers(self):
        graph = self.private_feedback_graph()
        pr = deepcopy(graph["nodes"][1])
        pr["id"] = "private2"
        graph["nodes"].extend(
            [self.node("codex2", "LaomedoCodexAgent", self.records[0]), pr]
        )
        graph["edges"].extend(
            [
                self.edge("private2", "codex2", "pr", "task"),
                self.edge("codex2", "private2", "answer", "pr_context"),
            ]
        )
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)

    def test_foreign_owner_stale_epoch_and_unsupported_authority_refuse(self):
        with self.assertRaises(ProviderConnectionError):
            self.prepare(owner=uuid4())
        graph = deepcopy(self.graph)
        graph["nodes"][0]["data"]["laomedo_authoring_bindings"]["generation"] = 2
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)
        for field, value in (
            ("operation", "resume"),
            ("skill_reference", [{}]),
            ("mcp_tools", [{}]),
            ("verified_changes", {"run_id": str(uuid4())}),
        ):
            with self.subTest(field=field):
                graph = deepcopy(self.graph)
                graph["nodes"][0]["data"]["node"]["template"][field] = {"value": value}
                with self.assertRaises(ProviderConnectionError):
                    self.prepare(graph)

    def test_wrong_review_output_dynamic_selection_or_edited_source_refuse(self):
        for output, field in (
            ("answer", "verified_changes"),
            ("run", "provider_connection"),
            ("run", "model"),
        ):
            graph = deepcopy(self.graph)
            graph["edges"] = [self.edge("codex", "claude", output, field)]
            with self.subTest(field=field), self.assertRaises(ProviderConnectionError):
                self.prepare(graph)
        graph = deepcopy(self.graph)
        graph["nodes"][0]["data"]["node"]["template"]["code"]["value"] += "\n# edited"
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.prepare(graph)

    def test_public_issue_is_exact_anonymous_read_not_a_dynamic_operation(self):
        graph = deepcopy(self.graph)
        issue = self.node("issue", "LaomedoGitHubIssue", self.records[0])
        issue["data"]["node"]["template"] = {
            name: {"value": value}
            for name, value in {
                "code": self.source,
                "repository_url": "https://github.com/owner/repo",
                "issue_choice": "#12 Selected issue",
                "public_service_only": True,
            }.items()
        }
        graph["nodes"].append(issue)
        graph["edges"].append(self.edge("issue", "codex", "task", "task"))
        prepared = self.prepare(graph)
        self.assertEqual(prepared.issues[0].number, 12)
        self.assertTrue(prepared.plan.nodes[0].policy.task_from_input)
        issue["data"]["node"]["template"]["public_service_only"]["value"] = False
        prepared = self.prepare(graph)
        self.assertEqual(prepared.issues, ())
        self.assertEqual(prepared.job.host_github, ("issue",))
        self.assertEqual(prepared.host_nodes[0].number, 12)

    def test_account_edges_refuse_instead_of_falling_back_to_host_or_public(self):
        for kind, choice, public in (
            ("LaomedoGitHubIssue", "issue_choice", True),
            ("LaomedoGitHubIssue", "issue_choice", False),
            ("LaomedoGitHubPR", "pr_choice", False),
        ):
            with self.subTest(kind=kind, public=public):
                graph = deepcopy(self.graph)
                target = self.node("target", kind, self.records[0])
                target["data"]["node"]["template"] = {
                    name: {"value": value}
                    for name, value in {
                        "code": self.source,
                        "repository_url": "https://github.com/owner/repo",
                        "github_connection": "",
                        choice: "#12 Selected target",
                        **({"public_service_only": public} if "Issue" in kind else {}),
                    }.items()
                }
                graph["nodes"].append(target)
                prepared = self.prepare(graph)
                if public:
                    self.assertEqual(prepared.issues[0].number, 12)
                else:
                    self.assertEqual(prepared.job.host_github, ("target",))
                graph["edges"].append(
                    self.edge("codex", "target", "answer", "github_connection")
                )
                with self.assertRaises(ProviderConnectionError):
                    self.prepare(graph)

    def test_saved_read_may_feed_configured_host_target_without_backend_substitution(
        self,
    ):
        connections = NodeConnectionFixture()
        connections.owner = self.owner
        self.admission.github_authority = GitHubRunAuthority(connections)
        graph = deepcopy(self.graph)
        for identifier, kind, choice, account, repository in (
            (
                "private-issue",
                "LaomedoGitHubIssue",
                "issue_choice",
                str(connections.connection),
                "synthetic/private",
            ),
            ("host-pr", "LaomedoGitHubPR", "pr_choice", "", "owner/repo"),
        ):
            node = self.node(identifier, kind, self.records[0])
            node["data"]["node"]["template"] = {
                name: {"value": value}
                for name, value in {
                    "code": self.source,
                    "repository_url": "https://github.com/" + repository,
                    "github_connection": account,
                    choice: "#12 Selected target",
                }.items()
            }
            graph["nodes"].append(node)
        graph["edges"].extend(
            (
                self.edge("private-issue", "codex", "task", "task"),
                self.edge("codex", "host-pr", "answer", "pr_context"),
            )
        )
        prepared = self.prepare(graph)
        self.assertEqual(prepared.job.private_github, ("private-issue",))
        self.assertEqual(prepared.job.host_github, ("host-pr",))
        self.assertEqual(prepared.github_nodes[0].connection_id, connections.connection)
        self.assertEqual(
            prepared.host_nodes[0].repository_url, "https://github.com/owner/repo"
        )
        self.assertEqual(prepared.issues, ())

    def test_duplicate_input_and_cycles_refuse_before_native_construction(self):
        graph = deepcopy(self.graph)
        graph["edges"].append(self.edge("codex", "claude", "run", "verified_changes"))
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)
        graph = deepcopy(self.graph)
        graph["edges"].append(self.edge("claude", "codex", "answer", "task"))
        with self.assertRaises(ProviderConnectionError):
            self.prepare(graph)
