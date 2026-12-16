"""Run approved worker writes when a saved OAuth access token expires."""

from pathlib import Path
import json
from runpy import run_path
from time import time
from types import SimpleNamespace
from uuid import UUID

from pydantic import SecretStr

import authenticated_worker_write
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_GITHUB_APPROVAL_HEADER,
)
from test_github.test_connections.test_service import GitHubConnectionServiceTests


class SyntheticRepository(GitHubConnectionServiceTests):
    """Use the archived worker graph's repository name with the test provider."""

    def provider(self, request):
        path = request.url.path.replace("/repos/owner/repo", "/repos/synthetic/private")
        return super().provider(SimpleNamespace(url=SimpleNamespace(path=path)))


class ApprovalExpiryClient:
    """Check revoked access and expiry through real prepared workflow plans."""

    def __init__(self, client, provider, connection_id):
        self.client = client
        self.provider = provider
        self.connection_id = connection_id
        self.prepared = 0
        self.revoked = 0

    async def post(self, url, **kwargs):
        response = await self.client.post(url, **kwargs)
        if url == "/api/v2/workflows/prepare" and response.status_code == 200:
            if response.json()["reference"]:
                await self.refuse_revoked_reference(
                    response.json()["reference"], **kwargs
                )
                response = await self.client.post(url, **kwargs)
                assert response.status_code == 200 and response.json()["reference"]
                current = self.provider.journal.get(
                    self.provider.owner, self.connection_id
                )
                self.provider.now = self.provider.oauth.now = (
                    current.access_expires_at + 1
                )
                self.prepared += 1
        elif url == "/api/v2/workflows":
            assert "synthetic-access" not in response.text
            assert "synthetic-refresh" not in response.text
        return response

    async def refuse_revoked_reference(self, reference, *, headers, json):
        approved = {**headers, PROVIDER_GITHUB_APPROVAL_HEADER: reference}
        self.provider.repository_status = 404
        try:
            refused = await self.client.post(
                "/api/v2/workflows", headers=approved, json=json
            )
            assert refused.status_code == 200 and "RUN_ERROR" in refused.text
            assert "RUN_FINISHED" not in refused.text
        finally:
            self.provider.repository_status = None
        replay = await self.client.post(
            "/api/v2/workflows", headers=approved, json=json
        )
        assert replay.status_code == 200 and "RUN_ERROR" in replay.text
        assert "RUN_FINISHED" not in replay.text
        self.revoked += 1


class AuthenticatedWorkerRenewal(authenticated_worker_write.AuthenticatedWriteCheck):
    """Retain the real broker and worker; substitute only upstream reads and OAuth."""

    async def verify_browser(self, client, csrf):
        self.phase = "native_saved_connection"
        fixture = SyntheticRepository()
        await fixture.asyncSetUp()
        runtime = self.runtime.private_runtime.root
        owner = None
        try:
            who = await client.get("/api/v1/users/whoami")
            assert who.status_code == 200
            owner = UUID(who.json()["id"])
            connection_service = self.runtime.executor.github_nodes.connections
            assert connection_service.journal.path == runtime / "connections.sqlite"
            fixture.service = connection_service
            fixture.journal = connection_service.journal
            fixture.vault = connection_service.vault
            fixture.owner = owner
            fixture.scope = GitHubConnectionScope(
                owner_id=owner,
                lease_binding=SecretStr("synthetic-seed-lease"),
                check=fixture.admit,
            )
            fixture.now = fixture.oauth.now = time()
            fixture.repo["full_name"] = "owner/repo"
            fixture.installation_permissions = {
                "issues": "write",
                "pull_requests": "write",
            }
            connection_service.read_client = fixture.reader
            connection_service.oauth_client = fixture.oauth
            connection_service.clock = lambda: fixture.now
            connection_id = await fixture.ready("browser")
            reference = SimpleNamespace(connection=connection_id)
            expiry = ApprovalExpiryClient(client, fixture, connection_id)
            for index, kind in enumerate(("issue", "pr"), start=1):
                original = fixture.journal.get(owner, connection_id)
                await self.verify_effect(expiry, csrf, reference, kind)
                current = fixture.journal.get(owner, connection_id)
                assert fixture.oauth.exchanges == 1
                assert (
                    fixture.oauth.refreshes
                    == expiry.prepared
                    == expiry.revoked
                    == index
                )
                assert original.generation < current.generation
                assert original.repositories == current.repositories
            print(
                json.dumps(
                    {
                        "browser_authorizations": 1,
                        "automatic_refreshes": 2,
                        "scoped_effects": 2,
                        "revoked_access_refusals": 2,
                        "stale_approval_refusals": 2,
                    }
                )
            )
        finally:
            if owner is not None:
                cleanup = run_path(
                    str(Path(__file__).with_name("saved-connection-restart.py"))
                )["clean_native_targets"]
                count = cleanup(runtime, owner, journal_name="connections.sqlite")
                print(f"Verified absence of {count} test-owned Windows vault targets")
            fixture.doCleanups()


if __name__ == "__main__":
    authenticated_worker_write.AuthenticatedWriteCheck = AuthenticatedWorkerRenewal
    authenticated_worker_write.main()
