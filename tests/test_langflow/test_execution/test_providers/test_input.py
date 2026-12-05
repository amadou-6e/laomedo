"""Graph request bytes are bounded before native parsing or endpoint handling."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from laomedo.integrations.langflow.execution.providers.browser import (
    ProviderGraphInputBoundary,
)


class ProviderInputTests(unittest.IsolatedAsyncioTestCase):
    """Exercise actual HTTP parsing and raw ASGI chunk delivery at the boundary."""

    def setUp(self):
        self.received = []
        self.policy = SimpleNamespace(same_origin=Mock(return_value=True))

    async def endpoint(self, payload: dict):
        self.received.append(payload)
        return payload

    async def test_valid_json_replays_once_but_oversized_json_never_parses(self):
        app = FastAPI()
        app.add_api_route("/api/v1/flows/", self.endpoint, methods=["POST"])
        app.add_middleware(ProviderGraphInputBoundary, policy=self.policy)
        with patch(
            "laomedo.integrations.langflow.execution.providers.browser.PROVIDER_GRAPH_BODY_BYTES",
            32,
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://127.0.0.1:17885"
            ) as client:
                response = await client.post("/api/v1/flows/", json={"name": "Valid"})
                self.assertEqual(response.status_code, 200)
                response = await client.post(
                    "/api/v1/flows/", content=b"{" + b"PRIVATE_INPUT" * 10
                )
                self.assertEqual(response.status_code, 413)
                self.assertEqual(
                    response.json(), {"detail": {"code": "graph_input_too_large"}}
                )
                self.assertNotIn("PRIVATE_INPUT", response.text)
        self.assertEqual(self.received, [{"name": "Valid"}])

    def scope(self, headers=()):
        return {
            "type": "http",
            "method": "PATCH",
            "path": "/api/v1/flows/fixture",
            "headers": list(headers),
        }

    async def test_approval_preparation_is_bounded_before_body_parsing(self):
        app, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
        scope = self.scope(((b"content-length", b"33"),))
        scope.update(method="POST", path="/api/v2/workflows/prepare")
        boundary = ProviderGraphInputBoundary(app, policy=self.policy)
        with patch(
            "laomedo.integrations.langflow.execution.providers.browser.PROVIDER_GRAPH_BODY_BYTES",
            32,
        ):
            await boundary(scope, receive, send)
        receive.assert_not_awaited()
        app.assert_not_awaited()
        self.assertEqual(send.call_args_list[0].args[0]["status"], 413)

    async def test_declared_length_and_foreign_origin_refuse_before_reading(self):
        app, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
        boundary = ProviderGraphInputBoundary(app, policy=self.policy)
        with patch(
            "laomedo.integrations.langflow.execution.providers.browser.PROVIDER_GRAPH_BODY_BYTES",
            32,
        ):
            await boundary(self.scope(((b"content-length", b"33"),)), receive, send)
        receive.assert_not_awaited()
        app.assert_not_awaited()
        self.assertEqual(send.call_args_list[0].args[0]["status"], 413)
        send.reset_mock()
        self.policy.same_origin.return_value = False
        await boundary(self.scope(), receive, send)
        receive.assert_not_awaited()
        app.assert_not_awaited()
        self.assertEqual(send.call_args_list[0].args[0]["status"], 403)

    async def test_chunked_or_underdeclared_bytes_cannot_bypass_the_cap(self):
        for headers in ((), ((b"content-length", b"1"),)):
            with self.subTest(headers=headers):
                app, send = AsyncMock(), AsyncMock()
                receive = AsyncMock(
                    side_effect=[
                        {"type": "http.request", "body": b"x" * 32, "more_body": True},
                        {"type": "http.request", "body": b"x", "more_body": True},
                    ]
                )
                boundary = ProviderGraphInputBoundary(app, policy=self.policy)
                with patch(
                    "laomedo.integrations.langflow.execution.providers.browser.PROVIDER_GRAPH_BODY_BYTES",
                    32,
                ):
                    await boundary(self.scope(headers), receive, send)
                self.assertEqual(receive.await_count, 2)
                app.assert_not_awaited()
                self.assertEqual(send.call_args_list[0].args[0]["status"], 413)
