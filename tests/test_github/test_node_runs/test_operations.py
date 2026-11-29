"""Current effect lifecycle guard; no HTTP, model or live integration acceptance."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.operations import GitHubWriteAttempt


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
