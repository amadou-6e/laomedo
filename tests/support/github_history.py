"""Connect the installed history regression to the real saved-account read path."""

import asyncio
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlsplit
from uuid import UUID

from httpx2 import MockTransport, Response
from pydantic import SecretStr

from laomedo.agents.connections.graph_runs import ProviderGraphRuns
from laomedo.agents.connections.models import BrowserProviderSession, GraphRunPlan
from laomedo.agents.connections.service import ProviderConnections
from laomedo.github.connections.client import GitHubReadClient
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.connections.service import GitHubConnectionService
from laomedo.github.connections.settings import GITHUB_CALLBACK_PATH
from laomedo.github.node_runs.access import GitHubNodeAccess
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.models import GitHubNodeSelection
from laomedo.github.transport.rest.transport import GitHubRestTransport
from laomedo.host.mediation.store import MediationStore
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.history import (
    ProviderGitHubHistory,
)
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerCall
from test_github.test_connections.fixtures import ConnectionVaultFixture
from test_github.test_issues.provider import FakeGitHub as FakeIssues
from test_github.test_pull_requests.provider import FakeGitHub as FakePullRequests


async def capture_disconnected_github_history(test, plan, job_id):
    """Capture both private record types, then revoke access without deleting history."""
    root = test.fixture.root
    journal = GitHubConnectionJournal(root / "history-connections.sqlite")
    vault = ConnectionVaultFixture()
    repository = {"id": 456, "full_name": "owner/repo", "private": True}
    inventory = {
        "/user": {"id": 123, "login": "synthetic"},
        "/user/repos": [repository],
        "/repos/owner/repo": repository,
        "/repos/owner/repo/branches": [],
    }
    service = GitHubConnectionService(
        journal,
        vault,
        callback_uri=test.fixture.origin + GITHUB_CALLBACK_PATH,
        commit_lock=asyncio.Lock(),
        read_client=lambda credential: GitHubReadClient(
            credential,
            transport=MockTransport(
                lambda request: Response(200, json=inventory[request.url.path])
            ),
        ),
    )
    scope = GitHubConnectionScope(
        owner_id=plan.profile_id,
        lease_binding=SecretStr("synthetic-history-lease"),
        check=AsyncMock(),
    )
    staged = await service.begin_token(scope, SecretStr("github_pat_synthetic"))
    record = await service.confirm(scope, UUID(staged["request_id"]), (456,))
    connection_id = UUID(record["id"])
    connected = journal.get(plan.profile_id, connection_id)
    kinds = ("issue", "pr")
    vertices = {kind: f"{kind}-fixture" for kind in kinds}
    graph = {"nodes": [{"id": vertex} for vertex in vertices.values()], "edges": []}
    authority = GitHubRunAuthority(service)
    run_plan = GraphRunPlan(
        profile_id=plan.profile_id,
        flow_id=plan.flow_id,
        lease_hash="synthetic-history-lease",
        graph_digest="sha256:" + authority.digest_graph(graph),
        nodes=(),
        deadline=monotonic() + 60.0,
    )
    selections = tuple(
        GitHubNodeSelection(
            vertex_id=vertex,
            kind=kind,
            connection_id=connection_id,
            repository=connected.repositories[0],
            number=1,
        )
        for kind, vertex in vertices.items()
    )
    prepared = SimpleNamespace(
        plan=run_plan,
        github_nodes=selections,
        job=SimpleNamespace(
            job_id=job_id,
            flow_id=plan.flow_id,
            graph=graph,
            private_github=tuple(vertices.values()),
        ),
    )
    issues, pull_requests = FakeIssues(), FakePullRequests()

    def open_provider(request, timeout=15):
        path = urlsplit(request.full_url).path
        provider = pull_requests if "/pulls/" in path else issues
        return provider.open(request, timeout=timeout)

    provider = SimpleNamespace(open=Mock(side_effect=open_provider))
    access = GitHubNodeAccess(
        service,
        MediationStore(root / "history-effects.sqlite"),
        transport=lambda repo, token: GitHubRestTransport(repo, token, opener=provider),
    )
    admission = ProviderRunAdmission(
        scope,
        run_plan,
        browser=BrowserProviderSession(
            profile_id=plan.profile_id, lease_hash=run_plan.lease_hash
        ),
    )
    run = ProviderGitHubRun(authority, access, prepared, admission)
    captured = ProviderGitHubHistory(run_plan, job_id)
    providers = ProviderConnections(root / "history-providers")
    test.addCleanup(providers.close)
    graph_runs = ProviderGraphRuns(providers, read_run=None)
    capability = graph_runs.admit(run_plan)
    controllers = SimpleNamespace(graph_runs=graph_runs)
    dispatcher = ProviderGraphDispatcher(
        controllers,
        capability,
        run_plan.graph_digest,
        admission=admission,
        private_github=run,
        github_history=captured,
    )
    calls = {
        kind: ProviderWorkerCall(
            request_id=index,
            action="private_github",
            vertex_id=vertices[kind],
            body={"number": 1, "labels": [], "state": "open"},
        )
        for index, kind in enumerate(kinds, start=1)
    }
    try:
        await run.open()
        snapshots = {}
        for kind, body in (("issue", "Current issue body"), ("pr", "Current PR body")):
            reply = await asyncio.to_thread(dispatcher.request, calls[kind])
            test.assertEqual(reply.status, 200)
            snapshots[kind] = reply.payload[kind]
            test.assertEqual(snapshots[kind]["body"], body)
        await captured.persist(completed=True)
        disconnected = await service.disconnect(
            scope, connection_id, connected.generation
        )
        test.assertTrue(disconnected["credential_cleanup_confirmed"])
        test.assertEqual(vault.values, {})
        provider_calls = provider.open.call_count
        test.assertGreater(provider_calls, 0)
        for index, (kind, call) in enumerate(calls.items(), start=3):
            denied = await asyncio.to_thread(
                dispatcher.request, call.model_copy(update={"request_id": index})
            )
            test.assertEqual(denied.status, 409)
            test.assertNotIn(snapshots[kind]["body"], denied.model_dump_json())
        test.assertEqual(provider.open.call_count, provider_calls)
        test.assertEqual(issues.patch_count, 0)
        test.assertEqual(pull_requests.writes, [])
    finally:
        run.close()
        await run.drain()
    return captured, snapshots
