"""Host-only private GitHub access on the isolated graph's bound job pipe."""

import asyncio
import re
from concurrent.futures import TimeoutError as FutureTimeoutError
from time import monotonic

from pydantic import SecretStr, ValidationError

from laomedo.github.connections.errors import GitHubConnectionError
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.errors import (
    GitHubNodeAuthorizationError,
    GitHubNodeOperationNotApproved,
)
from laomedo.github.node_runs.models import (
    GitHubNodeOperationReceipt,
    GitHubWorkerOperationRequest,
    GitHubWorkerReadRequest,
    GitHubWorkerFeedbackRequest,
)
from laomedo.github.node_runs.worker_access import GitHubWorkerAccess
from laomedo.github.node_runs.operations import (
    GitHubNodeGrantIssuer,
    GitHubWriteAttempt,
    GitHubWriteSession,
    GitHubFeedbackSession,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderFeedbackReservation,
)
from laomedo.github.node_runs.settings import (
    GITHUB_NODE_GRANT_RENEW_SECONDS,
    GITHUB_NODE_LEASE_SCOPE,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
)


class ProviderGitHubRun:
    """Reuse canonical GitHub authority without exposing it to native graph code."""

    def __init__(
        self,
        authority,
        reader,
        prepared,
        admission,
        *,
        service_instance=None,
        feedbacks=(),
    ):
        self.authority, self.reader = authority, reader
        self.prepared, self.admission = prepared, admission
        self.loop = asyncio.get_running_loop()
        self.capability = None
        self.reference = None
        self.closed = False
        self.pending = set()
        self.service_instance = service_instance
        self.issuer = None
        self.renewal = None
        self.revocation = None
        self.attempts = set()
        self.operation_locks = {}
        self.renewal_failure = None
        self.feedback_bindings = {binding.pr_vertex: binding for binding in feedbacks}
        self.feedback_reservations = {}
        self.scope = GitHubConnectionScope(
            owner_id=admission.scope.owner_id,
            lease_binding=admission.scope.lease_binding,
            check=self.check,
        )

    async def open(self, approval=None):
        """Consume exact approved bounds before any Agent or GitHub dispatch."""
        await self.check()
        selected = self.prepared.github_nodes
        job = self.prepared.job
        if (
            not selected
            or {node.vertex_id for node in selected} != set(job.private_github)
            or len(set(job.private_github)) != len(job.private_github)
            or self.capability is not None
        ):
            raise GitHubNodeAuthorizationError()
        write_capable = any(node.operations for node in selected)
        if write_capable:
            if (
                not isinstance(approval, str)
                or re.fullmatch(r"[A-Za-z0-9_-]{43}", approval) is None
            ):
                raise GitHubNodeAuthorizationError()
            reference = approval
        else:
            if approval is not None:
                raise GitHubNodeAuthorizationError()
            reference, _ = await self.authority.prepare(
                self.scope, job.flow_id, job.graph, selected
            )
            self.reference = reference
        try:
            await self.authority.admit(
                reference,
                self.scope,
                flow_id=job.flow_id,
                graph=job.graph,
                selections=selected,
                job_id=job.job_id,
                approved=write_capable,
            )
            # A submitted foreign reference is never ours to finish. Only
            # successful admission transfers ownership of it to this run.
            self.reference = reference
            self.capability = self.authority.issue_worker(
                job.job_id, deadline=self.prepared.plan.deadline
            )
        except BaseException:
            if self.reference is not None:
                self.authority.finish(self.reference)
                self.reference = None
            raise

    async def check(self):
        """Retain both native provider and initiating private-browser authority."""
        if self.closed:
            raise GitHubNodeAuthorizationError()
        await self.admission.check()
        if self.closed:
            raise GitHubNodeAuthorizationError()

    async def inspect(self, call):
        """Derive job/vertex from this private pipe, never from its JSON body."""
        await self.check()
        if (
            self.capability is None
            or call.action != "private_github"
            or call.vertex_id not in self.prepared.job.private_github
            or call.method != "POST"
            or call.path
            or not isinstance(call.body, dict)
            or set(call.body) != {"labels", "state", "number"}
        ):
            raise GitHubNodeAuthorizationError()
        request = GitHubWorkerReadRequest(
            job_id=self.prepared.job.job_id, vertex_id=call.vertex_id, **call.body
        )
        result = await GitHubWorkerAccess(self.authority, self.reader).inspect(
            self.capability, request, run_in_thread=self.run_in_thread
        )
        await self.check()
        return result

    async def run_in_thread(self, operation, *args):
        """Retain the inner gateway thread independently of cancelled callers."""
        await self.check()
        return await self._retained_thread(operation, *args)

    async def _retained_thread(self, operation, *args):
        """Retain host work, including local classification after authority is lost."""
        pending = asyncio.create_task(asyncio.to_thread(operation, *args))
        self.pending.add(pending)
        try:
            return await asyncio.shield(pending)
        finally:
            if pending.done():
                self.pending.discard(pending)

    async def drain(self):
        """Release a revoked run only after every retained gateway thread settles."""
        if not self.closed:
            raise GitHubNodeAuthorizationError()
        if self.renewal is not None:
            await asyncio.shield(asyncio.gather(self.renewal, return_exceptions=True))
        pending = tuple(self.pending)
        if pending:
            await asyncio.shield(asyncio.gather(*pending, return_exceptions=True))
            self.pending.difference_update(pending)
        if self.issuer is not None:
            if self.revocation is None or (
                self.revocation.done()
                and (
                    self.revocation.cancelled()
                    or self.revocation.exception() is not None
                )
            ):
                self.revocation = asyncio.create_task(
                    asyncio.to_thread(self.issuer.revoke)
                )
            await asyncio.shield(self.revocation)

    async def grant_for(self, session):
        """Register an actual host attempt and retain its issuer until revocation."""
        self.attempts.add(session.attempt)
        if self.closed:
            session.attempt.deactivate()
        await self.check()
        if self.capability is None or not self.service_instance:
            raise GitHubNodeAuthorizationError()
        if self.issuer is None:
            self.issuer = GitHubNodeGrantIssuer(
                self.authority,
                self.reader,
                self.capability,
                self.prepared.job.job_id,
                lease_scope=GITHUB_NODE_LEASE_SCOPE,
                service_instance=self.service_instance,
            )
        grant = await self.issuer.issue(session, run_in_thread=self.run_in_thread)
        await self.check()
        if self.renewal is None:
            self.renewal = asyncio.create_task(self._renew_grants())
        return grant

    async def _renew_grants(self):
        """Renew within live browser/worker authority; failure stops further writes."""
        try:
            while True:
                await asyncio.sleep(GITHUB_NODE_GRANT_RENEW_SECONDS)
                await self.check()
                await self.issuer.renew(run_in_thread=self.run_in_thread)
        except asyncio.CancelledError:
            self.issuer.close()
            raise
        except Exception as error:
            self.renewal_failure = (
                error.code
                if isinstance(error, GitHubConnectionError)
                else GitHubNodeAuthorizationError.code
            )
            self.issuer.close()

    def _operation_request(self, call):
        """Derive the job/vertex from this exact pipe, never its operation JSON."""
        required = {"labels", "state", "number", "operation"}
        if (
            call.action != "private_github_operation"
            or call.method != "POST"
            or call.path
            or call.vertex_id not in self.prepared.job.private_github
            or not isinstance(call.body, dict)
            or set(call.body) not in (required, required | {"expected"})
        ):
            raise GitHubNodeAuthorizationError()
        try:
            return GitHubWorkerOperationRequest(
                job_id=self.prepared.job.job_id,
                vertex_id=call.vertex_id,
                **call.body,
            )
        except ValidationError:
            raise GitHubNodeAuthorizationError() from None

    def _operation_kind(self, vertex_id):
        """Select only the already admitted host capability, never a worker route."""
        for selected in self.prepared.github_nodes:
            if selected.vertex_id == vertex_id:
                return selected.kind
        raise GitHubNodeAuthorizationError()

    def _refused_intent(self, request, attempt):
        """A new refusal cannot erase an earlier effect for the same intent.

        This local journal read neither resolves credentials nor restores grants.
        An unreadable receipt remains uncertain rather than proving non-dispatch.
        """
        try:
            previous = self.reader.mediation.effect(
                str(request.job_id), request.effect_id()
            )
        except Exception:
            attempt.observe_outcome("unknown")
            return
        status = (
            "failed"
            if previous is None or previous.get("state") == "rejected"
            else "unknown"
        )
        attempt.observe_outcome(status)

    async def operate(self, request, attempt, *, feedback_proposal=None):
        """Run one finite effect through existing custody, grant and retained owner."""
        if (
            type(request) is not GitHubWorkerOperationRequest
            or request.job_id != self.prepared.job.job_id
            or request.vertex_id not in self.prepared.job.private_github
        ):
            raise GitHubNodeAuthorizationError()
        session = GitHubWriteSession(
            self.authority,
            self.reader,
            self.capability,
            request,
            deadline=self.prepared.plan.deadline,
            attempt=attempt,
        )
        self.attempts.add(attempt)
        receipt = GitHubNodeOperationReceipt(
            kind=self._operation_kind(request.vertex_id),
            mask_unknown=attempt.mask_unknown,
            release_private=session.release_dispatch,
        )
        executing = False
        try:
            await self.check()
            lock = self.operation_locks.setdefault(request.vertex_id, asyncio.Lock())
            async with lock:
                await self.check()
                reservation = self.feedback_reservations.get(request.vertex_id)
                if request.vertex_id in self.feedback_bindings:
                    if feedback_proposal is None or reservation is None:
                        raise GitHubNodeOperationNotApproved()
                    actual = await self.run_in_thread(
                        feedback_proposal, request.vertex_id
                    )
                    expected = reservation.request.operation_request(actual)
                    if expected != request:
                        raise GitHubNodeOperationNotApproved()
                elif feedback_proposal is not None:
                    raise GitHubNodeOperationNotApproved()
                if self.renewal_failure is not None:
                    await self._retained_thread(self._refused_intent, request, attempt)
                    return receipt.with_failure(self.renewal_failure)
                grant = await self.grant_for(session)
                executing = True
                if feedback_proposal is None:
                    result = await self.run_in_thread(
                        session.execute, grant, self.issuer.mediation
                    )
                else:
                    result = await self.run_in_thread(
                        session.apply_feedback,
                        grant,
                        self.issuer.mediation,
                        reservation.ticket,
                    )
                receipt = receipt.with_result(result)
                await self.check()
                return receipt
        except Exception as error:
            if not executing or session.refused_before_dispatch(error):
                await self._retained_thread(self._refused_intent, request, attempt)
            code = self.renewal_failure or session.failure_code(error)
            return receipt.with_failure(code)
        finally:
            attempt.deactivate()

    def operate_dispatch(self, call):
        """Keep a private-free receipt even when the owning coroutine times out."""
        request = self._operation_request(call)
        return self._dispatch_operation(request)

    def _dispatch_operation(self, request, *, feedback_proposal=None):
        """Share the exact deadline, attempt, timeout and masked receipt lifecycle."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            raise GitHubNodeAuthorizationError()
        deadline = self.prepared.plan.deadline
        attempt = GitHubWriteAttempt(
            deadline=deadline, clock=self.authority.monotonic_time
        )
        receipt = GitHubNodeOperationReceipt(
            kind=self._operation_kind(request.vertex_id),
            mask_unknown=attempt.mask_unknown,
        )
        remaining = deadline - self.authority.monotonic_time()
        if self.closed or not self.loop.is_running() or remaining <= 0:
            self._refused_intent(request, attempt)
            return receipt
        try:
            attempt.waiting()
        except GitHubNodeAuthorizationError:
            self._refused_intent(request, attempt)
            return receipt
        operation = (
            self.operate(request, attempt)
            if feedback_proposal is None
            else self.operate(request, attempt, feedback_proposal=feedback_proposal)
        )
        pending = None
        try:
            pending = asyncio.run_coroutine_threadsafe(operation, self.loop)
            return pending.result(timeout=remaining)
        except Exception as error:
            attempt.mask_unknown()
            if pending is None:
                operation.close()
            else:
                pending.cancel()
            code = (
                error.code
                if isinstance(error, GitHubConnectionError)
                else GitHubNodeAuthorizationError.code
            )
            return receipt.with_failure(code)

    def check_feedback_start(self, vertex_id):
        """Require the host reservation before its original Agent can start."""
        for binding in self.feedback_bindings.values():
            if binding.agent_vertex == vertex_id and (
                self.closed or binding.pr_vertex not in self.feedback_reservations
            ):
                raise GitHubNodeOperationNotApproved()

    async def reserve_feedback(self, request):
        """Retain one stable host ticket before the original Agent can start."""
        await self.check()
        if (
            type(request) is not GitHubWorkerFeedbackRequest
            or request.job_id != self.prepared.job.job_id
            or request.vertex_id not in self.feedback_bindings
        ):
            raise GitHubNodeOperationNotApproved()
        lock = self.operation_locks.setdefault(request.vertex_id, asyncio.Lock())
        async with lock:
            await self.check()
            session = GitHubFeedbackSession(
                self.authority,
                self.reader,
                self.capability,
                request,
                deadline=self.prepared.plan.deadline,
                feedback_enabled=True,
            )
            try:
                grant = await self.grant_for(session)
                result = await self.run_in_thread(
                    session.reserve, grant, self.issuer.mediation
                )
                reservation = ProviderFeedbackReservation(
                    request=request, ticket=SecretStr(result["ticket"])
                )
                current = self.feedback_reservations.get(request.vertex_id)
                if current is not None and current != reservation:
                    raise GitHubNodeOperationNotApproved()
                self.feedback_reservations[request.vertex_id] = reservation
                await self.check()
                return {"status": "prepared"}
            finally:
                session.attempt.deactivate()

    def reserve_feedback_dispatch(self, call):
        """Validate finite read fields; neither ticket nor authority enters the pipe."""
        if (
            call.action != "reserve_feedback"
            or call.method != "POST"
            or call.path
            or not isinstance(call.body, dict)
            or set(call.body) != {"labels", "state", "number", "expected"}
        ):
            raise GitHubNodeAuthorizationError()
        request = GitHubWorkerFeedbackRequest(
            job_id=self.prepared.job.job_id, vertex_id=call.vertex_id, **call.body
        )
        return self._dispatch_read(self.reserve_feedback(request))

    def apply_feedback_dispatch(self, call, proposal):
        """Require the retained host reservation and authoritative native proposal."""
        reservation = self.feedback_reservations.get(call.vertex_id)
        if (
            call.action != "apply_feedback"
            or call.method != "POST"
            or call.path
            or reservation is None
            or not isinstance(call.body, dict)
            or set(call.body) != {"operation"}
        ):
            raise GitHubNodeOperationNotApproved()
        request = reservation.request.operation_request(call.body["operation"])
        return self._dispatch_operation(request, feedback_proposal=proposal)

    def inspect_dispatch(self, call):
        """Bound a dispatcher-thread call to this run's owning event loop."""
        return self._dispatch_read(self.inspect(call))

    def _dispatch_read(self, operation):
        """Bridge bounded read/reservation work without losing unsubmitted coroutines."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        remaining = min(
            PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
            self.prepared.plan.deadline - monotonic(),
        )
        if (
            running is self.loop
            or self.loop.is_closed()
            or self.closed
            or remaining <= 0
        ):
            operation.close()
            raise GitHubNodeAuthorizationError()
        try:
            pending = asyncio.run_coroutine_threadsafe(operation, self.loop)
        except Exception:
            operation.close()
            raise
        try:
            return pending.result(timeout=remaining)
        except FutureTimeoutError:
            pending.cancel()
            raise GitHubNodeAuthorizationError() from None

    def close(self):
        """Revoke before draining; acquired profile history is not erased."""
        self.closed = True
        for attempt in self.attempts:
            attempt.deactivate()
        if self.issuer is not None:
            self.issuer.close()
        if self.renewal is not None:
            self.renewal.cancel()
        if self.reference is not None:
            self.authority.finish(self.reference)
            self.reference = None
