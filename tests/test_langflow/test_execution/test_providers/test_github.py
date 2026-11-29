"""Host-bound private node reads; synthetic provider evidence, not live acceptance."""

import asyncio
from types import SimpleNamespace
from time import monotonic
import unittest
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

    async def test_read_bridge_cannot_admit_write_capable_selections(self):
        self.prepared.github_nodes = (
            self.selection.model_copy(update={"operations": ("modify",)}),
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open()
        self.assertEqual(self.connections.reads, 0)
        self.assertEqual(self.authority.pending, {})
        self.assertEqual(self.authority.runs, {})

    async def test_real_job_deadline_cannot_be_extended_by_pipe_requests(self):
        self.prepared.plan.deadline = monotonic() - 1
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.open()
        self.assertEqual(self.authority.runs, {})
