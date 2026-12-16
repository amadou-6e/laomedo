"""Actual job-owner lease/custody composition; synthetic HTTP, never live writes."""

import asyncio
from contextlib import closing
from concurrent.futures import TimeoutError as FutureTimeoutError
from importlib.util import find_spec
from pathlib import Path
import tempfile
import threading
from time import monotonic
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

if find_spec("httpx2") is None or find_spec("authlib") is None:
    raise unittest.SkipTest(
        "Optional private GitHub protocol dependencies are not installed"
    )

from httpx2 import MockTransport, Response
from pydantic import SecretStr

from laomedo.github.connections.client import GitHubReadClient
from laomedo.github.connections.errors import GitHubRepositoryAccessError
from laomedo.github.connections.journal import GitHubConnectionJournal
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.connections.service import GitHubConnectionService
from laomedo.github.connections.settings import GITHUB_CALLBACK_PATH
from laomedo.github.node_runs.access import GitHubNodeAccess
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import (
    GitHubNodeSelection,
    GitHubWorkerOperationRequest,
    GitHubWorkerFeedbackRequest,
)
from laomedo.github.node_runs.operations import GitHubWriteSession
from laomedo.github.node_runs.operations import GitHubFeedbackSession
from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from laomedo.github.transport.rest.transport import GitHubRestTransport
from laomedo.host.mediation.store import MediationStore
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerCall
from test_github.test_connections.fixtures import (
    ConnectionOAuthFactory,
    ConnectionVaultFixture,
)
from test_github.test_issues.provider import FakeGitHub
from test_github.test_pull_requests.provider import FakeGitHub as FakePRGitHub


class ProviderGitHubGrantLifecycleTests(unittest.IsolatedAsyncioTestCase):
    """The real owner must retain issuance and revocation independently of callers."""

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.owner, self.job, self.flow = uuid4(), uuid4(), uuid4()
        self.active = True
        self.requests = []
        self.installation_permissions = {
            "issues": "write",
            "pull_requests": "write",
            "contents": "read",
        }
        self.effects = FakeGitHub()
        self.effect_requests = []
        self.effect_hook = None
        self.scope = GitHubConnectionScope(
            owner_id=self.owner,
            lease_binding=SecretStr("synthetic-lease"),
            check=self.check,
        )
        self.connections = GitHubConnectionService(
            GitHubConnectionJournal(root / "connections.sqlite"),
            ConnectionVaultFixture(),
            callback_uri="http://127.0.0.1:17885" + GITHUB_CALLBACK_PATH,
            commit_lock=asyncio.Lock(),
            read_client=self.reader,
            clock=lambda: 1000.0,
        )
        pending = await self.connections.begin_token(
            self.scope, SecretStr("github_pat_synthetic")
        )
        record = await self.connections.confirm(
            self.scope, UUID(pending["request_id"]), (456,)
        )
        self.connection = UUID(record["id"])
        repository = self.connections.selected_repository(
            self.owner, self.connection, "owner/repo"
        )
        self.authority = GitHubRunAuthority(self.connections)
        self.nodes = GitHubNodeAccess(
            self.connections,
            MediationStore(root / "effects.sqlite"),
            transport=Mock(
                side_effect=AssertionError("No effect HTTP is part of this check")
            ),
        )
        self.selection = GitHubNodeSelection(
            vertex_id="private",
            kind="issue",
            connection_id=self.connection,
            repository=repository,
            number=1,
            operations=("modify",),
        )
        self.prepared = SimpleNamespace(
            github_nodes=(self.selection,),
            plan=SimpleNamespace(deadline=monotonic() + 120),
            job=SimpleNamespace(
                job_id=self.job,
                flow_id=self.flow,
                private_github=("private",),
                graph={"nodes": [{"id": "private"}], "edges": []},
            ),
        )
        self.bridge = ProviderGitHubRun(
            self.authority,
            self.nodes,
            self.prepared,
            SimpleNamespace(scope=self.scope, check=self.check),
            service_instance="synthetic-native-broker-instance",
        )
        self.addAsyncCleanup(self.cleanup_run)
        approval, _ = await self.authority.prepare(
            self.scope,
            self.flow,
            self.prepared.job.graph,
            self.prepared.github_nodes,
        )
        await self.bridge.open(approval)
        request = GitHubWorkerOperationRequest(
            job_id=self.job,
            vertex_id="private",
            labels=[],
            state="all",
            number=1,
            operation={
                "action": "modify",
                "request_id": "intent",
                "changes": {"title": "Scoped change"},
            },
        )
        self.session = GitHubWriteSession(
            self.authority,
            self.nodes,
            self.bridge.capability,
            request,
            deadline=self.prepared.plan.deadline,
        )

    async def check(self):
        if not self.active:
            raise GitHubNodeAuthorizationError()

    def reader(self, credential):
        return GitHubReadClient(credential, transport=MockTransport(self.respond))

    def respond(self, request):
        self.requests.append((request.method, request.url.path))
        repository = {"id": 456, "full_name": "owner/repo", "private": True}
        data = {
            "/user": {"id": 123, "login": "synthetic"},
            "/user/repos": [repository],
            "/repos/owner/repo": repository,
            "/repos/owner/repo/branches": [],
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
                "repositories": [repository],
            },
        }
        return Response(200, json=data[request.url.path])

    def effect_transport(self, repository, token, *, before_dispatch=None):
        return GitHubRestTransport(
            repository, token, opener=self, before_dispatch=before_dispatch
        )

    def open(self, request, timeout=15):
        self.effect_requests.append((request.get_method(), request.full_url))
        if self.effect_hook is not None:
            self.effect_hook(request)
        return self.effects.open(request, timeout=timeout)

    def operation_call(self, *, changes=None, request_id="intent"):
        return ProviderWorkerCall(
            request_id=1,
            action="private_github_operation",
            vertex_id="private",
            body={
                "labels": [],
                "state": "all",
                "number": 1,
                "operation": {
                    "action": "modify",
                    "request_id": request_id,
                    "changes": changes or {"title": "Approved change"},
                },
            },
        )

    async def operation_result(self, call=None, *, private_allowed=True):
        receipt = await asyncio.to_thread(
            self.bridge.operate_dispatch, call or self.operation_call()
        )
        return await asyncio.to_thread(
            receipt.response, private_allowed=private_allowed
        )

    async def browser_connection(self):
        """Use the real connection lifecycle with synthetic OAuth and App GETs."""
        self.bridge.close()
        await self.bridge.drain()
        prior = self.connections.journal.get(self.owner, self.connection)
        await self.connections.disconnect(self.scope, self.connection, prior.generation)
        self.connections.oauth_client = ConnectionOAuthFactory()
        await self.connections.configure_app(
            self.scope,
            client_id="Iv1.synthetic",
            slug="synthetic-app",
            secret=SecretStr("synthetic-client-secret"),
        )
        app = self.connections.journal.app(self.owner)
        pending = await self.connections.begin(self.scope, app_id=app.id)
        state = parse_qs(urlsplit(pending["authorization_url"]).query)["state"][0]
        callback = SecretStr(
            self.connections.callback_uri
            + "?"
            + urlencode({"code": "synthetic", "state": state})
        )
        pending = await self.connections.complete(self.scope, callback)
        record = await self.connections.confirm(
            self.scope, UUID(pending["request_id"]), (456,)
        )
        self.connection = UUID(record["id"])
        self.job = uuid4()
        self.prepared.job.job_id = self.job
        self.selection = self.selection.model_copy(
            update={"connection_id": self.connection}
        )
        self.prepared.github_nodes = (self.selection,)
        self.bridge = ProviderGitHubRun(
            self.authority,
            self.nodes,
            self.prepared,
            SimpleNamespace(scope=self.scope, check=self.check),
            service_instance="synthetic-native-broker-instance",
        )
        approval = None
        if self.selection.operations:
            approval, _ = await self.authority.prepare(
                self.scope,
                self.flow,
                self.prepared.job.graph,
                self.prepared.github_nodes,
            )
        await self.bridge.open(approval)

    async def test_actual_owner_uses_canonical_custody_gateway_and_replay_journal(self):
        self.nodes.transport = self.effect_transport
        result = await self.operation_result()
        self.assertEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(result["issue"]["title"], "Approved change")
        self.assertEqual(await self.operation_result(), result)
        self.assertEqual(self.effects.patch_count, 1)
        refused = await self.operation_result(
            self.operation_call(changes={"title": "Conflicting change"})
        )
        self.assertEqual(refused["operation"]["status"], "unknown")
        self.assertEqual(self.effects.patch_count, 1)

    async def test_cached_prior_effect_is_masked_unknown_when_outer_release_is_lost(
        self,
    ):
        self.nodes.transport = self.effect_transport
        await self.operation_result()
        masked = await self.operation_result(private_allowed=False)
        self.assertIsNone(masked["issue"])
        self.assertEqual(
            masked["operation"],
            {"status": "unknown", "error_category": "issue_write_unknown"},
        )
        self.assertEqual(self.effects.patch_count, 1)

    async def test_disconnect_after_dispatch_masks_result_and_never_replays_the_write(
        self,
    ):
        self.nodes.transport = self.effect_transport
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hold_patch(request):
            if request.get_method() == "PATCH":
                entered.set()
                if not release.wait(5):
                    raise AssertionError("fixture PATCH was not released")

        self.effect_hook = hold_patch
        operation = asyncio.create_task(self.operation_result())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            record = self.connections.journal.get(self.owner, self.connection)
            await self.connections.disconnect(
                self.scope, self.connection, record.generation
            )
        finally:
            release.set()
        result = await operation
        self.assertIsNone(result["issue"])
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(self.effects.patch_count, 1)
        again = await self.operation_result()
        self.assertEqual(again["operation"]["status"], "unknown")
        self.assertEqual(self.effects.patch_count, 1)

    async def reopen_selection(self, *, kind="issue", operations=("modify",)):
        self.bridge.close()
        await self.bridge.drain()
        self.job = uuid4()
        self.prepared.job.job_id = self.job
        self.selection = self.selection.model_copy(
            update={"kind": kind, "operations": operations}
        )
        self.prepared.github_nodes = (self.selection,)
        self.bridge = ProviderGitHubRun(
            self.authority,
            self.nodes,
            self.prepared,
            SimpleNamespace(scope=self.scope, check=self.check),
            service_instance="synthetic-native-broker-instance",
        )
        approval = None
        if self.selection.operations:
            approval, _ = await self.authority.prepare(
                self.scope,
                self.flow,
                self.prepared.job.graph,
                self.prepared.github_nodes,
            )
        await self.bridge.open(approval)

    async def test_pr_modify_uses_expected_digest_and_pins_head_base_through_owner(
        self,
    ):
        await self.reopen_selection(kind="pr")
        self.effects = FakePRGitHub()
        self.nodes.transport = self.effect_transport
        read = ProviderWorkerCall(
            request_id=1,
            action="private_github",
            vertex_id="private",
            body={"labels": [], "state": "all", "number": 1},
        )
        initial = await self.bridge.inspect(read)
        call = self.operation_call()
        call = call.model_copy(
            update={"body": {**call.body, "expected": initial["content_digest"]}}
        )
        result = await self.operation_result(call)
        self.assertEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(result["pr"]["title"], "Approved change")
        self.assertEqual(await self.operation_result(call), result)
        self.assertEqual(len(self.effects.writes), 1)

        self.effects.prs[1]["head"]["ref"] = "different-head"
        refused = await self.operation_result(
            self.operation_call(request_id="new-intent")
        )
        self.assertEqual(refused["operation"]["status"], "failed")
        self.assertEqual(len(self.effects.writes), 1)

    async def test_feedback_session_reserves_through_same_custody_and_issuer_without_proposal(
        self,
    ):
        await self.reopen_selection(kind="pr")
        self.effects = FakePRGitHub()
        self.nodes.transport = self.effect_transport
        current = await self.bridge.inspect(
            ProviderWorkerCall(
                request_id=1,
                action="private_github",
                vertex_id="private",
                body={"labels": [], "state": "all", "number": 1},
            )
        )
        request = GitHubWorkerFeedbackRequest(
            job_id=self.job,
            vertex_id="private",
            labels=[],
            state="all",
            number=1,
            expected=current["content_digest"],
        )
        session = GitHubFeedbackSession(
            self.authority,
            self.nodes,
            self.bridge.capability,
            request,
            deadline=self.prepared.plan.deadline,
            feedback_enabled=True,
        )
        grant = await self.bridge.grant_for(session)
        first = await self.bridge.run_in_thread(
            session.reserve, grant, self.bridge.issuer.mediation
        )
        repeated = await self.bridge.run_in_thread(
            session.reserve, grant, self.bridge.issuer.mediation
        )
        self.assertEqual(first, repeated)
        with closing(self.nodes.mediation._connect()) as db:
            row = db.execute(
                "SELECT request_id FROM pr_feedback_tickets WHERE ticket=?",
                (first["ticket"],),
            ).fetchone()
        self.assertEqual(row[0], request.reservation_id())
        self.assertNotIn("operation", request.model_dump())
        self.assertEqual(self.effects.writes, [])
        await self.bridge.issuer.renew(run_in_thread=self.bridge.run_in_thread)
        write_request = GitHubWorkerOperationRequest(
            job_id=self.job,
            vertex_id="private",
            labels=[],
            state="all",
            number=1,
            operation={
                "action": "modify",
                "request_id": "another-intent",
                "changes": {"title": "Scoped"},
            },
        )
        write_session = GitHubWriteSession(
            self.authority,
            self.nodes,
            self.bridge.capability,
            write_request,
            deadline=self.prepared.plan.deadline,
        )
        self.assertIs(await self.bridge.grant_for(write_session), grant)
        self.assertEqual(len(self.grant_rows()), 1)
        self.bridge.close()
        with self.assertRaises(GitHubNodeAuthorizationError):
            await asyncio.to_thread(
                session.reserve, grant, self.bridge.issuer.mediation
            )
        self.assertEqual(self.effects.writes, [])

    async def test_feedback_session_cannot_borrow_issue_readonly_or_unprepared_authority(
        self,
    ):
        for enabled, kind, operations, number in (
            (False, "pr", ("modify",), 1),
            (True, "issue", ("modify",), 1),
            (True, "pr", (), 1),
            (True, "pr", ("modify",), 2),
        ):
            with self.subTest(
                enabled=enabled, kind=kind, operations=operations, number=number
            ):
                await self.reopen_selection(kind=kind, operations=operations)
                request = GitHubWorkerFeedbackRequest(
                    job_id=self.job,
                    vertex_id="private",
                    labels=[],
                    state="all",
                    number=number,
                    expected="sha256:" + "a" * 64,
                )
                session = GitHubFeedbackSession(
                    self.authority,
                    self.nodes,
                    self.bridge.capability,
                    request,
                    deadline=self.prepared.plan.deadline,
                    feedback_enabled=enabled,
                )
                with self.assertRaises(GitHubNodeOperationNotApproved):
                    await self.bridge.grant_for(session)
                self.assertEqual(self.grant_rows(), [])
        self.assertEqual(self.effect_requests, [])

    async def test_close_uses_the_exact_approved_action_through_owner(self):
        await self.reopen_selection(operations=("close",))
        self.nodes.transport = self.effect_transport
        call = self.operation_call()
        call = call.model_copy(
            update={
                "body": {
                    **call.body,
                    "operation": {"action": "close", "request_id": "close-intent"},
                }
            }
        )
        result = await self.operation_result(call)
        self.assertEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(result["issue"]["state"], "closed")
        self.assertEqual(await self.operation_result(call), result)
        self.assertEqual(self.effects.patch_count, 1)

    async def test_real_dispatcher_bridge_release_and_unexpected_postcheck_failure(
        self,
    ):
        self.nodes.transport = self.effect_transport
        admission = SimpleNamespace(check_dispatch=Mock())
        controllers = SimpleNamespace(
            graph_runs=SimpleNamespace(
                plan=Mock(return_value=SimpleNamespace(nodes=()))
            )
        )
        dispatcher = ProviderGraphDispatcher(
            controllers,
            "synthetic-capability",
            "synthetic-digest",
            admission=admission,
            private_github=self.bridge,
        )
        result = await asyncio.to_thread(dispatcher.request, self.operation_call())
        self.assertEqual(result.status, 200)
        self.assertEqual(result.payload["issue"]["title"], "Approved change")
        admission.check_dispatch.side_effect = [
            None,
            RuntimeError("synthetic private detail must not escape"),
        ]
        masked = await asyncio.to_thread(dispatcher.request, self.operation_call())
        self.assertEqual(masked.status, 200)
        self.assertIsNone(masked.payload["issue"])
        self.assertEqual(masked.payload["operation"]["status"], "unknown")
        self.assertEqual(self.effects.patch_count, 1)
        self.assertEqual(
            next(iter(dispatcher.failures.values()))["code"], "issue_write_unknown"
        )

    async def test_unreadable_journal_cannot_turn_a_refusal_into_proven_failure(self):
        with patch.object(
            self.nodes.mediation,
            "effect",
            side_effect=OSError("synthetic private detail"),
        ):
            self.bridge.renewal_failure = GitHubRepositoryAccessError.code
            result = await self.operation_result()
        self.assertIsNone(result["issue"])
        self.assertEqual(result["operation"]["status"], "unknown")

    async def test_closed_owner_cannot_erase_a_prior_confirmed_intent(self):
        self.nodes.transport = self.effect_transport
        self.assertEqual(
            (await self.operation_result())["operation"]["status"], "succeeded"
        )
        self.bridge.close()
        result = await self.operation_result()
        self.assertIsNone(result["issue"])
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(self.effects.patch_count, 1)

    async def test_refusal_journal_read_does_not_block_loop_and_is_retained(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.nodes.mediation.effect

        def hold_read(*args):
            entered.set()
            if not release.wait(5):
                raise AssertionError("fixture journal read was not released")
            return original(*args)

        self.bridge.renewal_failure = GitHubRepositoryAccessError.code
        with patch.object(self.nodes.mediation, "effect", side_effect=hold_read):
            operation = asyncio.create_task(self.operation_result())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                self.assertTrue(self.bridge.pending)
                self.bridge.close()
                drain = asyncio.create_task(self.bridge.drain())
                await asyncio.sleep(0)
                self.assertFalse(drain.done())
            finally:
                release.set()
            result = await operation
            await drain
        self.assertEqual(result["operation"]["status"], "failed")
        self.assertEqual(self.bridge.pending, set())
        self.assertEqual(self.effect_requests, [])

    async def test_actual_app_permission_denial_and_upgrade_compose_through_owner(self):
        await self.browser_connection()
        self.nodes.transport = self.effect_transport
        self.installation_permissions["issues"] = "read"
        denied = await self.operation_result()
        self.assertEqual(
            denied["operation"],
            {"status": "failed", "error_category": "github_app_permissions_required"},
        )
        self.assertEqual(self.effect_requests, [])
        self.installation_permissions["issues"] = "write"
        accepted = await self.operation_result()
        self.assertEqual(accepted["operation"]["status"], "succeeded")
        self.assertEqual(self.effects.patch_count, 1)
        self.assertIn(("GET", "/user/installations"), self.requests)

    async def test_worker_cannot_supply_authority_or_widen_the_admitted_target(self):
        self.nodes.transport = self.effect_transport
        original = self.operation_call()
        malformed = (
            {**original.body, "connection_id": str(uuid4())},
            {**original.body, "job_id": str(uuid4())},
            {
                **original.body,
                "operation": {**original.body["operation"], "grant_ref": "forged"},
            },
        )
        for body in malformed:
            with self.subTest(body_keys=tuple(body)):
                call = original.model_copy(update={"body": body})
                with self.assertRaises(GitHubNodeAuthorizationError):
                    await self.operation_result(call)
        for update in (
            {"number": 2},
            {"operation": {"action": "close", "request_id": "other"}},
        ):
            result = await self.operation_result(
                original.model_copy(update={"body": {**original.body, **update}})
            )
            self.assertEqual(result["operation"]["status"], "failed")
        self.assertEqual(self.effect_requests, [])

    async def test_dispatch_timeout_inactivates_guard_and_retains_actual_patch(self):
        self.nodes.transport = self.effect_transport
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hold_patch(request):
            if request.get_method() == "PATCH":
                entered.set()
                if not release.wait(5):
                    raise AssertionError("fixture PATCH was not released")

        self.effect_hook = hold_patch
        original = asyncio.run_coroutine_threadsafe

        def expire_after_patch(coroutine, loop):
            future = original(coroutine, loop)
            if coroutine.cr_code.co_name != "operate":
                return future
            result = Mock()

            def timeout(*, timeout):
                if not entered.wait(3):
                    raise AssertionError("fixture PATCH never started")
                raise FutureTimeoutError()

            result.result.side_effect = timeout
            result.cancel.side_effect = future.cancel
            return result

        with patch(
            "laomedo.integrations.langflow.execution.providers.github.asyncio.run_coroutine_threadsafe",
            side_effect=expire_after_patch,
        ):
            result = await self.operation_result()
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertIsNone(result["issue"])
        self.assertTrue(self.bridge.pending)
        for attempt in self.bridge.attempts:
            with self.assertRaises(GitHubNodeAuthorizationError):
                attempt.before_dispatch()
        self.bridge.close()
        drain = asyncio.create_task(self.bridge.drain())
        try:
            await asyncio.sleep(0)
            self.assertFalse(drain.done())
        finally:
            release.set()
        await drain
        self.assertEqual(self.effects.patch_count, 1)
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))

    async def test_dispatch_timeout_before_preparation_cannot_start_effect_http(self):
        self.nodes.transport = self.effect_transport
        entered = threading.Event()
        original_operate = self.bridge.operate
        attempts = []

        async def before_preparation(request, attempt):
            attempts.append(attempt)
            entered.set()
            await asyncio.Event().wait()
            return await original_operate(request, attempt)

        original = asyncio.run_coroutine_threadsafe

        def expire_before_preparation(coroutine, loop):
            future = original(coroutine, loop)
            if coroutine.cr_code.co_name != "before_preparation":
                return future
            result = Mock()

            def timeout(*, timeout):
                if not entered.wait(3):
                    raise AssertionError("fixture coroutine never started")
                raise FutureTimeoutError()

            result.result.side_effect = timeout
            result.cancel.side_effect = future.cancel
            return result

        with (
            patch.object(self.bridge, "operate", new=before_preparation),
            patch(
                "laomedo.integrations.langflow.execution.providers.github.asyncio.run_coroutine_threadsafe",
                side_effect=expire_before_preparation,
            ),
        ):
            result = await self.operation_result()
        self.assertEqual(result["operation"]["status"], "unknown")
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempts[0].before_dispatch()
        self.assertEqual(self.effect_requests, [])
        self.assertIsNone(self.bridge.issuer)

    async def cleanup_run(self):
        self.bridge.close()
        await self.bridge.drain()

    def grant_rows(self):
        with closing(self.nodes.mediation._connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT revoked_at FROM grants WHERE run_id=?", (str(self.job),)
                )
            ]

    async def test_owner_stops_renewal_and_revokes_after_inner_issuance_settles(self):
        original = MediationStore.issue
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def committed_then_wait(store, *args, **kwargs):
            result = original(store, *args, **kwargs)
            entered.set()
            if not release.wait(5):
                raise AssertionError("fixture issuance was not released")
            return result

        with patch.object(MediationStore, "issue", new=committed_then_wait):
            issuing = asyncio.create_task(self.bridge.grant_for(self.session))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                issuing.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await issuing
                self.assertTrue(self.bridge.issuer.closed)
                self.bridge.close()
                drain = asyncio.create_task(self.bridge.drain())
                await asyncio.sleep(0)
                self.assertFalse(drain.done())
                self.assertEqual(len(self.bridge.pending), 1)
            finally:
                release.set()
            await drain
        self.assertTrue(self.grant_rows())
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))
        self.assertEqual(self.bridge.pending, set())
        self.assertFalse(self.session.attempt.deactivate())

    async def test_failed_revocation_keeps_a_retryable_owner_receipt(self):
        await self.bridge.grant_for(self.session)
        issuer = self.bridge.issuer
        original = issuer.revoke
        self.bridge.close()
        with patch.object(
            issuer, "revoke", side_effect=OSError("synthetic storage failure")
        ):
            with self.assertRaises(OSError):
                await self.bridge.drain()
        self.assertIsNotNone(self.bridge.revocation)
        self.assertTrue(self.bridge.revocation.done())
        self.assertTrue(self.bridge.renewal.done())
        self.assertFalse(issuer.current(str(self.connection), 1, "owner/repo"))
        await self.bridge.drain()
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))
        self.assertEqual(original(), 0)

    async def test_cancelling_drain_keeps_the_actual_revocation_thread(self):
        await self.bridge.grant_for(self.session)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.bridge.issuer.revoke

        def held_revocation():
            entered.set()
            if not release.wait(5):
                raise AssertionError("fixture revocation was not released")
            return original()

        with patch.object(
            self.bridge.issuer, "revoke", side_effect=held_revocation
        ) as revoke:
            self.bridge.close()
            drain = asyncio.create_task(self.bridge.drain())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                drain.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await drain
                self.assertFalse(self.bridge.revocation.done())
                retry = asyncio.create_task(self.bridge.drain())
                await asyncio.sleep(0)
                self.assertFalse(retry.done())
            finally:
                release.set()
            await retry
            self.assertEqual(revoke.call_count, 1)
        self.assertTrue(all(row["revoked_at"] is not None for row in self.grant_rows()))

    async def test_transient_renewal_failure_inactivates_the_whole_issuer(self):
        with patch(
            "laomedo.integrations.langflow.execution.providers.github.GITHUB_NODE_GRANT_RENEW_SECONDS",
            0,
        ):
            await self.bridge.grant_for(self.session)
            with patch.object(
                self.connections,
                "authorize_operation",
                new=AsyncMock(side_effect=GitHubRepositoryAccessError()),
            ):
                await asyncio.wait_for(self.bridge.renewal, timeout=2)
        self.assertTrue(self.bridge.issuer.closed)
        self.assertEqual(self.bridge.renewal_failure, GitHubRepositoryAccessError.code)
        result = await self.operation_result()
        self.assertEqual(
            result["operation"],
            {"status": "failed", "error_category": GitHubRepositoryAccessError.code},
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.session.attempt.before_dispatch()
        self.assertTrue(all(method == "GET" for method, _ in self.requests))

    async def test_no_write_lease_without_the_initialized_broker_instance(self):
        self.bridge.service_instance = None
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.bridge.grant_for(self.session)
        self.assertIsNone(self.bridge.issuer)
        self.assertEqual(self.grant_rows(), [])
