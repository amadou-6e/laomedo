"""Private HTTP controls never echo credential input or admit owner selection."""

from importlib.util import find_spec
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

if find_spec("langflow") is None:
    raise unittest.SkipTest("Optional Langflow runtime is not installed")

from starlette.requests import Request

from laomedo.integrations.langflow.authentication.connections import (
    app_registration_callback,
    connection_action,
    connection_callback,
    connection_capability,
    connection_index,
)
from laomedo.integrations.langflow.authentication.errors import PrivateRequestRefused
from laomedo.github.connections.settings import CONNECTION_BODY_BYTES
from laomedo.github.connections.errors import (
    GitHubConnectionAttemptExpired,
    GitHubVerificationPending,
)


class PrivateConnectionHttpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner = uuid4()
        self.scope = SimpleNamespace(owner_id=self.owner)
        self.service = SimpleNamespace(
            status=AsyncMock(return_value={"revision": 9, "connections": []}),
            begin_token=AsyncMock(return_value={"phase": "consent"}),
            complete=AsyncMock(),
        )
        self.policy = SimpleNamespace(
            authorize=AsyncMock(return_value=object()),
            mutation=Mock(),
            callback=AsyncMock(),
        )
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                private_access_policy=self.policy,
                private_github_connections=self.service,
            )
        )
        # Route admission lives in private_requests; OAuth callbacks admit in
        # connections. Both must see the same stubbed scope.
        self.admission = Mock()
        self.admission.return_value.scope.return_value = self.scope
        for module in ("connections", "private_requests"):
            admission = patch(
                "laomedo.integrations.langflow.authentication."
                + module
                + ".PrivateGitHubAdmission",
                self.admission,
            )
            admission.start()
            self.addCleanup(admission.stop)

    def request(
        self, body=b"{}", *, method="POST", query=b"", content_type=b"application/json"
    ):
        self.receive = AsyncMock(return_value={"type": "http.request", "body": body})
        return Request(
            {
                "type": "http",
                "method": method,
                "scheme": "http",
                "path": (
                    "/api/v1/laomedo/github-connections/callback"
                    if method == "GET"
                    else "/api/v1/laomedo/github-connections/token"
                ),
                "query_string": query,
                "headers": [
                    (b"host", b"127.0.0.1:17867"),
                    (b"content-type", content_type),
                ],
                "server": ("127.0.0.1", 17867),
                "app": self.app,
            },
            self.receive,
        )

    async def test_capability_exposes_only_explicit_service_configuration(self):
        with patch.dict(
            "os.environ",
            {
                "LAOMEDO_GITHUB_ISSUE_URL": "https://operator.invalid/issue",
                "LAOMEDO_GITHUB_PR_URL": "  ",
            },
        ):
            response = await connection_capability(self.request(method="GET"))
        self.assertEqual(
            json.loads(response.body),
            {"enabled": True, "host_connections": {"issue": True, "pr": False}},
        )
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(b"operator.invalid", response.body)
        del self.app.state.private_github_connections
        with patch.dict(
            "os.environ",
            {"LAOMEDO_GITHUB_ISSUE_URL": "", "LAOMEDO_GITHUB_PR_URL": ""},
        ):
            response = await connection_capability(self.request(method="GET"))
        self.assertEqual(
            json.loads(response.body),
            {"enabled": False, "host_connections": {"issue": False, "pr": False}},
        )

    async def test_inventory_uses_csrf_admission_and_exact_pending_identity(self):
        request_id = uuid4()
        self.service.inspect_inventory = AsyncMock(return_value={"phase": "consent"})
        response = await connection_action(
            "inventory",
            self.request(json.dumps({"request_id": str(request_id)}).encode()),
            object(),
        )
        self.assertEqual(response.status_code, 200)
        self.service.inspect_inventory.assert_awaited_once_with(self.scope, request_id)
        self.policy.mutation.assert_called_once()

    async def test_pending_verification_returns_safe_retryable_failure(self):
        connection_id = uuid4()
        self.service.verify = AsyncMock(side_effect=GitHubVerificationPending())
        response = await connection_action(
            "verify",
            self.request(
                json.dumps(
                    {"connection_id": str(connection_id), "generation": 3}
                ).encode()
            ),
            object(),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            json.loads(response.body), {"code": GitHubVerificationPending.code}
        )
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_verify_uses_owner_and_exact_generation(self):
        connection_id = uuid4()
        self.service.verify = AsyncMock(return_value={"state": "ready"})
        response = await connection_action(
            "verify",
            self.request(
                json.dumps(
                    {"connection_id": str(connection_id), "generation": 3}
                ).encode()
            ),
            object(),
        )
        self.assertEqual(response.status_code, 200)
        self.service.verify.assert_awaited_once_with(self.scope, connection_id, 3)
        self.policy.mutation.assert_called_once()

    async def test_browser_begin_uses_explicit_owned_app_selection(self):
        app_id = uuid4()
        self.service.begin = AsyncMock(return_value={"phase": "authorize"})
        response = await connection_action(
            "begin",
            self.request(json.dumps({"app_id": str(app_id)}).encode()),
            object(),
        )
        self.assertEqual(response.status_code, 200)
        self.service.begin.assert_awaited_once_with(self.scope, None, app_id=app_id)

    async def test_edit_uses_admitted_owner_and_explicit_connection(self):
        connection_id = uuid4()
        self.service.edit = AsyncMock(return_value={"phase": "consent"})
        response = await connection_action(
            "edit",
            self.request(json.dumps({"connection_id": str(connection_id)}).encode()),
            object(),
        )
        self.assertEqual(response.status_code, 200)
        self.service.edit.assert_awaited_once_with(self.scope, connection_id)
        self.policy.mutation.assert_called_once()

    async def test_provision_requires_mutation_and_returns_bound_metadata(self):
        provisioner = SimpleNamespace(
            begin=AsyncMock(return_value={"manifest": {"public": False}})
        )
        self.app.state.private_github_provisioner = provisioner
        response = await connection_action("provision", self.request(), object())
        self.assertEqual(response.status_code, 200)
        self.policy.mutation.assert_called_once()
        provisioner.begin.assert_awaited_once_with(self.scope)

    async def test_registration_failure_has_fixed_safe_return(self):
        self.policy.callback.side_effect = PrivateRequestRefused()
        response = await app_registration_callback(
            self.request(method="GET", query=b"code=sensitive-example&state=secret")
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"],
            "/settings/github?registration=unconfirmed",
        )
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")

    async def test_csrf_failure_precedes_secret_body_ingestion(self):
        request = self.request(b'{"token":"sensitive-example"}')
        self.policy.mutation.side_effect = PrivateRequestRefused()
        response = await connection_action("token", request, object())
        self.assertEqual(response.status_code, 409)
        self.receive.assert_not_awaited()
        self.service.begin_token.assert_not_awaited()
        self.assertNotIn(b"sensitive-example", response.body)

    async def test_invalid_bodies_never_echo_credentials_or_call_service(self):
        payloads = (
            b'{"token":"sensitive-example","owner_id":"forged"}',
            b'{"token":"sensitive-example","token":"second"}',
            b'{"token":',
            b"[]",
            b"x" * (CONNECTION_BODY_BYTES + 1),
        )
        for payload in payloads:
            with self.subTest(length=len(payload)):
                response = await connection_action(
                    "token", self.request(payload), object()
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    json.loads(response.body),
                    {"code": "github_connection_input_invalid"},
                )
        self.service.begin_token.assert_not_awaited()

    async def test_explicit_token_is_secret_and_owner_comes_from_admission(self):
        request = self.request(b'{"token":"sensitive-example"}')
        response = await connection_action("token", request, object())
        self.assertEqual(response.status_code, 200)
        args = self.service.begin_token.await_args.args
        self.assertIs(args[0], self.scope)
        self.assertEqual(args[1].get_secret_value(), "sensitive-example")
        self.assertNotIn(b"sensitive-example", response.body)
        binding = request.state.github_response_binding
        self.assertEqual((binding.owner_id, binding.revision), (self.owner, 9))

    async def test_service_exception_diagnostics_are_not_serialized(self):
        self.service.status.side_effect = RuntimeError("sensitive-example")
        response = await connection_index(self.request(method="GET"), object())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            json.loads(response.body), {"code": "github_connection_unavailable"}
        )

    async def test_callback_failure_cannot_forward_code_or_external_return(self):
        self.policy.callback.side_effect = PrivateRequestRefused()
        request = self.request(
            method="GET",
            query=b"code=sensitive-example&state=secret&return=https://example.org",
        )
        response = await connection_callback(request)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"],
            "/settings/github?outcome=authorization-unconfirmed",
        )
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.service.complete.assert_not_awaited()

    async def test_expired_signin_has_explicit_safe_recovery(self):
        self.service.complete.side_effect = GitHubConnectionAttemptExpired()
        response = await connection_callback(
            self.request(method="GET", query=b"code=sensitive-example&state=secret")
        )
        self.assertEqual(
            response.headers["location"], "/settings/github?outcome=signin-expired"
        )
        self.assertNotIn("sensitive-example", response.headers["location"])

    async def test_callback_success_forwards_only_trusted_pending_reference(self):
        reference = str(uuid4())
        self.service.complete.return_value = {"request_id": reference}
        response = await connection_callback(
            self.request(method="GET", query=b"code=sensitive-example&state=secret")
        )
        self.assertEqual(
            response.headers["location"],
            "/settings/github?outcome=consent&request=" + reference,
        )
        self.assertNotIn("sensitive-example", response.headers["location"])
