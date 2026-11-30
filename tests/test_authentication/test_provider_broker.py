"""Curated provider app wiring; this is not live container/model acceptance."""

import json
import asyncio
from importlib.util import find_spec
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace
from contextlib import asynccontextmanager

if find_spec("langflow") is None or find_spec("httpx") is None:
    raise unittest.SkipTest("Optional native Langflow HTTP runtime is not installed")

from httpx import ASGITransport, AsyncClient
from fastapi import FastAPI
from pydantic import BaseModel
from starlette.requests import Request
from langflow.services.auth.utils import get_current_active_user

from laomedo.integrations.langflow.authentication.provider import (
    ProviderBrokerRuntime,
    ProviderBrowserRoutes,
)
from laomedo.integrations.langflow.authentication.settings import PrivateBrowserSettings
from laomedo.integrations.langflow.authentication.errors import PrivateRequestRefused
from laomedo.integrations.langflow.authentication.errors import PrivateSessionError
from laomedo.integrations.langflow.authentication.runtime import PrivateBrowserRuntime
from laomedo.integrations.langflow.execution.providers.settings import (
    ProviderAppSettings,
)
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings
from laomedo.integrations.langflow.graph_admission.catalog import GitHubGraphCatalog
from laomedo.integrations.langflow.local_profiles.cookies import ProfileCookieBoundary


class RejectedFlowInput(BaseModel):
    """Validation must not reflect an invalid caller value in a broker response."""

    quantity: int


class NativeCookieConsumer:
    """Capture what a later native authentication middleware actually receives."""

    def __init__(self, app, *, observed):
        self.app, self.observed = app, observed

    async def __call__(self, scope, receive, send):
        self.observed(scope)
        await self.app(scope, receive, send)


class ProviderBrokerTests(unittest.IsolatedAsyncioTestCase):
    """The account host has no native Python construction or execution endpoints."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.root = root
        self.frontend = root / "frontend"
        self.frontend.mkdir()
        (self.frontend / "assets").mkdir()
        (self.frontend / "index.html").write_text("<html>Curated provider app</html>")
        self.components = root / "components"
        self.components.mkdir()
        profile = Mock()
        profile.provider_source = None
        profile.admission.root = root / "profile-state"
        profile.admission.database = profile.admission.root / "langflow" / "flow.db"
        profile.admission.marker.port = 17885
        profile.configure.side_effect = self.configure_profile
        self.catalog = Mock()
        self.catalog.for_owner = AsyncMock(return_value={})
        self.policy = SimpleNamespace(
            authorize=AsyncMock(side_effect=PrivateRequestRefused()),
            mutation=Mock(),
            same_origin=Mock(return_value=True),
        )
        self.stack = []
        for target in (
            "laomedo.integrations.langflow.authentication.broker.PrivateBrowserRuntime",
            "laomedo.integrations.langflow.authentication.broker.get_rate_limiter",
            "laomedo.integrations.langflow.authentication.provider.ProviderComponentCatalog",
            "laomedo.integrations.langflow.authentication.provider.ProviderGraphExecutor",
            "laomedo.integrations.langflow.authentication.provider.get_settings_service",
        ):
            current = patch(target)
            self.stack.append(current.start())
            self.addCleanup(current.stop)
        private = PrivateBrowserSettings(
            origin="http://127.0.0.1:17885", runtime_root=root / "private"
        )
        self.stack[0].return_value.settings = private
        self.stack[0].return_value.policy = self.policy
        self.observed = Mock()
        self.stack[0].return_value.configure.side_effect = self.configure_private
        self.stack[2].return_value = self.catalog
        self.stack[3].return_value.start = AsyncMock()
        self.stack[3].return_value.close = AsyncMock()
        self.stack[3].return_value.reconcile = AsyncMock()
        self.stack[4].return_value.settings.config_dir = str(
            root / "profile-state" / "langflow"
        )
        self.runtime = ProviderBrokerRuntime(
            profile,
            private,
            ProviderAppSettings(
                components=self.components,
                frontend=self.frontend,
                worker=GraphWorkerSettings(
                    image_id="sha256:" + "a" * 64, lease_state=root / "worker-lease"
                ),
            ),
        )
        self.app = self.runtime.create_app()
        self.app.dependency_overrides[get_current_active_user] = self.authenticated

    async def authenticated(self):
        from uuid import uuid4

        return SimpleNamespace(id=uuid4())

    async def validation_probe(self, payload: RejectedFlowInput):
        raise AssertionError("Invalid input must not reach the handler")

    async def test_native_validation_never_reflects_rejected_input(self):
        app = FastAPI()
        ProviderBrowserRoutes(self.catalog, self.policy).install(app)
        app.add_api_route(
            "/api/v1/flows/validation-probe", self.validation_probe, methods=["POST"]
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://127.0.0.1:17885"
        ) as client:
            response = await client.post(
                "/api/v1/flows/validation-probe",
                json={"quantity": "PRIVATE_INPUT_CANARY"},
            )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json(), {"detail": {"code": "isolated_graph_unsupported"}}
        )
        self.assertNotIn("PRIVATE_INPUT_CANARY", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def pending_execution(self):
        self.entered.set()
        try:
            await asyncio.Future()
        finally:
            self.cleaned.set()

    async def registry_still_active(self):
        from laomedo.agents.mcp.registry import McpRegistry

        self.assertIs(McpRegistry.current(), self.app.state.laomedo_mcp)

    async def test_readiness_and_shutdown_drain_only_this_app_execution(self):
        self.entered, self.cleaned = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(self.pending_execution())
        await self.entered.wait()
        self.runtime.canvas.jobs = {"fixture": SimpleNamespace(task=task)}
        self.runtime.executor.close = AsyncMock(side_effect=self.registry_still_active)
        self.runtime.executor.reconcile = AsyncMock()
        with (
            patch.object(self.runtime, "storage_lifespan", self.empty_private_upstream),
        ):
            self.assertFalse(self.runtime.ready)
            async with self.app.router.lifespan_context(self.app):
                self.assertTrue(self.runtime.ready)
            self.assertFalse(self.runtime.ready)
        self.assertTrue(task.cancelled())
        self.assertTrue(self.cleaned.is_set())
        self.runtime.executor.close.assert_awaited_once()
        self.runtime.executor.reconcile.assert_awaited_once()
        self.runtime.executor.start.assert_awaited_once()

    @asynccontextmanager
    async def empty_private_upstream(self, app=None):
        yield None

    async def assert_exclusive_start(self):
        self.assertFalse(self.runtime.ready)
        self.assertIsNotNone(self.private_fixture._owner_file)
        rival = PrivateBrowserRuntime(self.private_fixture.settings)
        with self.assertRaises(PrivateSessionError):
            rival._claim_process()

    @unittest.skipUnless(
        sys.platform == "win32", "Native broker process locks are Windows-only"
    )
    async def test_stale_grants_are_retired_only_under_exclusive_broker_ownership(self):
        self.private_fixture = PrivateBrowserRuntime(
            PrivateBrowserSettings(
                origin="http://127.0.0.1:17885",
                runtime_root=self.root / "native-private-lock",
            )
        )
        self.private_fixture._admit_directory()
        self.private_fixture.policy = SimpleNamespace(verify_runtime=Mock())
        self.private_fixture._upstream_lifespan = self.empty_private_upstream
        self.runtime.upstream = self.private_fixture.lifespan
        self.runtime.executor.start.side_effect = self.assert_exclusive_start
        async with self.runtime.graph_lifespan(self.app):
            self.assertTrue(self.runtime.ready)
            self.assertIsNotNone(self.private_fixture._owner_file)
        self.assertFalse(self.runtime.ready)
        self.assertIsNone(self.private_fixture._owner_file)

    @unittest.skipUnless(
        sys.platform == "win32", "Native broker process locks are Windows-only"
    )
    async def test_failed_grant_startup_never_exposes_readiness_or_keeps_process_lock(
        self,
    ):
        self.private_fixture = PrivateBrowserRuntime(
            PrivateBrowserSettings(
                origin="http://127.0.0.1:17885",
                runtime_root=self.root / "failed-native-lock",
            )
        )
        self.private_fixture._admit_directory()
        self.private_fixture.policy = SimpleNamespace(verify_runtime=Mock())
        self.private_fixture._upstream_lifespan = self.empty_private_upstream
        self.runtime.upstream = self.private_fixture.lifespan
        self.runtime.executor.start.side_effect = OSError("synthetic journal failure")
        with self.assertRaises(OSError):
            async with self.runtime.graph_lifespan(self.app):
                self.fail("Failed grant startup must not yield readiness")
        self.assertFalse(self.runtime.ready)
        self.assertIsNone(self.private_fixture._owner_file)

    def configure_profile(self, app):
        app.state.provider_connections = SimpleNamespace(controllers=Mock())

    def configure_private(self, app):
        app.state.private_github_nodes = Mock()
        app.add_middleware(NativeCookieConsumer, observed=self.observed)

    async def test_profile_cookie_translation_precedes_private_auth_consumers(self):
        async with AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://127.0.0.1:17885"
        ) as client:
            response = await client.get(
                "/api/v1/all",
                headers={
                    "Cookie": "access_token_lf=foreign; laomedo_profile_17885_access_token_lf=selected; "
                    "laomedo_profile_17885_laomedo_private_session=private-selected; "
                    "laomedo_profile_9999_access_token_lf=another-preview"
                },
            )
        self.assertEqual(response.status_code, 200)
        cookie = dict(self.observed.call_args.args[0]["headers"])[b"cookie"]
        self.assertIn(b"access_token_lf=selected", cookie)
        self.assertIn(b"laomedo_private_session=private-selected", cookie)
        self.assertNotIn(b"foreign", cookie)
        self.assertNotIn(b"another-preview", cookie)

    def test_source_workspace_cannot_include_private_runtime_or_account_state(self):
        profile = Mock()
        profile.admission.root = self.root / "profile-state"
        profile.admission.database = profile.admission.root / "langflow" / "flow.db"
        private = self.stack[0].return_value.settings
        settings = ProviderAppSettings(
            components=self.components,
            frontend=self.frontend,
            worker=GraphWorkerSettings(
                image_id="sha256:" + "a" * 64, lease_state=self.root / "worker-lease"
            ),
        )
        for source in (
            profile.admission.root,
            profile.admission.root / "provider-runs",
            profile.admission.root.parent,
        ):
            profile.provider_source = source
            with self.subTest(source=source), self.assertRaises(ValueError):
                ProviderBrokerRuntime(profile, private, settings).create_app()

    def test_public_roots_cannot_publish_private_state(self):
        original = self.runtime.settings
        before = self.stack[2].call_count
        try:
            for field in ("frontend", "components"):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    self.runtime.settings = original.model_copy(
                        update={field: self.root}
                    )
                    self.runtime.create_app()
        finally:
            self.runtime.settings = original
        self.assertEqual(self.stack[2].call_count, before)

    def test_agent_mounts_and_declared_public_roots_cannot_expose_databases(self):
        original = self.runtime.private_runtime.settings
        try:
            for file in (
                self.runtime.operational_storage.settings.identity_database,
                self.runtime.operational_storage.settings.database,
            ):
                for field in ("agent_mounts", "public_roots"):
                    with self.subTest(file=file.name, field=field):
                        self.runtime.private_runtime.settings = original.model_copy(
                            update={field: (file.parent,)}
                        )
                        with self.assertRaises(ValueError):
                            self.runtime.create_app()
        finally:
            self.runtime.private_runtime.settings = original

    def test_static_build_cannot_contain_environment_or_repository_files(self):
        for name in (".env", ".env.local", ".git"):
            with self.subTest(name=name):
                forbidden = self.frontend / "assets" / name
                forbidden.write_text("Fixture only")
                try:
                    with self.assertRaises(ValueError):
                        self.runtime.create_app()
                finally:
                    forbidden.unlink()

    def test_native_config_and_worker_lease_state_cannot_be_static_assets(self):
        with self.assertRaises(ValueError):
            self.runtime.admit_public_roots(config_root=self.frontend / "native-config")
        original = self.runtime.settings
        try:
            self.runtime.settings = original.model_copy(
                update={
                    "worker": original.worker.model_copy(
                        update={"lease_state": self.frontend / "worker-state"}
                    )
                }
            )
            with self.assertRaises(ValueError):
                self.runtime.admit_public_roots()
        finally:
            self.runtime.settings = original

    def test_source_export_refuses_environment_files_and_repository_metadata(self):
        source = self.root / "clean-export"
        source.mkdir()
        (source / "module.py").write_text("# tracked source")
        with self.assertRaises(ValueError):
            ProviderBrokerRuntime.admit_source(source)
        (self.root / ".git").mkdir()
        ProviderBrokerRuntime.admit_source(source)
        for name in (".env", ".env.local", ".git"):
            with self.subTest(name=name):
                forbidden = source / name
                forbidden.write_text("fixture only")
                try:
                    with self.assertRaises(ValueError):
                        ProviderBrokerRuntime.admit_source(source)
                finally:
                    forbidden.unlink()

    async def test_static_modules_ignore_host_text_file_associations(self):
        from mimetypes import types_map

        (self.frontend / "assets/app.js").write_text("export const ready = true;")
        with patch.dict(types_map, {".js": "text/plain"}):
            app = self.runtime.create_app()
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1:17885"
            ) as client:
                response = await client.get("/assets/app.js")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["content-type"], "text/javascript; charset=utf-8"
        )
        self.assertEqual(response.text, "export const ready = true;")

    async def test_python_and_native_execution_apis_are_absent_in_credential_process(
        self,
    ):
        async with AsyncClient(
            transport=ASGITransport(app=self.app), base_url="http://127.0.0.1:17885"
        ) as client:
            response = await client.get("/api/v1/custom_component/update")
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json(), {"detail": "Not Found"})
            response = await client.get("/api/v1/flows/basic_examples/")
            self.assertEqual(response.json(), [])
            response = await client.get("/api/v1/auto_login")
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json(), {"detail": {"auto_login": False}})
            for path in (
                "/api/v1/build/flow/flow",
                "/api/v1/validate/code",
                "/api/v1/custom_component",
                "/api/v1/run/flow",
            ):
                response = await client.post(path, json={"code": "never executed"})
                self.assertIn(response.status_code, (404, 405), path)
            response = await client.post(
                "/api/v1/custom_component/update",
                json={"code": "raise AssertionError('never evaluate')"},
            )
            self.assertEqual(response.status_code, 403)
            self.assertIn("Custom component", response.json()["detail"])
            response = await client.post(
                "/api/v2/workflows", json={"code": "never executed"}
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(
                response.json(), {"detail": {"code": "private_request_refused"}}
            )
            self.stack[3].return_value.execute.assert_not_called()
        self.assertIs(
            self.app.state.laomedo_provider.executor, self.stack[3].return_value
        )
        self.assertFalse(hasattr(self.app.state, "laomedo_assistant"))

    @asynccontextmanager
    async def stored_flow(self):
        yield SimpleNamespace(get=AsyncMock(return_value=self.flow))

    async def test_config_reports_fixed_catalog_without_changing_other_native_settings(
        self,
    ):
        native = Mock()
        native.model_dump.return_value = {
            "allow_custom_components": True,
            "auto_saving": True,
        }
        with patch(
            "langflow.api.v1.endpoints.get_config", new=AsyncMock(return_value=native)
        ):
            result = await ProviderBrowserRoutes(
                self.catalog, self.policy
            ).configuration(user=object())
        self.assertEqual(
            result, {"allow_custom_components": False, "auto_saving": True}
        )

    async def test_existing_filesystem_flow_cannot_trigger_native_storage_write(self):
        from fastapi import HTTPException
        from uuid import uuid4
        from langflow.services.database.models.flow.model import Flow

        owner, identifier = uuid4(), uuid4()
        self.flow = Flow(
            id=identifier, user_id=owner, name="Managed flow", fs_path="managed.json"
        )
        self.policy.authorize.side_effect = None
        self.policy.authorize.return_value = object()
        request = await self.request({"name": "Edited name"})
        request.scope["path_params"] = {"flow_id": str(identifier)}
        with patch("langflow.services.deps.session_scope", new=self.stored_flow):
            with self.assertRaises(HTTPException):
                await ProviderBrowserRoutes(self.catalog, self.policy).admit_flow_write(
                    request, SimpleNamespace(id=owner)
                )

    async def request(self, payload):
        body = json.dumps(payload).encode()

        async def receive():
            return {"type": "http.request", "body": body}

        return Request(
            {
                "type": "http",
                "method": "PATCH",
                "path": "/api/v1/flows/fixture",
                "headers": [(b"content-type", b"application/json")],
            },
            receive=receive,
        )

    async def test_flow_writes_cannot_import_custom_code_or_enable_host_publication(
        self,
    ):
        from fastapi import HTTPException

        source = "raise AssertionError('must not execute')"
        catalog = GitHubGraphCatalog.capture(
            {"io": {"TextInput": {"template": {"code": {"value": source}}}}}
        )
        boundary = ProviderBrowserRoutes(
            SimpleNamespace(admission=catalog), self.policy
        )
        self.policy.authorize.side_effect = None
        self.policy.authorize.return_value = object()
        graph = {
            "nodes": [
                {
                    "id": "text",
                    "data": {
                        "id": "text",
                        "type": "TextInput",
                        "node": {"template": {"code": {"value": source}}},
                    },
                }
            ],
            "edges": [],
        }
        await boundary.admit_flow_write(await self.request({"data": graph}))
        graph["nodes"][0]["data"]["node"]["template"]["mcp_server"] = {
            "value": {
                "name": "fixture-server",
                "config": {"headers": {"Authorization": "fixture-only"}},
            }
        }
        with self.assertRaises(HTTPException):
            await boundary.admit_flow_write(await self.request({"data": graph}))
        graph["nodes"][0]["data"]["node"]["template"].pop("mcp_server")
        graph["nodes"][0]["data"]["node"]["template"]["code"]["value"] += "\n# forged"
        with self.assertRaises(HTTPException):
            await boundary.admit_flow_write(await self.request({"data": graph}))
        for field in (
            "fs_path",
            "mcp_enabled",
            "a2a_enabled",
            "webhook",
            "is_component",
            "endpoint_name",
        ):
            with self.subTest(field=field), self.assertRaises(HTTPException):
                await boundary.admit_flow_write(
                    await self.request({field: "unexpected"})
                )
