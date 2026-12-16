"""GET-only permission controls against a synthetic API, not real acceptance."""

from importlib.util import find_spec
import unittest

if find_spec("httpx2") is None:
    raise unittest.SkipTest("Optional private-source HTTPX2 is not installed")

from httpx2 import MockTransport, Response
from pydantic import SecretStr

from laomedo.github.connections.client import GitHubReadClient, GitHubRepositoryAccess
from laomedo.github.connections.errors import GitHubRepositoryAccessError
from laomedo.github.connections.errors import GitHubAppPermissionsRequired
from laomedo.github.connections.models import (
    GitHubConnectionCredential,
    GitHubPrincipal,
    GitHubRepositoryIdentity,
)


class GitHubRepositoryAccessTests(unittest.IsolatedAsyncioTestCase):
    """Exercise real HTTPX2 boundaries and account/repository identity checks."""

    async def asyncSetUp(self):
        """Use one explicit synthetic token and fixed-response provider."""
        self.requests = []
        self.user = {"id": 123, "login": "synthetic"}
        self.repository = {"id": 456, "full_name": "synthetic/private", "private": True}
        self.responses = {
            "/user": self.user,
            "/user/repos": [self.repository],
            "/repos/synthetic/private": self.repository,
            "/repos/synthetic/private/branches": [],
            "/user/installations": {
                "total_count": 1,
                "installations": [
                    {"id": 12, "app_slug": "synthetic-app", "suspended_at": None}
                ],
            },
            "/user/installations/12/repositories": {
                "total_count": 1,
                "repositories": [self.repository],
            },
        }
        self.clock = 0.0
        credential = GitHubConnectionCredential.from_token(
            SecretStr("github_pat_synthetic")
        )
        self.client = GitHubReadClient(
            credential,
            transport=MockTransport(self.respond),
            clock=lambda: self.clock,
        )
        self.addAsyncCleanup(self.client.close)
        self.access = GitHubRepositoryAccess(self.client)

    def respond(self, request):
        """Inspect only synthetic Authorization and destination, then emit test JSON."""
        self.requests.append(request)
        value = self.responses.get(request.url.path)
        if isinstance(value, Response):
            return value
        return Response(200, json=value)

    async def test_verified_inventory_does_not_mutate_or_infer_consent(self):
        """Both modes use only fixed authenticated GETs; no credential enters models."""
        for mode in ("browser", "token"):
            inventory = await self.access.inventory(mode, app_slug="synthetic-app")
            self.assertEqual(inventory.principal.id, 123)
            self.assertEqual(inventory.repositories[0].id, 456)
            self.assertNotIn("github_pat_", inventory.model_dump_json())
            self.assertNotIn("consent", inventory.model_dump())
        for request in self.requests:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "api.github.com")
            self.assertEqual(
                request.headers["Authorization"], "Bearer github_pat_synthetic"
            )

    async def test_current_app_write_permission_is_bound_to_exact_repository(self):
        installation = self.responses["/user/installations"]["installations"][0]
        installation["permissions"] = {"issues": "write", "pull_requests": "write"}
        repository = GitHubRepositoryIdentity(**self.repository)
        for kind in ("issue", "pr"):
            await self.access.require_write_permission(
                repository, app_slug="synthetic-app", kind=kind
            )
        self.assertTrue(self.requests)
        self.assertTrue(all(request.method == "GET" for request in self.requests))
        installation["permissions"]["issues"] = "read"
        # A current PR permission cannot lend write access to an Issue operation.
        with self.assertRaises(GitHubAppPermissionsRequired):
            await self.access.require_write_permission(
                repository, app_slug="synthetic-app", kind="issue"
            )
        await self.access.require_write_permission(
            repository, app_slug="synthetic-app", kind="pr"
        )
        # Read inventory remains supported without requiring write permission.
        self.assertEqual(
            (
                await self.access.inventory("browser", app_slug="synthetic-app")
            ).repositories,
            (repository,),
        )

    async def test_missing_or_malformed_app_permission_does_not_claim_write_access(
        self,
    ):
        installation = self.responses["/user/installations"]["installations"][0]
        repository = GitHubRepositoryIdentity(**self.repository)
        for permissions in (
            None,
            [],
            {"issues": True},
            {"issues": "admin"},
            {"issues": ["write"]},
        ):
            with self.subTest(permissions=permissions):
                installation["permissions"] = permissions
                with self.assertRaises(GitHubRepositoryAccessError):
                    await self.access.require_write_permission(
                        repository, app_slug="synthetic-app", kind="issue"
                    )
        for permissions in ({}, {"issues": "read"}):
            with self.subTest(permissions=permissions):
                installation["permissions"] = permissions
                with self.assertRaises(GitHubAppPermissionsRequired):
                    await self.access.require_write_permission(
                        repository, app_slug="synthetic-app", kind="issue"
                    )

    async def test_another_installation_cannot_lend_its_permissions_to_selected_repo(
        self,
    ):
        first = self.responses["/user/installations"]["installations"][0]
        first["permissions"] = {"issues": "read"}
        self.responses["/user/installations"] = {
            "total_count": 2,
            "installations": [
                first,
                {**first, "id": 13, "permissions": {"issues": "write"}},
            ],
        }
        self.responses["/user/installations/13/repositories"] = {
            "total_count": 1,
            "repositories": [
                {**self.repository, "id": 789, "full_name": "synthetic/other"}
            ],
        }
        with self.assertRaises(GitHubAppPermissionsRequired):
            await self.access.require_write_permission(
                GitHubRepositoryIdentity(**self.repository),
                app_slug="synthetic-app",
                kind="issue",
            )

    async def test_ambiguous_installation_or_changed_membership_refuses_write(self):
        installation = self.responses["/user/installations"]["installations"][0]
        installation["permissions"] = {"issues": "write"}
        repository = GitHubRepositoryIdentity(**self.repository)
        for change in (
            {"app_slug": "another-app"},
            {"suspended_at": "2026-01-01"},
            {"id": True},
        ):
            with self.subTest(change=change):
                self.responses["/user/installations"]["installations"] = [
                    {**installation, **change}
                ]
                with self.assertRaises(GitHubRepositoryAccessError):
                    await self.access.require_write_permission(
                        repository, app_slug="synthetic-app", kind="issue"
                    )
        self.responses["/user/installations"]["installations"] = [installation]
        for candidates in (
            [],
            [{**self.repository, "full_name": "elsewhere/private"}],
            [self.repository, self.repository],
        ):
            with self.subTest(candidates=candidates):
                self.responses["/user/installations/12/repositories"] = {
                    "total_count": len(candidates),
                    "repositories": candidates,
                }
                with self.assertRaises(GitHubRepositoryAccessError):
                    await self.access.require_write_permission(
                        repository, app_slug="synthetic-app", kind="issue"
                    )

    async def test_verified_empty_is_distinct_from_provider_failure(self):
        """An inaccessible installation is never reported as a successful empty list."""
        self.responses["/user/installations"] = {"total_count": 0, "installations": []}
        inventory = await self.access.inventory("browser", app_slug="synthetic-app")
        self.assertEqual(inventory.repositories, ())
        self.responses["/user/installations"] = Response(
            404, json={"message": "synthetic-private-detail"}
        )
        with self.assertRaises(GitHubRepositoryAccessError) as error:
            await self.access.inventory("browser", app_slug="synthetic-app")
        self.assertEqual(str(error.exception), "github_repository_access_unconfirmed")

    async def test_redirect_is_refused_without_forwarding_authorization(self):
        """Even an API redirect cannot forward the selected credential to another URL."""
        self.responses["/user"] = Response(
            302, headers={"Location": "https://evil.invalid/user"}
        )
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.access.principal()
        self.assertEqual(len(self.requests), 1)

    async def test_total_deadline_is_shared_across_all_requests(self):
        """Later cached-content checks cannot reset an exhausted user-read budget."""
        await self.access.principal()
        self.clock = 61.0
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.access.principal()
        self.assertEqual(len(self.requests), 1)

    async def test_wrong_principal_repository_transfer_and_missing_contents_refuse(
        self,
    ):
        """Metadata alone does not prove Contents read or the originally consented ID."""
        principal = GitHubPrincipal(**self.user)
        repository = GitHubRepositoryIdentity(**self.repository)
        result = await self.access.verify(principal, repository)
        self.assertEqual(result, repository)
        self.user["id"] = 999
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.access.verify(principal, repository)
        self.user["id"] = 123
        self.repository["id"] = 888
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.access.verify(principal, repository)
        self.repository["id"] = 456
        self.responses["/repos/synthetic/private/branches"] = Response(
            403, json={"message": "not allowed"}
        )
        with self.assertRaises(GitHubRepositoryAccessError):
            await self.access.verify(principal, repository)

    async def test_renamed_or_transferred_repository_requires_fresh_consent(self):
        """Retained numeric identity cannot silently move consent to a new location."""
        principal = GitHubPrincipal(**self.user)
        repository = GitHubRepositoryIdentity(**self.repository)
        for response in (
            Response(
                301,
                headers={"Location": "https://api.github.com/repos/new-owner/private"},
            ),
            {**self.repository, "full_name": "synthetic/renamed"},
            {**self.repository, "full_name": "new-owner/private"},
        ):
            with self.subTest(response=response):
                self.requests.clear()
                self.responses["/repos/synthetic/private"] = response
                with self.assertRaises(GitHubRepositoryAccessError):
                    await self.access.verify(principal, repository)
                self.assertEqual(
                    [request.url.path for request in self.requests],
                    ["/user", "/repos/synthetic/private"],
                )

    async def test_wrong_app_and_incomplete_or_excess_inventory_refuse(self):
        """A candidate list must establish its installation origin and completeness."""
        for payload in (
            {"total_count": 2, "installations": []},
            {"total_count": 1001, "installations": []},
            {"total_count": 1, "installations": [{"id": 12, "app_slug": "other-app"}]},
            {
                "total_count": 1,
                "installations": [
                    {"id": 12, "app_slug": "synthetic-app", "suspended_at": "now"}
                ],
            },
        ):
            self.responses["/user/installations"] = payload
            with self.subTest(), self.assertRaises(GitHubRepositoryAccessError):
                await self.access.inventory("browser", app_slug="synthetic-app")

    async def test_arbitrary_urls_and_paths_never_reach_transport(self):
        """Only the fixed API surface can carry this private credential."""
        for path in (
            "https://evil.invalid/user",
            "//evil.invalid/user",
            "/user?access_token=bad",
            "/repos/synthetic/private/issues",
            "/repos/../private",
            "/user#fragment",
        ):
            with self.subTest(), self.assertRaises(GitHubRepositoryAccessError):
                await self.client.get(path)
        self.assertFalse(self.requests)
