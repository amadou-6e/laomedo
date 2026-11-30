"""Real local client/service/gateway boundary; no live GitHub, model or browser claim."""

import asyncio
from time import monotonic
from threading import Event
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import AsyncMock, Mock

from laomedo.github.node_runs.errors import (
    GitHubNodeAuthorizationError,
    GitHubNodeOperationNotApproved,
)
from laomedo.integrations.langflow.execution.providers.host import HostGitHubRun
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.models import (
    HostGitHubSelection,
    ProviderWorkerCall,
)
from laomedo.integrations.langflow.feedback.models import PRFeedbackBinding
from test_langflow.test_execution.test_providers.host_fixtures import HostServiceFixture


class ConfiguredHostTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.services = HostServiceFixture()
        self.addCleanup(self.services.close)
        self.services.open()
        self.selections = tuple(
            HostGitHubSelection(
                vertex_id=kind,
                kind=kind,
                repository_url="https://github.com/owner/repo",
                number=1,
            )
            for kind in ("issue", "pr")
        )
        self.prepared = SimpleNamespace(
            plan=SimpleNamespace(
                deadline=monotonic() + 60, nodes=(), profile_id=uuid4()
            ),
            job=SimpleNamespace(job_id=uuid4(), host_github=("issue", "pr")),
            host_nodes=self.selections,
        )
        self.admission = SimpleNamespace(check=AsyncMock(), check_dispatch=Mock())
        self.bridge = HostGitHubRun(self.prepared, self.admission)
        self.addAsyncCleanup(self.close_bridge)

    async def close_bridge(self):
        self.bridge.close()
        await self.bridge.drain()

    def call(self, kind, action, **extra):
        return ProviderWorkerCall(
            request_id=1,
            action=action,
            vertex_id=kind,
            body={"number": 1, "labels": [], "state": "open", **extra},
        )

    async def test_real_authenticated_host_reads_and_scoped_operations(self):
        for kind in ("issue", "pr"):
            with self.subTest(kind=kind):
                result = await asyncio.to_thread(
                    self.bridge.inspect_dispatch, self.call(kind, "host_inspect")
                )
                self.assertEqual(result[kind]["number"], 1)
                receipt = await asyncio.to_thread(
                    self.bridge.operate_dispatch,
                    self.call(
                        kind,
                        "host_operate",
                        operation={
                            "action": "modify",
                            "request_id": "host-update",
                            "grant_ref": "grant",
                            "changes": {"title": "Configured update"},
                        },
                    ),
                )
                result = await asyncio.to_thread(receipt.response, private_allowed=True)
                self.assertEqual(result["operation"]["status"], "succeeded")
                self.assertEqual(result[kind]["title"], "Configured update")

    async def test_dispatcher_releases_the_complete_host_read_and_effect_envelopes(
        self,
    ):
        controllers = Mock()
        controllers.graph_runs.plan.return_value = self.prepared.plan
        dispatcher = ProviderGraphDispatcher(
            controllers,
            "synthetic-host-plan",
            "sha256:" + "a" * 64,
            admission=self.admission,
            host_github=self.bridge,
        )
        read = await asyncio.to_thread(
            dispatcher.request, self.call("pr", "host_inspect")
        )
        self.assertEqual(read.status, 200)
        self.assertEqual(read.payload["pr"]["number"], 1)
        result = await asyncio.to_thread(
            dispatcher.request,
            self.call(
                "pr",
                "host_operate",
                operation={
                    "action": "close",
                    "request_id": "dispatcher-host-close",
                    "grant_ref": "grant",
                },
            ),
        )
        self.assertEqual(result.status, 200)
        self.assertEqual(result.payload["operation"]["status"], "succeeded")

    async def test_target_filter_path_and_backend_mismatch_refuse_before_service(self):
        for extra in (
            {"number": 2},
            {"labels": ["backend"]},
            {"state": "all"},
            {"repository_url": "https://github.com/other/repo"},
        ):
            with (
                self.subTest(extra=extra),
                self.assertRaises(GitHubNodeAuthorizationError),
            ):
                await asyncio.to_thread(
                    self.bridge.inspect_dispatch,
                    self.call("pr", "host_inspect", **extra),
                )
        for changes in (
            {"action": "private_github"},
            {"vertex_id": "saved"},
            {"path": "http://example.test/"},
        ):
            call = self.call("pr", "host_inspect").model_copy(update=changes)
            with (
                self.subTest(changes=changes),
                self.assertRaises(GitHubNodeAuthorizationError),
            ):
                await asyncio.to_thread(self.bridge.inspect_dispatch, call)
        self.assertEqual(self.services.cases["pr"].provider.writes, [])

    async def test_invalid_host_reference_cannot_mint_authority_or_write(self):
        for kind in ("issue", "pr"):
            with self.subTest(kind=kind):
                receipt = await asyncio.to_thread(
                    self.bridge.operate_dispatch,
                    self.call(
                        kind,
                        "host_operate",
                        operation={
                            "action": "close",
                            "request_id": "invalid-reference",
                            "grant_ref": "saved-account-approval",
                        },
                    ),
                )
                result = await asyncio.to_thread(receipt.response, private_allowed=True)
                self.assertEqual(result["operation"]["status"], "failed")
                self.assertEqual(
                    result["operation"]["error_category"], kind + "_grant_unavailable"
                )
                if kind == "issue":
                    self.assertEqual(self.services.cases[kind].provider.patch_count, 0)
                else:
                    self.assertEqual(self.services.cases[kind].provider.writes, [])

    async def refuse_after_write(self):
        if self.services.cases["pr"].provider.writes:
            raise GitHubNodeAuthorizationError()

    async def test_lost_admission_after_actual_write_is_never_a_pre_dispatch_failure(
        self,
    ):
        self.admission.check.side_effect = self.refuse_after_write
        receipt = await asyncio.to_thread(
            self.bridge.operate_dispatch,
            self.call(
                "pr",
                "host_operate",
                operation={
                    "action": "close",
                    "request_id": "lost-admission",
                    "grant_ref": "grant",
                },
            ),
        )
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertIsNone(result["pr"])
        self.assertEqual(len(self.services.cases["pr"].provider.writes), 1)

    async def test_effect_dispatch_refuses_blocking_its_own_loop(self):
        call = self.call(
            "pr",
            "host_operate",
            operation={
                "action": "close",
                "request_id": "same-loop",
                "grant_ref": "grant",
            },
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.bridge.operate_dispatch(call)
        self.assertEqual(self.services.cases["pr"].provider.writes, [])

    async def test_lost_remote_ack_and_later_closed_refusal_keep_possible_effect(self):
        provider = self.services.cases["pr"].provider
        provider.timeout_after_write = True
        call = self.call(
            "pr",
            "host_operate",
            operation={
                "action": "modify",
                "request_id": "uncertain-host-intent",
                "grant_ref": "grant",
                "changes": {"title": "Uncertain host update"},
            },
        )
        receipt = await asyncio.to_thread(self.bridge.operate_dispatch, call)
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(len(provider.writes), 1)
        refused = call.model_copy(deep=True)
        refused.body["operation"]["grant_ref"] = "saved-account-approval"
        receipt = await asyncio.to_thread(self.bridge.operate_dispatch, refused)
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(len(provider.writes), 1)
        self.bridge.close()
        await self.bridge.drain()
        again = await asyncio.to_thread(self.bridge.operate_dispatch, call)
        result = await asyncio.to_thread(again.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertIsNone(result["pr"])
        self.assertEqual(len(provider.writes), 1)

    def blocked_read(self, raw):
        self.entered.set()
        if not self.released.wait(timeout=10):
            raise TimeoutError("synthetic blocked host request")

    async def test_cancelled_caller_retains_actual_host_thread_until_drain(self):
        self.entered, self.released = Event(), Event()
        self.addCleanup(self.released.set)
        provider = self.services.cases["pr"].provider
        provider.before_read = self.blocked_read
        call = self.call(
            "pr",
            "host_operate",
            operation={
                "action": "close",
                "request_id": "cancelled-host-intent",
                "grant_ref": "grant",
            },
        )
        caller = asyncio.create_task(
            asyncio.to_thread(self.bridge.operate_dispatch, call)
        )
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            self.bridge.close()
            draining = asyncio.create_task(self.bridge.drain())
            await asyncio.sleep(0)
            self.assertFalse(draining.done())
            self.assertTrue(self.bridge.pending)
        finally:
            self.released.set()
        await draining
        self.assertEqual(self.bridge.pending, set())
        receipt = await asyncio.to_thread(self.bridge.operate_dispatch, call)
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(len(provider.writes), 1)

    async def test_host_feedback_keeps_ticket_and_uses_actual_original_proposal(self):
        self.bridge.close()
        await self.bridge.drain()
        self.bridge = HostGitHubRun(
            self.prepared,
            self.admission,
            feedbacks=(
                PRFeedbackBinding(
                    pr_vertex="pr",
                    agent_vertex="codex",
                    agent_output="answer",
                    skill_vertices=(),
                ),
            ),
        )
        with self.assertRaises(GitHubNodeOperationNotApproved):
            self.bridge.check_feedback_start("codex")
        initial = await asyncio.to_thread(
            self.bridge.inspect_dispatch, self.call("pr", "host_inspect")
        )
        call = self.call(
            "pr",
            "host_reserve_feedback",
            state="all",
            expected=initial["content_digest"],
        )
        result = await asyncio.to_thread(self.bridge.reserve_feedback_dispatch, call)
        self.assertEqual(result, {"status": "prepared"})
        self.bridge.check_feedback_start("codex")
        operation = {
            "action": "modify",
            "changes": {"title": "Original Agent proposal"},
        }
        call = ProviderWorkerCall(
            request_id=2,
            action="host_apply_feedback",
            vertex_id="pr",
            body={"operation": operation},
        )
        receipt = await asyncio.to_thread(
            self.bridge.apply_feedback_dispatch,
            call,
            Mock(return_value='{"action":"close"}'),
        )
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertNotEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(self.services.cases["pr"].provider.writes, [])
        receipt = await asyncio.to_thread(
            self.bridge.apply_feedback_dispatch, call, Mock(return_value=operation)
        )
        result = await asyncio.to_thread(receipt.response, private_allowed=True)
        self.assertEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(result["pr"]["title"], "Original Agent proposal")
        self.assertNotIn("ticket", result)
