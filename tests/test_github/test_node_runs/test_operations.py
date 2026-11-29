"""Current effect lifecycle guard; no HTTP, model or live integration acceptance."""

from concurrent.futures import ThreadPoolExecutor
import asyncio
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4
from pydantic import SecretStr, ValidationError

from laomedo.github.models import GitHubGrantBinding
from laomedo.github.node_runs.access import GitHubNodeAccess
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from laomedo.github.node_runs.operations import GitHubWriteAttempt
from laomedo.github.node_runs.operations import GitHubWriteSession
from laomedo.github.node_runs.models import GitHubNodeGrant, GitHubNodeSelection
from laomedo.github.node_runs.models import GitHubWorkerOperationRequest
from laomedo.github.pull_requests.models import PRContextOperation
from laomedo.github.transport.rest.transport import GitHubRestTransport
from laomedo.host.mediation.errors import KnownRejected
from laomedo.host.mediation.store import MediationStore
from test_github.test_node_runs.test_authority import NodeConnectionFixture


class GitHubWorkerOperationRequestTests(unittest.TestCase):
    """A private effect request cannot bring configured-host authority with it."""

    def setUp(self):
        self.fields = dict(
            job_id=uuid4(),
            vertex_id="selected",
            labels=[],
            state="all",
            number=7,
            operation={"action": "close", "request_id": "intent-1"},
        )

    def test_operation_has_an_exact_target_and_no_credential_or_grant(self):
        request = GitHubWorkerOperationRequest(**self.fields)
        self.assertEqual(request.number, 7)
        self.assertEqual(
            request.operation.model_dump(exclude_unset=True), self.fields["operation"]
        )
        for change in (
            {"number": None},
            {"number": True},
            {"connection_id": str(uuid4())},
            {"owner_id": str(uuid4())},
            {"grant_ref": "host-ref"},
            {"operation": {**self.fields["operation"], "grant_ref": "host-ref"}},
            {"operation": {**self.fields["operation"], "request_id": "unbounded" * 20}},
        ):
            with self.subTest(fields=tuple(change)):
                with self.assertRaises(ValidationError):
                    GitHubWorkerOperationRequest(**{**self.fields, **change})

    def test_effect_identity_is_bound_to_job_vertex_and_intent_not_patch_contents(self):
        original = GitHubWorkerOperationRequest(**self.fields)
        changed = GitHubWorkerOperationRequest(
            **{
                **self.fields,
                "operation": {
                    "action": "modify",
                    "request_id": "intent-1",
                    "changes": {"title": "Changed"},
                },
            }
        )
        self.assertEqual(original.effect_id(), changed.effect_id())
        for change in (
            {"job_id": uuid4()},
            {"vertex_id": "another-node"},
            {"operation": {"action": "close", "request_id": "another-intent"}},
        ):
            with self.subTest(change=tuple(change)):
                other = GitHubWorkerOperationRequest(**{**self.fields, **change})
                self.assertNotEqual(original.effect_id(), other.effect_id())

    def test_host_grant_model_is_not_a_credential_free_operation_instance(self):
        operation = PRContextOperation(
            action="close", request_id="intent-1", grant_ref="host-ref"
        )
        with self.assertRaises(ValidationError):
            GitHubWorkerOperationRequest(**{**self.fields, "operation": operation})


class GitHubWriteAttemptTests(unittest.TestCase):
    """Inactivation cannot be mistaken for proof that an earlier write never began."""

    def test_inactive_attempt_refuses_readiness_and_dispatch(self):
        attempt = GitHubWriteAttempt()
        self.assertFalse(attempt.deactivate())
        for action in (attempt.check_active, attempt.before_dispatch):
            with self.assertRaises(GitHubNodeAuthorizationError):
                action()
        self.assertFalse(attempt.deactivate())

    def test_possible_dispatch_remains_possible_after_repeated_inactivation(self):
        attempt = GitHubWriteAttempt()
        attempt.check_active()
        attempt.before_dispatch()
        self.assertTrue(attempt.deactivate())
        self.assertTrue(attempt.deactivate())
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempt.before_dispatch()

    def test_deadline_expiry_is_permanent_even_if_the_clock_moves_back(self):
        now = [1.0]
        attempt = GitHubWriteAttempt(deadline=2.0, clock=lambda: now[0])
        now[0] = 2.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempt.before_dispatch()
        now[0] = 1.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempt.check_active()
        self.assertFalse(attempt.deactivate())

    def test_expiry_never_erases_possible_dispatch(self):
        now = [1.0]
        attempt = GitHubWriteAttempt(deadline=2.0, clock=lambda: now[0])
        attempt.before_dispatch()
        now[0] = 2.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempt.check_active()
        self.assertTrue(attempt.deactivate())

    def test_deadline_must_be_finite_and_numeric(self):
        for deadline in (True, "2", float("inf"), float("nan")):
            with self.subTest(deadline=repr(deadline)):
                with self.assertRaises(GitHubNodeAuthorizationError):
                    GitHubWriteAttempt(deadline=deadline)

    def test_readiness_before_inactivation_cannot_authorize_later_thread_dispatch(self):
        attempt = GitHubWriteAttempt()
        ready, proceed = Event(), Event()

        def delayed_dispatch():
            attempt.check_active()
            ready.set()
            if not proceed.wait(2):
                raise AssertionError("fixture dispatch was not released")
            attempt.before_dispatch()

        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(delayed_dispatch)
            try:
                self.assertTrue(ready.wait(2))
                self.assertFalse(attempt.deactivate())
            finally:
                proceed.set()
            with self.assertRaises(GitHubNodeAuthorizationError):
                pending.result(timeout=2)
        self.assertFalse(attempt.deactivate())


class RenewingNodeConnectionFixture(NodeConnectionFixture):
    """Simulate recorded refresh continuity without changing the original grant."""

    async def authorize_operation(self, scope, connection, repository, *, kind):
        """Synthetic custody only; production permission checks have separate tests."""
        return await self.authorize_read(scope, connection, repository)

    def run_generation_current(self, owner, connection, generation, repository):
        return (
            self.get(owner, connection) is not None
            and self.state == "ready"
            and 1 <= generation <= self.generation
            and repository in self.repositories
        )


class GitHubWriteSessionTests(unittest.IsolatedAsyncioTestCase):
    """Actual custody/gateway/journal composition with synthetic HTTP only."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 0.0
        self.connections = RenewingNodeConnectionFixture()
        self.connections.repository = self.connections.repository.model_copy(
            update={"full_name": "owner/repo"}
        )
        self.connections.repositories = (self.connections.repository,)
        self.connections.read_access_token = AsyncMock(
            wraps=self.connections.read_access_token
        )
        self.authority = GitHubRunAuthority(self.connections, clock=lambda: self.now)
        self.job, self.flow = uuid4(), uuid4()
        self.graph = {"nodes": [], "edges": []}
        self.mediation = MediationStore(
            Path(self.temp.name) / "effects.sqlite",
            now=lambda: 100.0 + self.now,
            monotonic=lambda: self.now,
            connection_is_current=self.connection_current,
        )
        self.reader = GitHubNodeAccess(
            self.connections, self.mediation, transport=self.transport
        )
        self.http = []
        self.before_http = None

    def connection_current(self, connection, generation, repository):
        return (
            connection == str(self.connections.connection)
            and repository == self.connections.repository.full_name
            and self.connections.run_generation_current(
                self.connections.owner,
                self.connections.connection,
                generation,
                self.connections.repository,
            )
        )

    def transport(self, repository, token, *, before_dispatch=None):
        return GitHubRestTransport(
            repository, token, opener=self, before_dispatch=before_dispatch
        )

    def open(self, request, timeout=15):
        self.http.append((request.get_method(), request.full_url))
        if self.before_http is not None:
            self.before_http(request)
        return self.provider.open(request, timeout=timeout)

    async def prepare(
        self, *, kind="issue", action="modify", changes=None, expected=None
    ):
        if kind == "issue":
            from test_github.test_issues.provider import FakeGitHub
        else:
            from test_github.test_pull_requests.provider import FakeGitHub
        self.provider = FakeGitHub()
        selection = GitHubNodeSelection(
            vertex_id="selected",
            kind=kind,
            connection_id=self.connections.connection,
            repository=self.connections.repository,
            number=1,
            operations=("modify", "close"),
        )
        scope = self.connections.scope()
        reference, _ = await self.authority.prepare(
            scope, self.flow, self.graph, [selection]
        )
        await self.authority.admit(
            reference,
            scope,
            flow_id=self.flow,
            graph=self.graph,
            selections=(selection,),
            job_id=self.job,
            approved=True,
        )
        capability = self.authority.issue_worker(self.job, deadline=50.0)
        operation = {"action": action, "request_id": "intent-1"}
        if action == "modify":
            operation["changes"] = changes or {"title": "Updated"}
        elif changes is not None:
            operation["changes"] = changes
        request = GitHubWorkerOperationRequest(
            job_id=self.job,
            vertex_id="selected",
            labels=[],
            state="open",
            number=1,
            operation=operation,
            expected=expected,
        )
        self.session = GitHubWriteSession(
            self.authority, self.reader, capability, request, deadline=50.0
        )
        await self.session.prepare()
        kwargs = (
            {"target_issues": {1}}
            if kind == "issue"
            else {"target_prs": {1: "main"}, "branch": "demo"}
        )
        grant_id, token = self.mediation.issue(
            run_id=str(self.job),
            invocation_id="selected",
            repository="owner/repo",
            operations={"issue_update" if kind == "issue" else "pr_node_update"},
            ttl_seconds=60,
            connection_id=str(self.connections.connection),
            connection_generation=1,
            expires_not_after_monotonic=50.0,
            **kwargs,
        )
        self.grant = GitHubNodeGrant(
            binding=GitHubGrantBinding(grant_id=grant_id, run_id=str(self.job)),
            admission=self.session.admission,
            reference=SecretStr("root-reference"),
            token=SecretStr(token),
            lease_token=SecretStr("vertex-lease"),
        )

    async def execute(self):
        return await asyncio.to_thread(self.session.execute, self.grant, self.mediation)

    async def test_modify_uses_actual_gateway_and_repeated_intent_does_not_resend(self):
        await self.prepare()
        first = await self.execute()
        self.assertEqual(first["operation"]["status"], "succeeded")
        self.assertEqual(first["issue"]["title"], "Updated")
        self.assertEqual(await self.execute(), first)
        self.assertEqual(self.provider.patch_count, 1)
        self.assertEqual(
            self.mediation.effect(str(self.job), self.session.request.effect_id())[
                "state"
            ],
            "confirmed",
        )
        self.assertTrue(self.session.attempt.deactivate())
        wire = json.dumps(first)
        for value in (
            self.grant.token.get_secret_value(),
            "root-reference",
            "synthetic-access-token",
        ):
            self.assertNotIn(value, wire)

    async def test_close_uses_the_existing_gateway_shape_for_empty_changes(self):
        for kind in ("issue", "pr"):
            for changes in (None, {}):
                with self.subTest(kind=kind, changes=changes):
                    # Each assertion uses its own actual admitted run and ledger identity.
                    self.job = uuid4()
                    await self.prepare(kind=kind, action="close", changes=changes)
                    result = await self.execute()
                    self.assertEqual(result["operation"]["status"], "succeeded")
                    self.assertEqual(result[kind]["state"], "closed")

    async def test_pr_modify_keeps_partial_remote_failure_unknown_without_resend(self):
        await self.prepare(
            kind="pr", changes={"title": "Updated", "labels": ["backend"]}
        )
        self.provider.reject_labels = True
        result = await self.execute()
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(await self.execute(), result)
        self.assertEqual(len(self.provider.writes), 1)
        self.assertTrue(self.session.attempt.deactivate())

    async def test_original_generation_uses_current_proof_after_recorded_refresh(self):
        await self.prepare()
        self.connections.generation = 2
        result = await self.execute()
        self.assertEqual(result["operation"]["status"], "succeeded")
        self.assertEqual(self.grant.admission.generation, 1)
        self.assertTrue(self.connections.read_access_token.await_args_list)
        for call in self.connections.read_access_token.await_args_list:
            self.assertEqual(call.args[1].generation, 2)

    async def test_inactivation_during_custody_never_enters_http(self):
        await self.prepare()
        original = self.connections.read_access_token

        async def revoke_in_custody(*args):
            token = await original(*args)
            self.session.attempt.deactivate()
            return token

        self.connections.read_access_token = AsyncMock(side_effect=revoke_in_custody)
        with self.assertRaisesRegex(KnownRejected, "provider_credential_unavailable"):
            await self.execute()
        self.assertEqual(self.http, [])
        self.assertIsNone(
            self.mediation.effect(str(self.job), self.session.request.effect_id())
        )
        self.assertFalse(self.session.attempt.deactivate())

    async def test_revoke_after_http_entry_retains_possible_effect_and_ledger(self):
        await self.prepare()

        def revoke_on_write(request):
            if request.get_method() == "PATCH":
                self.session.attempt.deactivate()

        self.before_http = revoke_on_write
        result = await self.execute()
        self.assertEqual(result["operation"]["status"], "unknown")
        self.assertEqual(result["operation"]["error_category"], "issue_write_unknown")
        self.assertTrue(self.session.attempt.deactivate())
        self.assertEqual(self.provider.patch_count, 1)
        self.assertEqual(
            self.mediation.effect(str(self.job), self.session.request.effect_id())[
                "state"
            ],
            "unknown",
        )

    async def test_changed_payload_under_the_same_intent_is_rejected_without_resend(
        self,
    ):
        await self.prepare()
        await self.execute()
        request = GitHubWorkerOperationRequest.model_validate(
            {
                **self.session.request.model_dump(),
                "operation": {
                    "action": "modify",
                    "request_id": "intent-1",
                    "changes": {"title": "Another title"},
                },
            }
        )
        session = GitHubWriteSession(
            self.authority,
            self.reader,
            self.session.capability,
            request,
            deadline=50.0,
        )
        await session.prepare()
        with self.assertRaisesRegex(ValueError, "issue_operation_conflict"):
            await asyncio.to_thread(session.execute, self.grant, self.mediation)
        self.assertEqual(self.provider.patch_count, 1)

    async def test_revoked_worker_cannot_obtain_a_current_credential(self):
        await self.prepare()
        self.authority.revoke_worker(self.job)
        with self.assertRaisesRegex(KnownRejected, "provider_credential_unavailable"):
            await self.execute()
        self.assertEqual(self.http, [])
        self.connections.read_access_token.assert_not_awaited()

    async def test_wrong_original_binding_cannot_request_a_different_credential(self):
        await self.prepare()
        for args in (
            (str(uuid4()), 1),
            (str(self.connections.connection), 2),
            (None, 1),
        ):
            with self.subTest(args=args):
                with self.assertRaises(GitHubNodeAuthorizationError):
                    await asyncio.to_thread(self.session.token, *args)
        self.assertEqual(self.http, [])
        self.connections.read_access_token.assert_not_awaited()

    async def test_host_grant_cannot_be_serialized_or_resolved_by_another_reference(
        self,
    ):
        await self.prepare()
        self.assertEqual(self.grant.model_dump(), {})
        for value in (
            "root-reference",
            self.grant.token.get_secret_value(),
            "vertex-lease",
        ):
            self.assertNotIn(value, repr(self.grant))
        for reference in (None, "another-reference", "\u00e9"):
            with self.assertRaises(GitHubNodeOperationNotApproved):
                self.grant.resolve(reference)
        with self.assertRaises(ValidationError):
            GitHubNodeGrant.model_validate(self.grant.model_dump())

    async def test_different_run_or_selection_cannot_reuse_a_host_grant(self):
        await self.prepare()
        original = self.grant
        wrong_run = original.binding.model_copy(update={"run_id": str(uuid4())})
        wrong_admission = original.admission.model_copy(update={"generation": 2})
        for grant in (
            original.model_copy(update={"binding": wrong_run}),
            original.model_copy(update={"admission": wrong_admission}),
        ):
            self.grant = grant
            with self.assertRaises(GitHubNodeOperationNotApproved):
                await self.execute()
        self.assertEqual(self.http, [])

    async def test_actual_worker_deadline_caps_preparation(self):
        await self.prepare()
        for deadline in (51.0, -1.0):
            session = GitHubWriteSession(
                self.authority,
                self.reader,
                self.session.capability,
                self.session.request,
                deadline=deadline,
            )
            with self.assertRaises(GitHubNodeAuthorizationError):
                await session.prepare()
        self.assertEqual(self.http, [])
