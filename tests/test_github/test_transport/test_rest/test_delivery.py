"""No-network tests of the narrow credential-owning REST adapter."""

import io
import json
import ssl
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock
from urllib import error
from urllib.request import HTTPSHandler

from laomedo.host.http import NoRedirect
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.operations import GitHubWriteAttempt
from laomedo.github.contract import issue_digest
from laomedo.github.pull_requests.contract import pr_value

from laomedo.host.mediation.errors import KnownRejected
from laomedo.github.transport.rest.transport import GitHubRestTransport
from laomedo.github.transport.rest.transport import ISSUE_GRAPHQL_QUERY


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class _Opener:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.responses = []

    def open(self, call, timeout):
        self.calls.append((call, timeout))
        if self.failure:
            raise self.failure
        return _Response(
            self.responses.pop(0) if self.responses else b'{"number":7,"state":"open"}'
        )


class GitHubRestTransportTests(unittest.TestCase):
    def test_default_https_verifies_host_and_chain_and_refuses_redirects(self):
        adapter = GitHubRestTransport("example/disposable", lambda: "synthetic-secret")
        https = next(
            handler
            for handler in adapter.opener.handlers
            if isinstance(handler, HTTPSHandler)
        )
        self.assertEqual(https._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(https._context.check_hostname)
        self.assertTrue(
            any(isinstance(handler, NoRedirect) for handler in adapter.opener.handlers)
        )

    def setUp(self):
        self.opener = _Opener()
        self.adapter = GitHubRestTransport(
            "example/disposable", lambda: "synthetic-secret", opener=self.opener
        )

    def test_list_reads_are_fixed_targets_and_issue_list_excludes_prs(self):
        self.opener.responses = [
            b'[{"number":7}]',
            b'[{"number":2},{"number":7,"pull_request":{}}]',
        ]
        self.assertEqual(
            self.adapter("example/disposable", "pr_list", {}),
            {"items": [{"number": 7}]},
        )
        self.assertEqual(
            self.adapter("example/disposable", "issue_list", {}),
            {"items": [{"number": 2}]},
        )
        self.assertEqual(
            [call.full_url for call, _ in self.opener.calls],
            [
                "https://api.github.com/repos/example/disposable/pulls",
                "https://api.github.com/repos/example/disposable/issues",
            ],
        )
        self.assertTrue(
            all(
                call.get_method() == "GET" and call.data is None
                for call, _ in self.opener.calls
            )
        )
        for operation in ("pr_list", "issue_list"):
            with self.assertRaisesRegex(KnownRejected, "list_payload_invalid"):
                self.adapter("example/disposable", operation, {"path": "/other"})
        self.assertEqual(len(self.opener.calls), 2)

    def test_fixed_graphql_read_is_host_constructed_and_repository_bound(self):
        nodes = [{"number": 8, "title": "T", "body": "B"}]
        self.opener.responses = [
            json.dumps({"data": {"repository": {"issues": {"nodes": nodes}}}}).encode()
        ]
        self.assertEqual(
            self.adapter(
                "example/disposable", "issue_list", {"format": "fixed_graphql"}
            ),
            {"items": nodes},
        )
        call, _ = self.opener.calls[0]
        self.assertEqual(call.get_method(), "POST")
        self.assertEqual(call.full_url, "https://api.github.com/graphql")
        self.assertEqual(
            json.loads(call.data),
            {
                "query": ISSUE_GRAPHQL_QUERY,
                "variables": {"owner": "example", "name": "disposable"},
            },
        )
        for operation, payload in [
            ("pr_list", {"format": "fixed_graphql"}),
            ("issue_list", {"format": "fixed_graphql", "query": "mutation {}"}),
            ("issue_list", {"format": "arbitrary"}),
        ]:
            with self.assertRaisesRegex(KnownRejected, "list_payload_invalid"):
                self.adapter("example/disposable", operation, payload)
        self.assertEqual(len(self.opener.calls), 1)

    def test_fixed_graphql_partial_errors_or_malformed_response_are_not_success(self):
        for value in [
            {
                "errors": [{"message": "partial"}],
                "data": {"repository": {"issues": {"nodes": []}}},
            },
            {},
            {"data": {"repository": None}},
            {
                "data": {
                    "repository": {
                        "issues": {
                            "nodes": [{"number": True, "title": "T", "body": "B"}]
                        }
                    }
                }
            },
        ]:
            self.opener.responses = [json.dumps(value).encode()]
            before = len(self.opener.calls)
            with self.assertRaisesRegex(ValueError, "graphql_response_invalid"):
                self.adapter(
                    "example/disposable", "issue_list", {"format": "fixed_graphql"}
                )
            self.assertEqual(len(self.opener.calls), before + 1)

    def test_list_rejects_malformed_provider_items_without_retry(self):
        for response in (
            b"{}",
            b"[1]",
            b'[{"number":true}]',
            b'[{"number":0}]',
            b'[{"number":"7"}]',
        ):
            self.opener.responses = [response]
            before = len(self.opener.calls)
            with self.assertRaisesRegex(ValueError, "list_response_invalid"):
                self.adapter("example/disposable", "pr_list", {})
            self.assertEqual(len(self.opener.calls), before + 1)

    def test_pr_create_is_bound_and_keeps_token_out_of_url_or_body(self):
        payload = {
            "title": "Test",
            "body": "marker-1",
            "head": "branch-a",
            "base": "main",
            "marker": "marker-1",
        }
        result = self.adapter("example/disposable", "pr_create", payload)
        self.assertEqual(result["number"], 7)
        call, timeout = self.opener.calls[0]
        self.assertEqual(call.get_method(), "POST")
        self.assertEqual(
            call.full_url, "https://api.github.com/repos/example/disposable/pulls"
        )
        self.assertEqual(timeout, 15)
        self.assertEqual(json.loads(call.data)["body"], "marker-1")
        self.assertNotIn("synthetic-secret", call.full_url + call.data.decode())
        self.assertEqual(call.get_header("Authorization"), "Bearer synthetic-secret")

    def test_changed_repository_or_missing_marker_never_reaches_provider(self):
        with self.assertRaisesRegex(KnownRejected, "repository_denied"):
            self.adapter("other/repo", "actions_read", {"job_id": 1})
        with self.assertRaisesRegex(KnownRejected, "pr_payload_invalid"):
            self.adapter(
                "example/disposable",
                "pr_create",
                {
                    "title": "x",
                    "body": "no marker",
                    "head": "b",
                    "base": "main",
                    "marker": "required",
                },
            )
        self.assertEqual(self.opener.calls, [])

    def test_actions_and_repository_scoped_read_only(self):
        self.adapter("example/disposable", "actions_read", {"job_id": 12})
        self.adapter("example/disposable", "actions_read", {"resource": "runs"})
        self.adapter(
            "example/disposable",
            "api_rest_read",
            {"path": "/repos/example/disposable/issues/1"},
        )
        self.assertEqual(
            [call.full_url for call, _ in self.opener.calls],
            [
                "https://api.github.com/repos/example/disposable/actions/jobs/12",
                "https://api.github.com/repos/example/disposable/actions/runs",
                "https://api.github.com/repos/example/disposable/issues/1",
            ],
        )
        with self.assertRaisesRegex(KnownRejected, "actions_target_invalid"):
            self.adapter("example/disposable", "actions_read", {"resource": "other"})
        for path in (
            "/repos/other/repo/issues/1",
            "/repos/example/disposable/../other",
            "/repos/example/disposable/%2e%2e/other",
        ):
            with self.assertRaisesRegex(KnownRejected, "api_path_denied"):
                self.adapter("example/disposable", "api_rest_read", {"path": path})
        self.assertEqual(len(self.opener.calls), 3)

    def test_unsupported_writes_fail_without_ambient_gh_fallback(self):
        for operation in ("git_push", "api_rest_write", "api_graphql_mutation"):
            with self.assertRaisesRegex(KnownRejected, "operation_not_implemented"):
                self.adapter("example/disposable", operation, {})
        with self.assertRaisesRegex(ValueError, "credential_supplier_required"):
            GitHubRestTransport("example/disposable", None)
        self.assertEqual(self.opener.calls, [])

    def test_pr_update_checks_real_head_before_patch(self):
        payload = {
            "number": 7,
            "title": "Changed",
            "head": "branch-a",
            "base": "main",
            "marker": "marker-1",
            "expected": {"title": "Old", "body": "Old body", "head_sha": "a" * 40},
        }
        with self.assertRaisesRegex(KnownRejected, "pr_target_denied"):
            self.adapter("example/disposable", "pr_update", payload)
        self.assertEqual([call.get_method() for call, _ in self.opener.calls], ["GET"])
        self.opener.calls.clear()
        existing = {
            "number": 7,
            "title": "Old",
            "body": "Old body",
            "head": {
                "ref": "branch-a",
                "sha": "a" * 40,
                "repo": {"full_name": "example/disposable"},
            },
            "base": {"ref": "main"},
        }
        updated = dict(existing, title="Changed")
        self.opener.responses = [
            json.dumps(item).encode() for item in (existing, updated, updated)
        ]
        self.adapter("example/disposable", "pr_update", payload)
        self.assertEqual(
            [call.get_method() for call, _ in self.opener.calls],
            ["GET", "PATCH", "GET"],
        )

    def test_pr_update_refuses_stale_snapshot_without_patch(self):
        existing = {
            "number": 7,
            "title": "Human edit",
            "body": "Old body",
            "head": {
                "ref": "branch-a",
                "sha": "a" * 40,
                "repo": {"full_name": "example/disposable"},
            },
            "base": {"ref": "main"},
        }
        self.opener.responses = [json.dumps(existing).encode()]
        with self.assertRaisesRegex(KnownRejected, "pr_snapshot_changed"):
            self.adapter(
                "example/disposable",
                "pr_update",
                {
                    "number": 7,
                    "title": "Changed",
                    "head": "branch-a",
                    "base": "main",
                    "marker": "m",
                    "expected": {
                        "title": "Old",
                        "body": "Old body",
                        "head_sha": "a" * 40,
                    },
                },
            )
        self.assertEqual([c.get_method() for c, _ in self.opener.calls], ["GET"])

    def test_pr_update_readback_mismatch_is_unknown_not_rejected(self):
        existing = {
            "number": 7,
            "title": "Old",
            "body": "Old body",
            "head": {
                "ref": "branch-a",
                "sha": "a" * 40,
                "repo": {"full_name": "example/disposable"},
            },
            "base": {"ref": "main"},
        }
        self.opener.responses = [json.dumps(existing).encode()] * 3
        with self.assertRaisesRegex(ValueError, "pr_update_readback_unknown"):
            self.adapter(
                "example/disposable",
                "pr_update",
                {
                    "number": 7,
                    "title": "Changed",
                    "head": "branch-a",
                    "base": "main",
                    "marker": "m",
                    "expected": {
                        "title": "Old",
                        "body": "Old body",
                        "head_sha": "a" * 40,
                    },
                },
            )
        self.assertEqual(
            [c.get_method() for c, _ in self.opener.calls], ["GET", "PATCH", "GET"]
        )

    def test_pr_read_returns_normalized_bound_readback(self):
        self.opener.responses = [
            json.dumps(
                {
                    "number": 7,
                    "title": "Ready",
                    "body": "Reviewed body",
                    "state": "open",
                    "head": {
                        "ref": "branch-a",
                        "sha": "a" * 40,
                        "repo": {"full_name": "example/disposable"},
                    },
                    "base": {"ref": "main"},
                }
            ).encode()
        ]
        result = self.adapter("example/disposable", "pr_read", {"number": 7})
        self.assertEqual(result["body"], "Reviewed body")
        self.assertEqual(result["head"]["sha"], "a" * 40)
        self.assertEqual(self.opener.calls[0][0].get_method(), "GET")
        self.assertEqual(
            self.opener.calls[0][0].full_url,
            "https://api.github.com/repos/example/disposable/pulls/7",
        )
        with self.assertRaisesRegex(KnownRejected, "pr_read_target_invalid"):
            self.adapter("example/disposable", "pr_read", {"number": 7, "path": "evil"})

    def test_complete_rejection_and_ambiguous_error_are_distinct(self):
        self.opener.failure = error.HTTPError(
            "https://api.github.com", 403, "Forbidden", None, None
        )
        with self.assertRaisesRegex(KnownRejected, "github_http_403"):
            self.adapter("example/disposable", "actions_read", {"job_id": 1})
        self.opener.failure = error.HTTPError(
            "https://api.github.com", 500, "Server error", None, None
        )
        with self.assertRaises(error.HTTPError):
            self.adapter("example/disposable", "actions_read", {"job_id": 1})

    def test_bound_connection_requires_context_aware_token_supplier(self):
        with self.assertRaisesRegex(KnownRejected, "provider_credential_unavailable"):
            self.adapter(
                "example/disposable",
                "actions_read",
                {"job_id": 1},
                connection_id="connection-a",
                connection_generation=2,
            )
        self.assertEqual(self.opener.calls, [])
        seen = []

        def selected_token(connection_id, generation):
            seen.append((connection_id, generation))
            if (connection_id, generation) != ("connection-a", 2):
                raise KeyError("not current")
            return "synthetic-selected-secret"

        adapter = GitHubRestTransport(
            "example/disposable", selected_token, opener=self.opener
        )
        adapter(
            "example/disposable",
            "actions_read",
            {"job_id": 1},
            connection_id="connection-a",
            connection_generation=2,
        )
        self.assertEqual(seen, [("connection-a", 2)])
        self.assertEqual(
            self.opener.calls[0][0].get_header("Authorization"),
            "Bearer synthetic-selected-secret",
        )
        with self.assertRaisesRegex(KnownRejected, "provider_credential_unavailable"):
            adapter(
                "example/disposable",
                "actions_read",
                {"job_id": 1},
                connection_id="connection-a",
                connection_generation=1,
            )
        self.assertEqual(len(self.opener.calls), 1)

    def test_credential_owner_refusal_is_known_before_any_http_request(self):
        def revoked_token():
            raise GitHubNodeAuthorizationError()

        self.adapter.token_supplier = revoked_token
        with self.assertRaisesRegex(KnownRejected, "provider_credential_unavailable"):
            self.adapter("example/disposable", "actions_read", {"job_id": 1})
        self.assertEqual(self.opener.calls, [])

    def test_cancel_between_credential_lookup_and_dispatch_sends_nothing(self):
        token = _BlockingToken()
        attempt = GitHubWriteAttempt()
        adapter = GitHubRestTransport(
            "example/disposable",
            token,
            opener=self.opener,
            before_dispatch=attempt.before_dispatch,
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                adapter,
                "example/disposable",
                "issue_create",
                {"title": "T", "body": "marker", "marker": "marker"},
            )
            try:
                self.assertTrue(token.entered.wait(5))
                self.assertFalse(attempt.deactivate())
            finally:
                token.release.set()
            with self.assertRaisesRegex(
                KnownRejected, "provider_credential_unavailable"
            ):
                pending.result(timeout=5)
        self.assertEqual(self.opener.calls, [])

    def test_cancel_after_dispatch_guard_retains_possible_send(self):
        opener = _BlockingOpener()
        attempt = GitHubWriteAttempt()
        adapter = GitHubRestTransport(
            "example/disposable",
            lambda: "synthetic-secret",
            opener=opener,
            before_dispatch=attempt.before_dispatch,
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                adapter,
                "example/disposable",
                "issue_create",
                {"title": "T", "body": "marker", "marker": "marker"},
            )
            try:
                self.assertTrue(opener.entered.wait(5))
                self.assertTrue(attempt.deactivate())
            finally:
                opener.release.set()
            self.assertEqual(pending.result(timeout=5)["number"], 7)
        self.assertEqual(len(opener.calls), 1)

    def test_write_guard_is_not_used_for_gets_or_fixed_graphql_read_posts(self):
        guard = Mock(side_effect=GitHubNodeAuthorizationError())
        self.adapter.before_dispatch = guard
        self.adapter("example/disposable", "actions_read", {"job_id": 1})
        self.opener.responses = [b'{"data":{"repository":{"issues":{"nodes":[]}}}}']
        self.adapter("example/disposable", "issue_list", {"format": "fixed_graphql"})
        guard.assert_not_called()
        self.assertEqual(
            [call.method for call, _ in self.opener.calls], ["GET", "POST"]
        )

    def test_inactive_guard_refuses_both_create_endpoints_without_a_send(self):
        for operation in ("issue_create", "pr_create"):
            with self.subTest(operation=operation):
                attempt = GitHubWriteAttempt()
                attempt.deactivate()
                self.adapter.before_dispatch = attempt.before_dispatch
                payload = {"title": "T", "body": "marker", "marker": "marker"}
                if operation == "pr_create":
                    payload.update(head="topic", base="main")
                with self.assertRaisesRegex(
                    KnownRejected, "provider_credential_unavailable"
                ):
                    self.adapter("example/disposable", operation, payload)
                self.assertEqual(self.opener.calls, [])

    def test_refused_label_dispatch_after_pr_metadata_is_still_uncertain(self):
        original = {
            "number": 7,
            "html_url": "https://github.com/example/disposable/pull/7",
            "node_id": "PR_7",
            "updated_at": "2026-11-29T12:00:00Z",
            "title": "Old",
            "body": "Body",
            "state": "open",
            "draft": False,
            "labels": [],
            "head": {
                "ref": "topic",
                "sha": "a" * 40,
                "repo": {"full_name": "example/disposable"},
            },
            "base": {"ref": "main", "repo": {"full_name": "example/disposable"}},
        }
        updated = dict(original, title="Changed")
        self.opener.responses = [
            json.dumps(value).encode()
            for value in (
                original,
                [{"name": "bug"}],
                updated,
                updated,
            )
        ]
        self.adapter.before_dispatch = Mock(
            side_effect=[None, GitHubNodeAuthorizationError()]
        )
        with self.assertRaisesRegex(ValueError, "pr_partial_update_unknown"):
            self.adapter(
                "example/disposable",
                "pr_node_update",
                {
                    "number": 7,
                    "changes": {"title": "Changed", "labels": ["bug"]},
                    "head": "topic",
                    "base": "main",
                    "expected": issue_digest(
                        pr_value(original, "example/disposable", 7)
                    ),
                },
                before_write=Mock(),
            )
        self.assertEqual(
            [call.method for call, _ in self.opener.calls],
            ["GET", "GET", "PATCH", "GET"],
        )


class _BlockingToken:
    def __init__(self):
        self.entered = Event()
        self.release = Event()

    def __call__(self):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError("credential_barrier_timeout")
        return "synthetic-secret"


class _BlockingOpener(_Opener):
    def __init__(self):
        super().__init__()
        self.entered = Event()
        self.release = Event()

    def open(self, call, timeout):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError("dispatch_barrier_timeout")
        return super().open(call, timeout)


if __name__ == "__main__":
    unittest.main()
