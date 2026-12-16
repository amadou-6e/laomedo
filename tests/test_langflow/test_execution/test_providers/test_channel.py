"""Exercise the actual private frame/HTTP adapter without network or models."""

from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

from laomedo.integrations.langflow.execution.providers.channel import (
    ProviderWorkerChannel,
    ProviderWorkerHttp,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderNodeRoute,
    ProviderWorkerJob,
)
from laomedo.integrations.langflow.execution.worker.channel import GraphWorkerChannel
from laomedo.integrations.langflow.execution.worker.errors import GraphWorkerError


class ProviderChannelTests(unittest.TestCase):
    """Virtual routing never forwards a host endpoint, credential or other vertex."""

    def channel(self, payload=None, *, status=200, request_id=1):
        incoming, outgoing = BytesIO(), BytesIO()
        GraphWorkerChannel.write_message(
            incoming,
            {
                "version": 2,
                "request_id": request_id,
                "status": status,
                "payload": payload if payload is not None else {"status": "running"},
            },
        )
        incoming.seek(0)
        job = SimpleNamespace(
            providers=(ProviderNodeRoute(vertex_id="codex", port=10000),),
            public_issues=("issue",),
            private_github=("private",),
            host_github=("host",),
        )
        return ProviderWorkerChannel(job, incoming, outgoing)

    def test_private_read_contains_only_bound_vertex_and_filters(self):
        channel = self.channel({"pr": {"number": 12}})
        self.assertEqual(
            channel.inspect("private", [], "all", 12), {"pr": {"number": 12}}
        )
        channel.outgoing.seek(0)
        call = GraphWorkerChannel.read_message(channel.outgoing)
        self.assertEqual(call["action"], "private_github")
        self.assertEqual(call["body"], {"labels": [], "state": "all", "number": 12})
        self.assertNotIn("capability", call)
        with self.assertRaises(GraphWorkerError):
            channel.inspect("unadmitted", [], "all", 12)

    def test_configured_host_operations_use_only_explicit_finite_routes(self):
        operation = {
            "action": "close",
            "request_id": "host-intent",
            "grant_ref": "operator-reference",
        }
        for method, action, arguments, payload in (
            ("inspect", "host_inspect", ("host", [], "all", 1), {"pr": {"number": 1}}),
            (
                "operate",
                "host_operate",
                ("host", [], "all", 1, operation),
                {"operation": {"status": "succeeded"}},
            ),
            (
                "reserve_feedback",
                "host_reserve_feedback",
                ("host", [], "all", 1, "sha256:" + "a" * 64),
                {"status": "prepared"},
            ),
            (
                "apply_feedback",
                "host_apply_feedback",
                ("host", {"action": "close"}),
                {"operation": {"status": "succeeded"}},
            ),
        ):
            with self.subTest(method=method):
                channel = self.channel(payload)
                getattr(channel, method)(*arguments)
                channel.outgoing.seek(0)
                request = GraphWorkerChannel.read_message(channel.outgoing)
                self.assertEqual(
                    (request["action"], request["vertex_id"], request["path"]),
                    (action, "host", ""),
                )
                self.assertNotIn("ticket", request["body"])
                self.assertNotIn("Authorization", json.dumps(request))

    def test_operation_preserves_structured_unknown_without_authority_fields(self):
        payload = {
            "issue": None,
            "operation": {"status": "unknown", "error_category": "issue_write_unknown"},
        }
        channel = self.channel(payload)
        operation = {
            "action": "modify",
            "request_id": "intent",
            "changes": {"title": "Scoped"},
        }
        self.assertEqual(channel.operate("private", [], "all", 1, operation), payload)
        channel.outgoing.seek(0)
        call = GraphWorkerChannel.read_message(channel.outgoing)
        self.assertEqual(call["action"], "private_github_operation")
        self.assertEqual(
            call["body"],
            {"labels": [], "state": "all", "number": 1, "operation": operation},
        )
        with self.assertRaises(GraphWorkerError):
            channel.operate("unadmitted", [], "all", 1, operation)

    def test_adapter_forwards_only_virtual_vertex_path_and_json_body(self):
        channel = self.channel()
        response = ProviderWorkerHttp(channel).open(
            Request(
                "http://127.0.0.1:10000/v1/runs/async",
                data=b'{"task":"untrusted"}',
                headers={"Authorization": "Bearer should-not-cross"},
            )
        )
        self.assertEqual(json.load(response), {"status": "running"})
        channel.outgoing.seek(0)
        call = GraphWorkerChannel.read_message(channel.outgoing)
        self.assertEqual(
            call,
            {
                "version": 2,
                "request_id": 1,
                "action": "http",
                "vertex_id": "codex",
                "method": "POST",
                "path": "/v1/runs/async",
                "body": {"task": "untrusted"},
            },
        )

    def test_adapter_refuses_arbitrary_destinations_without_sending_a_frame(self):
        for url in (
            "https://127.0.0.1:10000/v1/runs",
            "http://localhost:10000/v1/runs",
            "http://127.0.0.1:10001/v1/runs",
            "http://host.docker.internal/v1/runs",
            "http://127.0.0.1:10000/v1/runs#fragment",
        ):
            with self.subTest(url=url):
                channel = self.channel()
                with self.assertRaises(GraphWorkerError):
                    ProviderWorkerHttp(channel).open(Request(url))
                self.assertEqual(channel.outgoing.getvalue(), b"")

    def test_replies_cannot_change_correlation_or_stage_a_malformed_hash(self):
        with self.assertRaises(GraphWorkerError):
            self.channel(request_id=2).call("issue", "issue")
        for payload in ({"expected_request_hash": "arbitrary"}, {"grant": "secret"}):
            with self.subTest(payload=payload), self.assertRaises(GraphWorkerError):
                self.channel(payload).review("codex", {})

    def test_refusal_preserves_http_error_handling_and_public_issue_pin(self):
        with self.assertRaises(HTTPError) as error:
            ProviderWorkerHttp(self.channel(status=409)).open(
                Request("http://127.0.0.1:10000/v1/runs/async", data=b"{}")
            )
        self.assertEqual(error.exception.code, 409)
        with self.assertRaises(GraphWorkerError):
            self.channel().issue("other-issue", [], "open", 1)

    def test_bootstrap_contains_no_capability_field(self):
        job = ProviderWorkerJob(
            job_id=uuid4(),
            flow_id=uuid4(),
            graph={},
            graph_digest="a" * 64,
            timeout_seconds=60.0,
            providers=(ProviderNodeRoute(vertex_id="codex", port=10000),),
            catalog={
                "entries": (
                    {
                        "component_type": "Codex",
                        "classification": "agent",
                        "code_digest": "b" * 64,
                    },
                )
            },
        )
        self.assertNotIn("capability", job.private_payload())
        self.assertEqual(
            ProviderWorkerJob.model_validate_json(job.model_dump_json()), job
        )
        from pydantic import ValidationError

        for updates in (
            {"host_github": ("codex",)},
            {"host_github": ("same",), "private_github": ("same",)},
            {"host_github": ("same",), "public_issues": ("same",)},
            {"host_github": ("same", "same")},
        ):
            with self.subTest(updates=updates), self.assertRaises(ValidationError):
                ProviderWorkerJob.model_validate({**job.model_dump(), **updates})

    def test_channel_is_one_job_only_and_requires_the_native_run_identity(self):
        from unittest.mock import patch

        job_id = uuid4()
        channel = self.channel()
        channel.job.job_id = job_id
        with patch.object(ProviderWorkerChannel, "_active", None):
            self.assertIsNone(ProviderWorkerChannel.for_graph(None))
            with patch.object(ProviderWorkerChannel, "_active", channel):
                self.assertIs(
                    ProviderWorkerChannel.for_graph(SimpleNamespace(run_id=job_id)),
                    channel,
                )
                with self.assertRaises(GraphWorkerError):
                    ProviderWorkerChannel.install(channel.job, BytesIO(), BytesIO())
                for run_id in (uuid4(), "malformed", None):
                    with (
                        self.subTest(run_id=run_id),
                        self.assertRaises(GraphWorkerError),
                    ):
                        ProviderWorkerChannel.for_graph(SimpleNamespace(run_id=run_id))

    def test_missing_payload_and_refused_private_calls_never_fall_back(self):
        from pydantic import ValidationError

        for reply in (
            {"version": 2, "request_id": 1, "status": 200},
            {"version": 2, "request_id": 2, "status": 200, "payload": {}},
            {"version": 2, "request_id": 1, "status": 403, "payload": {}},
        ):
            channel = self.channel()
            incoming = BytesIO()
            GraphWorkerChannel.write_message(incoming, reply)
            incoming.seek(0)
            channel.incoming = incoming
            with (
                self.subTest(reply=reply),
                self.assertRaises((GraphWorkerError, ValidationError)),
            ):
                channel.inspect("private", [], "open", 1)
