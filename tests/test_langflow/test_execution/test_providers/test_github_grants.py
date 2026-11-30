"""Actual job-owner lease/custody composition; synthetic HTTP, never live writes."""

import asyncio
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
import tempfile
import threading
from time import monotonic
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4
from types import SimpleNamespace

if find_spec("httpx2") is None or find_spec("authlib") is None:
    raise unittest.SkipTest(
        "Optional private GitHub protocol dependencies are not installed"
    )

from httpx2 import MockTransport, Response
from pydantic import SecretStr

from laomedo.github.connections.client import GitHubReadClient
from laomedo.github.connections.errors import GitHubRepositoryAccessError
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.connections.service import GitHubConnectionService
from laomedo.github.connections.settings import GITHUB_CALLBACK_PATH
from laomedo.github.node_runs.access import GitHubNodeAccess
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import (
    GitHubNodeSelection,
    GitHubWorkerOperationRequest,
)
from laomedo.github.node_runs.operations import GitHubWriteSession
from laomedo.host.mediation.store import MediationStore
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from test_github.test_connections.fixtures import ConnectionVaultFixture


class ProviderGitHubGrantLifecycleTests(unittest.IsolatedAsyncioTestCase):
    """The real owner must retain issuance and revocation independently of callers."""

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.owner, self.job, self.flow = uuid4(), uuid4(), uuid4()
        self.active = True
        self.requests = []
        self.scope = GitHubConnectionScope(
            owner_id=self.owner,
            lease_binding=SecretStr("synthetic-lease"),
            check=self.check,
        )
        self.connections = GitHubConnectionService(
            GitHubConnectionJournal(root / "connections.sqlite"),
            ConnectionVaultFixture(),
            callback_uri="http://127.0.0.1:17885" + GITHUB_CALLBACK_PATH,
            commit_lock=asyncio.Lock(),
            read_client=self.reader,
        )
        pending = await self.connections.begin_token(
            self.scope, SecretStr("github_pat_synthetic")
        )
        record = await self.connections.confirm(
            self.scope, UUID(pending["request_id"]), (456,)
        )
        self.connection = UUID(record["id"])
        repository = self.connections.selected_repository(
            self.owner, self.connection, "owner/repo"
        )
        self.authority = GitHubRunAuthority(self.connections)
        self.nodes = GitHubNodeAccess(
            self.connections,
            MediationStore(root / "effects.sqlite"),
            transport=Mock(
                side_effect=AssertionError("No effect HTTP is part of this check")
            ),
        )
        self.selection = GitHubNodeSelection(
            vertex_id="private",
            kind="issue",
            connection_id=self.connection,
            repository=repository,
            number=1,
            operations=("modify",),
        )
        self.prepared = SimpleNamespace(
            github_nodes=(self.selection,),
            plan=SimpleNamespace(deadline=monotonic() + 120),
            job=SimpleNamespace(
                job_id=self.job,
                flow_id=self.flow,
                private_github=("private",),
                graph={"nodes": [{"id": "private"}], "edges": []},
            ),
        )
        self.bridge = ProviderGitHubRun(
            self.authority,
            self.nodes,
            self.prepared,
            SimpleNamespace(scope=self.scope, check=self.check),
            service_instance="synthetic-native-broker-instance",
        )
        self.addAsyncCleanup(self.cleanup_run)
        approval, _ = await self.authority.prepare(
            self.scope,
            self.flow,
            self.prepared.job.graph,
            self.prepared.github_nodes,
        )
        await self.bridge.open(approval)
        request = GitHubWorkerOperationRequest(
            job_id=self.job,
            vertex_id="private",
            labels=[],
            state="all",
            number=1,
            operation={
                "action": "modify",
                "request_id": "intent",
                "changes": {"title": "Scoped change"},
            },
        )
        self.session = GitHubWriteSession(
            self.authority,
            self.nodes,
            self.bridge.capability,
            request,
            deadline=self.prepared.plan.deadline,
        )

    async def check(self):
        if not self.active:
            raise GitHubNodeAuthorizationError()

    def reader(self, credential):
        return GitHubReadClient(credential, transport=MockTransport(self.respond))

    def respond(self, request):
        self.requests.append((request.method, request.url.path))
        repository = {"id": 456, "full_name": "owner/repo", "private": True}
        data = {
            "/user": {"id": 123, "login": "synthetic"},
            "/user/repos": [repository],
            "/repos/owner/repo": repository,
            "/repos/owner/repo/branches": [],
        }
        return Response(200, json=data[request.url.path])

    async def cleanup_run(self):
        self.bridge.close()
        await self.bridge.drain()

    def grant_rows(self):
        with closing(self.nodes.mediation._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT revoked_at FROM grants WHERE run_id=?", (str(self.job),)
                )
            ]

    async def test_owner_stops_renewal_and_revokes_after_inner_issuance_settles(self):
        original = MediationStore.issue
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def committed_then_wait(store, *args, **kwargs):
            result = original(store, *args, **kwargs)
            entered.set()
            if not release.wait(5):
                raise AssertionError("fixture issuance was not released")
            return result

        with patch.object(MediationStore, "issue", new=committed_then_wait):
            issuing = asyncio.create_task(self.bridge.grant_for(self.session))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                issuing.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await issuing
                self.assertTrue(self.bridge.issuer.closed)
                self.bridge.close()
                drain = asyncio.create_task(self.bridge.drain())
                await asyncio.sleep(0)
                self.assertFalse(drain.done())
                self.assertEqual(len(self.bridge.pending), 1)
            finally:
                release.set()
            await drain
        self.assertTrue(self.grant_rows())
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))
        self.assertEqual(self.bridge.pending, set())
        self.assertFalse(self.session.attempt.deactivate())

    async def test_failed_revocation_keeps_a_retryable_owner_receipt(self):
        await self.bridge.grant_for(self.session)
        issuer = self.bridge.issuer
        original = issuer.revoke
        self.bridge.close()
        with patch.object(
            issuer, "revoke", side_effect=OSError("synthetic storage failure")
        ):
            with self.assertRaises(OSError):
                await self.bridge.drain()
        self.assertIsNotNone(self.bridge.revocation)
        self.assertTrue(self.bridge.revocation.done())
        self.assertTrue(self.bridge.renewal.done())
        self.assertFalse(issuer.current(str(self.connection), 1, "owner/repo"))
        await self.bridge.drain()
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))
        self.assertEqual(original(), 0)

    async def test_cancelling_drain_keeps_the_actual_revocation_thread(self):
        await self.bridge.grant_for(self.session)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.bridge.issuer.revoke

        def held_revocation():
            entered.set()
            if not release.wait(5):
                raise AssertionError("fixture revocation was not released")
            return original()

        with patch.object(
            self.bridge.issuer, "revoke", side_effect=held_revocation
        ) as revoke:
            self.bridge.close()
            drain = asyncio.create_task(self.bridge.drain())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                drain.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await drain
                self.assertFalse(self.bridge.revocation.done())
                retry = asyncio.create_task(self.bridge.drain())
                await asyncio.sleep(0)
                self.assertFalse(retry.done())
            finally:
                release.set()
            await retry
            self.assertEqual(revoke.call_count, 1)
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))

    async def test_transient_renewal_failure_inactivates_the_whole_issuer(self):
        with patch(
            "laomedo.integrations.langflow.execution.providers.github.GITHUB_NODE_GRANT_RENEW_SECONDS",
            0,
        ):
            await self.bridge.grant_for(self.session)
            with patch.object(
                self.connections,
                "authorize_operation",
                new=AsyncMock(side_effect=GitHubRepositoryAccessError()),
            ):
                await asyncio.wait_for(self.bridge.renewal, timeout=2)
        self.assertTrue(self.bridge.issuer.closed)
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.session.attempt.before_dispatch()
        self.assertTrue(all(method == "GET" for method, _ in self.requests))

    async def test_no_write_lease_without_the_initialized_broker_instance(self):
        self.bridge.service_instance = None
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.grant_for(self.session)
        self.assertIsNone(self.bridge.issuer)
        self.assertEqual(self.grant_rows(), [])
