"""Exercise real native broker identity services in a disposable child runtime."""

import asyncio
from pathlib import Path
import os
import json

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

    async def run(self):
        """Create one synthetic profile, sign in, read custody status and sign out."""
        root = Path(os.environ["LAOMEDO_LOCAL_PROFILE_RUNTIME"])
        origin = "http://127.0.0.1:27889"
        app = PrivateBrokerRuntime(
            LocalProfileRuntime(root),
            PrivateBrowserSettings(
                origin=origin,
                runtime_root=root / "private-github",
                public_roots=(root / "registry",),
            ),
        ).create_app()
        self.phase = "route_inventory"
        assert self.route_paths(app) == {
            "/api/v1/login",
            "/api/v1/refresh",
            "/api/v1/logout",
            "/api/v1/session",
            "/api/v1/users/whoami",
            "/api/v1/laomedo/profile-mode",
            "/api/v1/laomedo/profiles",
            "/api/v1/laomedo/provider-connections",
            "/api/v1/laomedo/provider-connections/graphs/{flow_id}",
            "/api/v1/laomedo/provider-connections/attempts",
            "/api/v1/laomedo/provider-connections/opencode-go",
            "/api/v1/laomedo/provider-connections/claude/attempts/{attempt_id}",
            "/api/v1/laomedo/provider-connections/claude/attempts/{attempt_id}/code",
            "/api/v1/laomedo/provider-connections/{connection_id}/disconnect",
            "/api/v1/laomedo/provider-connections/{connection_id}/cleanup",
            "/api/v1/laomedo/provider-connections/attempts/{attempt_id}",
            "/api/v1/laomedo/provider-connections/attempts/{attempt_id}/cancel",
            "/auth/callback",
            "/api/v1/laomedo/private-session",
            "/api/v1/laomedo/github-connections-capability",
            "/api/v1/laomedo/github-connections",
            "/api/v1/laomedo/github-connections/{action}",
            "/api/v1/laomedo/github-connections/callback",
            "/api/v1/laomedo/github-connections/app-registration/callback",
            "/api/v1/laomedo/private-skills/{action}",
            "/api/v1/laomedo/private-github-nodes/{action}",
        }, "broker runtime installed an unexpected endpoint"
        self.phase = "native_service_startup"
        async with app.router.lifespan_context(app):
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
                self.phase = "connection_inventory"
                response = await client.get("/api/v1/laomedo/github-connections")
                assert response.status_code == 200, "empty connection inventory failed"
                self.phase = "native_endpoint_exclusion"
                response = await client.get("/api/v1/auto_login")
                assert response.status_code == 404, "native auto-login entered broker"
                for path in ("/api/v2/workflows", "/api/v1/custom_component/update"):
                    response = await client.post(path, json={})
                    assert response.status_code == 404, "graph endpoint entered broker"
                self.phase = "native_logout"
                response = await client.post("/api/v1/logout")
                assert response.status_code == 200, "native logout failed"
                response = await client.get("/api/v1/laomedo/private-session")
                assert response.status_code != 200, "logout retained private admission"


if __name__ == "__main__":
    check = BrokerStartupCheck()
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
