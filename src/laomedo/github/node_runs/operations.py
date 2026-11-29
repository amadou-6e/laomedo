"""Host-owned effect lifecycle and delivery using exact pre-issued mediation grants."""

import asyncio
from concurrent.futures import TimeoutError as FutureTimeoutError
from math import isfinite
from threading import Lock
from time import monotonic

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from laomedo.github.node_runs.access import GitHubNodeReadSession
from laomedo.github.node_runs.worker_access import GitHubWorkerWriteSession
from laomedo.github.node_runs.settings import (
    GITHUB_NODE_OPERATION_AUTHORIZATION_SECONDS,
)
from laomedo.github.issues.gateway import GitHubIssueGateway
from laomedo.github.pull_requests.gateway import GitHubPRGateway


class GitHubWriteAttempt:
    """Fence cancellation against dispatch without holding a lock during I/O."""

    def __init__(self, *, deadline=None, clock=monotonic):
        if deadline is not None and (
            type(deadline) not in (int, float) or not isfinite(deadline)
        ):
            raise GitHubNodeAuthorizationError()
        self._lock = Lock()
        self._active = True
        self._possible = False
        self._deadline = deadline
        self._clock = clock

    def _require_active(self):
        """Check under the caller's lock; deadline expiry permanently inactivates."""
        if self._deadline is not None and self._clock() >= self._deadline:
            self._active = False
        if not self._active:
            raise GitHubNodeAuthorizationError()

    def check_active(self):
        """Refuse inactive preparation; readiness is not a later dispatch permit."""
        with self._lock:
            self._require_active()

    def before_dispatch(self):
        """Commit possible dispatch atomically with the cancellation fence."""
        with self._lock:
            self._require_active()
            self._possible = True

    def deactivate(self):
        """Stop later guards; return whether an earlier dispatch may still settle."""
        with self._lock:
            self._active = False
            return self._possible


class GitHubWriteSession(GitHubWorkerWriteSession):
    """One host effect intent; the caller owns its retained thread and grant lease."""

    def __init__(self, authority, reader, capability, request, *, deadline):
        super().__init__(authority, capability, request)
        self.reader = reader
        self.loop = asyncio.get_running_loop()
        self.clock = authority.monotonic_time
        self.deadline = deadline
        self.attempt = GitHubWriteAttempt(deadline=deadline, clock=self.clock)
        self.admission = None

    async def prepare(self):
        """Retain the original admission only after the current worker proof passes."""
        self.attempt.check_active()
        access = await self.authorize()
        run = self.authority.run_for_job(self.request.job_id)
        admitted = (
            run.node_for_vertex(self.request.vertex_id) if run is not None else None
        )
        if (
            admitted is None
            or admitted.selection != access.selection
            or run.worker_deadline is None
            or self.deadline > run.worker_deadline
        ):
            raise GitHubNodeAuthorizationError()
        self.attempt.check_active()
        self.admission = admitted
        return access

    async def current_read_session(self):
        """Use a fresh current proof after validating original renewal continuity."""
        self.attempt.check_active()
        access = await self.authorize()
        if self.admission is None or access.selection != self.admission.selection:
            raise GitHubNodeAuthorizationError()
        authorization = await self.reader.connections.authorize_operation(
            access.scope,
            access.selection.connection_id,
            access.selection.repository.id,
            kind=access.selection.kind,
        )
        await self.revalidate()
        self.attempt.check_active()
        return GitHubNodeReadSession(
            self.reader.connections,
            access.scope,
            authorization,
            loop=self.loop,
            clock=self.clock,
        )

    def token(self, connection_id=None, connection_generation=None):
        """Validate the original grant binding, then reuse current-proof custody."""
        self.attempt.check_active()
        admitted = self.admission
        if admitted is None or (connection_id, connection_generation) not in (
            (None, None),
            (str(admitted.selection.connection_id), admitted.generation),
        ):
            raise GitHubNodeAuthorizationError()
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        remaining = min(
            GITHUB_NODE_OPERATION_AUTHORIZATION_SECONDS, self.deadline - self.clock()
        )
        if running is self.loop or self.loop.is_closed() or remaining <= 0:
            raise GitHubNodeAuthorizationError()
        pending = asyncio.run_coroutine_threadsafe(
            self.current_read_session(), self.loop
        )
        try:
            current = pending.result(timeout=remaining)
        except FutureTimeoutError:
            pending.cancel()
            raise GitHubNodeAuthorizationError() from None
        # The original grant generation may precede this proof after renewal.
        # The canonical reader still enforces its own exact CURRENT generation.
        token = current.token()
        self.attempt.check_active()
        return token

    def execute(self, grant, mediation):
        """Deliver one exact intent on a retained host thread, never issue a grant."""
        self.attempt.check_active()
        if (
            self.admission is None
            or grant.admission != self.admission
            or grant.binding.run_id != str(self.request.job_id)
            or mediation.path != self.reader.mediation.path
        ):
            raise GitHubNodeOperationNotApproved()
        selection = self.admission.selection
        repository = selection.repository.full_name
        transport = self.reader.transport(
            repository,
            self.token,
            before_dispatch=self.attempt.before_dispatch,
        )
        gateway_class = (
            GitHubIssueGateway if selection.kind == "issue" else GitHubPRGateway
        )
        gateway = gateway_class({repository: transport}, mediation, grant.resolve)
        operation = self.request.operation.model_dump(exclude_unset=True)
        if operation["action"] == "close":
            # The credential-free model permits an empty changes field. The
            # existing gateway deliberately represents close without that key.
            operation.pop("changes", None)
        operation.update(
            request_id=self.request.effect_id(),
            grant_ref=grant.reference.get_secret_value(),
        )
        kwargs = {"expected": self.request.expected} if selection.kind == "pr" else {}
        return gateway.execute(
            "https://github.com/" + repository,
            self.request.labels,
            self.request.state,
            selection.number,
            operation=operation,
            **kwargs,
        )
