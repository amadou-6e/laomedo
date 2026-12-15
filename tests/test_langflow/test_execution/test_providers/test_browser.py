"""Real canvas HTTP/protocol boundary with inert execution; no model acceptance."""

import asyncio
import socket
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
from uuid import uuid4
from pydantic import SecretStr
from laomedo.integrations.langflow.authentication.models import (
    PrivateBrowserContext,
    PrivateSession,
)
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubRunApproval, GitHubNodeSelection
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.settings import GITHUB_NODE_APPROVAL_SECONDS
from laomedo.integrations.langflow.execution.providers.executor import (
    ProviderGraphExecutor,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_GITHUB_APPROVAL_HEADER,
)
from test_github.test_node_runs.fixtures import NodeConnectionFixture
from laomedo.integrations.langflow.authentication.errors import (
    PrivateRequestRefused,
    PrivateSessionRequired,
)

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langflow.services.auth.utils import get_current_active_user

from laomedo.integrations.langflow.execution.providers.browser import (
    ProviderCanvasRoutes,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderCanvasJob,
    ProviderWorkerEvent,
)
from lfx.workflow.adapters import StreamAdapterContext, get_stream_adapter
from laomedo.agents.errors import RunnerError
from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.connections.models import BrowserProviderSession
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_PROGRESS_QUEUE_SIZE,
)


class ProviderCanvasTests(unittest.IsolatedAsyncioTestCase):
    """Ownership, run policy and native AG-UI framing survive the isolated adapter."""

    async def asyncSetUp(self):
        self.owner = SimpleNamespace(id=uuid4())
        self.executor = SimpleNamespace(
            browser=Mock(), execute=AsyncMock(side_effect=self.execute)
        )
        self.context = PrivateBrowserContext(
            session=PrivateSession(
                owner_id=self.owner.id, issued_at=1.0, expires_at=9999999999.0
            ),
            cookie=SecretStr("fixture-cookie"),
            upstream_token=SecretStr("fixture-token"),
        )
        self.policy = SimpleNamespace(
            authorize=AsyncMock(return_value=self.context),
            mutation=Mock(),
            revalidate_run=AsyncMock(),
        )
        self.scope = GitHubConnectionScope(
            owner_id=self.owner.id, lease_binding=SecretStr("lease"), check=AsyncMock()
        )
        self.plan = SimpleNamespace(
            profile_id=self.owner.id,
            lease_hash="native-lease",
            deadline=time.monotonic() + 60,
        )
        self.admission = ProviderRunAdmission(
            self.scope,
            self.plan,
            browser=BrowserProviderSession(
                profile_id=self.owner.id, lease_hash="native-lease"
            ),
        )
        self.executor.validate_graph = Mock(
            return_value=SimpleNamespace(plan=self.plan, github_nodes=())
        )
        self.executor.check_registered = AsyncMock(return_value=self.admission)
        self.executor.prepare_github = AsyncMock(return_value=GitHubRunApproval())
        self.routes = ProviderCanvasRoutes(
            "http://127.0.0.1:17885", self.executor, self.policy
        )
        self.routes.snapshot = AsyncMock(
            return_value=SimpleNamespace(
                id=uuid4(), data={"nodes": [{"id": "text"}], "edges": []}
            )
        )
        self.app = FastAPI()
        self.app.dependency_overrides[get_current_active_user] = self.authenticated
        self.routes.install(self.app)

    async def authenticated(self):
        return self.owner

    async def execute(
        self,
        snapshot,
        action,
        actor,
        run_id,
        *,
        scope,
        on_event=None,
        github_approval=None,
    ):
        on_event(ProviderWorkerEvent(event="build_start", data={"id": "text"}))
        on_event(
            ProviderWorkerEvent(
                event="end_vertex",
                data={
                    "build_data": {
                        "id": "text",
                        "valid": True,
                        "data": {"results": {"text": "Actual fixture output"}},
                    }
                },
            )
        )
        return object()

    def client(self, *, origin="http://127.0.0.1:17885"):
        return AsyncClient(
            transport=ASGITransport(app=self.app),
            base_url="http://127.0.0.1:17885",
            headers={"Origin": origin},
        )

    def payload(self, **extra):
        return {
            "flow_id": str(uuid4()),
            "mode": "stream",
            "stream_protocol": "agui",
            **extra,
        }

    async def test_existing_canvas_protocol_streams_actual_progress_and_cleans_task(
        self,
    ):
        async with self.client() as client:
            response = await client.post("/api/v2/workflows", json=self.payload())
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        self.assertIn('"type":"RUN_STARTED"', response.text)
        self.assertIn('"type":"STEP_FINISHED"', response.text)
        self.assertIn("Actual fixture output", response.text)
        self.assertIn('"type":"RUN_FINISHED"', response.text)
        self.executor.execute.assert_awaited_once()
        self.assertEqual(self.routes.jobs, {})

    async def test_readonly_preparation_creates_no_run_or_write_plan(self):
        async with self.client() as client:
            response = await client.post(
                "/api/v2/workflows/prepare", json=self.payload()
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"reference": None, "nodes": []})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.executor.execute.assert_not_awaited()
        self.assertEqual(self.routes.jobs, {})

    async def test_preparation_uses_host_verified_targets_without_starting_execution(
        self,
    ):
        connections = NodeConnectionFixture()
        connections.owner = self.owner.id
        self.executor.github_authority = GitHubRunAuthority(connections)
        prepared = self.executor.validate_graph.return_value
        prepared.job = SimpleNamespace(
            flow_id=uuid4(), graph={"nodes": [], "edges": []}
        )
        prepared.github_nodes = (
            GitHubNodeSelection(
                vertex_id="private",
                kind="pr",
                connection_id=connections.connection,
                repository=connections.repository,
                number=12,
                operations=("modify", "close"),
            ),
        )

        async def prepare(prepared, *, scope):
            return await ProviderGraphExecutor.prepare_github(
                self.executor, prepared, scope=scope
            )

        self.executor.prepare_github.side_effect = prepare
        async with self.client() as client:
            response = await client.post(
                "/api/v2/workflows/prepare", json=self.payload()
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["expires_in_seconds"], GITHUB_NODE_APPROVAL_SECONDS)
        self.assertEqual(body["nodes"][0]["selection"]["number"], 12)
        self.assertEqual(body["nodes"][0]["principal"]["id"], connections.principal.id)
        self.assertEqual(
            body["nodes"][0]["selection"]["operations"], ["modify", "close"]
        )
        self.assertIn(body["reference"], self.executor.github_authority.pending)
        self.assertEqual(self.executor.github_authority.runs, {})
        self.executor.execute.assert_not_awaited()
        self.assertEqual(self.routes.jobs, {})

    async def test_write_run_requires_plan_header_and_readonly_run_refuses_one(self):
        prepared = self.executor.validate_graph.return_value
        async with self.client() as client:
            response = await client.post(
                "/api/v2/workflows",
                json=self.payload(),
                headers={PROVIDER_GITHUB_APPROVAL_HEADER: "x" * 43},
            )
            self.assertEqual(response.status_code, 422)
            prepared.github_nodes = (SimpleNamespace(operations=("modify",)),)
            for reference in (None, "invalid"):
                headers = (
                    {}
                    if reference is None
                    else {PROVIDER_GITHUB_APPROVAL_HEADER: reference}
                )
                response = await client.post(
                    "/api/v2/workflows", json=self.payload(), headers=headers
                )
                self.assertEqual(response.status_code, 422)
            self.executor.execute.assert_not_awaited()
            response = await client.post(
                "/api/v2/workflows",
                json=self.payload(),
                headers={PROVIDER_GITHUB_APPROVAL_HEADER: "x" * 43},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.executor.execute.call_args.kwargs["github_approval"], "x" * 43
        )
        self.assertNotIn("x" * 43, response.text)

    async def test_missing_private_session_or_csrf_refuses_before_flow_lookup(self):
        for path in ("/api/v2/workflows", "/api/v2/workflows/prepare"):
            for refusal in (PrivateSessionRequired(), PrivateRequestRefused()):
                with self.subTest(path=path, code=refusal.code):
                    self.policy.mutation.side_effect = refusal
                    async with self.client() as client:
                        response = await client.post(path, json=self.payload())
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(
                        response.json(), {"detail": {"code": refusal.code}}
                    )
        self.routes.snapshot.assert_not_awaited()
        self.executor.execute.assert_not_awaited()

    async def test_invalid_source_or_saved_selection_refuses_without_dispatch(self):
        for boundary in (self.routes.snapshot, self.executor.validate_graph):
            with self.subTest(boundary=boundary):
                boundary.side_effect = GitHubNodeAuthorizationError()
                try:
                    async with self.client() as client:
                        response = await client.post(
                            "/api/v2/workflows", json=self.payload()
                        )
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(
                        response.json(),
                        {"detail": {"code": "isolated_graph_unsupported"}},
                    )
                finally:
                    boundary.side_effect = None
        self.executor.execute.assert_not_awaited()
        self.assertEqual(self.routes.jobs, {})

    async def test_queued_output_is_withheld_after_scope_expires_and_task_drains(self):
        expired, cleaned = asyncio.Event(), asyncio.Event()

        async def execute(*args, on_event=None, **kwargs):
            on_event(
                ProviderWorkerEvent(
                    event="end_vertex",
                    data={
                        "build_data": {
                            "id": "text",
                            "valid": True,
                            "data": {"results": {"text": "PRIVATE_QUEUED_OUTPUT"}},
                        }
                    },
                )
            )
            expired.set()
            try:
                await asyncio.Future()
            finally:
                cleaned.set()

        self.executor.execute.side_effect = execute
        identifier = uuid4()
        adapter = get_stream_adapter(
            "agui",
            StreamAdapterContext(
                run_id=str(identifier),
                thread_id=str(identifier),
            ),
        )
        events = self.routes.events(
            self.routes.snapshot.return_value,
            object(),
            self.owner,
            identifier,
            adapter,
            admission=self.admission,
        )
        await anext(events)
        await anext(events)
        await asyncio.wait_for(expired.wait(), 2)
        self.scope.check.side_effect = PrivateSessionRequired()
        with self.assertRaises(ProviderConnectionError):
            await anext(events)
        self.assertTrue(cleaned.is_set())
        self.assertEqual(self.routes.jobs, {})

    async def test_refused_modes_overrides_and_foreign_origin_never_dispatch(self):
        for fields in (
            {"globals": {"secret": "fixture"}},
            {"mode": "background"},
            {"tweaks": {"node": {"code": "not executed"}}},
            {"files": ["host-file"]},
        ):
            async with self.client() as client:
                response = await client.post(
                    "/api/v2/workflows", json=self.payload(**fields)
                )
            self.assertEqual(response.status_code, 422)
        async with self.client(origin="http://foreign.example") as client:
            response = await client.post("/api/v2/workflows", json=self.payload())
        self.assertEqual(response.status_code, 403)
        self.executor.execute.assert_not_awaited()
        self.routes.snapshot.assert_not_awaited()

    async def test_host_error_code_is_visible_but_arbitrary_details_are_not(self):
        for code, expected in (
            (
                "runner_model_catalog_unavailable_check_runner_connection",
                "runner_model_catalog_unavailable_check_runner_connection",
            ),
            ("private_secret_value", "github_graph_runtime_unavailable"),
        ):
            with self.subTest(code=code):
                self.executor.execute.side_effect = RunnerError(code)
                async with self.client() as client:
                    response = await client.post(
                        "/api/v2/workflows", json=self.payload()
                    )
                self.assertIn(expected, response.text)
                self.assertNotIn("private_secret", response.text)

    async def test_stop_cannot_cancel_another_owners_task(self):
        identifier = uuid4()
        task = asyncio.create_task(asyncio.sleep(30))
        self.routes.jobs[identifier] = ProviderCanvasJob(owner_id=uuid4(), task=task)
        try:
            async with self.client() as client:
                response = await client.post(
                    "/api/v2/workflows/stop", json={"job_id": str(identifier)}
                )
            self.assertEqual(response.status_code, 404)
            self.assertFalse(task.cancelling())
            self.routes.jobs[identifier] = ProviderCanvasJob(
                owner_id=self.owner.id, task=task
            )
            async with self.client() as client:
                response = await client.post(
                    "/api/v2/workflows/stop", json={"job_id": str(identifier)}
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(task.cancelling())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_disconnected_stream_waits_for_its_execution_cleanup(self):
        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def execute(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        self.executor.execute.side_effect = execute
        identifier = uuid4()
        adapter = get_stream_adapter(
            "agui",
            StreamAdapterContext(run_id=str(identifier), thread_id=str(identifier)),
        )
        snapshot = self.routes.snapshot.return_value
        events = self.routes.events(
            snapshot,
            object(),
            self.owner,
            identifier,
            adapter,
            admission=self.admission,
        )
        await anext(events)
        await entered.wait()
        await events.aclose()
        self.assertTrue(cleaned.is_set())
        self.assertEqual(self.routes.jobs, {})

    async def test_stalled_observer_drops_progress_without_aborting_execution(self):
        completed = asyncio.Event()

        async def execute(*args, scope, on_event=None, github_approval=None):
            for _ in range(PROVIDER_PROGRESS_QUEUE_SIZE + 10):
                on_event(ProviderWorkerEvent(event="build_start", data={"id": "text"}))
            completed.set()
            return object()

        self.executor.execute.side_effect = execute
        identifier = uuid4()
        adapter = get_stream_adapter(
            "agui",
            StreamAdapterContext(run_id=str(identifier), thread_id=str(identifier)),
        )
        events = self.routes.events(
            self.routes.snapshot.return_value,
            object(),
            self.owner,
            identifier,
            adapter,
            admission=self.admission,
        )
        await anext(events)
        task = self.routes.jobs[identifier].task
        await asyncio.wait_for(completed.wait(), 2)
        await task
        frames = b"".join([frame async for frame in events]).decode()
        self.assertIn('"type":"RUN_FINISHED"', frames)
        self.assertNotIn('"type":"RUN_ERROR"', frames)
        self.assertIn("dropped_updates", frames)
        self.assertEqual(self.routes.jobs, {})

    async def test_real_uvicorn_disconnect_releases_task_and_receipt(self):
        import uvicorn

        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def execute(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        self.executor.execute.side_effect = execute
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.routes.origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(
            uvicorn.Config(self.app, log_config=None, access_log=False, lifespan="off")
        )
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                self.assertLess(time.monotonic(), deadline)
                await asyncio.sleep(0.01)
            async with AsyncClient(
                base_url=self.routes.origin,
                trust_env=False,
                headers={"Origin": self.routes.origin},
            ) as client:
                async with client.stream(
                    "POST", "/api/v2/workflows", json=self.payload()
                ) as response:
                    self.assertEqual(response.status_code, 200)
                    async for line in response.aiter_lines():
                        if "RUN_STARTED" in line:
                            break
                    await asyncio.wait_for(entered.wait(), 2)
            await asyncio.wait_for(cleaned.wait(), 3)
            await asyncio.sleep(0)
            self.assertEqual(self.routes.jobs, {})
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 5)
            listener.close()

    def test_component_run_includes_only_the_selected_upstream_subgraph(self):
        graph = {
            "nodes": [
                {"id": value} for value in ("issue", "codex", "claude", "downstream")
            ],
            "edges": [
                {"source": "issue", "target": "codex"},
                {"source": "codex", "target": "claude"},
                {"source": "claude", "target": "downstream"},
            ],
        }
        selected = self.routes.through(graph, "claude")
        self.assertEqual(
            [node["id"] for node in selected["nodes"]], ["issue", "codex", "claude"]
        )
        self.assertEqual(len(selected["edges"]), 2)
        self.assertEqual(len(graph["nodes"]), 4)
