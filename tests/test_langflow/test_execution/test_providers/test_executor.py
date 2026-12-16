"""Broker dispatch/replay tests with synthetic worker replies, never model acceptance."""

from contextlib import ExitStack, closing
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
import time
from pydantic import SecretStr, ValidationError
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection
from laomedo.github.node_runs.settings import GITHUB_NODE_LEASE_SCOPE
from laomedo.host.mediation.store import MediationStore
from test_github.test_node_runs.fixtures import NodeConnectionFixture
from test_github.test_node_runs.fixtures import WorkerReadFixture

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
from laomedo.integrations.langflow.execution.providers.container import (
    DockerProviderGraphWorker,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderJobResources,
    ProviderOperationFailure,
)
from laomedo.integrations.langflow.provider_connections.bindings import (
    ProviderGraphBindings,
)


class ProviderExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def register_late_host_resource(self, job):
        self.executor.jobs[self.job_id].host_github = self.host_resource
        return self.worker.run.return_value

    async def publish_late_host_outcome(self):
        self.dispatcher.failures["host-write"] = ProviderOperationFailure(
            node_id="host-pr",
            operation="host_operate",
            code="pr_write_unknown",
        ).to_metadata()

    async def test_host_outcome_settling_during_cleanup_reaches_final_history(self):
        self.host_resource = Mock(
            close=Mock(), drain=AsyncMock(side_effect=self.publish_late_host_outcome)
        )
        self.worker.run.side_effect = self.register_late_host_resource
        await self.execute()
        metadata = self.jobs.update_job_metadata.await_args.args[1]
        self.assertEqual(
            metadata["isolated_provider_failures"][0]["code"], "pr_write_unknown"
        )
        self.assertTrue(metadata["native_cleanup_confirmed"])
        self.worker.run.assert_awaited_once()

    async def test_cleanup_retry_refreshes_late_host_outcome_without_replaying_work(
        self,
    ):
        self.host_resource = Mock(
            close=Mock(),
            drain=AsyncMock(
                side_effect=[RuntimeError("synthetic pending host call"), None]
            ),
        )
        self.worker.run.side_effect = self.register_late_host_resource
        await self.execute()
        self.assertIn(self.job_id, self.executor.jobs)
        self.assertFalse(
            self.jobs.update_job_metadata.await_args.args[1]["native_cleanup_confirmed"]
        )
        await self.publish_late_host_outcome()
        await self.executor.reconcile()
        metadata = self.jobs.update_job_metadata.await_args.args[1]
        self.assertEqual(
            metadata["isolated_provider_failures"][0]["code"], "pr_write_unknown"
        )
        self.assertTrue(metadata["native_cleanup_confirmed"])
        self.assertNotIn(self.job_id, self.executor.jobs)
        self.assertEqual(self.host_resource.drain.await_count, 2)
        self.worker.run.assert_awaited_once()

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
            finish_graph=Mock(return_value=()),
            prepare_graph=Mock(),
            skill_store=None,
        )
        self.executor = ProviderGraphExecutor(
            None, SimpleNamespace(admission=Mock()), self.controllers
        )
        self.controllers.graph_runs.admit.return_value = "a" * 64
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
            github_history=None,
        )
        self.stack.enter_context(
            patch(
                "laomedo.integrations.langflow.execution.providers.executor.ProviderGraphDispatcher",
                return_value=self.dispatcher,
            )
        )
        self.worker = Mock(
            spec=DockerProviderGraphWorker,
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
            host_nodes=(),
            feedbacks=(),
            mcps=(),
        )
        self.executor.admission.prepare = Mock(return_value=self.prepared)
        self.executor.admission.check_resources = Mock()
        self.executor._public_gateway = Mock(return_value=object())
        self.snapshot = SimpleNamespace(id=self.flow, user_id=self.owner, data={})
        self.actor = SimpleNamespace(id=self.owner)
        self.request = SimpleNamespace(input_value="", output_component=None)

    def resource(self, name):
        """Read this job's actual retained handle; assertions stay in each scenario."""
        state = self.executor.jobs.get(self.job_id)
        return getattr(state, name) if state is not None else None

    async def execute(self, **options):
        """Invoke this test's exact owner, snapshot, job and scope; keep policy explicit."""
        return await self.executor.execute(
            self.snapshot,
            self.request,
            self.actor,
            str(self.job_id),
            scope=self.scope,
            **options,
        )

    async def test_startup_retires_only_its_scope_and_cannot_revoke_active_jobs_on_repeat(
        self,
    ):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = MediationStore(Path(directory.name) / "effects.sqlite")
        self.executor.github_nodes = SimpleNamespace(mediation=store)
        common = dict(
            invocation_id="private",
            repository="owner/repo",
            operations={"issue_update"},
            target_issues={1},
            ttl_seconds=60,
        )
        old, _ = store.issue(
            **common,
            run_id="previous-job",
            lease_token="previous-lease",
            lease_scope=GITHUB_NODE_LEASE_SCOPE,
            service_instance="previous-broker",
        )
        unrelated, _ = store.issue(
            **common,
            run_id="other-feature",
            lease_token="other-lease",
            lease_scope="another-feature",
            service_instance="another-owner",
        )
        await self.executor.start()
        identity = self.executor.github_instance
        self.assertIsNotNone(identity)
        active, _ = store.issue(
            **common,
            run_id="current-job",
            lease_token="current-lease",
            lease_scope=GITHUB_NODE_LEASE_SCOPE,
            service_instance=identity,
        )
        await self.executor.start()
        self.assertEqual(identity, self.executor.github_instance)
        with closing(store._connect()) as db:
            revoked = {
                row["grant_id"]: row["revoked_at"]
                for row in db.execute("SELECT grant_id,revoked_at FROM grants")
            }
        self.assertIsNotNone(revoked[old])
        self.assertIsNone(revoked[unrelated])
        self.assertIsNone(revoked[active])
        self.jobs.create_job.assert_not_awaited()

    async def test_failed_startup_cannot_create_a_broker_instance(self):
        store = SimpleNamespace(
            revoke_lease_scope=Mock(side_effect=OSError("synthetic journal failure"))
        )
        self.executor.github_nodes = SimpleNamespace(mediation=store)
        with self.assertRaises(OSError):
            await self.executor.start()
        self.assertIsNone(self.executor.github_instance)
        store.revoke_lease_scope.side_effect = None
        await self.executor.start()
        self.assertIsNotNone(self.executor.github_instance)
        self.jobs.create_job.assert_not_awaited()

    async def test_cancelled_scope_retirement_settles_before_retry_can_become_ready(
        self,
    ):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []

        def retire(scope):
            calls.append(scope)
            if len(calls) == 1:
                entered.set()
                if not release.wait(5):
                    raise AssertionError("fixture startup was not released")

        store = SimpleNamespace(revoke_lease_scope=Mock(side_effect=retire))
        self.executor.github_nodes = SimpleNamespace(mediation=store)
        startup = asyncio.create_task(self.executor.start())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            startup.cancel()
            retry = asyncio.create_task(self.executor.start())
            await asyncio.sleep(0)
            self.assertFalse(startup.done())
            self.assertFalse(retry.done())
            self.assertFalse(self.executor.startup_task.done())
            self.assertIsNone(self.executor.github_instance)
            self.assertEqual(len(calls), 1)
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await startup
        await retry
        self.assertIsNotNone(self.executor.github_instance)
        self.assertEqual(calls, [GITHUB_NODE_LEASE_SCOPE, GITHUB_NODE_LEASE_SCOPE])

    async def test_native_job_barrier_precedes_worker_and_keeps_existing_response_shape(
        self,
    ):
        response = await self.execute()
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
        self.assertFalse(any(state.active for state in self.executor.jobs.values()))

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
        await self.execute(github_approval=approval.reference)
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
            await self.execute()
        self.jobs.create_job.assert_not_awaited()
        self.controllers.graph_runs.admit.assert_not_called()
        self.worker_factory.assert_not_called()

    async def test_completed_native_output_is_withheld_when_lease_expires(self):
        from laomedo.integrations.langflow.authentication.errors import (
            PrivateSessionRequired,
        )

        self.scope.check.side_effect = [None, None, PrivateSessionRequired()]
        with self.assertRaises(ProviderConnectionError):
            await self.execute()
        self.worker.run.assert_awaited_once()
        self.assertFalse(any(state.active for state in self.executor.jobs.values()))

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
            await self.execute()
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1][
                "isolated_provider_failures"
            ],
            [failure],
        )
        self.assertFalse(
            any(state.worker_cleanup_pending for state in self.executor.jobs.values())
        )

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
            await self.execute()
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
            await self.execute()
        self.worker_factory.assert_not_called()
        self.controllers.finish_graph.assert_called_once()
        self.assertFalse(any(state.active for state in self.executor.jobs.values()))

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
                await self.execute()
        self.worker_factory.assert_not_called()
        self.controllers.graph_runs.admit.assert_not_called()
        self.controllers.prepare_graph.assert_not_called()
        resources.close.assert_awaited_once()
        self.assertIsNone(self.resource("mcp"))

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
            await self.execute()
        self.assertIs(self.resource("mcp"), resources)
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
        resources.close.side_effect = None
        await self.executor.reconcile()
        self.assertIsNone(self.resource("mcp"))
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {
                "native_cleanup_confirmed": True,
                "isolated_provider_nodes": [{"node_id": "codex", "state": "succeeded"}],
                "isolated_provider_failures": [],
            },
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
            await self.execute(github_approval=approval.reference)
        receipt = self.resource("github")
        self.assertTrue(receipt.closed)
        self.assertIsNone(authority.run_for_job(self.job_id))
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
        await self.executor.reconcile()
        self.assertIsNone(self.resource("github"))
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {
                "native_cleanup_confirmed": True,
                "isolated_provider_nodes": [{"node_id": "codex", "state": "succeeded"}],
                "isolated_provider_failures": [],
            },
        )
        self.worker.run.assert_awaited_once()

    async def test_repeated_cleanup_cancellation_does_not_abandon_github_receipt(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def drain():
            entered.set()
            await release.wait()

        receipt = SimpleNamespace(close=Mock(), drain=drain)
        self.executor.jobs[self.job_id] = ProviderJobResources(
            active=False, github=receipt
        )
        cleanup = asyncio.create_task(self.executor._close_github(self.job_id))
        await entered.wait()
        cleanup.cancel()
        await asyncio.sleep(0)
        cleanup.cancel()
        await asyncio.sleep(0)
        self.assertFalse(cleanup.done())
        self.assertIs(self.resource("github"), receipt)
        release.set()
        await cleanup
        self.assertIsNone(self.resource("github"))
        receipt.close.assert_called_once()

    async def test_failed_final_evidence_retains_original_outcome_and_terminal_status(
        self,
    ):
        _, authority = self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.jobs.update_job_metadata.side_effect = OSError(
            "fixture metadata unavailable"
        )
        with self.assertRaises(OSError):
            await self.execute(github_approval=approval.reference)
        self.assertIsNone(self.resource("github"))
        self.assertTrue(self.resource("evidence").completed)
        self.assertEqual(
            self.resource("evidence").nodes,
            [{"node_id": "codex", "state": "succeeded"}],
        )
        self.assertIsNone(authority.run_for_job(self.job_id))
        self.assertFalse(self.executor.jobs[self.job_id].active)
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertIsNone(self.resource("github"))
        self.assertEqual(
            self.jobs.update_job_metadata.call_args.args[1],
            {
                "native_cleanup_confirmed": True,
                "isolated_provider_nodes": [{"node_id": "codex", "state": "succeeded"}],
                "isolated_provider_failures": [],
            },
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
                self.execute(github_approval=approval.reference)
            )
            try:
                await entered.wait()
                execution.cancel()
                await asyncio.sleep(0)
                await self.executor.reconcile()
                self.assertTrue(self.executor.jobs[self.job_id].active)
                drain.assert_awaited_once()
            finally:
                release.set()
            await execution
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertIsNone(self.resource("github"))

    async def test_invalid_final_evidence_cannot_skip_private_run_revocation(self):
        _, authority = self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.dispatcher.failures = {"malformed": {"operation": "fixture", "code": 123}}
        with self.assertRaises(ValidationError):
            await self.execute(github_approval=approval.reference)
        self.assertIsNone(authority.run_for_job(self.job_id))
        self.assertIsNone(self.resource("github"))
        self.assertFalse(any(state.active for state in self.executor.jobs.values()))
        self.assertEqual(self.jobs.update_job_status.call_args.args[1].name, "FAILED")
        metadata = self.jobs.update_job_metadata.call_args.args[1]
        self.assertEqual(metadata["isolated_provider_nodes"], [])
        self.assertEqual(
            metadata["isolated_provider_failures"],
            [
                {
                    "operation": "finalization",
                    "code": "provider_runner_unavailable",
                }
            ],
        )
        self.assertTrue(metadata["native_cleanup_confirmed"])

    async def test_invalid_final_evidence_retains_failure_while_preserving_run_error(
        self,
    ):
        from laomedo.agents.errors import RunnerError

        self.dispatcher.failures = {"malformed": {"operation": "fixture", "code": 123}}
        self.worker.run.side_effect = RunnerError("runner_model_catalog_unavailable")
        self.jobs.update_job_metadata.side_effect = OSError(
            "fixture storage unavailable"
        )
        with self.assertRaisesRegex(RunnerError, "runner_model_catalog_unavailable"):
            await self.execute()
        receipt = self.resource("evidence")
        self.assertFalse(receipt.completed)
        self.assertEqual(receipt.nodes, [])
        self.assertEqual(
            receipt.failures,
            [
                {
                    "operation": "finalization",
                    "code": "runner_model_catalog_unavailable",
                }
            ],
        )
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertIsNone(self.resource("evidence"))
        self.assertEqual(self.jobs.update_job_status.call_args.args[1].name, "FAILED")

    async def test_failed_final_storage_preserves_original_native_error(self):
        from laomedo.agents.errors import RunnerError

        self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.controllers.prepare_graph.side_effect = RunnerError(
            "runner_model_catalog_unavailable"
        )
        self.jobs.update_job_metadata.side_effect = OSError(
            "fixture storage unavailable"
        )
        with self.assertRaisesRegex(RunnerError, "runner_model_catalog_unavailable"):
            await self.execute(github_approval=approval.reference)
        self.assertFalse(self.resource("evidence").completed)
        self.jobs.update_job_metadata.side_effect = None
        await self.executor.reconcile()
        self.assertIsNone(self.resource("evidence"))
        self.assertEqual(self.jobs.update_job_status.call_args.args[1].name, "FAILED")
        self.worker_factory.assert_not_called()

    async def test_failed_native_finish_blocks_cleanup_until_explicit_reconciliation(
        self,
    ):
        from laomedo.agents.errors import RunnerError

        self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.controllers.prepare_graph.side_effect = RunnerError(
            "runner_model_catalog_unavailable"
        )
        self.controllers.finish_graph.side_effect = OSError(
            "fixture native finish failed"
        )
        with self.assertRaises(RunnerError):
            await self.execute(github_approval=approval.reference)
        self.assertIsNotNone(self.resource("native"))
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )
        await self.executor.reconcile()
        self.assertIsNotNone(self.resource("native"))
        self.assertIsNotNone(self.resource("evidence"))
        self.controllers.finish_graph.side_effect = None
        self.controllers.finish_graph.return_value = (SimpleNamespace(settled=False),)
        await self.executor.reconcile()
        self.assertIsNotNone(self.resource("native"))
        self.assertIsNotNone(self.resource("evidence"))
        self.controllers.finish_graph.return_value = ()
        await self.executor.reconcile()
        self.assertIsNone(self.resource("native"))
        self.assertIsNone(self.resource("evidence"))
        self.assertEqual(self.jobs.update_job_status.call_args.args[1].name, "FAILED")
        metadata = self.jobs.update_job_metadata.call_args.args[1]
        self.assertTrue(metadata["native_cleanup_confirmed"])
        self.assertEqual(
            metadata["isolated_provider_failures"],
            [{"operation": "preparation", "code": "runner_model_catalog_unavailable"}],
        )
        self.controllers.prepare_graph.assert_called_once()
        self.worker_factory.assert_not_called()

    async def test_cancelled_native_finish_is_drained_before_cleanup_confirmation(self):
        from laomedo.agents.errors import RunnerError

        self.private_selection()
        approval = await self.executor.prepare_github(self.prepared, scope=self.scope)
        self.controllers.prepare_graph.side_effect = RunnerError(
            "runner_model_catalog_unavailable"
        )
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def finish(capability):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("native_finish_barrier_timeout")
            return ()

        self.controllers.finish_graph.side_effect = finish
        execution = asyncio.create_task(
            self.execute(github_approval=approval.reference)
        )
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            execution.cancel()
            await asyncio.sleep(0)
            await self.executor.reconcile()
            self.assertFalse(execution.done())
            receipt = self.resource("native")
            self.assertFalse(receipt.task.done())
            self.assertEqual(receipt.model_dump(), {})
            self.jobs.update_job_metadata.assert_not_awaited()
            self.controllers.finish_graph.assert_called_once()
        finally:
            release.set()
        with self.assertRaises(RunnerError):
            await execution
        self.assertIsNone(self.resource("native"))
        self.assertTrue(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )

    async def test_cancelled_discovery_is_drained_before_authority_cleanup(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def prepare(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("control timed out")

        self.controllers.prepare_graph.side_effect = prepare
        task = asyncio.create_task(self.execute())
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
        await self.execute()
        admitted = self.executor.admission.prepare.call_args.args[-1]
        self.assertEqual(
            admitted["nodes"][0]["data"]["node"]["template"]["input_value"]["value"],
            "Approved text",
        )
        self.assertEqual(self.snapshot.data, original)

    async def test_existing_job_is_not_replayed_or_admitted_to_provider_authority(self):
        self.jobs.create_job.side_effect = RuntimeError("duplicate job UUID")
        with self.assertRaises(RuntimeError):
            await self.execute()
        self.worker_factory.assert_not_called()
        self.controllers.graph_runs.admit.assert_not_called()
        self.assertFalse(any(state.active for state in self.executor.jobs.values()))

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
        await self.execute()
        self.assertTrue(self.executor.jobs[self.job_id].worker_cleanup_pending)
        self.assertIs(self.executor.jobs[self.job_id].worker, self.worker)
        self.assertFalse(
            self.jobs.update_job_metadata.call_args.args[1]["native_cleanup_confirmed"]
        )

    async def test_reconciliation_keeps_active_and_failed_jobs_separate_from_settled_jobs(
        self,
    ):
        active_id, failed_id, settled_id = uuid4(), uuid4(), uuid4()
        active = SimpleNamespace(close=Mock(), drain=AsyncMock())
        failed = SimpleNamespace(
            close=Mock(), drain=AsyncMock(side_effect=OSError("cleanup unavailable"))
        )
        settled = SimpleNamespace(close=AsyncMock())
        self.executor.jobs.update(
            {
                active_id: ProviderJobResources(github=active),
                failed_id: ProviderJobResources(active=False, github=failed),
                settled_id: ProviderJobResources(active=False, mcp=settled),
            }
        )
        await self.executor.reconcile()
        active.close.assert_not_called()
        active.drain.assert_not_awaited()
        failed.close.assert_called_once()
        failed.drain.assert_awaited_once()
        settled.close.assert_awaited_once()
        self.assertEqual(set(self.executor.jobs), {active_id, failed_id})
        self.assertIs(self.executor.jobs[failed_id].github, failed)
        self.assertFalse(self.executor.jobs[failed_id].cleanup_confirmed)
        self.assertEqual(self.executor.jobs[failed_id].model_dump(), {})
        self.assertEqual(repr(self.executor.jobs[failed_id]), "ProviderJobResources()")
