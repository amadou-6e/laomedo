"""Broker dispatch/replay tests with synthetic worker replies, never model acceptance."""

from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
import unittest
import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
import time
from pydantic import SecretStr
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection
from test_github.test_node_runs.test_authority import NodeConnectionFixture
from test_github.test_node_runs.test_worker_access import WorkerReadFixture

from langflow.services.auth.context import (
    AuthCredentialContext,
    get_current_auth_context,
    set_current_auth_context,
)

from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.connections.models import BrowserProviderSession
from laomedo.integrations.langflow.execution.providers.executor import (
    ProviderGraphExecutor,
)
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderGraphAdmission,
)
from laomedo.integrations.langflow.execution.worker.models import GraphWorkerResult
from laomedo.integrations.langflow.provider_connections.bindings import (
    ProviderGraphBindings,
)


class ProviderExecutorTests(unittest.IsolatedAsyncioTestCase):
    """Only a verified owner can reach one durable job and its isolated worker."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.owner, self.flow, self.job_id = uuid4(), uuid4(), uuid4()
        self.scope = GitHubConnectionScope(
            owner_id=self.owner,
            lease_binding=SecretStr("independent-private-lease"),
            check=AsyncMock(),
        )
        self.controllers = SimpleNamespace(
            service=Mock(),
            graph_runs=Mock(),
            finish_graph=Mock(),
            prepare_graph=Mock(),
            skill_store=None,
        )
        self.executor = ProviderGraphExecutor(
            None, SimpleNamespace(admission=Mock()), self.controllers
        )
        browser = BrowserProviderSession(profile_id=self.owner, lease_hash="lease")
        marker = ProviderGraphBindings.session.set(browser)
        self.addCleanup(ProviderGraphBindings.session.reset, marker)
        previous = get_current_auth_context()
        set_current_auth_context(AuthCredentialContext(method="jwt"))
        self.addCleanup(set_current_auth_context, previous)
        self.stack.enter_context(
            patch.object(ProviderGraphBindings, "service", self.controllers.service)
        )
        self.jobs = SimpleNamespace(
            create_job=AsyncMock(),
            update_job_status=AsyncMock(),
            update_job_metadata=AsyncMock(),
        )
        self.stack.enter_context(
            patch("langflow.services.deps.get_job_service", return_value=self.jobs)
        )
        self.dispatcher = SimpleNamespace(
            node_outcomes={"codex": {"node_id": "codex", "state": "succeeded"}},
            failures={},
        )
        self.stack.enter_context(
            patch(
                "laomedo.integrations.langflow.execution.providers.executor.ProviderGraphDispatcher",
                return_value=self.dispatcher,
            )
        )
        self.worker = SimpleNamespace(
            stops=(SimpleNamespace(settled=True, cancel_confirmed=False),),
            run=AsyncMock(
                return_value=GraphWorkerResult(
                    event="completed",
                    job_id=self.job_id,
                    outputs=[{"inputs": {}, "outputs": []}],
                )
            ),
        )
        self.worker_factory = self.stack.enter_context(
            patch(
                "laomedo.integrations.langflow.execution.providers.executor.DockerProviderGraphWorker",
                return_value=self.worker,
            )
        )
        self.prepared = SimpleNamespace(
            plan=SimpleNamespace(
                graph_digest="sha256:" + "a" * 64,
                profile_id=self.owner,
                lease_hash="lease",
                deadline=time.monotonic() + 60,
            ),
            job=Mock(),
            issues=(),
            github_nodes=(),
            mcps=(),
        )
        self.executor.admission.prepare = Mock(return_value=self.prepared)
        self.executor.admission.check_resources = Mock()
        self.executor._public_gateway = Mock(return_value=object())
        self.snapshot = SimpleNamespace(id=self.flow, user_id=self.owner, data={})
        self.actor = SimpleNamespace(id=self.owner)
        self.request = SimpleNamespace(input_value="", output_component=None)

    async def test_native_job_barrier_precedes_worker_and_keeps_existing_response_shape(
        self,
    ):
        response = await self.executor.execute(
            self.snapshot, self.request, self.actor, str(self.job_id), scope=self.scope
        )
        self.assertEqual(response.session_id, str(self.job_id))
        self.jobs.create_job.assert_awaited_once()
        self.assertEqual(self.jobs.create_job.call_args.kwargs["user_id"], self.owner)
        self.assertEqual(self.jobs.create_job.call_args.args, (self.job_id, self.flow))
        self.worker.run.assert_awaited_once()
        metadata = self.jobs.update_job_metadata.call_args.args[1]
        self.assertEqual(
            metadata["isolated_provider_nodes"],
            [{"node_id": "codex", "state": "succeeded"}],
        )
        self.assertTrue(metadata["native_cleanup_confirmed"])
        self.assertEqual(self.executor.workers, {})

    async def test_readonly_preparation_creates_no_approval_or_native_job(self):
        self.executor.github_authority = SimpleNamespace(prepare=AsyncMock())
        result = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.assertEqual(
            result.model_dump(mode="json"), {"reference": None, "nodes": []}
        )
        self.executor.github_authority.prepare.assert_not_awaited()
        self.jobs.create_job.assert_not_awaited()
        self.controllers.prepare_graph.assert_not_called()
        self.worker.run.assert_not_awaited()

    def private_selection(self):
        connections = NodeConnectionFixture()
        connections.owner = self.owner
        authority = GitHubRunAuthority(connections)
        self.executor.github_authority = authority
        self.executor.github_nodes = WorkerReadFixture(authority)
        self.prepared.github_nodes = (
            GitHubNodeSelection(
                vertex_id="private",
                kind="pr",
                connection_id=connections.connection,
                repository=connections.repository,
                number=12,
                operations=("modify",),
            ),
        )
        self.prepared.job = Mock(
            job_id=self.job_id,
            flow_id=self.flow,
            private_github=("private",),
            graph={"nodes": [{"id": "private"}], "edges": []},
        )
        return connections, authority

    async def test_online_plan_timeout_creates_no_job_or_retained_authority(self):
        connections, authority = self.private_selection()
        cancelled = asyncio.Event()

        async def stalled(*args):
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        connections.authorize_read = AsyncMock(side_effect=stalled)
        with patch(
            "laomedo.integrations.langflow.execution.providers.executor.PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS",
            0.01,
        ):
            with self.assertRaises(GitHubNodeAuthorizationError):
                await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(authority.pending, {})
        self.assertEqual(authority.runs, {})
        self.jobs.create_job.assert_not_awaited()
        self.controllers.prepare_graph.assert_not_called()

    async def test_actual_job_consumes_exact_approval_and_releases_it_on_completion(
        self,
    ):
        _, authority = self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        await self.executor.execute(
            self.snapshot,
            self.request,
            self.actor,
            str(self.job_id),
            scope=self.scope,
            github_approval=approval.reference,
        )
        self.worker.run.assert_awaited_once()
        self.assertEqual(authority.pending, {})
        self.assertEqual(authority.runs, {})
        self.assertEqual(authority.workers, {})

    async def test_expired_scope_never_creates_job_or_dispatches_model(self):
        from laomedo.integrations.langflow.authentication.errors import (
            PrivateSessionRequired,
        )

        self.scope.check.side_effect = PrivateSessionRequired()
        with self.assertRaises(ProviderConnectionError):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.jobs.create_job.assert_not_awaited()
        self.controllers.graph_runs.admit.assert_not_called()
        self.worker_factory.assert_not_called()

    async def test_completed_native_output_is_withheld_when_lease_expires(self):
        from laomedo.integrations.langflow.authentication.errors import (
            PrivateSessionRequired,
        )

        self.scope.check.side_effect = [None, None, PrivateSessionRequired()]
        with self.assertRaises(ProviderConnectionError):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.worker.run.assert_awaited_once()
        self.assertEqual(self.executor.workers, {})

    async def test_host_refusal_survives_worker_generic_failure(self):
        from laomedo.agents.errors import RunnerError

        failure = {
            "node_id": "claude",
            "operation": "http",
            "code": "runner_model_catalog_unavailable_check_runner_connection",
        }
        self.dispatcher.failures = {("claude", "http"): failure}
        self.worker.run.return_value = GraphWorkerResult(
            event="failed", job_id=self.job_id, code="github_graph_runtime_unavailable"
        )
        with self.assertRaisesRegex(RunnerError, "runner_model_catalog_unavailable"):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1][
                "isolated_provider_failures"
            ],
            [failure],
        )
        self.assertEqual(self.executor.uncertain, {})

    async def test_late_resource_loss_blocks_output_without_rewriting_completion(self):
        from laomedo.agents.interface.models import RunnerDiagnostics

        self.assertEqual(
            RunnerDiagnostics.safe_code("skill_revision_unavailable"),
            "skill_revision_unavailable",
        )
        self.executor.admission.check_resources.side_effect = ProviderConnectionError(
            "skill_revision_unavailable"
        )
        with self.assertRaisesRegex(
            ProviderConnectionError, "skill_revision_unavailable"
        ):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.assertEqual(
            self.jobs.update_job_status.call_args.args[1].value, "completed"
        )
        self.assertTrue(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )

    def test_readiness_plans_without_issuing_authority_or_creating_a_job(self):
        self.executor.validate_graph(self.owner, self.flow, {})
        self.executor.admission.prepare.assert_called_once()
        self.controllers.graph_runs.admit.assert_not_called()
        self.jobs.create_job.assert_not_called()
        self.worker_factory.assert_not_called()
        self.controllers.prepare_graph.assert_not_called()

    async def test_catalog_failure_refuses_before_worker_or_model_dispatch(self):
        from laomedo.agents.errors import RunnerError

        self.controllers.prepare_graph.side_effect = RunnerError(
            "runner_model_catalog_unavailable_check_runner_connection"
        )
        with self.assertRaisesRegex(RunnerError, "runner_model_catalog_unavailable"):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.worker_factory.assert_not_called()
        self.controllers.finish_graph.assert_called_once()
        self.assertEqual(self.executor.workers, {})

    async def test_mcp_discovery_failure_never_starts_a_worker_or_model(self):
        from laomedo.agents.mcp.errors import McpError

        self.prepared.mcps = (SimpleNamespace(vertex_id="tools"),)
        resources = SimpleNamespace(
            prepare=AsyncMock(side_effect=McpError("mcp_registration_unavailable")),
            close=AsyncMock(),
        )
        with patch(
            "laomedo.integrations.langflow.execution.providers.executor.RegisteredMcpTools",
            return_value=resources,
        ):
            with self.assertRaises(McpError):
                await self.executor.execute(
                    self.snapshot,
                    self.request,
                    self.actor,
                    str(self.job_id),
                    scope=self.scope,
                )
        self.worker_factory.assert_not_called()
        self.controllers.graph_runs.admit.assert_not_called()
        self.controllers.prepare_graph.assert_not_called()
        resources.close.assert_awaited_once()
        self.assertEqual(self.executor.mcp_resources, {})

    async def test_mcp_cleanup_failure_is_retained_and_reconciled_without_reexecution(
        self,
    ):
        self.prepared.mcps = (SimpleNamespace(vertex_id="tools"),)
        self.prepared.model_copy = Mock(return_value=self.prepared)
        resources = SimpleNamespace(
            prepare=AsyncMock(return_value=self.prepared.plan),
            check=AsyncMock(),
            close=AsyncMock(side_effect=OSError("fixture cleanup failed")),
        )
        with patch(
            "laomedo.integrations.langflow.execution.providers.executor.RegisteredMcpTools",
            return_value=resources,
        ):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.assertIs(self.executor.mcp_resources[self.job_id], resources)
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
        resources.close.side_effect = None
        await self.executor.reconcile()
        self.assertEqual(self.executor.mcp_resources, {})
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {"native_cleanup_confirmed": True},
        )
        self.worker.run.assert_awaited_once()

    async def test_github_cleanup_failure_retains_receipt_until_reconciled(self):
        _, authority = self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        with patch(
            "laomedo.integrations.langflow.execution.providers.executor.ProviderGitHubRun.drain",
            new_callable=AsyncMock,
            side_effect=OSError("fixture gateway drain failed"),
        ):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
                github_approval=approval.reference,
            )
        receipt = self.executor.github_resources[self.job_id]
        self.assertTrue(receipt.closed)
        self.assertIsNone(authority.run_for_job(self.job_id))
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
        await self.executor.reconcile()
        self.assertEqual(self.executor.github_resources, {})
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {"native_cleanup_confirmed": True},
        )
        self.worker.run.assert_awaited_once()

    async def test_repeated_cleanup_cancellation_does_not_abandon_github_receipt(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def drain():
            entered.set()
            await release.wait()

        receipt = SimpleNamespace(close=Mock(), drain=drain)
        self.executor.github_resources[self.job_id] = receipt
        cleanup = asyncio.create_task(self.executor._close_github(self.job_id))
        await entered.wait()
        cleanup.cancel()
        await asyncio.sleep(0)
        cleanup.cancel()
        await asyncio.sleep(0)
        self.assertFalse(cleanup.done())
        self.assertIs(self.executor.github_resources[self.job_id], receipt)
        release.set()
        await cleanup
        self.assertEqual(self.executor.github_resources, {})
        receipt.close.assert_called_once()

    async def test_failed_cleanup_evidence_retains_closed_github_receipt(self):
        _, authority = self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.jobs.update_job_metadata.side_effect = OSError(
            "fixture metadata unavailable"
        )
        with self.assertRaises(OSError):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
                github_approval=approval.reference,
            )
        self.assertTrue(self.executor.github_resources[self.job_id].closed)
        self.assertIsNone(authority.run_for_job(self.job_id))
        self.assertNotIn(self.job_id, self.executor.workers)
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertEqual(self.executor.github_resources, {})
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {"native_cleanup_confirmed": True},
        )
        self.worker.run.assert_awaited_once()

    async def test_reconcile_waits_for_active_job_cleanup_evidence(self):
        self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        entered, release = asyncio.Event(), asyncio.Event()

        async def metadata(*args):
            entered.set()
            await release.wait()

        self.jobs.update_job_metadata.side_effect = metadata
        with patch(
            "laomedo.integrations.langflow.execution.providers.executor.ProviderGitHubRun.drain",
            new_callable=AsyncMock,
            side_effect=OSError("fixture drain unavailable"),
        ) as drain:
            execution = asyncio.create_task(
                self.executor.execute(
                    self.snapshot,
                    self.request,
                    self.actor,
                    str(self.job_id),
                    scope=self.scope,
                    github_approval=approval.reference,
                )
            )
            try:
                await entered.wait()
                await self.executor.reconcile()
                self.assertIn(self.job_id, self.executor.workers)
                drain.assert_awaited_once()
            finally:
                release.set()
            await execution
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertEqual(self.executor.github_resources, {})

    async def test_cancelled_discovery_is_drained_before_authority_cleanup(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def prepare(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("control timed out")

        self.controllers.prepare_graph.side_effect = prepare
        task = asyncio.create_task(
            self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        )
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        task.cancel()
        await asyncio.sleep(0.01)
        self.assertFalse(task.done())
        task.cancel()
        await asyncio.sleep(0.01)
        self.assertFalse(task.done())
        self.controllers.finish_graph.assert_not_called()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.controllers.finish_graph.assert_called_once()
        self.worker_factory.assert_not_called()

    async def test_approved_text_is_projected_before_admission_without_saved_graph_mutation(
        self,
    ):
        graph = {
            "nodes": [
                {
                    "id": "text",
                    "data": {
                        "type": "TextInput",
                        "node": {"template": {"input_value": {"value": "Saved"}}},
                    },
                }
            ],
            "edges": [],
        }
        original = deepcopy(graph)
        projection = ProviderGraphAdmission(
            self.controllers.service,
            SimpleNamespace(effective_graph=deepcopy, classification=lambda kind: kind),
        )
        self.executor.admission.input_graph = projection.input_graph
        self.snapshot.data = graph
        self.request.input_value = "Approved text"
        self.request.input_type = "text"
        await self.executor.execute(
            self.snapshot, self.request, self.actor, str(self.job_id), scope=self.scope
        )
        admitted = self.executor.admission.prepare.call_args.args[-1]
        self.assertEqual(
            admitted["nodes"][0]["data"]["node"]["template"]["input_value"]["value"],
            "Approved text",
        )
        self.assertEqual(self.snapshot.data, original)

    async def test_existing_job_is_not_replayed_or_admitted_to_provider_authority(self):
        self.jobs.create_job.side_effect = RuntimeError("duplicate job UUID")
        with self.assertRaises(RuntimeError):
            await self.executor.execute(
                self.snapshot,
                self.request,
                self.actor,
                str(self.job_id),
                scope=self.scope,
            )
        self.worker_factory.assert_not_called()
        self.controllers.graph_runs.admit.assert_not_called()
        self.assertEqual(self.executor.workers, {})

    async def test_foreign_owner_api_key_and_missing_session_cannot_reach_worker(self):
        with self.assertRaises(ProviderConnectionError):
            await self.executor.execute(
                self.snapshot,
                self.request,
                SimpleNamespace(id=uuid4()),
                str(self.job_id),
                scope=self.scope,
            )
        set_current_auth_context(AuthCredentialContext(method="api_key"))
        with self.assertRaises(ProviderConnectionError):
            self.executor.browser(self.owner)
        set_current_auth_context(AuthCredentialContext(method="jwt"))
        marker = ProviderGraphBindings.session.set(None)
        try:
            with self.assertRaises(ProviderConnectionError):
                self.executor.browser(self.owner)
        finally:
            ProviderGraphBindings.session.reset(marker)
        self.worker_factory.assert_not_called()
        self.jobs.create_job.assert_not_awaited()

    async def test_unconfirmed_cleanup_is_retained_and_never_reported_confirmed(self):
        self.worker.stops = None
        await self.executor.execute(
            self.snapshot, self.request, self.actor, str(self.job_id), scope=self.scope
        )
        self.assertIs(self.executor.uncertain[self.job_id], self.worker)
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
