"""Fresh synthetic connection/custody setup; no TestCase or test-order dependency."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

from pydantic import SecretStr, ValidationError

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.connections.models import (
    GitHubConnectionScope,
    GitHubReadAuthorization,
    GitHubPrincipal,
    GitHubRepositoryIdentity,
)
from laomedo.github.node_runs.models import GitHubNodeSelection, GitHubRunApproval
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.settings import GITHUB_NODE_PENDING_PER_OWNER_LIMIT

from laomedo.github.node_runs.models import GitHubNodeReadResult


class NodeConnectionPoolFixture:
    """Delegate online checks to separately owned synthetic connections."""

    def __init__(self, *connections):
        self.owners = {connection.owner: connection for connection in connections}

    async def authorize_read(self, scope, connection, repository):
        if scope.owner_id not in self.owners:
            raise GitHubNodeAuthorizationError()
        return await self.owners[scope.owner_id].authorize_read(
            scope, connection, repository
        )

    def run_generation_current(self, owner, connection, generation, repository):
        selected = self.owners.get(owner)
        return selected is not None and selected.run_generation_current(
            owner, connection, generation, repository
        )


class NodeConnectionFixture:
    """Expose a single selected connection and observable online admissions."""

    def __init__(self):
        self.owner = uuid4()
        self.connection = uuid4()
        self.repository = GitHubRepositoryIdentity(
            id=12, full_name="synthetic/private", private=True
        )
        self.principal = GitHubPrincipal(id=34, login="synthetic")
        self.generation = 1
        self.state = "ready"
        self.repositories = (self.repository,)
        self.revoked_lease = False
        self.reads = 0
        self.journal = self

    async def check(self):
        if self.revoked_lease:
            raise GitHubNodeAuthorizationError()

    def scope(self, *, owner=None, lease="lease-one"):
        return GitHubConnectionScope(
            owner_id=owner or self.owner,
            lease_binding=SecretStr(lease),
            check=self.check,
        )

    def get(self, owner, connection):
        return self if owner == self.owner and connection == self.connection else None

    def run_generation_current(self, owner, connection, generation, repository):
        return (
            self.get(owner, connection) is not None
            and self.state == "ready"
            and generation == self.generation
            and repository in self.repositories
        )

    def selected_repository(self, owner, connection, repository_key):
        """Mirror the service's consented-repository lookup for the fixture."""
        if self.get(owner, connection) is None:
            return None
        return next(
            (
                item
                for item in self.repositories
                if item.full_name.lower() == repository_key
            ),
            None,
        )

    def current(self, authorization):
        """Mirror the service's exact consent check for the fixture."""
        return self.run_generation_current(
            authorization.owner_id,
            authorization.connection_id,
            authorization.generation,
            authorization.repository,
        )

    async def confirm_read(self, scope, authorization, within_deadline):
        """Mirror the service's locked deadline and consent recheck."""
        await scope.revalidate()
        return within_deadline() and self.current(authorization)

    async def read_access_token(self, scope, authorization, within_deadline):
        """Return a synthetic token only while the admitted read still holds."""
        await scope.revalidate()
        if not within_deadline() or not self.current(authorization):
            return None
        return "synthetic-access-token"

    async def authorize_read(self, scope, connection, repository):
        await scope.revalidate()
        self.reads += 1
        if (
            self.get(scope.owner_id, connection) is None
            or repository != 12
            or self.state != "ready"
        ):
            raise GitHubNodeAuthorizationError()
        return GitHubReadAuthorization(
            owner_id=self.owner,
            connection_id=self.connection,
            generation=self.generation,
            repository=self.repository,
            principal=self.principal,
            deadline=60,
        )


class WorkerReadFixture:
    """Observe derived provider inputs and optionally revoke before response release."""

    def __init__(self, authority):
        self.authority = authority
        self.calls = []
        self.revoke_job = None

    async def read(self, scope, connection_id, **values):
        await scope.revalidate()
        authorization = await self.authority.connections.authorize_read(
            scope, connection_id, 12
        )
        self.calls.append((scope.owner_id, connection_id, values))
        if self.revoke_job is not None:
            self.authority.revoke_worker(self.revoke_job)
        return GitHubNodeReadResult(
            authorization=authorization, payload={"synthetic": "private issue text"}
        )
