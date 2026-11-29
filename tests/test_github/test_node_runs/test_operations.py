"""Current effect lifecycle guard; no HTTP, model or live integration acceptance."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from uuid import uuid4
from pydantic import ValidationError

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.operations import GitHubWriteAttempt
from laomedo.github.node_runs.models import GitHubWorkerOperationRequest
from laomedo.github.pull_requests.models import PRContextOperation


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
