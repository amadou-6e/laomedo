"""Authenticated local clients never delegate credential delivery to a proxy."""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import os

from laomedo.github.interface.issues.client import issue_request
from laomedo.github.interface.pull_requests.client import pr_request


class ClientListener(ThreadingHTTPServer):
    """Fresh local capture endpoint; never forwards a request anywhere."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), ClientRequestHandler)
        self.calls = []
        self.redirect = False
        self.thread = Thread(target=self.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.shutdown()
        self.thread.join(timeout=5)
        self.server_close()
        if self.thread.is_alive():
            raise RuntimeError("local client listener did not stop")

    def url(self):
        return "http://127.0.0.1:" + str(self.server_port)


class ClientRequestHandler(BaseHTTPRequestHandler):
    """Capture synthetic authorization without logging request or token values."""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.path, self.headers.get("Authorization")))
        self.send_response(302 if self.server.redirect else 200)
        if self.server.redirect:
            self.send_header("Location", "/redirected")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def do_GET(self):
        self.do_POST()

    def log_message(self, format, *args):
        """Do not emit even synthetic credentials or request contents."""


class LocalGitHubClientTests(TestCase):
    """Use actual stdlib transport and file lookup for both client contracts."""

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.token_file = Path(self.directory.name) / "service-token"
        self.origin = ClientListener()
        self.addCleanup(self.origin.close)
        self.proxy = ClientListener()
        self.addCleanup(self.proxy.close)
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        contexts.enter_context(
            patch.dict(
                os.environ,
                {
                    "HTTP_PROXY": self.proxy.url(),
                    "http_proxy": self.proxy.url(),
                    "NO_PROXY": "",
                    "no_proxy": "",
                },
            )
        )

    def test_proxy_cannot_receive_local_credentials_and_rotation_stays_dynamic(self):
        for feature, client, route in (
            ("issues", issue_request, "/v1/github-issues/discover"),
            ("pull_requests", pr_request, "/v1/github-prs/discover"),
        ):
            with (
                self.subTest(feature=feature),
                patch(
                    "laomedo.github.interface." + feature + ".client.Settings",
                    return_value=SimpleNamespace(
                        url=self.origin.url(), token_file=str(self.token_file)
                    ),
                ),
            ):
                self.origin.calls.clear()
                self.proxy.calls.clear()
                for token in ("a" * 32, "b" * 32):
                    self.token_file.write_text(token, encoding="utf-8")
                    self.assertEqual(client("discover"), {})
                self.assertEqual(self.proxy.calls, [])
                self.assertEqual(
                    self.origin.calls,
                    [(route, "Bearer " + "a" * 32), (route, "Bearer " + "b" * 32)],
                )

    def test_redirect_is_refused_without_forwarding_local_credentials(self):
        self.origin.redirect = True
        self.token_file.write_text("a" * 32, encoding="utf-8")
        for feature, client, code in (
            ("issues", issue_request, "github_issue_unavailable"),
            ("pull_requests", pr_request, "github_pr_unavailable"),
        ):
            with (
                self.subTest(feature=feature),
                patch(
                    "laomedo.github.interface." + feature + ".client.Settings",
                    return_value=SimpleNamespace(
                        url=self.origin.url(), token_file=str(self.token_file)
                    ),
                ),
            ):
                self.origin.calls.clear()
                self.proxy.calls.clear()
                with self.assertRaisesRegex(ValueError, "^" + code + "$"):
                    client("discover")
                self.assertEqual(self.proxy.calls, [])
                self.assertEqual(len(self.origin.calls), 1)
                self.assertNotEqual(self.origin.calls[0][0], "/redirected")
