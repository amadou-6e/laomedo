"""Broker-side worker reads; no reusable credential crosses the worker boundary."""

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.errors import GitHubNodeOperationNotApproved
from laomedo.github.connections.models import GitHubConnectionScope
from laomedo.github.node_runs.models import GitHubWorkerAuthorization
from laomedo.github.node_runs.models import GitHubWorkerOperationRequest


class GitHubWorkerReadSession:
    """Revalidate one worker capability throughout a buffered provider read."""

    def __init__(self, authority, capability, request):
        """Retain host-owned authority and one masked worker request in memory only."""
        self.authority = authority
        self.capability = capability
        self.request = request

    async def resolve(self):
        """Return exact broker-held node authority after current worker admission."""
        return await self.authority.resolve_worker(
            self.capability,
            job_id=self.request.job_id,
            vertex_id=self.request.vertex_id,
        )

    async def revalidate(self):
        """Refuse a revoked worker, ended job, lost lease or changed connection."""
        await self.authority.revalidate_worker(
            self.capability,
            job_id=self.request.job_id,
            vertex_id=self.request.vertex_id,
        )

    async def authorize(self):
        """Group current read proof, selection and the worker's live scope on host only."""
        authorization, selection = await self.resolve()
        run = self.authority.run_for_job(self.request.job_id)
        if run is None:
            raise GitHubNodeAuthorizationError()
        return GitHubWorkerAuthorization(
            authorization=authorization,
            selection=selection,
            scope=GitHubConnectionScope(
                owner_id=authorization.owner_id,
                lease_binding=run.scope.lease_binding,
                check=self.revalidate,
            ),
        )


class GitHubWorkerWriteSession(GitHubWorkerReadSession):
    """Authenticate an effect intent without creating or widening write authority."""

    async def authorize(self):
        """Require the host-approved exact target and action before any grant."""
        if type(self.request) is not GitHubWorkerOperationRequest:
            raise GitHubNodeOperationNotApproved()
        access = await super().authorize()
        selected = access.selection
        operation = self.request.operation
        changes = operation.changes
        allowed_patch = (operation.action == "close" and changes in (None, {})) or (
            operation.action == "modify"
            and bool(changes)
            and set(changes)
            <= set(selected.modify_fields or ("title", "body", "labels"))
        )
        if (
            selected.number is None
            or self.request.number != selected.number
            or operation.action not in selected.operations
            or (
                selected.fixed_operation is not None
                and operation != selected.fixed_operation
            )
            or not allowed_patch
            or (selected.kind == "issue" and self.request.expected is not None)
        ):
            raise GitHubNodeOperationNotApproved()
        return access


class GitHubWorkerAccess:
    """Dispatch worker reads using only the broker's admitted account and target."""

    def __init__(self, authority, reader):
        """Reuse the run authority and existing credential-custody read gateway."""
        self.authority = authority
        self.reader = reader

    async def inspect(self, capability, request, *, run_in_thread=None):
        """Read an admitted vertex and fence revocation before returning its payload.

        The request cannot supply owner, account, repository or a grant. Runtime
        read references must match a picker target whenever one was admitted.
        Provider credentials remain inside the existing broker read gateway.
        """
        session = GitHubWorkerReadSession(self.authority, capability, request)
        access = await session.authorize()
        scope, selection = access.scope, access.selection
        if (
            selection.number is not None
            and request.number is not None
            and selection.number != request.number
        ):
            raise GitHubNodeAuthorizationError()
        number = selection.number if selection.number is not None else request.number
        result = await self.reader.read(
            scope,
            selection.connection_id,
            kind=selection.kind,
            action="inspect",
            repository_url="https://github.com/" + selection.repository.full_name,
            labels=request.labels,
            state=request.state,
            number=number,
            **({"run_in_thread": run_in_thread} if run_in_thread is not None else {}),
        )
        await session.revalidate()
        return result.payload
