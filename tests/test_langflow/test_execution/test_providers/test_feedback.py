"""Actual host feedback/custody/journal, synthetic HTTP/native records; no live inference."""

from contextlib import closing
import json
import unittest
from unittest.mock import patch

from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from test_langflow.test_execution.provider_fixtures import ProviderFeedbackFixture


class ProviderFeedbackTests(unittest.IsolatedAsyncioTestCase):
    """Only an admitted original Agent's acknowledged proposal can consume its ticket."""

    async def asyncSetUp(self):
        self.fixture = ProviderFeedbackFixture()
        self.addAsyncCleanup(self.fixture.close)
        await self.fixture.open()

    async def test_reserve_has_no_ticket_in_pipe_and_apply_binds_original_agent(self):
        case = self.fixture
        result = await case.reserve()
        self.assertEqual(result.status, 200)
        self.assertEqual(result.payload, {"status": "prepared"})
        reservation = case.bridge.feedback_reservations["pr"]
        self.assertEqual(reservation.model_dump(), {})
        self.assertNotIn(reservation.ticket.get_secret_value(), repr(reservation))
        request = reservation.request.operation_request(case.answer)
        self.assertEqual(request.effect_id(), reservation.request.reservation_id())
        reply = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(reply.payload["operation"]["status"], "succeeded")
        self.assertEqual(case.provider.writes[0][2], {"title": "Agent proposal"})
        case.controllers.graph_runs.run_for_vertex.assert_called_with(
            "synthetic-provider-capability", case.plan.graph_digest, "agent"
        )
        case.controllers.graph_native.assert_called_with(
            case.connections.owner, case.node
        )
        case.controllers.graph_native.return_value.runner.status.assert_called_with(
            "native-agent-run"
        )

    async def test_agent_start_requires_host_reservation_before_native_dispatch(self):
        case = self.fixture
        body = {"request_id": "e4d43388-6063-43dd-9c01-3909bc22fef0"}
        before = await case.request("http", body, vertex="agent", path="/v1/runs/async")
        self.assertEqual(before.status, 409)
        self.assertEqual(
            before.payload["error_category"], "github_node_operation_not_approved"
        )
        case.controllers.start_graph_node.assert_not_called()
        self.assertEqual(case.bridge.feedback_reservations, {})
        await case.reserve()
        case.controllers.start_graph_node.return_value = {
            **case.record,
            "run_id": "native-agent-run",
        }
        after = await case.request("http", body, vertex="agent", path="/v1/runs/async")
        self.assertEqual(after.status, 202)
        case.controllers.start_graph_node.assert_called_once_with(
            "synthetic-provider-capability", case.plan.graph_digest, "agent", body
        )
        case.bridge.close()
        with self.assertRaises(GitHubNodeOperationNotApproved):
            case.bridge.check_feedback_start("agent")

    async def test_direct_operation_cannot_bypass_feedback_acknowledgement(self):
        case = self.fixture
        reply = await case.request(
            "private_github_operation",
            {
                "labels": [],
                "state": "all",
                "number": 1,
                "operation": {"action": "close", "request_id": "worker-chosen"},
            },
        )
        self.assertEqual(
            reply.payload["operation"],
            {
                "status": "failed",
                "error_category": GitHubNodeOperationNotApproved.code,
            },
        )
        self.assertEqual(case.provider.writes, [])
        self.assertIsNone(case.bridge.issuer)

    async def test_missing_native_completion_or_changed_answer_cannot_dispatch(self):
        case = self.fixture
        await case.reserve()
        for record in (
            {"status": "running", "answer": json.dumps(case.answer)},
            {"status": "completed", "answer": json.dumps({"action": "close"})},
            {"status": "completed", "answer": "not JSON"},
        ):
            with self.subTest(record=record):
                case.record = record
                reply = await case.request("apply_feedback", {"operation": case.answer})
                self.assertEqual(reply.payload["operation"]["status"], "failed")
                self.assertEqual(case.provider.writes, [])

    async def test_replayed_apply_has_one_effect_and_conflicting_native_proposal_cannot_resend(
        self,
    ):
        case = self.fixture
        await case.reserve()
        first = await case.request("apply_feedback", {"operation": case.answer})
        again = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(first.payload, again.payload)
        self.assertEqual(len(case.provider.writes), 1)
        changed = {"action": "modify", "changes": {"title": "Different proposal"}}
        case.record["answer"] = json.dumps(changed)
        refused = await case.request("apply_feedback", {"operation": changed})
        self.assertEqual(refused.payload["operation"]["status"], "unknown")
        self.assertEqual(len(case.provider.writes), 1)

    async def test_lost_remote_reply_stays_unknown_and_never_repeats_patch(self):
        case = self.fixture
        await case.reserve()
        case.provider.timeout_after_write = True
        first = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(first.payload["operation"]["status"], "unknown")
        again = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(again.payload["operation"]["status"], "unknown")
        self.assertEqual(len(case.provider.writes), 1)

    async def test_lost_host_reply_can_read_back_the_same_effect_without_another_patch(
        self,
    ):
        case = self.fixture
        await case.reserve()
        actual = case.bridge.operate

        async def lose_reply(request, attempt, **kwargs):
            await actual(request, attempt, **kwargs)
            raise TimeoutError("synthetic lost reply")

        with patch.object(case.bridge, "operate", side_effect=lose_reply):
            first = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(first.payload["operation"]["status"], "unknown")
        again = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(again.payload["operation"]["status"], "succeeded")
        self.assertEqual(len(case.provider.writes), 1)

    async def test_apply_without_reservation_cannot_issue_a_grant_or_start_native_work(
        self,
    ):
        case = self.fixture
        reply = await case.request("apply_feedback", {"operation": case.answer})
        self.assertEqual(reply.status, 409)
        self.assertIsNone(case.bridge.issuer)
        case.controllers.graph_native.assert_not_called()
        self.assertEqual(case.provider.writes, [])

    async def test_failed_private_release_masks_success_without_erasing_effect(self):
        case = self.fixture
        await case.reserve()
        original = case.provider.open

        def revoke_after_write(request, **kwargs):
            response = original(request, **kwargs)
            if request.get_method() == "PATCH":
                case.connections.revoked_lease = True
            return response

        with patch.object(case.provider, "open", side_effect=revoke_after_write):
            reply = await case.request("apply_feedback", {"operation": case.answer})
        self.assertIsNone(reply.payload["pr"])
        self.assertEqual(reply.payload["operation"]["status"], "unknown")
        self.assertEqual(len(case.provider.writes), 1)

    async def test_nonfeedback_vertex_and_injected_ticket_identity_are_refused(self):
        case = self.fixture
        initial = await case.request(
            "private_github", {"labels": [], "state": "all", "number": 1}
        )
        refused = await case.request(
            "reserve_feedback",
            {
                "labels": [],
                "state": "all",
                "number": 1,
                "expected": initial.payload["content_digest"],
            },
            vertex="other",
        )
        self.assertEqual(refused.status, 409)
        await case.reserve()
        for injected in ("request_id", "grant_ref", "ticket", "repository", "number"):
            with self.subTest(field=injected):
                reply = await case.request(
                    "apply_feedback",
                    {
                        "operation": {**case.answer, injected: "worker-chosen"},
                    },
                )
                self.assertEqual(reply.status, 409)
        self.assertEqual(case.provider.writes, [])

    async def test_repeated_reservation_has_one_durable_ticket_and_no_write(self):
        case = self.fixture
        first = await case.reserve()
        again = await case.reserve()
        self.assertEqual(first.payload, again.payload)
        with closing(case.mediation._connect()) as database:
            rows = database.execute("SELECT * FROM pr_feedback_tickets").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(case.provider.writes, [])
