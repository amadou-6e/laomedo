"""Lifecycle race/crash controls with real SQLite and synthetic external systems."""

import asyncio
from importlib.util import find_spec
from pathlib import Path
import tempfile
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
import unittest
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

if find_spec("httpx2") is None or find_spec("authlib") is None:
    raise unittest.SkipTest(
        "Optional private-source protocol dependencies are not installed"
    )

from httpx2 import MockTransport, Response
from pydantic import SecretStr

from laomedo.github.connections.client import GitHubReadClient
from laomedo.github.connections.errors import (
    GitHubConnectionChanged,
    GitHubConnectionAttemptExpired,
    GitHubOAuthError,
    GitHubReauthorizationRequired,
    GitHubRepositoryAccessError,
    GitHubVerificationPending,
    GitHubTokenUnsupported,
    GitHubAppPermissionsRequired,
)
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.connections.models import (
    GitHubConnectionScope,
    GitHubConnectionCredential,
    GitHubPrincipal,
)
from laomedo.github.node_runs.models import (
    GitHubNodeSelection,
    GitHubWorkerReadRequest,
)
from laomedo.github.node_runs.worker_access import GitHubWorkerReadSession
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.access import (
    GitHubNodeAccess,
    GitHubNodeReadSession,
)
from laomedo.github.transport.rest.transport import GitHubRestTransport
from laomedo.host.mediation.store import MediationStore
from test_github.response import JsonResponse
from laomedo.github.connections.service import GitHubConnectionService
from laomedo.github.connections.provisioning import GitHubAppProvisioner
from laomedo.github.connections.settings import (
    GITHUB_CALLBACK_PATH,
    GITHUB_PROVISION_CALLBACK_PATH,
)
from laomedo.host.credentials.github.errors import GitHubVaultError
from test_github.test_connections.fixtures import (
    ConnectionOAuthFactory,
    ConnectionVaultFixture,
)


class GitHubConnectionServiceTests(unittest.IsolatedAsyncioTestCase):
    """No real credentials, OAuth, vault or GitHub acceptance is claimed here."""

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.journal = GitHubConnectionJournal(
            Path(self.directory.name) / "connections.sqlite"
        )
        self.vault, self.oauth = ConnectionVaultFixture(), ConnectionOAuthFactory()
        self.now = 1000.0
        self.active = True
        self.owner = uuid4()
        self.scope = GitHubConnectionScope(
            owner_id=self.owner, lease_binding=SecretStr("lease-one"), check=self.admit
        )
        self.user = {"id": 123, "login": "synthetic"}
        self.repo = {"id": 456, "full_name": "synthetic/private", "private": True}
        self.requests = []
        self.branch_hook = None
        self.provider_status = None
        self.repository_status = None
        self.installation_permissions = None
        self.installation_hook = None
        self.service = self.new_service()

    async def admit(self):
        """Represent a trusted request-bound upstream/lease revalidation callback."""
        if not self.active:
            raise PermissionError("synthetic session revoked")

    def provider(self, request):
        self.requests.append(request.url.path)
        if self.provider_status is not None:
            return Response(self.provider_status)
        if (
            self.repository_status is not None
            and request.url.path == "/repos/synthetic/private"
        ):
            return Response(
                self.repository_status,
                headers={"location": "https://elsewhere.invalid/repository"},
            )
        data = {
            "/user": self.user,
            "/user/repos": [self.repo],
            "/user/installations": {
                "total_count": 1,
                "installations": [
                    {
                        "id": 12,
                        "app_slug": "synthetic-app",
                        "suspended_at": None,
                        "permissions": self.installation_permissions,
                    }
                ],
            },
            "/user/installations/12/repositories": {
                "total_count": 1,
                "repositories": [self.repo],
            },
            "/repos/synthetic/private": self.repo,
            "/repos/synthetic/private/branches": [],
        }
        if request.url.path.endswith("/branches") and self.branch_hook:
            self.branch_hook()
        if request.url.path == "/user/installations" and self.installation_hook:
            self.installation_hook()
        return Response(200, json=data[request.url.path])

    def reader(self, credential):
        return GitHubReadClient(credential, transport=MockTransport(self.provider))

    def new_service(self):
        return GitHubConnectionService(
            self.journal,
            self.vault,
            callback_uri="http://127.0.0.1:17867" + GITHUB_CALLBACK_PATH,
            commit_lock=asyncio.Lock(),
            read_client=self.reader,
            oauth_client=self.oauth,
            clock=lambda: self.now,
        )

    async def token_attempt(self, connection_id=None):
        return await self.service.begin_token(
            self.scope, SecretStr("github_pat_synthetic"), connection_id
        )

    async def ready(self, mode="token"):
        if mode == "browser":
            await self.service.configure_app(
                self.scope,
                client_id="Iv1.synthetic",
                slug="synthetic-app",
                secret=SecretStr("synthetic-app-secret"),
            )
            attempt = await self.service.begin(
                self.scope, app_id=self.journal.app(self.owner).id
            )
            state = parse_qs(urlsplit(attempt["authorization_url"]).query)["state"][0]
            callback = SecretStr(
                self.service.callback_uri
                + "?"
                + urlencode({"code": "synthetic", "state": state})
            )
            attempt = await self.service.complete(self.scope, callback)
        else:
            attempt = await self.token_attempt()
        record = await self.service.confirm(
            self.scope, UUID(attempt["request_id"]), (456,)
        )
        return UUID(record["id"])

    async def test_duplicate_browser_account_cannot_replace_existing_app(self):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        app = await self.service.configure_app(
            self.scope,
            client_id="Iv1.other",
            slug="synthetic-app",
            secret=SecretStr("other-secret"),
        )
        attempt = await self.service.begin(self.scope, app_id=UUID(app["id"]))
        state = parse_qs(urlsplit(attempt["authorization_url"]).query)["state"][0]
        callback = SecretStr(
            self.service.callback_uri
            + "?"
            + urlencode({"code": "synthetic", "state": state})
        )
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.complete(self.scope, callback)
        self.assertEqual(self.journal.get(self.owner, connection_id), original)

    async def test_duplicate_token_cannot_change_browser_connection_mode(self):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        with self.assertRaises(GitHubConnectionChanged):
            await self.token_attempt()
        self.assertEqual(self.journal.get(self.owner, connection_id), original)

    async def test_registration_for_existing_account_keeps_original_app_and_custody(
        self,
    ):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        custody = dict(self.vault.values)
        client = SimpleNamespace(
            convert=AsyncMock(
                return_value={
                    "client_id": "Iv1.other",
                    "client_secret": "other-secret",
                    "slug": "other-app",
                    "owner": GitHubPrincipal(id=123, login="synthetic"),
                }
            )
        )
        provisioner = GitHubAppProvisioner(
            self.service, client_factory=lambda: client, clock=lambda: self.now
        )
        manifest = await provisioner.begin(self.scope)
        state = parse_qs(urlsplit(manifest["action"]).query)["state"][0]
        callback = SecretStr(
            "http://127.0.0.1:17867"
            + GITHUB_PROVISION_CALLBACK_PATH
            + "?"
            + urlencode({"code": "synthetic", "state": state})
        )
        destination = await provisioner.complete(self.scope, callback)
        self.assertEqual(
            parse_qs(urlsplit(destination).query)["connection"], [str(connection_id)]
        )
        self.assertEqual(self.journal.get(self.owner, connection_id), original)
        self.assertEqual(self.vault.values, custody)
        self.assertEqual(len(self.journal.apps(self.owner)), 1)

    async def test_inventory_reinspection_updates_candidates_without_consent_or_custody(
        self,
    ):
        connection_id = await self.ready("browser")
        before = self.journal.get(self.owner, connection_id)
        attempt = await self.service.edit(self.scope, connection_id)
        request_id = UUID(attempt["request_id"])
        custody = dict(self.vault.values)
        exchanges = self.oauth.exchanges
        self.repo = {"id": 789, "full_name": "synthetic/another", "private": True}
        updated = await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(updated["mode"], "browser")
        self.assertEqual(updated["inventory"]["repositories"][0]["id"], 789)
        self.assertEqual(self.vault.values, custody)
        self.assertEqual(self.oauth.exchanges, exchanges)
        self.assertEqual(self.journal.get(self.owner, connection_id), before)
        self.assertEqual(updated["expires_at"], attempt["expires_at"])

    async def test_inventory_reinspection_rejects_principal_change_without_replacing_candidates(
        self,
    ):
        connection_id = await self.ready("browser")
        attempt = await self.service.edit(self.scope, connection_id)
        request_id = UUID(attempt["request_id"])
        before = self.service.pending[request_id]
        self.user = {"id": 999, "login": "other"}
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(self.service.pending[request_id], before)

    async def test_inventory_reinspection_fences_expiry_lease_and_saved_generation(
        self,
    ):
        connection_id = await self.ready("browser")
        attempt = await self.service.edit(self.scope, connection_id)
        request_id = UUID(attempt["request_id"])
        before = self.service.pending[request_id]
        other = self.scope.model_copy(update={"lease_binding": SecretStr("other")})
        requests = len(self.requests)
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.inspect_inventory(other, request_id)
        self.assertEqual(len(self.requests), requests)
        self.now = attempt["expires_at"]
        with self.assertRaises(GitHubConnectionAttemptExpired):
            await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(len(self.requests), requests)
        self.now = 1000.0
        record = self.journal.get(self.owner, connection_id)
        self.journal.disconnect(self.owner, connection_id, record.generation)
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(self.service.pending[request_id], before)

    async def test_inventory_reinspection_rejects_token_and_authorization_stages(self):
        token = await self.token_attempt()
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.inspect_inventory(self.scope, UUID(token["request_id"]))
        await self.service.configure_app(
            self.scope,
            client_id="Iv1.synthetic",
            slug="synthetic-app",
            secret=SecretStr("synthetic"),
        )
        browser = await self.service.begin(
            self.scope, app_id=self.journal.app(self.owner).id
        )
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.inspect_inventory(
                self.scope, UUID(browser["request_id"])
            )

    async def test_reconnect_keeps_its_private_app_after_another_account_is_configured(
        self,
    ):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        newer = await self.service.configure_app(
            self.scope,
            client_id="Iv1.second",
            slug="second-private-app",
            secret=SecretStr("second-secret"),
            principal=GitHubPrincipal(id=999, login="second"),
        )
        attempt = await self.service.begin(self.scope, connection_id)
        pending = self.service.pending[UUID(attempt["request_id"])]
        self.assertEqual(pending.app_id, original.app_id)
        self.assertFalse(attempt["onboarding"])
        second = await self.service.begin(self.scope, app_id=UUID(newer["id"]))
        self.assertEqual(
            self.service.pending[UUID(second["request_id"])].expected_principal_id, 999
        )
        state = parse_qs(urlsplit(second["authorization_url"]).query)["state"][0]
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.service.complete(
                self.scope,
                SecretStr(
                    self.service.callback_uri
                    + "?"
                    + urlencode({"code": "synthetic", "state": state})
                ),
            )
        self.assertEqual(self.journal.get(self.owner, connection_id), original)

    async def test_pending_installation_slug_remains_bound_to_original_app_version(
        self,
    ):
        connection_id = await self.ready("browser")
        attempt = await self.service.edit(self.scope, connection_id)
        request_id = UUID(attempt["request_id"])
        app_id = self.service.pending[request_id].app_id
        await self.service.configure_app(
            self.scope,
            client_id="Iv1.newer",
            slug="newer-app",
            secret=SecretStr("newer-secret"),
        )
        status = await self.service.status(self.scope)
        self.assertEqual(status["app"]["slug"], "newer-app")
        self.assertEqual(status["pending"][0]["app_slug"], "synthetic-app")
        refreshed = await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(refreshed["inventory"]["repositories"][0]["id"], 456)
        self.assertEqual(self.service.pending[request_id].app_id, app_id)

    async def test_inventory_reinspection_refuses_inconsistent_candidate_custody(self):
        connection_id = await self.ready("browser")
        attempt = await self.service.edit(self.scope, connection_id)
        request_id = UUID(attempt["request_id"])
        pending = self.service.pending[request_id]
        token = GitHubConnectionCredential.from_token(SecretStr("github_pat_synthetic"))
        self.vault.values[pending.secret_reference] = token.to_vault_value()
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.inspect_inventory(self.scope, request_id)
        self.assertEqual(self.service.pending[request_id], pending)

    async def test_edit_saved_token_stages_explicit_consent_without_new_login(self):
        connection_id = await self.ready()
        before = self.journal.get(self.owner, connection_id)
        attempt = await self.service.edit(self.scope, connection_id)
        self.assertEqual(attempt["phase"], "consent")
        self.assertIsNone(attempt["authorization_url"])
        self.assertEqual(attempt["inventory"]["principal"]["id"], before.principal.id)
        self.assertEqual(self.journal.get(self.owner, connection_id), before)
        await self.service.cancel(self.scope, UUID(attempt["request_id"]))
        self.assertEqual(self.journal.get(self.owner, connection_id), before)

    async def test_edit_saved_browser_preserves_app_binding_and_commits_new_generation(
        self,
    ):
        connection_id = await self.ready("browser")
        before = self.journal.get(self.owner, connection_id)
        attempt = await self.service.edit(self.scope, connection_id)
        updated = await self.service.confirm(
            self.scope, UUID(attempt["request_id"]), (456,)
        )
        self.assertEqual(updated["generation"], before.generation + 1)
        self.assertEqual(updated["app_id"], str(before.app_id))
        self.assertEqual(updated["principal"]["id"], before.principal.id)

    async def test_edit_refuses_changed_account_without_replacing_saved_access(self):
        connection_id = await self.ready()
        before = self.journal.get(self.owner, connection_id)
        self.user = {"id": 999, "login": "another-account"}
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.service.edit(self.scope, connection_id)
        self.assertEqual(self.journal.get(self.owner, connection_id), before)

    async def test_candidates_are_not_read_consent_and_secrets_stay_excluded(self):
        attempt = await self.token_attempt()
        self.assertEqual(self.journal.list(self.owner), ())
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.service.confirm(self.scope, UUID(attempt["request_id"]), (999,))
        connection_id = UUID(
            (
                await self.service.confirm(
                    self.scope, UUID(attempt["request_id"]), (456,)
                )
            )["id"]
        )
        before = len(self.requests)
        authorization = await self.service.authorize_read(
            self.scope, connection_id, 456
        )
        self.assertEqual(len(self.requests) - before, 3)
        self.assertTrue(self.service.current(authorization))
        status = await self.service.status(self.scope)
        self.assertNotIn("github_pat_", str(status))
        self.assertEqual(status["connections"][0]["availability"], "ready")
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.service.authorize_read(self.scope, connection_id, 999)

    async def test_other_owner_or_other_browser_lease_cannot_consume_pending(self):
        attempt = await self.token_attempt()
        for owner, lease in ((uuid4(), "lease-one"), (self.owner, "lease-two")):
            other = GitHubConnectionScope(
                owner_id=owner, lease_binding=SecretStr(lease), check=self.admit
            )
            with self.assertRaises(GitHubConnectionChanged):
                await self.service.confirm(other, UUID(attempt["request_id"]), (456,))
            with self.assertRaises(GitHubConnectionChanged):
                await self.service.cancel(other, UUID(attempt["request_id"]))
        self.assertEqual(self.journal.list(self.owner), ())

    async def test_cancel_preserves_ready_and_cleans_only_provisional_custody(self):
        connection_id = await self.ready()
        old = self.journal.get(self.owner, connection_id)
        attempt = await self.token_attempt(connection_id)
        self.assertEqual(len(self.vault.values), 2)
        result = await self.service.cancel(self.scope, UUID(attempt["request_id"]))
        self.assertTrue(result["credential_cleanup_confirmed"])
        self.assertFalse(result["provider_consent_revoked"])
        self.assertEqual(self.journal.get(self.owner, connection_id), old)
        self.assertEqual(len(self.vault.values), 1)

    async def test_add_same_account_reviews_existing_and_cancel_preserves_it(self):
        """Repeated Add is a consent review, not another saved account row."""
        connection_id = await self.ready()
        before = self.journal.get(self.owner, connection_id)
        attempt = await self.token_attempt()
        self.assertEqual(attempt["connection_id"], str(connection_id))
        await self.service.cancel(self.scope, UUID(attempt["request_id"]))
        self.assertEqual(self.journal.get(self.owner, connection_id), before)
        attempt = await self.token_attempt()
        await self.service.confirm(self.scope, UUID(attempt["request_id"]), (456,))
        self.assertEqual(len(self.journal.list(self.owner)), 1)
        self.assertTrue(self.journal.current(self.owner, connection_id, 2))
        self.assertFalse(
            (await self.service.status(self.scope))["credential_cleanup_pending"]
        )
        self.assertEqual(len(self.vault.values), 1)

    async def test_saved_replacement_survives_retired_credential_cleanup_failure(self):
        """Failed removal must stay retryable without undoing the explicit Save."""
        connection_id = await self.ready()
        attempt = await self.token_attempt()
        self.vault.fail_remove = True
        await self.service.confirm(self.scope, UUID(attempt["request_id"]), (456,))
        self.assertTrue(self.journal.current(self.owner, connection_id, 2))
        self.assertTrue(
            (await self.service.status(self.scope))["credential_cleanup_pending"]
        )
        self.vault.fail_remove = False
        await self.service.cleanup(self.scope)
        self.assertEqual(len(self.vault.values), 1)

    async def test_concurrent_new_attempts_cannot_commit_duplicate_accounts(self):
        """Two pre-consent inventories cannot evade account uniqueness at commit."""
        first, second = await self.token_attempt(), await self.token_attempt()
        await self.service.confirm(self.scope, UUID(first["request_id"]), (456,))
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.confirm(self.scope, UUID(second["request_id"]), (456,))
        self.assertEqual(len(self.journal.list(self.owner)), 1)

    async def test_failed_provisional_store_retains_exact_crash_cleanup_target(self):
        self.vault.fail_store = True
        with self.assertRaises(GitHubVaultError):
            await self.token_attempt()
        self.assertEqual(self.journal.list(self.owner), ())
        self.assertEqual(len(self.vault.values), 1)
        result = await self.service.cleanup(self.scope)
        self.assertTrue(result["credential_cleanup_confirmed"])
        self.assertEqual(self.vault.values, {})

    async def test_cleanup_excludes_live_pending_secret(self):
        await self.token_attempt()
        await self.service.cleanup(self.scope)
        self.assertEqual(len(self.vault.values), 1)
        self.now += 601
        await self.service.cleanup(self.scope)
        self.assertEqual(self.vault.values, {})

    async def test_matched_expired_callback_never_exchanges_or_changes_ready_connection(
        self,
    ):
        """Delayed account selection has an actionable outcome without replay."""
        connection_id = await self.ready("browser")
        initial_exchanges = self.oauth.exchanges
        await self.service.configure_app(
            self.scope,
            client_id="Iv1.synthetic",
            slug="synthetic-app",
            secret=SecretStr("synthetic-app-secret"),
        )
        attempt = await self.service.begin(self.scope, connection_id)
        state = parse_qs(urlsplit(attempt["authorization_url"]).query)["state"][0]
        self.now += 601
        callback = SecretStr(
            self.service.callback_uri
            + "?"
            + urlencode({"code": "synthetic", "state": state})
        )
        with self.assertRaises(GitHubConnectionAttemptExpired):
            await self.service.complete(self.scope, callback)
        self.assertEqual(self.oauth.exchanges, initial_exchanges)
        self.assertTrue(self.journal.current(self.owner, connection_id, 1))

    async def test_stale_reconnect_cannot_replace_newer_explicit_consent(self):
        connection_id = await self.ready()
        first, stale = await self.token_attempt(
            connection_id
        ), await self.token_attempt(connection_id)
        await self.service.confirm(self.scope, UUID(first["request_id"]), (456,))
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.confirm(self.scope, UUID(stale["request_id"]), (456,))
        self.assertTrue(self.journal.current(self.owner, connection_id, 2))

    async def test_reconnect_wrong_account_keeps_previous_ready(self):
        connection_id = await self.ready()
        old = self.journal.get(self.owner, connection_id)
        self.user["id"] = 999
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.token_attempt(connection_id)
        self.assertEqual(self.journal.get(self.owner, connection_id), old)

    async def test_logout_during_verification_prevents_commit(self):
        attempt = await self.token_attempt()
        self.branch_hook = lambda: setattr(self, "active", False)
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.scope, UUID(attempt["request_id"]), (456,))
        self.assertEqual(self.journal.list(self.owner), ())

    async def test_disconnect_fences_before_failed_deletion_and_cleanup_retry(self):
        connection_id = await self.ready()
        authorization = await self.service.authorize_read(
            self.scope, connection_id, 456
        )
        self.vault.before_remove = lambda _: self.assertFalse(
            self.service.current(authorization)
        )
        self.vault.fail_remove = True
        result = await self.service.disconnect(self.scope, connection_id, 1)
        self.assertTrue(result["disconnected"])
        self.assertFalse(result["credential_cleanup_confirmed"])
        self.assertFalse(result["provider_consent_revoked"])
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.authorize_read(self.scope, connection_id, 456)
        self.vault.fail_remove = False
        self.assertTrue(
            (await self.service.cleanup(self.scope))["credential_cleanup_confirmed"]
        )

    async def test_disconnect_reports_own_cleanup_separately_from_abandoned_attempt(
        self,
    ):
        """A retired unrelated reservation must not imply this disconnect failed."""
        connection_id = await self.ready()
        abandoned = self.journal.reserve_secret(self.owner, "connection", uuid4())
        self.vault.store(abandoned.id, SecretStr("synthetic-abandoned"))
        result = await self.service.disconnect(self.scope, connection_id, 1)
        self.assertTrue(result["credential_cleanup_confirmed"])
        status = await self.service.status(self.scope)
        self.assertTrue(status["credential_cleanup_pending"])
        selected = next(
            item
            for item in status["connections"]
            if item["connection"]["id"] == str(connection_id)
        )
        self.assertFalse(selected["credential_cleanup_pending"])
        self.assertIsNotNone(self.vault.load(abandoned.id))

    async def test_callback_consumed_once_and_wrong_lease_cannot_exchange(self):
        await self.service.configure_app(
            self.scope,
            client_id="Iv1.synthetic",
            slug="synthetic-app",
            secret=SecretStr("synthetic-app-secret"),
        )
        attempt = await self.service.begin(
            self.scope, app_id=self.journal.app(self.owner).id
        )
        state = parse_qs(urlsplit(attempt["authorization_url"]).query)["state"][0]
        callback = SecretStr(
            self.service.callback_uri
            + "?"
            + urlencode({"code": "synthetic", "state": state})
        )
        other = GitHubConnectionScope(
            owner_id=self.owner, lease_binding=SecretStr("different"), check=self.admit
        )
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.complete(other, callback)
        self.assertEqual(self.oauth.exchanges, 0)
        await self.service.complete(self.scope, callback)
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.complete(self.scope, callback)
        self.assertEqual(self.oauth.exchanges, 1)

    async def test_uncertain_refresh_stays_fenced_after_restart_and_is_not_replayed(
        self,
    ):
        connection_id = await self.ready("browser")
        self.oauth.fail_refresh = True
        with self.assertRaises(GitHubOAuthError):
            await self.service.refresh(self.scope, connection_id)
        restored = self.new_service()
        with self.assertRaises(GitHubReauthorizationRequired):
            await restored.refresh(self.scope, connection_id)
        self.assertEqual(self.oauth.refreshes, 1)
        self.assertEqual(
            self.journal.get(self.owner, connection_id).state,
            "reauthorization_required",
        )

    async def test_successful_refresh_fences_old_reads_and_preserves_consent(self):
        connection_id = await self.ready("browser")
        authorization = await self.service.authorize_read(
            self.scope, connection_id, 456
        )
        record = await self.service.refresh(self.scope, connection_id)
        self.assertGreater(record["generation"], authorization.generation)
        self.assertEqual(record["repositories"][0]["id"], 456)
        self.assertFalse(self.service.current(authorization))

    async def test_running_job_survives_proven_refresh_but_not_disconnect(self):
        connection_id = await self.ready("browser")
        record = self.journal.get(self.owner, connection_id)
        authority = GitHubRunAuthority(self.service)
        graph = {"nodes": [{"id": "pr-1"}], "edges": []}
        selection = GitHubNodeSelection(
            vertex_id="pr-1",
            kind="pr",
            connection_id=connection_id,
            repository=record.repositories[0],
            number=12,
            operations=("modify",),
        )
        flow, job = uuid4(), uuid4()
        reference, _ = await authority.prepare(self.scope, flow, graph, [selection])
        await authority.admit(
            reference,
            self.scope,
            flow_id=flow,
            graph=graph,
            selections=(selection,),
            job_id=job,
            approved=True,
        )
        job_deadline = authority.clock() + 60.0
        capability = authority.issue_worker(job, deadline=job_deadline)
        worker_request = GitHubWorkerReadRequest(
            job_id=job, vertex_id="pr-1", labels=[], state="open"
        )
        worker_read = GitHubWorkerReadSession(authority, capability, worker_request)
        worker_scope = (await worker_read.authorize()).scope
        original, _ = await authority.resolve_worker(
            capability, job_id=job, vertex_id="pr-1"
        )
        credential_read = GitHubNodeReadSession(
            self.service, worker_scope, original, loop=asyncio.get_running_loop()
        )
        # Exercise the real commit lock and credential callback: a worker scope
        # that recursively calls authorize_read deadlocks here.
        token = await asyncio.wait_for(credential_read.credential(), timeout=2)
        self.assertTrue(token)
        authority.revoke_worker(job)
        with self.assertRaises(GitHubNodeAuthorizationError):
            await asyncio.wait_for(credential_read.credential(), timeout=2)
        capability = authority.issue_worker(job, deadline=job_deadline)
        for _ in range(2):
            await self.service.refresh(self.scope, connection_id)
            authorization, _ = await authority.resolve_worker(
                capability,
                job_id=job,
                vertex_id="pr-1",
            )
            self.assertTrue(
                self.service.run_generation_current(
                    self.owner, connection_id, record.generation, record.repositories[0]
                )
            )
            self.assertGreater(authorization.generation, record.generation)
        # Metadata alone after restart cannot reconstruct the refresh proof.
        self.assertFalse(
            self.new_service().run_generation_current(
                self.owner, connection_id, record.generation, record.repositories[0]
            )
        )
        current = self.journal.get(self.owner, connection_id)
        await self.service.disconnect(self.scope, connection_id, current.generation)
        with self.assertRaises(
            (GitHubNodeAuthorizationError, GitHubReauthorizationRequired)
        ):
            await authority.resolve_worker(
                capability,
                job_id=job,
                vertex_id="pr-1",
            )

    async def test_recovered_verification_cannot_restore_admitted_job_continuity(self):
        connection_id = await self.ready("browser")
        record = self.journal.get(self.owner, connection_id)
        authority = GitHubRunAuthority(self.service)
        graph = {"nodes": [{"id": "pr-1"}], "edges": []}
        selection = GitHubNodeSelection(
            vertex_id="pr-1",
            kind="pr",
            connection_id=connection_id,
            repository=record.repositories[0],
            number=12,
        )
        flow, job = uuid4(), uuid4()
        reference, _ = await authority.prepare(self.scope, flow, graph, [selection])
        await authority.admit(
            reference,
            self.scope,
            flow_id=flow,
            graph=graph,
            selections=(selection,),
            job_id=job,
            approved=True,
        )
        capability = authority.issue_worker(job, deadline=authority.clock() + 60)
        self.provider_status = 503
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        pending = self.journal.get(self.owner, connection_id)
        self.provider_status = None
        result = await self.service.verify(
            self.scope, connection_id, pending.generation
        )
        self.assertEqual(result["state"], "ready")
        self.assertFalse(
            self.service.run_generation_current(
                self.owner, connection_id, record.generation, record.repositories[0]
            )
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await authority.resolve_worker(capability, job_id=job, vertex_id="pr-1")

    async def test_same_account_same_repository_reconsent_breaks_refresh_continuity(
        self,
    ):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        await self.service.refresh(self.scope, connection_id)
        attempt = await self.service.edit(self.scope, connection_id)
        await self.service.confirm(self.scope, UUID(attempt["request_id"]), (456,))
        await self.service.refresh(self.scope, connection_id)
        self.assertFalse(
            self.service.run_generation_current(
                self.owner, connection_id, original.generation, original.repositories[0]
            )
        )

    def node_transport(self, repository, supplier):
        """Exercise the actual REST transport with an explicitly synthetic provider."""
        return GitHubRestTransport(repository, supplier, opener=self)

    def open(self, call, timeout=15):
        """Return bounded synthetic JSON; every provider request must use selected custody."""
        self.assertEqual(call.get_method(), "GET")
        self.assertEqual(
            call.get_header("Authorization"), "Bearer github_pat_synthetic"
        )
        path = urlsplit(call.full_url).path
        self.node_requests.append(path)
        if path.endswith("/labels"):
            return JsonResponse([{"name": "backend"}])
        issue = dict(
            number=12,
            title="Private target",
            body="Private body",
            state="open",
            node_id="synthetic-node",
            labels=[{"name": "backend"}],
            updated_at="2026-11-16T12:00:00Z",
        )
        if "/pulls" in path:
            issue.update(
                html_url="https://github.com/synthetic/private/pull/12",
                draft=True,
                merged_at=None,
                head={
                    "ref": "topic",
                    "sha": "a" * 40,
                    "repo": {"full_name": "synthetic/private"},
                },
                base={"ref": "main", "repo": {"full_name": "synthetic/private"}},
            )
        else:
            issue.update(
                html_url="https://github.com/synthetic/private/issues/12",
                repository_url="https://api.github.com/repos/synthetic/private",
            )
        return JsonResponse([issue] if path.endswith(("/issues", "/pulls")) else issue)

    async def test_selected_account_browser_reads_reuse_issue_pr_gateways_and_never_grant_writes(
        self,
    ):
        connection_id = await self.ready()
        self.node_requests = []
        mediation = MediationStore(Path(self.directory.name) / "node-effects.sqlite")
        access = GitHubNodeAccess(
            self.service, mediation, transport=self.node_transport
        )
        runner = AsyncMock(wraps=asyncio.to_thread)
        for kind, resource in (("issue", "issues"), ("pr", "prs")):
            discovery = await access.read(
                self.scope,
                connection_id,
                kind=kind,
                action="discover",
                repository_url="https://github.com/synthetic/private",
                labels=["backend"],
                state="open",
            )
            self.assertEqual(discovery.payload[resource][0]["number"], 12)
            result = await access.read(
                self.scope,
                connection_id,
                kind=kind,
                action="inspect",
                repository_url="https://github.com/synthetic/private",
                labels=["backend"],
                state="open",
                number=12,
                run_in_thread=runner,
            )
            self.assertEqual(result.payload[kind]["body"], "Private body")
            self.assertEqual(result.payload["operation"]["status"], "not_requested")
            self.assertNotIn("github_pat", result.model_dump_json())
        self.assertEqual(runner.await_count, 2)
        self.assertTrue(self.node_requests)
        with self.assertRaises(GitHubNodeAuthorizationError):
            access.refuse_grant("any-reference")

    async def test_browser_read_wrong_owner_account_repo_and_write_actions_do_not_dispatch(
        self,
    ):
        connection_id = await self.ready()
        self.node_requests = []
        access = GitHubNodeAccess(
            self.service,
            MediationStore(Path(self.directory.name) / "node-effects.sqlite"),
            transport=self.node_transport,
        )
        values = dict(
            kind="pr",
            action="discover",
            repository_url="https://github.com/synthetic/private",
            labels=[],
            state="open",
        )
        for scope, selected, changes in (
            (self.scope, uuid4(), {}),
            (self.scope.model_copy(update={"owner_id": uuid4()}), connection_id, {}),
            (
                self.scope,
                connection_id,
                {"repository_url": "https://github.com/other/private"},
            ),
            (self.scope, connection_id, {"action": "modify"}),
        ):
            with self.assertRaises(
                (GitHubRepositoryAccessError, GitHubNodeAuthorizationError)
            ):
                await access.read(scope, selected, **{**values, **changes})
        self.assertEqual(self.node_requests, [])
        authorization = await self.service.authorize_read(
            self.scope, connection_id, 456
        )
        session = GitHubNodeReadSession(
            self.service, self.scope, authorization, loop=asyncio.get_running_loop()
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            session.token()  # Loop-thread calls must refuse rather than deadlock.
        with self.assertRaises(GitHubNodeAuthorizationError):
            await asyncio.to_thread(
                session.token, "different-connection", authorization.generation
            )

    async def test_rotated_credential_survives_unavailable_verification_and_restart(
        self,
    ):
        connection_id = await self.ready("browser")
        previous = self.journal.get(self.owner, connection_id)
        authorization = await self.service.authorize_read(
            self.scope, connection_id, 456
        )

        def unavailable():
            raise OSError("synthetic outage")

        self.branch_hook = unavailable
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        pending = self.journal.get(self.owner, connection_id)
        self.assertEqual(pending.state, "verification_pending")
        self.assertNotEqual(pending.secret_reference, previous.secret_reference)
        self.assertIsNotNone(self.vault.load(pending.secret_reference))
        await self.service.cleanup(self.scope)
        self.assertIsNotNone(self.vault.load(pending.secret_reference))
        self.assertFalse(self.service.current(authorization))
        self.assertEqual(self.oauth.refreshes, 1)
        restored = self.new_service()
        with self.assertRaises(GitHubVerificationPending):
            await restored.authorize_read(self.scope, connection_id, 456)
        with self.assertRaises(GitHubVerificationPending):
            await restored.verify(self.scope, connection_id, pending.generation)
        self.assertEqual(self.oauth.refreshes, 1)
        self.branch_hook = None
        result = await restored.verify(self.scope, connection_id, pending.generation)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(self.oauth.refreshes, 1)
        await restored.authorize_read(self.scope, connection_id, 456)

    async def test_pending_verification_remains_owner_and_generation_bound_and_disconnects(
        self,
    ):
        connection_id = await self.ready("browser")
        self.branch_hook = lambda: (_ for _ in ()).throw(OSError("synthetic outage"))
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        pending = self.journal.get(self.owner, connection_id)
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.verify(self.scope, connection_id, pending.generation - 1)
        other = GitHubConnectionScope(
            owner_id=uuid4(), lease_binding=SecretStr("other"), check=self.admit
        )
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.verify(other, connection_id, pending.generation)
        await self.service.disconnect(self.scope, connection_id, pending.generation)
        self.assertIsNone(self.vault.load(pending.secret_reference))
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.verify(self.scope, connection_id, pending.generation)

    async def test_pending_expired_refresh_requires_sign_in_without_an_exchange(self):
        connection_id = await self.ready("browser")
        self.branch_hook = lambda: (_ for _ in ()).throw(OSError("synthetic outage"))
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        pending = self.journal.get(self.owner, connection_id)
        self.now = pending.refresh_expires_at + 1
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.verify(self.scope, connection_id, pending.generation)
        self.assertEqual(self.oauth.refreshes, 1)
        self.assertEqual(
            self.journal.get(self.owner, connection_id).state,
            "reauthorization_required",
        )

    async def test_pending_expired_access_refreshes_new_token_once(self):
        connection_id = await self.ready("browser")
        self.branch_hook = lambda: (_ for _ in ()).throw(OSError("synthetic outage"))
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        pending = self.journal.get(self.owner, connection_id)
        rotated = GitHubConnectionCredential.from_vault_value(
            self.vault.load(pending.secret_reference)
        )
        self.now = pending.access_expires_at + 1
        self.oauth.now = self.now
        self.branch_hook = None
        result = await self.service.verify(
            self.scope, connection_id, pending.generation
        )
        self.assertEqual(result["state"], "ready")
        self.assertEqual(self.oauth.refreshes, 2)
        self.assertEqual(
            self.oauth.refresh_tokens[1], rotated.refresh_token.get_secret_value()
        )
        self.assertNotEqual(self.oauth.refresh_tokens[0], self.oauth.refresh_tokens[1])

    async def test_confirmed_account_change_after_rotation_requires_reauthorization(
        self,
    ):
        connection_id = await self.ready("browser")
        original = self.journal.get(self.owner, connection_id)
        self.user = {"id": 999, "login": "other"}
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.refresh(self.scope, connection_id)
        self.assertEqual(
            self.journal.get(self.owner, connection_id).state,
            "reauthorization_required",
        )
        self.assertFalse(
            self.service.run_generation_current(
                self.owner, connection_id, original.generation, original.repositories[0]
            )
        )

    async def test_moved_repository_retires_rotated_credential_without_following_redirect(
        self,
    ):
        connection_id = await self.ready("browser")
        self.repository_status = 301
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.refresh(self.scope, connection_id)
        record = self.journal.get(self.owner, connection_id)
        self.assertEqual(record.state, "reauthorization_required")
        self.assertIsNone(self.vault.load(record.secret_reference))
        self.assertNotIn("/repository", self.requests)

    async def test_temporary_repository_redirect_remains_retryable(self):
        connection_id = await self.ready("browser")
        self.repository_status = 307
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        record = self.journal.get(self.owner, connection_id)
        self.assertEqual(record.state, "verification_pending")
        self.assertIsNotNone(self.vault.load(record.secret_reference))

    async def test_missing_pending_credential_requires_sign_in(self):
        connection_id = await self.ready("browser")
        self.provider_status = 503
        with self.assertRaises(GitHubVerificationPending):
            await self.service.refresh(self.scope, connection_id)
        record = self.journal.get(self.owner, connection_id)
        self.vault.remove(record.secret_reference)
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.verify(self.scope, connection_id, record.generation)
        self.assertEqual(
            self.journal.get(self.owner, connection_id).state,
            "reauthorization_required",
        )

    async def test_unauthenticated_rotation_requires_sign_in_but_forbidden_stays_retryable(
        self,
    ):
        for status, error, state in (
            (401, GitHubReauthorizationRequired, "reauthorization_required"),
            (403, GitHubVerificationPending, "verification_pending"),
            (404, GitHubVerificationPending, "verification_pending"),
        ):
            with self.subTest(status=status):
                self.provider_status = None
                connection_id = await self.ready("browser")
                self.provider_status = status
                with self.assertRaises(error):
                    await self.service.refresh(self.scope, connection_id)
                self.assertEqual(
                    self.journal.get(self.owner, connection_id).state, state
                )
                self.provider_status = None
                record = self.journal.get(self.owner, connection_id)
                await self.service.disconnect(
                    self.scope, connection_id, record.generation
                )

    async def test_vault_failure_after_exchange_is_fenced_and_not_replayed(self):
        connection_id = await self.ready("browser")
        self.vault.fail_store = True
        with self.assertRaises(GitHubVaultError):
            await self.service.refresh(self.scope, connection_id)
        self.assertEqual(
            self.journal.get(self.owner, connection_id).state,
            "reauthorization_required",
        )
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.new_service().refresh(self.scope, connection_id)
        self.assertEqual(self.oauth.refreshes, 1)

    async def test_missing_ready_custody_is_not_reported_available_or_replaced(self):
        connection_id = await self.ready()
        self.vault.values.clear()
        status = await self.service.status(self.scope)
        self.assertEqual(status["connections"][0]["availability"], "unavailable")
        with self.assertRaises(GitHubReauthorizationRequired):
            await self.service.authorize_read(self.scope, connection_id, 456)

    async def test_unsupported_token_never_contacts_provider_or_vault(self):
        with self.assertRaises(GitHubTokenUnsupported):
            await self.service.begin_token(self.scope, SecretStr("ghp_classic"))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.values, {})

    async def test_app_operation_checks_current_installation_without_changing_consent(
        self,
    ):
        connection = await self.ready("browser")
        original = self.journal.get(self.owner, connection)
        self.installation_permissions = {"issues": "write", "pull_requests": "write"}
        for kind in ("issue", "pr"):
            proof = await self.service.authorize_operation(
                self.scope, connection, 456, kind=kind
            )
            self.assertEqual(proof.generation, original.generation)
            self.assertEqual(proof.repository, original.repositories[0])
            self.assertNotIn("permissions", proof.model_dump())
            self.assertNotIn("synthetic-access", proof.model_dump_json())
        self.assertEqual(self.journal.get(self.owner, connection), original)
        self.installation_permissions["issues"] = "read"
        with self.assertRaises(GitHubAppPermissionsRequired):
            await self.service.authorize_operation(
                self.scope, connection, 456, kind="issue"
            )
        # Removing write authority cannot silently remove or widen read consent.
        await self.service.authorize_read(self.scope, connection, 456)
        self.assertEqual(self.journal.get(self.owner, connection), original)

    async def test_token_operation_does_not_invent_a_permission_probe(self):
        connection = await self.ready()
        self.requests.clear()
        proof = await self.service.authorize_operation(
            self.scope, connection, 456, kind="pr"
        )
        self.assertEqual(proof.connection_id, connection)
        self.assertNotIn("/user/installations", self.requests)
        self.assertNotIn("permissions", proof.model_dump())

    async def test_lost_profile_during_permission_read_cannot_return_custody_proof(
        self,
    ):
        connection = await self.ready("browser")
        self.installation_permissions = {"issues": "write"}

        def revoke():
            self.active = False

        self.installation_hook = revoke
        with self.assertRaises(PermissionError):
            await self.service.authorize_operation(
                self.scope, connection, 456, kind="issue"
            )

    async def test_disconnect_during_permission_read_cannot_return_custody_proof(self):
        connection = await self.ready("browser")
        original = self.journal.get(self.owner, connection)
        self.installation_permissions = {"issues": "write"}

        def disconnect():
            self.journal.disconnect(self.owner, connection, original.generation)

        self.installation_hook = disconnect
        with self.assertRaises(GitHubConnectionChanged):
            await self.service.authorize_operation(
                self.scope, connection, 456, kind="issue"
            )
