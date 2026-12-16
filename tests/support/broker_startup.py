"""Exercise real native broker identity services in a disposable child runtime."""

import asyncio
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import json
import sys

from httpx import ASGITransport, AsyncClient

from laomedo.integrations.langflow.authentication.broker import PrivateBrokerRuntime
from laomedo.integrations.langflow.authentication.settings import PrivateBrowserSettings
from laomedo.integrations.langflow.local_profiles.runtime import LocalProfileRuntime


class BrokerStartupCheck:
    """Check native auth/lease composition without a listener or provider calls."""

    def __init__(self):
        """Start with a fixed diagnostic phase that contains no runtime data."""
        self.phase = "app_construction"

    @staticmethod
    def route_paths(app):
        """Inspect the full real runtime inventory, including native lazy routers."""
        paths = set()
        pending = list(app.routes)
        while pending:
            route = pending.pop()
            candidates = getattr(route, "effective_candidates", None)
            if candidates is not None:
                pending.extend(candidates())
            else:
                paths.add(route.path)
        return paths

    def create_app(self, root, origin):
        """Construct the credential-only factory from explicit disposable settings."""
        return PrivateBrokerRuntime(
            LocalProfileRuntime(root),
            PrivateBrowserSettings(
                origin=origin,
                runtime_root=root / "private-github",
                public_roots=(root / "registry",),
            ),
        ).create_app()

    def expected_paths(self):
        """Pin the credential broker's supported API inventory."""
        return {
            "/api/v1/login",
            "/api/v1/refresh",
            "/api/v1/logout",
            "/api/v1/session",
            "/api/v1/users/whoami",
            "/api/v1/laomedo/profile-mode",
            "/api/v1/laomedo/profiles",
            "/api/v1/laomedo/provider-connections",
            "/api/v1/laomedo/provider-connections/graphs/{flow_id}",
            "/api/v1/laomedo/provider-connections/graphs/{flow_id}/limits/{connection_id}",
            "/api/v1/laomedo/provider-connections/limits/{connection_id}",
            "/api/v1/laomedo/provider-connections/attempts",
            "/api/v1/laomedo/provider-connections/opencode-go",
            "/api/v1/laomedo/provider-connections/claude/attempts/{attempt_id}",
            "/api/v1/laomedo/provider-connections/claude/attempts/{attempt_id}/code",
            "/api/v1/laomedo/provider-connections/codex/attempts/{attempt_id}",
            "/api/v1/laomedo/provider-connections/codex/attempts/{attempt_id}/confirm",
            "/api/v1/laomedo/provider-connections/{connection_id}/disconnect",
            "/api/v1/laomedo/provider-connections/{connection_id}/cleanup",
            "/api/v1/laomedo/provider-connections/attempts/{attempt_id}",
            "/api/v1/laomedo/provider-connections/attempts/{attempt_id}/cancel",
            "/api/v1/laomedo/private-session",
            "/api/v1/laomedo/github-connections-capability",
            "/api/v1/laomedo/github-connections",
            "/api/v1/laomedo/github-connections/{action}",
            "/api/v1/laomedo/github-connections/callback",
            "/api/v1/laomedo/github-connections/app-registration/callback",
            "/api/v1/laomedo/private-skills/{action}",
            "/api/v1/laomedo/private-github-nodes/{action}",
        }

    def verify_routes(self, app):
        """No unapproved native API may enter the credential-only application."""
        assert (
            self.route_paths(app) == self.expected_paths()
        ), "broker runtime installed an unexpected endpoint"

    async def verify_browser(self, client, csrf):
        """Native graph and auto-login routes stay absent in credential-only mode."""
        self.phase = "native_endpoint_exclusion"
        response = await client.get("/api/v1/auto_login")
        assert response.status_code == 404, "native auto-login entered broker"
        for path in ("/api/v2/workflows", "/api/v1/custom_component/update"):
            response = await client.post(path, json={})
            assert response.status_code == 404, "graph endpoint entered broker"

    async def run(self):
        """Create one synthetic profile, sign in, read custody status and sign out."""
        root = Path(os.environ["LAOMEDO_LOCAL_PROFILE_RUNTIME"])
        origin = "http://127.0.0.1:27889"
        app = self.create_app(root, origin)
        self.phase = "native_service_startup"
        async with app.router.lifespan_context(app):
            self.phase = "route_inventory"
            self.verify_routes(app)
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url=origin,
                headers={"origin": origin, "sec-fetch-site": "same-origin"},
            ) as client:
                self.phase = "profile_creation"
                response = await client.post(
                    "/api/v1/laomedo/profiles",
                    json={
                        "name": "Broker fixture",
                        "pin": "123456",
                        "confirmation": "123456",
                    },
                )
                assert response.status_code == 201, "profile creation failed"
                self.phase = "native_login"
                response = await client.post(
                    "/api/v1/login",
                    data={"username": "Broker fixture", "password": "123456"},
                )
                assert response.status_code == 200, "native login failed"
                self.phase = "private_lease"
                response = await client.get("/api/v1/laomedo/private-session")
                assert response.status_code == 200, "private lease unavailable"
                assert response.json().get("ready") is True, "private lease not ready"
                csrf = response.json()["csrf_token"]
                self.phase = "connection_inventory"
                response = await client.get("/api/v1/laomedo/github-connections")
                assert response.status_code == 200, "empty connection inventory failed"
                await self.verify_browser(client, csrf)
                self.phase = "native_logout"
                response = await client.post("/api/v1/logout")
                assert response.status_code == 200, "native logout failed"
                response = await client.get("/api/v1/laomedo/private-session")
                assert response.status_code != 200, "logout retained private admission"


class ProviderBrokerStartupCheck(BrokerStartupCheck):
    """Real native identity and data-only canvas APIs, without worker/model calls."""

    def create_app(self, root, origin):
        from laomedo.integrations.langflow.authentication.provider import (
            ProviderBrokerRuntime,
        )
        from laomedo.integrations.langflow.execution.providers.settings import (
            ProviderAppSettings,
        )
        from laomedo.integrations.langflow.execution.worker.settings import (
            GraphWorkerSettings,
        )

        frontend = root.parent / "frontend"
        frontend.mkdir(exist_ok=True)
        (frontend / "assets").mkdir(exist_ok=True)
        (frontend / "index.html").write_text(
            "<html>Broker fixture</html>", encoding="utf-8"
        )
        components = Path(__file__).resolve().parents[2] / "components"
        return ProviderBrokerRuntime(
            LocalProfileRuntime(root),
            PrivateBrowserSettings(
                origin=origin,
                runtime_root=root / "private-github",
                public_roots=(root / "registry", frontend),
            ),
            ProviderAppSettings(
                components=components,
                frontend=frontend,
                worker=GraphWorkerSettings(
                    image_id="sha256:" + "a" * 64, lease_state=root / "worker-lease"
                ),
            ),
        ).create_app()

    def expected_paths(self):
        return super().expected_paths() | {
            "/api/v1/all",
            "/api/v1/config",
            "/api/v1/custom_component/update",
            "/api/v1/version",
            "/api/v1/auto_login",
            "/api/v1/flows/basic_examples/",
            "/api/v1/flows",
            "/api/v1/flows/",
            "/api/v1/flows/{flow_id}",
            "/api/v1/folders/",
            "/api/v1/projects/",
            "/api/v1/projects/{project_id}",
            "/api/v1/monitor/builds",
            "/api/v1/monitor/messages",
            "/api/v1/monitor/messages/sessions",
            "/api/v1/monitor/traces",
            "/api/v1/monitor/traces/{trace_id}",
            "/api/v2/workflows",
            "/api/v2/workflows/prepare",
            "/api/v2/workflows/stop",
            "/api/v1/laomedo/agent-executions/{flow}",
            "/api/v1/laomedo/agent-executions/{flow}/{node}/{run}",
            "/api/v1/laomedo/agent-activity/{flow}/{node}",
            "/api/v1/laomedo/agent-activity/{flow}/{node}/{run}",
            "/api/{unknown:path}",
            "/api/{_path:path}",
        }

    def verify_routes(self, app):
        paths = self.route_paths(app)
        actual = {
            path
            for path in paths
            if path.startswith("/api/") or path == "/auth/callback"
        }
        assert (
            actual == self.expected_paths()
        ), "curated broker installed an unexpected API"
        assert "/health" in paths, "curated readiness is absent"

    async def verify_browser(self, client, csrf):
        self.phase = "curated_endpoint_exclusion"
        assert (await client.get("/api/v1/auto_login")).status_code == 403
        for path in (
            "/api/v1/build/flow/flow",
            "/api/v1/validate/code",
            "/api/v1/run/flow",
        ):
            assert (
                await client.post(path, json={})
            ).status_code == 404, "native execution entered broker"
        assert (
            await client.post("/api/v1/custom_component/update", json={})
        ).status_code == 403
        self.phase = "curated_metadata"
        response = await client.get("/api/v1/all")
        assert response.status_code == 200 and isinstance(
            response.json(), dict
        ), "curated metadata unavailable"
        self.phase = "flow_csrf_refusal"
        response = await client.post("/api/v1/flows/", json={"name": "Native fixture"})
        assert response.status_code == 403, "flow write lacked private CSRF"
        self.phase = "native_flow_creation"
        proof = {"X-Laomedo-CSRF": csrf}
        response = await client.post(
            "/api/v1/flows/",
            headers=proof,
            json={"name": "Native fixture", "data": None},
        )
        if response.status_code != 201:
            self.phase = {
                403: "native_flow_forbidden",
                404: "native_flow_destination_missing",
                422: "native_flow_invalid_input",
                500: "native_flow_backend_failure",
            }.get(response.status_code, "native_flow_unexpected_status")
            detail = response.json().get("detail")
            if (
                isinstance(detail, dict)
                and detail.get("code") == "assistant_input_invalid"
            ):
                self.phase = "native_flow_admission_refused"
            raise AssertionError("native flow creation failed")
        identifier = response.json()["id"]
        self.flow_id = identifier
        self.phase = "native_project_list"
        response = await client.get("/api/v1/folders/", follow_redirects=True)
        assert response.status_code == 200 and len(response.json()) == 1
        project = response.json()[0]["id"]
        assert response.json()[0].get("auth_settings") is None
        self.phase = "native_project_detail"
        response = await client.get("/api/v1/projects/" + project)
        assert (
            response.status_code == 200 and response.json().get("auth_settings") is None
        )
        self.phase = "native_project_mutation_refusal"
        assert (
            await client.post("/api/v1/projects/", headers=proof, json={})
        ).status_code == 404
        self.phase = "native_flow_read_update"
        assert (await client.get("/api/v1/flows/" + identifier)).status_code == 200
        response = await client.patch(
            "/api/v1/flows/" + identifier,
            headers=proof,
            json={"name": "Updated native fixture"},
        )
        assert (
            response.status_code == 200
            and response.json()["name"] == "Updated native fixture"
        ), "native flow update failed"
        self.phase = "foreign_profile_isolation"
        response = await client.post(
            "/api/v1/laomedo/profiles",
            json={"name": "Other fixture", "pin": "123456", "confirmation": "123456"},
        )
        assert response.status_code == 201
        assert (
            await client.post(
                "/api/v1/login",
                data={"username": "Other fixture", "password": "123456"},
            )
        ).status_code == 200
        assert (
            await client.get("/api/v1/flows/" + identifier)
        ).status_code == 404, "foreign profile read another owner's flow"
        assert (await client.get("/api/v1/projects/" + project)).status_code == 404

    async def run(self):
        """Verify native migrations/HTTP behavior, physical persistence and restart."""
        await super().run()
        root = Path(os.environ["LAOMEDO_LOCAL_PROFILE_RUNTIME"])
        self.phase = "physical_storage_separation"
        with (
            closing(sqlite3.connect(root / "langflow" / "flow.db")) as identity,
            closing(sqlite3.connect(root / "operations" / "flow.db")) as operations,
        ):
            assert identity.execute("SELECT COUNT(*) FROM flow").fetchone()[0] == 0
            assert identity.execute("SELECT COUNT(*) FROM folder").fetchone()[0] == 0
            tables = {
                row[0]
                for row in operations.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table'"
                )
            }
            assert "user" not in tables and "apikey" not in tables
            assert "authz_audit_log" not in tables
            assert (
                operations.execute("SELECT name FROM flow").fetchone()[0]
                == "Updated native fixture"
            )
        self.phase = "same_storage_restart"
        origin = "http://127.0.0.1:27889"
        app = self.create_app(root, origin)
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url=origin,
                headers={"origin": origin, "sec-fetch-site": "same-origin"},
            ) as client:
                response = await client.post(
                    "/api/v1/login",
                    data={"username": "Broker fixture", "password": "123456"},
                )
                assert response.status_code == 200, "persisted profile could not log in"
                response = await client.get("/api/v1/flows/" + self.flow_id)
                assert (
                    response.status_code == 200
                    and response.json()["name"] == "Updated native fixture"
                )
                assert (await client.get("/api/v1/projects/")).status_code == 200


if __name__ == "__main__":
    check = (
        ProviderBrokerStartupCheck()
        if sys.argv[1:] == ["providers"]
        else BrokerStartupCheck()
    )
    try:
        asyncio.run(check.run())
    except Exception as error:
        # Emit only our fixed phase and exception class, never native diagnostics.
        print(
            json.dumps(
                {
                    "broker_startup_phase": check.phase,
                    "error_type": type(error).__name__,
                }
            )
        )
        raise SystemExit(1) from None
