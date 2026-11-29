"""Host-bound private node reads; synthetic provider evidence, not live acceptance."""

import asyncio
from types import SimpleNamespace
from time import monotonic
import unittest
import threading
from unittest.mock import Mock
from uuid import uuid4

from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerCall
from test_github.test_node_runs.test_authority import NodeConnectionFixture
from test_github.test_node_runs.test_worker_access import WorkerReadFixture


class ProviderGitHubRunTests(unittest.IsolatedAsyncioTestCase):
    """A worker's pipe cannot choose accounts, retain revoked access or grant writes."""

    async def asyncSetUp(self):
        self.connections = NodeConnectionFixture()
        self.authority = GitHubRunAuthority(self.connections)
        self.reader = WorkerReadFixture(self.authority)
        self.selection = GitHubNodeSelection(
            vertex_id="private",
            kind="pr",
            connection_id=self.connections.connection,
            repository=self.connections.repository,
            number=12,
        )
        self.prepared = SimpleNamespace(
            github_nodes=(self.selection,),
            plan=SimpleNamespace(deadline=monotonic() + 60),
            job=SimpleNamespace(
                job_id=uuid4(),
                flow_id=uuid4(),
                private_github=("private",),
                graph={"nodes": [{"id": "private"}], "edges": []},
            ),
        )
        self.admission = SimpleNamespace(
            scope=self.connections.scope(), check=self.connections.check
        )
        self.bridge = ProviderGitHubRun(
            self.authority, self.reader, self.prepared, self.admission
        )
        self.addCleanup(self.bridge.close)
        self.call = ProviderWorkerCall(
            request_id=1,
            action="private_github",
            vertex_id="private",
            body={"labels": [], "state": "all", "number": 12},
        )

    async def test_dispatch_thread_uses_bound_owner_repository_and_real_loop(self):
        await self.bridge.open()
        payload = await asyncio.to_thread(self.bridge.inspect_dispatch, self.call)
        self.assertEqual(payload, {"synthetic": "private issue text"})
        owner, connection, values = self.reader.calls[0]
        self.assertEqual(
            (owner, connection), (self.connections.owner, self.connections.connection)
        )
        self.assertEqual(values["kind"], "pr")
        self.assertEqual(
            values["repository_url"], "https://github.com/synthetic/private"
        )
        self.assertEqual(values["number"], 12)
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.bridge.inspect_dispatch(self.call)

    async def test_pipe_cannot_supply_identity_or_credential_selectors(self):
        await self.bridge.open()
        for body in (
            {**self.call.body, "connection_id": str(uuid4())},
            {**self.call.body, "owner_id": str(uuid4())},
            {**self.call.body, "job_id": str(uuid4())},
            {**self.call.body, "operation": {"action": "close"}},
            {**self.call.body, "number": 13},
        ):
            with self.subTest(body=tuple(body)):
                with self.assertRaises(GitHubNodeAuthorizationError):
                    await self.bridge.inspect(
                        self.call.model_copy(update={"body": body})
                    )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.inspect(
                self.call.model_copy(update={"vertex_id": "another"})
            )
        self.assertEqual(self.reader.calls, [])

    async def test_close_or_lease_loss_withholds_results_and_prevents_new_reads(self):
        await self.bridge.open()
        self.reader.revoke_job = self.prepared.job.job_id
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.inspect(self.call)
        self.assertEqual(len(self.reader.calls), 1)
        self.bridge.close()
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.inspect(self.call)
        self.assertIsNone(self.authority.run_for_job(self.prepared.job.job_id))
        self.assertEqual(len(self.reader.calls), 1)

    async def test_cancelled_caller_keeps_inner_thread_until_revoked_drain_finishes(
        self,
    ):
        await self.bridge.open()
        gateway = _GatewayBarrier()
        self.addCleanup(gateway.release.set)
        caller = asyncio.create_task(self.bridge.run_in_thread(gateway))
        self.assertTrue(await asyncio.to_thread(gateway.entered.wait, 5))
        caller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await caller
        self.assertEqual(len(self.bridge.pending), 1)
        self.bridge.close()
        self.assertIsNone(self.authority.run_for_job(self.prepared.job.job_id))
        drain = asyncio.create_task(self.bridge.drain())
        await asyncio.sleep(0)
        self.assertFalse(drain.done())
        drain.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await drain
        self.assertEqual(len(self.bridge.pending), 1)
        self.assertFalse(gateway.finished.is_set())
        gateway.release.set()
        await self.bridge.drain()
        self.assertTrue(gateway.finished.is_set())
        self.assertEqual(self.bridge.pending, set())
        refused = Mock()
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.run_in_thread(refused)
        refused.assert_not_called()

    async def test_write_capable_selection_requires_a_prepared_approval(self):
        self.prepared.github_nodes = (
            self.selection.model_copy(update={"operations": ("modify",)}),
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open()
        self.assertEqual(self.connections.reads, 0)
        self.assertEqual(self.authority.pending, {})
        self.assertEqual(self.authority.runs, {})

    async def test_exact_prepared_plan_binds_once_to_the_actual_job(self):
        self.prepared.github_nodes = (
            self.selection.model_copy(update={"operations": ("modify",)}),
        )
        reference, _ = await self.authority.prepare(
            self.admission.scope,
            self.prepared.job.flow_id,
            self.prepared.job.graph,
            self.prepared.github_nodes,
        )
        await self.bridge.open(reference)
        self.assertNotIn(reference, self.authority.pending)
        self.assertEqual(
            self.authority.run_for_job(self.prepared.job.job_id).nodes[0].selection,
            self.prepared.github_nodes[0],
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open(reference)

    async def test_foreign_approval_is_not_consumed_or_revoked_by_failure_cleanup(self):
        self.prepared.github_nodes = (
            self.selection.model_copy(update={"operations": ("modify",)}),
        )
        reference, _ = await self.authority.prepare(
            self.connections.scope(lease="another-login"),
            self.prepared.job.flow_id,
            self.prepared.job.graph,
            self.prepared.github_nodes,
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open(reference)
        self.bridge.close()
        self.assertIn(reference, self.authority.pending)
        self.assertEqual(self.authority.runs, {})

    async def test_failed_approval_cannot_finish_another_active_job(self):
        self.prepared.github_nodes = (
            self.selection.model_copy(update={"operations": ("modify",)}),
        )
        reference, _ = await self.authority.prepare(
            self.admission.scope,
            self.prepared.job.flow_id,
            self.prepared.job.graph,
            self.prepared.github_nodes,
        )
        other_job = uuid4()
        await self.authority.admit(
            reference,
            self.admission.scope,
            flow_id=self.prepared.job.flow_id,
            graph=self.prepared.job.graph,
            selections=self.prepared.github_nodes,
            job_id=other_job,
            approved=True,
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open(reference)
        self.bridge.close()
        self.assertIsNotNone(self.authority.run_for_job(other_job))
        self.authority.finish(reference)

    async def test_real_job_deadline_cannot_be_extended_by_pipe_requests(self):
        self.prepared.plan.deadline = monotonic() - 1
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open()
        self.assertEqual(self.authority.runs, {})


class _GatewayBarrier:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()

    def __call__(self):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError("gateway_barrier_timeout")
        self.finished.set()
        return {"synthetic": "private gateway result"}
