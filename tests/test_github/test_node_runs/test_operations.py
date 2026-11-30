"""Current effect lifecycle guard; no HTTP, model or live integration acceptance."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import asyncio
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4
from pydantic import SecretStr, ValidationError

from laomedo.github.models import GitHubGrantBinding
from laomedo.github.connections.errors import GitHubAppPermissionsRequired
from laomedo.github.node_runs.access import GitHubNodeAccess
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from laomedo.github.node_runs.operations import GitHubWriteAttempt
from laomedo.github.node_runs.operations import GitHubWriteSession
from laomedo.github.node_runs.operations import GitHubNodeGrantIssuer
from laomedo.github.node_runs.models import GitHubNodeGrant, GitHubNodeSelection
from laomedo.github.node_runs.models import GitHubNodeOperationReceipt
from laomedo.github.node_runs.models import GitHubWorkerOperationRequest
from laomedo.github.node_runs.models import GitHubWorkerFeedbackRequest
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


class GitHubWorkerFeedbackRequestTests(unittest.TestCase):
    """A reservation has no proposal or credential authority to manufacture."""

    def test_reservation_identity_is_stable_and_scoped_before_any_proposal(self):
        values = dict(
            job_id=uuid4(),
            vertex_id="pr",
            labels=[],
            state="all",
            number=1,
            expected="sha256:" + "a" * 64,
        )
        request = GitHubWorkerFeedbackRequest(**values)
        self.assertEqual(
            request.reservation_id(),
            GitHubWorkerFeedbackRequest(**values).reservation_id(),
        )
        self.assertNotEqual(
            request.reservation_id(),
            GitHubWorkerFeedbackRequest(
                **{**values, "job_id": uuid4()}
            ).reservation_id(),
        )
        self.assertNotEqual(
            request.reservation_id(),
            GitHubWorkerFeedbackRequest(
                **{**values, "vertex_id": "another"}
            ).reservation_id(),
        )
        for change in (
            {"operation": {"action": "close"}},
            {"grant_ref": "host"},
            {"number": None},
            {"expected": None},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValidationError):
                GitHubWorkerFeedbackRequest(**{**values, **change})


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


class GitHubNodeOperationReceiptTests(unittest.TestCase):
    """A lost release fence never leaks private bytes or invents safe non-dispatch."""

    def test_unsettled_queued_operation_is_masked_unknown_without_http_evidence(self):
        attempt = GitHubWriteAttempt()
        attempt.waiting()
        receipt = GitHubNodeOperationReceipt(
            kind="issue", mask_unknown=attempt.mask_unknown
        )
        self.assertEqual(
            receipt.response(private_allowed=False),
            {
                "schema_version": "laomedo.github-issue.v1",
                "issue": None,
                "operation": {
                    "status": "unknown",
                    "error_category": "issue_write_unknown",
                },
            },
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            attempt.before_dispatch()

    def test_cached_success_remains_unknown_when_private_release_is_lost(self):
        attempt = GitHubWriteAttempt()
        attempt.waiting()
        attempt.observe_outcome("succeeded")
        value = {
            "schema_version": "laomedo.github-pr.v1",
            "pr": {"body": "synthetic private body"},
            "operation": {"status": "succeeded"},
        }
        receipt = GitHubNodeOperationReceipt(
            kind="pr", mask_unknown=attempt.mask_unknown
        ).with_result(value)
        self.assertEqual(receipt.model_dump(), {})
        self.assertNotIn("synthetic private body", repr(receipt))
        masked = receipt.response(private_allowed=False)
        self.assertIsNone(masked["pr"])
        self.assertEqual(masked["operation"]["status"], "unknown")
        self.assertNotIn("synthetic private body", json.dumps(masked))

    def test_settled_refusal_is_failed_and_no_truthy_value_can_release_private_data(
        self,
    ):
        attempt = GitHubWriteAttempt()
        attempt.waiting()
        attempt.observe_outcome("failed")
        receipt = GitHubNodeOperationReceipt(
            kind="issue", mask_unknown=attempt.mask_unknown
        ).with_failure("github_node_operation_not_approved")
        self.assertEqual(
            receipt.response(private_allowed=False)["operation"],
            {
                "status": "failed",
                "error_category": "github_node_operation_not_approved",
            },
        )
        for allowed in ("true", 1, None):
            with (
                self.subTest(allowed=allowed),
                self.assertRaises(GitHubNodeAuthorizationError),
            ):
                receipt.response(private_allowed=allowed)

    def test_allowed_current_payload_preserves_the_existing_envelope(self):
        attempt = GitHubWriteAttempt()
        value = {
            "schema_version": "laomedo.github-issue.v1",
            "issue": {"body": "synthetic text"},
            "operation": {"status": "succeeded"},
        }
        receipt = GitHubNodeOperationReceipt(
            kind="issue",
            mask_unknown=attempt.mask_unknown,
            release_private=lambda: True,
        ).with_result(value)
        self.assertEqual(receipt.response(private_allowed=True), value)
        with self.assertRaises(ValidationError):
            receipt.with_result({**value, "schema_version": "laomedo.github-pr.v1"})

    def test_injected_guard_cannot_change_the_job_clock_or_extend_its_deadline(self):
        clock = lambda: 1.0
        GitHubWriteAttempt(deadline=5.0, clock=clock).require_bound(5.0, clock=clock)
        for attempt in (
            GitHubWriteAttempt(clock=clock),
            GitHubWriteAttempt(deadline=6.0, clock=clock),
            GitHubWriteAttempt(deadline=5.0, clock=lambda: 1.0),
        ):
            with self.assertRaises(GitHubNodeAuthorizationError):
                attempt.require_bound(5.0, clock=clock)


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
            self.connections,
            self.mediation,
            transport=self.transport,
            clock=lambda: self.now,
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
        self,
        *,
        kind="issue",
        action="modify",
        changes=None,
        expected=None,
        deadline=50.0,
        extra_vertex=False,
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
        selections = [selection]
        if extra_vertex:
            selections.append(
                selection.model_copy(update={"vertex_id": "another", "number": 2})
            )
        reference, _ = await self.authority.prepare(
            scope, self.flow, self.graph, selections
        )
        await self.authority.admit(
            reference,
            scope,
            flow_id=self.flow,
            graph=self.graph,
            selections=tuple(selections),
            job_id=self.job,
            approved=True,
        )
        capability = self.authority.issue_worker(self.job, deadline=deadline)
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
            self.authority, self.reader, capability, request, deadline=deadline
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
            expires_not_after_monotonic=deadline,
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
            with self.assertRaises(GitHubNodeAuthorizationError):
                session = GitHubWriteSession(
                    self.authority,
                    self.reader,
                    self.session.capability,
                    self.session.request,
                    deadline=deadline,
                )
                await session.prepare()
        self.assertEqual(self.http, [])

    def issuer(self):
        return GitHubNodeGrantIssuer(
            self.authority,
            self.reader,
            self.session.capability,
            self.job,
            lease_scope="github-nodes",
            service_instance="synthetic-broker-instance",
        )

    async def test_issuer_uses_distinct_per_vertex_leases_and_renews_exactly_one_row(
        self,
    ):
        await self.prepare(deadline=150.0, extra_vertex=True)
        issuer = self.issuer()
        first = await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        other_request = self.session.request.model_copy(
            update={"vertex_id": "another", "number": 2}
        )
        other = GitHubWriteSession(
            self.authority,
            self.reader,
            self.session.capability,
            other_request,
            deadline=150.0,
        )
        second = await issuer.issue(other, run_in_thread=asyncio.to_thread)
        self.assertNotEqual(first.lease_token, second.lease_token)
        self.assertNotEqual(first.reference, second.reference)
        self.assertIs(
            await issuer.issue(self.session, run_in_thread=asyncio.to_thread), first
        )
        self.now = 40.0
        await issuer.renew(run_in_thread=asyncio.to_thread)
        with closing(issuer.mediation._connect()) as db:
            rows = db.execute(
                "SELECT expires_monotonic,operations FROM grants WHERE grant_id IN (?,?)",
                (first.binding.grant_id, second.binding.grant_id),
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["expires_monotonic"] == 100.0 for row in rows))
        self.assertTrue(
            all(json.loads(row["operations"]) == ["issue_update"] for row in rows)
        )
        self.grant = first
        self.assertEqual(
            (await asyncio.to_thread(self.session.execute, first, issuer.mediation))[
                "operation"
            ]["status"],
            "succeeded",
        )
        issuer.close()
        self.assertEqual(await asyncio.to_thread(issuer.revoke), 3)
        self.assertFalse(
            issuer.current(str(self.connections.connection), 1, "owner/repo")
        )

    async def test_issuer_renewal_cannot_extend_or_resurrect_the_actual_job_deadline(
        self,
    ):
        await self.prepare(deadline=70.0)
        issuer = self.issuer()
        grant = await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        self.now = 50.0
        await issuer.renew(run_in_thread=asyncio.to_thread)
        with closing(issuer.mediation._connect()) as db:
            row = db.execute(
                "SELECT expires_monotonic FROM grants WHERE grant_id=?",
                (grant.binding.grant_id,),
            ).fetchone()
        self.assertEqual(row[0], 70.0)
        self.now = 70.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            await issuer.renew(run_in_thread=asyncio.to_thread)
        self.now = 65.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            await issuer.renew(run_in_thread=asyncio.to_thread)
        self.assertFalse(self.session.attempt.deactivate())

    async def test_expired_grant_is_not_resurrected_while_job_is_still_live(self):
        await self.prepare(deadline=150.0)
        issuer = self.issuer()
        grant = await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        self.now = 60.0
        with self.assertRaises(GitHubNodeAuthorizationError):
            await issuer.renew(run_in_thread=asyncio.to_thread)
        with closing(issuer.mediation._connect()) as db:
            row = db.execute(
                "SELECT expires_monotonic FROM grants WHERE grant_id=?",
                (grant.binding.grant_id,),
            ).fetchone()
        self.assertEqual(row[0], 60.0)
        self.assertTrue(issuer.closed)
        self.assertFalse(self.session.attempt.deactivate())

    async def test_issuer_pins_host_pr_head_base_and_denies_changed_target(self):
        await self.prepare(kind="pr")
        self.provider.prs[1]["head"]["ref"] = "host-read-branch"
        issuer = self.issuer()
        grant = await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        with closing(issuer.mediation._connect()) as db:
            row = db.execute(
                "SELECT branch FROM grants WHERE grant_id=?", (grant.binding.grant_id,)
            ).fetchone()
            target = db.execute(
                "SELECT number,base FROM pr_targets WHERE grant_id=?",
                (grant.binding.grant_id,),
            ).fetchone()
        self.assertEqual(row[0], "host-read-branch")
        self.assertEqual(tuple(target), (1, "main"))
        self.provider.prs[1]["head"]["ref"] = "another-branch"
        result = await asyncio.to_thread(self.session.execute, grant, issuer.mediation)
        self.assertEqual(result["operation"]["status"], "failed")
        self.assertEqual(self.provider.writes, [])

    async def test_issuer_refuses_old_capability_after_worker_reissue(self):
        await self.prepare()
        issuer = self.issuer()
        grant = await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        self.authority.revoke_worker(self.job)
        self.authority.issue_worker(self.job, deadline=50.0)
        self.assertFalse(
            issuer.current(str(self.connections.connection), 1, "owner/repo")
        )
        with self.assertRaises(GitHubNodeAuthorizationError):
            await issuer.renew(run_in_thread=asyncio.to_thread)
        self.assertFalse(
            issuer.current(
                str(self.connections.connection),
                grant.admission.generation,
                "owner/repo",
            )
        )

    async def test_lost_issuance_reply_is_revoked_after_actual_inner_thread_settles(
        self,
    ):
        await self.prepare()
        issuer = self.issuer()
        committed, release = Event(), Event()
        original = issuer._issue
        pending = set()

        def hold_issued(*args):
            result = original(*args)
            committed.set()
            if not release.wait(3):
                raise AssertionError("fixture grant thread was not released")
            return result

        async def retained(operation, *args):
            task = asyncio.create_task(asyncio.to_thread(operation, *args))
            pending.add(task)
            return await asyncio.shield(task)

        issuer._issue = hold_issued
        issuing = asyncio.create_task(
            issuer.issue(self.session, run_in_thread=retained)
        )
        try:
            self.assertTrue(await asyncio.to_thread(committed.wait, 2))
            issuing.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await issuing
            self.assertTrue(issuer.closed)
            with self.assertRaises(GitHubNodeAuthorizationError):
                await issuer.issue(self.session, run_in_thread=retained)
            self.assertTrue(any(not task.done() for task in pending))
            self.assertEqual(issuer.grants, {})
        finally:
            release.set()
            await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.to_thread(issuer.revoke)
        with closing(issuer.mediation._connect()) as db:
            rows = db.execute(
                "SELECT revoked_at FROM grants WHERE run_id=?", (str(self.job),)
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row[0] is not None for row in rows))
        self.assertFalse(self.session.attempt.deactivate())

    async def test_permission_loss_during_renewal_inactivates_registered_attempts(self):
        await self.prepare()
        issuer = self.issuer()
        await issuer.issue(self.session, run_in_thread=asyncio.to_thread)
        self.connections.authorize_operation = AsyncMock(
            side_effect=GitHubAppPermissionsRequired()
        )
        with self.assertRaises(GitHubAppPermissionsRequired):
            await issuer.renew(run_in_thread=asyncio.to_thread)
        self.assertTrue(issuer.closed)
        with self.assertRaises(GitHubNodeAuthorizationError):
            self.session.attempt.before_dispatch()
        await asyncio.to_thread(issuer.revoke)
        self.assertFalse(
            issuer.current(str(self.connections.connection), 1, "owner/repo")
        )

    async def test_issuer_refuses_objects_outside_the_host_grant_session_contract(self):
        await self.prepare()
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.issuer().issue(
                SimpleNamespace(), run_in_thread=asyncio.to_thread
            )

    async def test_concurrent_issuance_cannot_create_two_vertex_grants(self):
        await self.prepare()
        issuer = self.issuer()
        first, second = await asyncio.gather(
            issuer.issue(self.session, run_in_thread=asyncio.to_thread),
            issuer.issue(self.session, run_in_thread=asyncio.to_thread),
        )
        self.assertIs(first, second)
        with closing(issuer.mediation._connect()) as db:
            count = db.execute(
                "SELECT COUNT(*) FROM lease_bindings WHERE run_id=?", (str(self.job),)
            ).fetchone()[0]
        self.assertEqual(count, 1)
        issuer.close()
        await asyncio.to_thread(issuer.revoke)
