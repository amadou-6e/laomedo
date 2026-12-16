"""Host dispatcher tests with real admission/controllers and inert native runs."""

from pathlib import Path
import hashlib
import json
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from laomedo.agents.connections.controllers import ProviderControllers
from laomedo.agents.connections.models import (
    ConnectionRecord,
    GraphNodePolicy,
    GraphRunNode,
    GraphRunPlan,
)
from laomedo.agents.connections.service import ProviderConnections
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerCall
from laomedo.github.node_runs.models import GitHubNodeOperationReceipt
from laomedo.github.node_runs.operations import GitHubWriteAttempt
from test_agents.test_connections.test_controllers import FakeNativeAgent
from laomedo.agents.errors import RunnerError
from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.mcp.models import McpManifest, McpRegistration, McpTool


class ProviderDispatcherTests(unittest.TestCase):
    """Worker input cannot select other native identities or add runner authority."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.service = ProviderConnections(root / "accounts")
        self.addCleanup(self.service.close)
        self.profile = uuid4()
        self.record = ConnectionRecord(
            provider="codex",
            connection_id=uuid4(),
            credential_id=uuid4(),
            client_id="fixture",
            subject_hash="fixture",
            generation=1,
            label="Fixture",
        )
        self.service._save(self.profile, [self.record])
        self.controllers = ProviderControllers(
            self.service,
            root / "runs",
            root / "skills",
            root / "source",
            factory=FakeNativeAgent,
        )
        self.addCleanup(self.controllers.close)
        self.plan = GraphRunPlan(
            profile_id=self.profile,
            lease_hash="lease",
            flow_id=uuid4(),
            graph_digest="sha256:" + "a" * 64,
            deadline=time.monotonic() + 60,
            nodes=(
                GraphRunNode(
                    vertex_id="codex",
                    provider="codex",
                    connection_id=self.record.connection_id,
                    generation=1,
                    policy=GraphNodePolicy(
                        model="m", effort="low", task="make fixture edit"
                    ),
                ),
            ),
        )
        self.capability = self.controllers.graph_runs.admit(self.plan)
        self.dispatcher = ProviderGraphDispatcher(
            self.controllers, self.capability, self.plan.graph_digest, admission=Mock()
        )
        self.body = {
            "request_id": str(uuid4()),
            "task": "make fixture edit",
            "model": "m",
            "effort": "low",
            "skill_refs": [],
        }

    def test_final_outer_fence_masks_and_retains_possible_effect_in_job_metadata(self):
        attempt = GitHubWriteAttempt()
        attempt.observe_outcome("succeeded")
        receipt = GitHubNodeOperationReceipt(
            kind="issue",
            mask_unknown=attempt.mask_unknown,
            release_private=lambda: True,
        ).with_result(
            {
                "schema_version": "laomedo.github-issue.v1",
                "issue": {"body": "synthetic private body"},
                "operation": {"status": "succeeded"},
            }
        )
        self.dispatcher.private_github = SimpleNamespace(
            operate_dispatch=Mock(return_value=receipt)
        )
        self.dispatcher.github_history = Mock()
        self.dispatcher.admission.check_dispatch.side_effect = [
            None,
            ProviderConnectionError("provider_session_required"),
        ]
        call = ProviderWorkerCall(
            request_id=1, action="private_github_operation", vertex_id="private"
        )
        result = self.dispatcher.request(call)
        self.dispatcher.github_history.record.assert_not_called()
        self.assertEqual(result.status, 200)
        self.assertIsNone(result.payload["issue"])
        self.assertEqual(result.payload["operation"]["status"], "unknown")
        key = ("private", "private_github_operation")
        self.assertEqual(self.dispatcher.failures[key]["code"], "issue_write_unknown")
        self.assertNotIn("synthetic private body", result.model_dump_json())
        refused = GitHubWriteAttempt()
        refused.observe_outcome("failed")
        self.dispatcher.private_github.operate_dispatch.return_value = (
            GitHubNodeOperationReceipt(kind="issue", mask_unknown=refused.mask_unknown)
        )
        self.dispatcher.admission.check_dispatch.side_effect = None
        self.assertEqual(
            self.dispatcher.request(call).payload["operation"]["status"], "failed"
        )
        self.assertEqual(self.dispatcher.failures[key]["code"], "issue_write_unknown")

    def call(self, path, *, body=None, method="POST", vertex="codex"):
        return self.dispatcher.request(
            ProviderWorkerCall(
                request_id=1,
                action="http",
                vertex_id=vertex,
                method=method,
                path=path,
                body=body,
            )
        )

    def test_native_identity_is_host_issued_and_status_releases_only_safe_fields(self):
        reply = self.call("/v1/runs/async", body=self.body)
        self.assertEqual(reply.status, 202)
        native_id = self.controllers.graph_runs.run_for_vertex(
            self.capability, self.plan.graph_digest, "codex"
        )
        slot = self.controllers.graph_native(self.profile, self.plan.nodes[0])
        native = slot.runner.status(native_id)
        self.assertNotEqual(native["client_request_id"], self.body["request_id"])
        self.assertEqual(reply.payload["client_request_id"], self.body["request_id"])
        native.update(
            task="private task",
            api_token="secret",
            state_path="private",
            grant="secret",
        )
        self.assertEqual(
            set(self.dispatcher._status("codex", native)),
            {"run_id", "status", "client_request_id", "precheck"},
        )
        self.assertEqual(
            self.call("/v1/requests/" + self.body["request_id"], method="GET").status,
            200,
        )
        self.assertEqual(
            self.call(
                "/v1/requests/" + native["client_request_id"], method="GET"
            ).status,
            409,
        )
        self.assertEqual(
            self.call("/v1/runs/" + str(uuid4()), method="GET").status, 409
        )
        self.assertEqual(
            self.call("/v1/runs/" + native_id + "/cancel", body={}).payload["status"],
            "cancelled",
        )

    def test_authority_fields_and_other_vertices_refuse_before_a_start(self):
        for key, value in (
            ("model", "another-model"),
            ("workspace", "host"),
            ("mcp_servers", [{}]),
            ("task", "changed"),
        ):
            with self.subTest(field=key):
                self.assertEqual(
                    self.call("/v1/runs/async", body={**self.body, key: value}).status,
                    409,
                )
        self.assertEqual(
            self.call("/v1/runs/async", body=self.body, vertex="claude").status, 409
        )
        self.assertEqual(self.call("/v1/runs/async", body=self.body).status, 202)
        self.assertEqual(self.call("/v1/runs/async", body=self.body).status, 409)

    def test_mcp_host_grant_preserves_worker_intent_without_releasing_native_hash(self):
        registration = McpRegistration(
            registration_id=uuid4(),
            manifest=McpManifest(
                tools=(
                    McpTool(
                        server="fixture",
                        upstream_name="echo",
                        display_name="echo",
                        description="Echo",
                        input_schema={"type": "object"},
                    ),
                )
            ),
        )
        node = self.plan.nodes[0]
        node = node.model_copy(
            update={
                "policy": node.policy.model_copy(
                    update={"mcp_registration": registration}
                )
            }
        )
        plan = self.plan.model_copy(update={"nodes": (node,)})
        capability = self.controllers.graph_runs.admit(plan)
        fence = SimpleNamespace(check_dispatch=Mock())
        self.dispatcher = ProviderGraphDispatcher(
            self.controllers,
            capability,
            plan.graph_digest,
            mcp_resources=fence,
            admission=Mock(),
        )
        slot = self.controllers.graph_native(self.profile, node)
        slot.runner.start_async = Mock(wraps=slot.runner.start_async)
        reply = self.call("/v1/runs/async", body=self.body)
        self.assertEqual(reply.status, 202)
        fence.check_dispatch.assert_called_once()
        native = slot.runner.start_async.call_args.args[0]
        self.assertEqual(native["mcp_registration"], str(registration.registration_id))
        expected = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(
                    {
                        key: value
                        for key, value in self.body.items()
                        if key != "request_id"
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode()
            ).hexdigest()
        )
        self.assertEqual(reply.payload["request_hash"], expected)
        native_record = slot.runner.status(reply.payload["run_id"])
        native_record["request_hash"] = "host-native-manifest-hash"
        projected = self.dispatcher._status("codex", native_record)
        self.assertEqual(projected["request_hash"], expected)
        self.assertEqual(native_record["request_hash"], "host-native-manifest-hash")
        self.assertNotIn(str(registration.registration_id), json.dumps(reply.payload))
        fence.check_dispatch.side_effect = ProviderConnectionError(
            "provider_connection_unavailable"
        )
        self.assertEqual(self.call("/v1/runs/async", body=self.body).status, 409)
        slot.runner.start_async.assert_called_once()

    def test_lease_revocation_refuses_every_further_operation(self):
        self.assertEqual(self.call("/v1/runs/async", body=self.body).status, 202)
        self.service.cancel_lease("lease")
        self.assertEqual(
            self.call("/v1/requests/" + self.body["request_id"], method="GET").status,
            409,
        )
        self.assertEqual(
            self.controllers.finish_graph(self.capability)[0].status, "cancelled"
        )

    def test_catalog_preflight_checks_every_pinned_choice_without_starting(self):
        slot = self.controllers.graph_native(self.profile, self.plan.nodes[0])
        slot.runner.model_catalog = Mock(
            return_value={"models": [{"id": "m", "efforts": ["low"]}]}
        )
        second = self.plan.nodes[0].model_copy(
            update={
                "vertex_id": "later",
                "policy": GraphNodePolicy(model="missing", effort="low", task="review"),
            }
        )
        plan = self.plan.model_copy(update={"nodes": (*self.plan.nodes, second)})
        capability = self.controllers.graph_runs.admit(plan)
        with patch.object(slot.runner, "start_async") as start:
            with self.assertRaisesRegex(
                RunnerError, "runner_model_catalog_unavailable"
            ):
                self.controllers.prepare_graph(capability, plan.graph_digest)
            start.assert_not_called()
        slot.runner.model_catalog.assert_called_once()
        self.assertEqual((slot.operations, slot.catalog_operations), (0, 0))
        slot.runner.model_catalog.return_value = {
            "models": [
                {"id": "m", "efforts": ["low"]},
                {"id": "alias", "resolved_model": "missing", "efforts": ["low"]},
            ]
        }
        self.controllers.prepare_graph(capability, plan.graph_digest)
        self.assertEqual(slot.runner.model_catalog.call_count, 2)

    def test_discovery_rechecks_revocation_and_releases_reservations(self):
        slot = self.controllers.graph_native(self.profile, self.plan.nodes[0])

        def discover():
            self.assertEqual((slot.operations, slot.catalog_operations), (1, 1))
            self.service.cancel_lease("lease")
            return {"models": [{"id": "m", "efforts": ["low"]}]}

        slot.runner.model_catalog = discover
        with self.assertRaises(ProviderConnectionError):
            self.controllers.prepare_graph(self.capability, self.plan.graph_digest)
        self.assertEqual((slot.operations, slot.catalog_operations), (0, 0))

    def test_native_refusal_records_only_sanitized_host_code(self):
        with patch.object(
            self.controllers,
            "start_graph_node",
            side_effect=RunnerError("private_secret_value"),
        ):
            reply = self.call("/v1/runs/async", body=self.body)
        self.assertEqual(reply.payload["error_category"], "provider_runner_unavailable")
        self.assertEqual(
            list(self.dispatcher.failures.values()),
            [
                {
                    "node_id": "codex",
                    "operation": "http",
                    "code": "provider_runner_unavailable",
                }
            ],
        )
        self.assertNotIn("private_secret", repr(self.dispatcher.failures))
