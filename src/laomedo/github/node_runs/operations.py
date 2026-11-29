"""Host-owned effect lifecycle; no credential or write capability is created here."""

from threading import Lock

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError


class GitHubWriteAttempt:
    """Fence cancellation against dispatch without holding a lock during I/O."""

    def __init__(self):
        self._lock = Lock()
        self._active = True
        self._possible = False

    def check_active(self):
        """Refuse inactive preparation; readiness is not a later dispatch permit."""
        with self._lock:
            if not self._active:
                raise GitHubNodeAuthorizationError()

    def before_dispatch(self):
        """Commit possible dispatch atomically with the cancellation fence."""
        with self._lock:
            if not self._active:
                raise GitHubNodeAuthorizationError()
            self._possible = True

    def deactivate(self):
        """Stop later guards; return whether an earlier dispatch may still settle."""
        with self._lock:
            self._active = False
            return self._possible
