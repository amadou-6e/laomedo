"""Host-owned effect lifecycle and delivery using exact pre-issued mediation grants."""

import asyncio
from abc import ABC, abstractmethod
from concurrent.futures import TimeoutError as FutureTimeoutError
from hmac import compare_digest
from math import isfinite
import secrets
from threading import Lock
from time import monotonic

from pydantic import SecretStr

from laomedo.github.connections.errors import GitHubConnectionError
from laomedo.github.issues.contract import ERROR_CODES as ISSUE_ERROR_CODES
from laomedo.github.issues.contract import (
    PRE_DISPATCH_ERRORS as ISSUE_PRE_DISPATCH_ERRORS,
)
from laomedo.github.issues.gateway import GitHubIssueGateway
from laomedo.github.models import GitHubGrantBinding
from laomedo.github.node_runs.access import GitHubNodeReadSession
from laomedo.github.node_runs.errors import (
    GitHubNodeAuthorizationError,
    GitHubNodeOperationNotApproved,
)
from laomedo.github.node_runs.models import (
    GitHubNodeGrant,
    GitHubWorkerReadRequest,
    GitHubWorkerFeedbackRequest,
)
from laomedo.github.node_runs.settings import (
    GITHUB_NODE_OPERATION_AUTHORIZATION_SECONDS,
    GITHUB_NODE_GRANT_SECONDS,
)
from laomedo.github.node_runs.worker_access import (
    GitHubWorkerReadSession,
    GitHubWorkerWriteSession,
)
from laomedo.github.pull_requests.gateway import GitHubPRGateway
from laomedo.github.pull_requests.contract import ERROR_CODES as PR_ERROR_CODES
from laomedo.github.pull_requests.contract import (
    PRE_DISPATCH_ERRORS as PR_PRE_DISPATCH_ERRORS,
)
from laomedo.host.mediation.store import MediationStore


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
        self._unsettled = False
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

    def require_bound(self, deadline, *, clock):
        """Refuse an injected guard whose clock or expiry can exceed this job."""
        with self._lock:
            if (
                type(deadline) not in (int, float)
                or not isfinite(deadline)
                or self._deadline is None
                or self._deadline > deadline
                or self._clock != clock
            ):
                raise GitHubNodeAuthorizationError()
            self._require_active()

    def waiting(self):
        """Retain uncertainty before queueing, including a possible cached prior effect."""
        with self._lock:
            self._require_active()
            self._unsettled = True

    def observe_outcome(self, status):
        """A trusted cached result can prove a possible effect without new HTTP."""
        if status not in {"succeeded", "failed", "unknown"}:
            raise GitHubNodeAuthorizationError()
        with self._lock:
            self._unsettled = False
            self._possible = self._possible or status in {"succeeded", "unknown"}

    def mask_unknown(self):
        """Inactivate atomically; uncertainty is not evidence of safe non-dispatch."""
        with self._lock:
            self._active = False
            return self._possible or self._unsettled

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


class GitHubGrantSession(GitHubWorkerReadSession, ABC):
    """Shared host custody and lease lifecycle; concrete requests own admission."""

    def __init__(
        self, authority, reader, capability, request, *, deadline, attempt=None
    ):
        super().__init__(authority, capability, request)
        self.reader = reader
        self.loop = asyncio.get_running_loop()
        self.clock = authority.monotonic_time
        self.deadline = deadline
        self.attempt = (
            attempt
            if attempt is not None
            else GitHubWriteAttempt(deadline=deadline, clock=self.clock)
        )
        if not isinstance(self.attempt, GitHubWriteAttempt):
            raise GitHubNodeAuthorizationError()
        self.attempt.require_bound(deadline, clock=self.clock)
        self.admission = None
        self.release_authorization = None
        self.release_scope = None

    @abstractmethod
    async def authorize(self):
        """Return current exact request authority or refuse before grant issuance."""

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
        self.release_authorization = authorization
        self.release_scope = access.scope
        return GitHubNodeReadSession(
            self.reader.connections,
            access.scope,
            authorization,
            loop=self.loop,
            clock=self.clock,
        )

    async def release_authorized(self):
        """Fence buffered private data with its last actual custody proof."""
        proof = self.release_authorization
        if proof is None or self.release_scope is None:
            return False
        try:
            return await self.reader.connections.confirm_read(
                self.release_scope,
                proof,
                lambda: self.clock() < min(self.deadline, proof.deadline),
            )
        except Exception:
            return False

    def release_dispatch(self):
        """Repeat the exact private release check from the dispatcher thread."""
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        remaining = min(
            GITHUB_NODE_OPERATION_AUTHORIZATION_SECONDS, self.deadline - self.clock()
        )
        if current_loop is self.loop or not self.loop.is_running() or remaining <= 0:
            return False
        pending = asyncio.run_coroutine_threadsafe(self.release_authorized(), self.loop)
        try:
            return pending.result(timeout=remaining) is True
        except Exception:
            pending.cancel()
            return False

    def failure_code(self, error):
        """Classify existing domain failures without publishing raw provider details."""
        if isinstance(error, GitHubConnectionError):
            return error.code
        if self.admission is None:
            return GitHubNodeAuthorizationError.code
        known = (
            ISSUE_ERROR_CODES
            if self.admission.selection.kind == "issue"
            else PR_ERROR_CODES
        )
        return str(error) if str(error) in known else GitHubNodeAuthorizationError.code

    def refused_before_dispatch(self, error):
        """Recognize explicit refusals, never infer non-dispatch from a fallback code."""
        if isinstance(error, GitHubConnectionError):
            return True
        if self.admission is None or not isinstance(error, ValueError):
            return False
        known = (
            ISSUE_PRE_DISPATCH_ERRORS
            if self.admission.selection.kind == "issue"
            else PR_PRE_DISPATCH_ERRORS
        )
        return str(error) in known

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

    def _gateway(self, grant, mediation):
        """Build only the admitted exact gateway on a retained host thread."""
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
        return gateway_class({repository: transport}, mediation, grant.resolve)


class GitHubWriteSession(GitHubGrantSession):
    """One concrete operation using canonical worker action and patch admission."""

    async def authorize(self):
        """Reuse the defining worker-write contract without duplicating its rules."""
        return await GitHubWorkerWriteSession(
            self.authority, self.capability, self.request
        ).authorize()

    def execute(self, grant, mediation):
        """Deliver one exact intent on a retained host thread, never issue a grant."""
        gateway = self._gateway(grant, mediation)
        selection = self.admission.selection
        repository = selection.repository.full_name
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
        result = gateway.execute(
            "https://github.com/" + repository,
            self.request.labels,
            self.request.state,
            selection.number,
            operation=operation,
            **kwargs,
        )
        self.attempt.observe_outcome(result["operation"]["status"])
        return result

    def apply_feedback(self, grant, mediation, ticket):
        """Apply the host-retained ticket through this exact operation's custody."""
        gateway = self._gateway(grant, mediation)
        selection = self.admission.selection
        gateway.feedback_grants = {
            f"{selection.repository.full_name}#{selection.number}": grant.reference.get_secret_value()
        }
        proposal = self.request.operation.model_dump(exclude_unset=True)
        proposal.pop("request_id")
        if proposal["action"] == "close":
            proposal.pop("changes", None)
        result = gateway.apply_feedback(ticket.get_secret_value(), proposal)
        self.attempt.observe_outcome(result["operation"]["status"])
        return result


class GitHubFeedbackSession(GitHubGrantSession):
    """Reserve the exact approved PR before any concrete Agent proposal exists."""

    def __init__(
        self,
        authority,
        reader,
        capability,
        request,
        *,
        deadline,
        feedback_enabled,
        attempt=None,
    ):
        super().__init__(
            authority, reader, capability, request, deadline=deadline, attempt=attempt
        )
        self.feedback_enabled = feedback_enabled

    async def authorize(self):
        """Require a host-prepared feedback vertex and approved exact PR bounds."""
        if (
            self.feedback_enabled is not True
            or type(self.request) is not GitHubWorkerFeedbackRequest
        ):
            raise GitHubNodeOperationNotApproved()
        access = await GitHubWorkerReadSession.authorize(self)
        selected = access.selection
        if (
            selected.kind != "pr"
            or selected.number != self.request.number
            or not selected.operations
        ):
            raise GitHubNodeOperationNotApproved()
        return access

    def reserve(self, grant, mediation):
        """Return a host-only idempotent ticket through the existing PR gateway."""
        gateway = self._gateway(grant, mediation)
        selection = self.admission.selection
        repository = selection.repository.full_name
        gateway.feedback_grants = {
            f"{repository}#{selection.number}": grant.reference.get_secret_value()
        }
        return gateway.prepare_feedback(
            "https://github.com/" + repository,
            self.request.labels,
            self.request.state,
            selection.number,
            self.request.expected,
            request_id=self.request.reservation_id(),
            deadline=self.deadline,
        )


class GitHubNodeGrantIssuer:
    """One admitted job's host-only leases; its caller retains all inner threads."""

    def __init__(
        self, authority, reader, capability, job_id, *, lease_scope, service_instance
    ):
        self.authority, self.reader = authority, reader
        self.capability, self.job_id = capability, job_id
        self.run = authority.run_for_job(job_id)
        if (
            self.run is None
            or self.run.worker_deadline is None
            or self.run.worker_deadline <= authority.monotonic_time()
            or not isinstance(capability, SecretStr)
            or not all(
                isinstance(value, str) and value
                for value in (lease_scope, service_instance)
            )
        ):
            raise GitHubNodeAuthorizationError()
        self.deadline = self.run.worker_deadline
        self.lease_scope, self.service_instance = lease_scope, service_instance
        self.closed = False
        self.grants = {}
        self.locks = {}
        self.attempts = set()
        self.mediation = MediationStore(
            reader.mediation.path,
            now=reader.mediation.now,
            monotonic=authority.monotonic_time,
            connection_is_current=self.current,
        )

    def current(self, connection_id, generation, repository):
        """Keep the mediation transaction synchronous; never bridge to the loop."""
        if (
            self.closed
            or self.authority.monotonic_time() >= self.deadline
            or self.authority.run_for_job(self.job_id) is not self.run
        ):
            return False
        return any(
            str(node.selection.connection_id) == connection_id
            and node.generation == generation
            and node.selection.repository.full_name == repository
            and self.authority.worker_capability_current(
                self.capability,
                job_id=self.job_id,
                vertex_id=node.selection.vertex_id,
            )
            and self.reader.connections.run_generation_current(
                self.run.scope.owner_id,
                node.selection.connection_id,
                generation,
                node.selection.repository,
            )
            for node in self.run.nodes
        )

    def _require_session(self, session):
        """Refuse another job, authority or custody owner even before a read."""
        if (
            not isinstance(session, GitHubGrantSession)
            or self.closed
            or session.authority is not self.authority
            or session.reader is not self.reader
            or session.request.job_id != self.job_id
            or session.deadline > self.deadline
            or not isinstance(session.capability, SecretStr)
            or not compare_digest(
                session.capability.get_secret_value().encode("utf-8"),
                self.capability.get_secret_value().encode("utf-8"),
            )
            or self.authority.run_for_job(self.job_id) is not self.run
        ):
            raise GitHubNodeAuthorizationError()
        session.attempt.check_active()

    async def issue(self, session, *, run_in_thread):
        """Issue once per vertex, pinning fresh host PR metadata when needed."""
        self._require_session(session)
        self.attempts.add(session.attempt)
        lock = self.locks.setdefault(session.request.vertex_id, asyncio.Lock())
        async with lock:
            self._require_session(session)
            access = await session.prepare()
            await session.current_read_session()
            self._require_session(session)
            existing = self.grants.get(session.request.vertex_id)
            if existing is not None:
                return existing
            pr = None
            if access.selection.kind == "pr":
                result = await self.reader.read(
                    access.scope,
                    access.selection.connection_id,
                    kind="pr",
                    action="inspect",
                    repository_url="https://github.com/"
                    + access.selection.repository.full_name,
                    labels=session.request.labels,
                    state=session.request.state,
                    number=access.selection.number,
                    run_in_thread=run_in_thread,
                )
                pr = result.payload["pr"]
                await session.current_read_session()
            self._require_session(session)
            try:
                grant = await run_in_thread(self._issue, session, pr)
                self._require_session(session)
            except BaseException:
                # A cancelled/lost reply can hide a committed grant. Never
                # issue again under this owner before retained-thread cleanup.
                self.close()
                raise
            self.grants[session.request.vertex_id] = grant
            return grant

    def _issue(self, session, pr):
        """Run on the retained host thread; journal even a caller's lost reply."""
        self._require_session(session)
        admitted = session.admission
        selection = admitted.selection
        kwargs = (
            {"target_issues": {selection.number}}
            if selection.kind == "issue"
            else {
                "target_prs": {selection.number: pr["base"]},
                "branch": pr["head"]["branch"],
            }
        )
        lease = secrets.token_urlsafe(32)
        grant_id, token = self.mediation.issue(
            run_id=str(self.job_id),
            invocation_id=selection.vertex_id,
            repository=selection.repository.full_name,
            operations={
                "issue_update" if selection.kind == "issue" else "pr_node_update"
            },
            ttl_seconds=GITHUB_NODE_GRANT_SECONDS,
            lease_token=lease,
            lease_scope=self.lease_scope,
            service_instance=self.service_instance,
            connection_id=str(selection.connection_id),
            connection_generation=admitted.generation,
            expires_not_after_monotonic=min(self.deadline, session.deadline),
            **kwargs,
        )
        return GitHubNodeGrant(
            binding=GitHubGrantBinding(grant_id=grant_id, run_id=str(self.job_id)),
            admission=admitted,
            reference=SecretStr(secrets.token_urlsafe(32)),
            token=SecretStr(token),
            lease_token=SecretStr(lease),
        )

    async def renew(self, *, run_in_thread):
        """Refresh each unique live lease only within the actual job deadline."""
        try:
            if self.closed:
                raise GitHubNodeAuthorizationError()
            for vertex_id, grant in tuple(self.grants.items()):
                if self.closed:
                    raise GitHubNodeAuthorizationError()
                request = GitHubWorkerReadRequest(
                    job_id=self.job_id,
                    vertex_id=vertex_id,
                    labels=[],
                    state="all",
                    number=grant.admission.selection.number,
                )
                session = GitHubWorkerReadSession(
                    self.authority, self.capability, request
                )
                access = await session.authorize()
                await self.reader.connections.authorize_operation(
                    access.scope,
                    access.selection.connection_id,
                    access.selection.repository.id,
                    kind=access.selection.kind,
                )
                await session.revalidate()
                await run_in_thread(self._renew, grant)
        except BaseException:
            self.close()
            raise

    def _renew(self, grant):
        """Use exact-lease renewal, whose success requires exactly one grant row."""
        selected = grant.admission.selection
        if not self.current(
            str(selected.connection_id),
            grant.admission.generation,
            selected.repository.full_name,
        ):
            raise GitHubNodeAuthorizationError()
        if not self.mediation.renew_lease(
            run_id=str(self.job_id),
            lease_token=grant.lease_token.get_secret_value(),
            lease_scope=self.lease_scope,
            ttl_seconds=GITHUB_NODE_GRANT_SECONDS,
            expires_not_after_monotonic=self.deadline,
        ):
            raise GitHubNodeAuthorizationError()

    def close(self):
        """Inactivate before any await; a possible dispatch remains possible."""
        self.closed = True
        for attempt in self.attempts:
            attempt.deactivate()

    def revoke(self):
        """Retire all grants after the owner has drained every retained thread."""
        if not self.closed:
            raise GitHubNodeAuthorizationError()
        count = self.mediation.revoke_run(str(self.job_id))
        self.grants.clear()
        return count
