"""Host-only private GitHub reads on the shared isolated graph's bound job pipe."""

import asyncio
import re
from concurrent.futures import TimeoutError as FutureTimeoutError
from time import monotonic

from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubWorkerReadRequest
from laomedo.github.node_runs.worker_access import GitHubWorkerAccess
from laomedo.github.node_runs.operations import GitHubNodeGrantIssuer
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
        self, authority, reader, prepared, admission, *, service_instance=None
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
        except Exception:
            self.issuer.close()

    def inspect_dispatch(self, call):
        """Bound a dispatcher-thread call to this run's owning event loop."""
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
            raise GitHubNodeAuthorizationError()
        pending = asyncio.run_coroutine_threadsafe(self.inspect(call), self.loop)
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
