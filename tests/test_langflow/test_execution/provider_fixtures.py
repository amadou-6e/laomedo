"""Fresh host dispatcher setup shared by worker confinement and lifecycle tests."""

from types import SimpleNamespace
import time
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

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
