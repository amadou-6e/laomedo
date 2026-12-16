"""Finite configured-host GitHub calls; credentials and grants stay in their services."""

import asyncio
from threading import Lock
from time import monotonic

from pydantic import SecretStr, ValidationError

from laomedo.github.interface.issues.client import issue_request
from laomedo.github.interface.pull_requests.client import pr_request
from laomedo.github.issues.contract import ERROR_CODES as ISSUE_ERROR_CODES
from laomedo.github.issues.contract import (
    PRE_DISPATCH_ERRORS as ISSUE_PRE_DISPATCH_ERRORS,
)
from laomedo.github.pull_requests.contract import ERROR_CODES as PR_ERROR_CODES
from laomedo.github.pull_requests.contract import (
    PRE_DISPATCH_ERRORS as PR_PRE_DISPATCH_ERRORS,
)
from laomedo.github.node_runs.errors import (
    GitHubNodeAuthorizationError,
    GitHubNodeOperationNotApproved,
)
from laomedo.github.node_runs.models import (
    GitHubNodeOperationReceipt,
    GitHubWorkerReadRequest,
    GitHubWorkerFeedbackRequest,
)
from laomedo.integrations.langflow.execution.providers.base import BaseGitHubRun
from laomedo.integrations.langflow.execution.providers.models import (
    HostGitHubOperationRequest,
    HostGitHubIntent,
    ProviderFeedbackReservation,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
)


class HostGitHubRun(BaseGitHubRun):
    """Pin host targets without issuing grants or inheriting saved-account authority."""

    def __init__(self, prepared, admission, *, feedbacks=()):
        super().__init__(prepared, admission)
        self.selections = {item.vertex_id: item for item in prepared.host_nodes}
        if len(self.selections) != len(prepared.host_nodes) or set(
            self.selections
        ) != set(prepared.job.host_github):
            raise GitHubNodeAuthorizationError()
        self.feedback_bindings = {item.pr_vertex: item for item in feedbacks}
        if set(self.feedback_bindings) - set(self.selections) or any(
            self.selections[key].kind != "pr" for key in self.feedback_bindings
        ):
            raise GitHubNodeAuthorizationError()
        self.feedback_reservations = {}
        self.operation_locks = {}
        self.intents = {}
        self._intent_lock = Lock()

    async def check(self):
        """Keep the initiating browser/provider run and deadline mandatory."""
        if self.closed or monotonic() >= self.prepared.plan.deadline:
            raise GitHubNodeAuthorizationError()
        await self.admission.check()
        if self.closed:
            raise GitHubNodeAuthorizationError()

    def _selection(self, call, action, fields):
        """Refuse URLs, extra selectors and another backend before any I/O."""
        if (
            call.action != action
            or call.method != "POST"
            or call.path
            or call.vertex_id not in self.selections
            or not isinstance(call.body, dict)
            or set(call.body) not in fields
        ):
            raise GitHubNodeAuthorizationError()
        return self.selections[call.vertex_id]

    def inspect_dispatch(self, call):
        selected = self._selection(
            call, "host_inspect", ({"number", "labels", "state"},)
        )
        try:
            request = GitHubWorkerReadRequest(
                job_id=self.prepared.job.job_id,
                vertex_id=call.vertex_id,
                **call.body,
            )
            selected.require_read(request)
        except ValidationError:
            raise GitHubNodeAuthorizationError() from None
        return self._dispatch_read(self.inspect(selected))

    async def inspect(self, selected):
        """Read only the broker's target through the current configured service."""
        result = await self.run_in_thread(self._execute, selected, None, None, None)
        await self.check()
        return result

    def _execute(self, selected, operation, expected, attempt):
        """Use existing client validation, credential lookup and effect classification."""
        if attempt is not None:
            attempt.before_dispatch()
        payload = selected.to_payload(operation, expected=expected)
        return self._request(selected.kind, "execute", attempt, **payload)

    @staticmethod
    def _request(kind, action, attempt, **payload):
        """Preserve proven client refusals, never reclassify later admission loss."""
        try:
            result = (issue_request if kind == "issue" else pr_request)(
                action, **payload
            )
        except ValueError as error:
            code = str(error)
            refused = (
                ISSUE_PRE_DISPATCH_ERRORS if kind == "issue" else PR_PRE_DISPATCH_ERRORS
            )
            if attempt is None or code not in refused:
                raise
            result = {
                "schema_version": "laomedo.github-" + kind + ".v1",
                kind: None,
                "operation": {"status": "failed", "error_category": code},
            }
        if attempt is not None:
            attempt.observe_outcome(result["operation"]["status"])
        return result

    def operate_dispatch(self, call):
        fields = {"number", "labels", "state", "operation"}
        selected = self._selection(
            call, "host_operate", (fields, fields | {"expected"})
        )
        if call.vertex_id in self.feedback_bindings:
            raise GitHubNodeOperationNotApproved()
        try:
            request = HostGitHubOperationRequest(
                job_id=self.prepared.job.job_id,
                vertex_id=call.vertex_id,
                **call.body,
            )
            selected.require_read(request)
            if selected.kind != "pr" and request.expected is not None:
                raise GitHubNodeAuthorizationError()
        except ValidationError:
            raise GitHubNodeAuthorizationError() from None
        return self._operation(selected, request)

    def _release(self):
        """Release content only to the same still-admitted job; not a new grant."""
        if self.closed or monotonic() >= self.prepared.plan.deadline:
            return False
        self.admission.check_dispatch()
        return True

    def _operation(self, selected, request, *, proposal=None):
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            raise GitHubNodeAuthorizationError()
        with self._intent_lock:
            intent = self.intents.setdefault(
                (selected.vertex_id, request.operation.request_id), HostGitHubIntent()
            )
            receipt = GitHubNodeOperationReceipt(
                kind=selected.kind,
                mask_unknown=intent.mask_unknown,
                release_private=self._release,
            )
            remaining = min(
                PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
                self.prepared.plan.deadline - monotonic(),
            )
            if self.closed or not self.loop.is_running() or remaining <= 0:
                return receipt
            attempt = intent.begin(self.prepared.plan.deadline)
            attempt.waiting()
        return self._dispatch_effect(
            self.operate(
                selected, request, attempt, receipt, intent, proposal=proposal
            ),
            attempt,
            receipt,
            remaining,
        )

    async def operate(
        self, selected, request, attempt, receipt, intent, *, proposal=None
    ):
        """Retain the real call and a possible-effect receipt through cancellation."""
        try:
            await self.check()
            lock = self.operation_locks.setdefault(selected.vertex_id, asyncio.Lock())
            async with lock:
                await self.check()
                if proposal is None:
                    result = await self.run_in_thread(
                        self._execute,
                        selected,
                        request.operation.model_dump(exclude_unset=True),
                        request.expected,
                        attempt,
                    )
                else:
                    reservation = self.feedback_reservations.get(selected.vertex_id)
                    if reservation is None:
                        raise GitHubNodeOperationNotApproved()
                    actual = await self.run_in_thread(proposal, selected.vertex_id)
                    if reservation.request.operation_request(actual) != request:
                        raise GitHubNodeOperationNotApproved()
                    operation = request.operation.model_dump(
                        exclude={"request_id"}, exclude_unset=True
                    )
                    result = await self.run_in_thread(
                        self._apply, reservation, operation, attempt
                    )
                if result["operation"]["status"] == "failed" and intent.prior_possible(
                    attempt
                ):
                    return receipt.with_failure(
                        result["operation"].get("error_category")
                        or GitHubNodeAuthorizationError.code
                    )
                receipt = receipt.with_result(result)
                await self.check()
                return receipt
        except Exception as error:
            code = str(error)
            allowed = ISSUE_ERROR_CODES if selected.kind == "issue" else PR_ERROR_CODES
            if code not in allowed:
                code = GitHubNodeAuthorizationError.code
            return receipt.with_failure(code)
        finally:
            attempt.deactivate()

    def check_feedback_start(self, vertex_id):
        """Require a retained reservation before the original feedback Agent starts."""
        for binding in self.feedback_bindings.values():
            if binding.agent_vertex == vertex_id and (
                self.closed or binding.pr_vertex not in self.feedback_reservations
            ):
                raise GitHubNodeOperationNotApproved()

    def reserve_feedback_dispatch(self, call):
        selected = self._selection(
            call, "host_reserve_feedback", ({"number", "labels", "state", "expected"},)
        )
        if call.vertex_id not in self.feedback_bindings:
            raise GitHubNodeOperationNotApproved()
        try:
            request = GitHubWorkerFeedbackRequest(
                job_id=self.prepared.job.job_id,
                vertex_id=call.vertex_id,
                **call.body,
            )
        except ValidationError:
            raise GitHubNodeAuthorizationError() from None
        if (
            request.number != selected.number
            or request.labels != []
            or request.state != "all"
        ):
            raise GitHubNodeAuthorizationError()
        return self._dispatch_read(self.reserve_feedback(selected, request))

    async def reserve_feedback(self, selected, request):
        """Keep the service's five-minute ticket on the broker, never on the pipe."""
        await self.check()
        lock = self.operation_locks.setdefault(selected.vertex_id, asyncio.Lock())
        async with lock:
            await self.check()
            current = self.feedback_reservations.get(selected.vertex_id)
            if current is not None:
                if current.request != request:
                    raise GitHubNodeOperationNotApproved()
                return {"status": "prepared"}
            result = await self.run_in_thread(self._reserve, selected, request)
            self.feedback_reservations[selected.vertex_id] = (
                ProviderFeedbackReservation(
                    request=request,
                    ticket=SecretStr(result["ticket"]),
                )
            )
            await self.check()
            return {"status": "prepared"}

    @staticmethod
    def _reserve(selected, request):
        return pr_request(
            "prepare-feedback",
            repository_url=selected.repository_url,
            labels=[],
            state="all",
            pr_number=selected.number,
            expected=request.expected,
        )

    @classmethod
    def _apply(cls, reservation, operation, attempt):
        attempt.before_dispatch()
        return cls._request(
            "pr",
            "apply-feedback",
            attempt,
            ticket=reservation.ticket.get_secret_value(),
            operation=operation,
        )

    def apply_feedback_dispatch(self, call, proposal):
        selected = self._selection(call, "host_apply_feedback", ({"operation"},))
        reservation = self.feedback_reservations.get(call.vertex_id)
        if call.vertex_id not in self.feedback_bindings or reservation is None:
            raise GitHubNodeOperationNotApproved()
        request = reservation.request.operation_request(call.body["operation"])
        return self._operation(selected, request, proposal=proposal)

    def close(self):
        """Fence new calls; pending service effects retain their original ownership."""
        with self._intent_lock:
            self.closed = True
            for intent in self.intents.values():
                intent.close()

    async def drain(self):
        """Drain actual backend work, then forget only local expiring tickets."""
        await self.drain_calls()
        self.feedback_reservations.clear()
