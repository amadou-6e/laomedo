"""Fresh host dispatcher setup shared by worker confinement and lifecycle tests."""

from types import SimpleNamespace
import asyncio
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from laomedo.agents.connections.models import (
    BrowserProviderSession,
    GraphNodePolicy,
    GraphRunNode,
    GraphRunPlan,
)
from laomedo.github.node_runs.access import GitHubNodeAccess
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
from laomedo.integrations.langflow.execution.providers.models import (
    PreparedProviderGraph,
    ProviderNodeRoute,
    ProviderWorkerCall,
    ProviderWorkerJob,
)
from laomedo.integrations.langflow.feedback.models import PRFeedbackBinding
from laomedo.integrations.langflow.graph_admission.models import (
    GitHubCatalogEntry,
    GitHubCatalogSnapshot,
)
from test_github.test_node_runs.fixtures import NodeConnectionFixture
from test_github.test_pull_requests.provider import FakeGitHub

from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.integrations.langflow.execution.providers.container import (
    DockerProviderGraphWorker,
)


class ProviderWorkerFixture:
    """Own one inert host plan; tests explicitly replace their scenario's effects."""

    def __init__(self, settings=None, *, job=None):
        """Create independent host mocks around one explicit or inert native job."""
        graph = {"nodes": [], "edges": []} if job is None else job.graph
        digest = GitHubRunAuthority.digest_graph(graph)
        self.plan = SimpleNamespace(
            profile_id=uuid4(),
            flow_id=uuid4() if job is None else job.flow_id,
            graph_digest="sha256:" + digest,
            nodes=(
                (SimpleNamespace(vertex_id="codex"),) if job is None else job.providers
            ),
            deadline=time.monotonic() + 60,
        )
        runs = SimpleNamespace(
            settle=Mock(),
            plan=Mock(return_value=self.plan),
            finish=Mock(return_value=object()),
            resolve=Mock(),
            run_for_vertex=Mock(),
        )
        self.controllers = SimpleNamespace(
            graph_runs=runs, stop_graph=Mock(return_value=()), graph_native=Mock()
        )
        self.job = job or SimpleNamespace(
            job_id=uuid4(),
            flow_id=self.plan.flow_id,
            graph_digest=digest,
            graph=graph,
            providers=(SimpleNamespace(vertex_id="codex"),),
            public_issues=(),
            private_github=(),
            private_payload=lambda: {},
        )
        self.dispatcher = SimpleNamespace(
            observe_node=Mock(),
            admission=SimpleNamespace(check=AsyncMock()),
            plan=self.plan,
            controllers=self.controllers,
            capability="host-only",
            graph_digest=self.plan.graph_digest,
            worker_graph_digest=digest,
            issues={},
            private_github=None,
        )
        self.worker = (
            None
            if self.job.private_github
            else DockerProviderGraphWorker(settings, self.job, self.dispatcher)
        )


class FeedbackConnectionFixture(NodeConnectionFixture):
    """Synthetic permission/custody proof; actual connection permissions test elsewhere."""

    async def authorize_read(self, scope, connection, repository):
        authorization = await super().authorize_read(scope, connection, repository)
        return authorization.model_copy(update={"deadline": time.monotonic() + 60})

    async def authorize_operation(self, scope, connection, repository, *, kind):
        return await self.authorize_read(scope, connection, repository)


class GitHubFeedbackResources:
    """Own fresh connection, real gateway/journal and synthetic HTTP resources."""

    def __init__(self):
        self.directory = tempfile.TemporaryDirectory()
        self.connections = FeedbackConnectionFixture()
        self.connections.repository = self.connections.repository.model_copy(
            update={"full_name": "owner/repo"}
        )
        self.connections.repositories = (self.connections.repository,)
        self.authority = GitHubRunAuthority(self.connections)
        self.provider = FakeGitHub()
        self.mediation = MediationStore(Path(self.directory.name) / "effects.sqlite")
        self.reader = GitHubNodeAccess(
            self.connections, self.mediation, transport=self.transport
        )

    def transport(self, repository, token, *, before_dispatch=None):
        return GitHubRestTransport(
            repository, token, opener=self.provider, before_dispatch=before_dispatch
        )

    def close(self):
        """Release this fixture's local journal after its owning run has drained."""
        self.directory.cleanup()


class ProviderFeedbackFixture(GitHubFeedbackResources):
    """Actual host pipeline with synthetic native records; no native scheduler claim."""

    def __init__(self):
        super().__init__()
        self.job_id, self.flow_id = uuid4(), uuid4()
        self.graph = {"nodes": [{"id": "pr"}, {"id": "agent"}], "edges": []}
        digest = self.authority.digest_graph(self.graph)
        self.node = GraphRunNode(
            vertex_id="agent",
            provider="codex",
            connection_id=uuid4(),
            generation=1,
            policy=GraphNodePolicy(
                model="synthetic",
                effort="low",
                task="PR proposal",
                task_from_input=True,
            ),
        )
        self.plan = GraphRunPlan(
            profile_id=self.connections.owner,
            lease_hash="synthetic-native-lease",
            flow_id=self.flow_id,
            graph_digest="sha256:" + digest,
            nodes=(self.node,),
            deadline=time.monotonic() + 120,
        )
        self.binding = PRFeedbackBinding(
            pr_vertex="pr",
            agent_vertex="agent",
            agent_output="answer",
            skill_vertices=(),
        )
        self.selection = GitHubNodeSelection(
            vertex_id="pr",
            kind="pr",
            connection_id=self.connections.connection,
            repository=self.connections.repository,
            number=1,
            operations=("modify", "close"),
        )
        self.prepared = PreparedProviderGraph(
            plan=self.plan,
            github_nodes=(self.selection,),
            feedbacks=(self.binding,),
            job=ProviderWorkerJob(
                job_id=self.job_id,
                flow_id=self.flow_id,
                graph=self.graph,
                graph_digest=digest,
                timeout_seconds=120.0,
                catalog=GitHubCatalogSnapshot(
                    entries=(
                        GitHubCatalogEntry(
                            component_type="LaomedoGitHubPR",
                            classification="LaomedoGitHubPR",
                            code_digest="a" * 64,
                        ),
                    )
                ),
                providers=(ProviderNodeRoute(vertex_id="agent", port=10000),),
                private_github=("pr",),
            ),
        )
        self.admission = ProviderRunAdmission(
            self.connections.scope(),
            self.plan,
            browser=BrowserProviderSession(
                profile_id=self.connections.owner,
                lease_hash=self.plan.lease_hash,
            ),
        )
        self.bridge = ProviderGitHubRun(
            self.authority,
            self.reader,
            self.prepared,
            self.admission,
            service_instance="synthetic-feedback-broker",
            feedbacks=self.prepared.feedbacks,
        )
        self.controllers = Mock()
        self.controllers.graph_runs.plan.return_value = self.plan
        self.controllers.graph_runs.resolve.return_value = self.node
        self.controllers.graph_runs.run_for_vertex.return_value = "native-agent-run"
        self.answer = {"action": "modify", "changes": {"title": "Agent proposal"}}
        self.record = {"status": "completed", "answer": json.dumps(self.answer)}
        self.controllers.graph_native.return_value.runner.status.side_effect = (
            lambda run_id: dict(self.record)
        )
        self.dispatcher = ProviderGraphDispatcher(
            self.controllers,
            "synthetic-provider-capability",
            self.plan.graph_digest,
            admission=self.admission,
            private_github=self.bridge,
        )

    async def open(self):
        reference, _ = await self.authority.prepare(
            self.admission.scope,
            self.flow_id,
            self.graph,
            self.prepared.github_nodes,
        )
        await self.bridge.open(reference)

    async def close(self):
        self.bridge.close()
        await self.bridge.drain()
        super().close()

    async def request(self, action, body, *, vertex="pr", path=""):
        return await asyncio.to_thread(
            self.dispatcher.request,
            ProviderWorkerCall(
                request_id=1, action=action, vertex_id=vertex, body=body, path=path
            ),
        )

    async def reserve(self):
        initial = await self.request(
            "private_github", {"labels": [], "state": "all", "number": 1}
        )
        return await self.request(
            "reserve_feedback",
            {
                "labels": [],
                "state": "all",
                "number": 1,
                "expected": initial.payload["content_digest"],
            },
        )
