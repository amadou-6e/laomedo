"""Exercise a reopened connection journal and new run admission with mock OAuth."""

import asyncio
import unittest
from uuid import uuid4

from laomedo.github.connections.errors import GitHubReauthorizationRequired
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.node_runs.access import GitHubNodeReadSession
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection, GitHubWorkerReadRequest
from laomedo.github.node_runs.worker_access import GitHubWorkerReadSession
from test_github.test_connections.test_service import GitHubConnectionServiceTests


class SavedConnectionRestart(GitHubConnectionServiceTests):
    async def verify_restart(self):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        self.now = original.access_expires_at + 1
        self.oauth.now = self.now
        self.journal = GitHubConnectionJournal(self.journal.path)
        self.service = self.new_service()
        authority = GitHubRunAuthority(self.service)
        selections = tuple(
            GitHubNodeSelection(
                vertex_id=name,
                kind=kind,
                connection_id=connection_id,
                repository=original.repositories[0],
                number=12,
                operations=("modify",),
            )
            for name, kind in (("issue-1", "issue"), ("pr-1", "pr"))
        )
        graph = {"nodes": [{"id": node.vertex_id} for node in selections], "edges": []}
        flow_id, job_id = uuid4(), uuid4()
        reference, admissions = await authority.prepare(
            self.scope, flow_id, graph, selections
        )
        reloaded = self.journal.get(self.owner, connection_id)
        self.assertEqual(self.oauth.exchanges, 1)
        self.assertEqual(self.oauth.refreshes, 1)
        self.assertGreater(reloaded.generation, original.generation)
        self.assertEqual(reloaded.repositories, original.repositories)
        self.assertTrue(
            all(node.generation == reloaded.generation for node in admissions)
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await authority.admit(
                reference,
                self.scope,
                flow_id=flow_id,
                graph=graph,
                selections=selections,
                job_id=job_id,
                approved=False,
            )
        reference, _ = await authority.prepare(self.scope, flow_id, graph, selections)
        await authority.admit(
            reference,
            self.scope,
            flow_id=flow_id,
            graph=graph,
            selections=selections,
            job_id=job_id,
            approved=True,
        )
        capability = authority.issue_worker(job_id, deadline=authority.clock() + 60)
        for selection in selections:
            request = GitHubWorkerReadRequest(
                job_id=job_id, vertex_id=selection.vertex_id, labels=[], state="open"
            )
            worker = GitHubWorkerReadSession(authority, capability, request)
            worker_scope = (await worker.authorize()).scope
            authorization, _ = await authority.resolve_worker(
                capability, job_id=job_id, vertex_id=selection.vertex_id
            )
            credential_read = GitHubNodeReadSession(
                self.service,
                worker_scope,
                authorization,
                loop=asyncio.get_running_loop(),
            )
            self.assertTrue(
                await asyncio.wait_for(credential_read.credential(), timeout=2)
            )
        self.assertEqual(self.oauth.refreshes, 1)
        await self.service.disconnect(self.scope, connection_id, reloaded.generation)
        for selection in selections:
            with self.assertRaises(
                (GitHubNodeAuthorizationError, GitHubReauthorizationRequired)
            ):
                await authority.resolve_worker(
                    capability, job_id=job_id, vertex_id=selection.vertex_id
                )


if __name__ == "__main__":
    suite = unittest.TestSuite([SavedConnectionRestart("verify_restart")])
    raise SystemExit(
        not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    )
