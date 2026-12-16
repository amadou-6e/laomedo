"""Shared owning-loop dispatch and retained threads, without GitHub authority."""

import asyncio
from abc import ABC, abstractmethod
from concurrent.futures import TimeoutError as FutureTimeoutError
from time import monotonic

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.connections.errors import GitHubConnectionError
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
)


class BaseGitHubRun(ABC):
    """Retain finite backend calls; concrete runs supply their admission policy."""

    def __init__(self, prepared, admission):
        self.prepared, self.admission = prepared, admission
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.pending = set()

    @abstractmethod
    async def check(self):
        """Refuse work unless this concrete run still has its original authority."""
        raise NotImplementedError

    async def run_in_thread(self, operation, *args):
        """Admit work before retaining its thread through caller cancellation."""
        await self.check()
        return await self._retained_thread(operation, *args)

    async def _retained_thread(self, operation, *args):
        """Retain actual work independently of cancelled awaiting coroutines."""
        pending = asyncio.create_task(asyncio.to_thread(operation, *args))
        self.pending.add(pending)
        try:
            return await asyncio.shield(pending)
        finally:
            if pending.done():
                self.pending.discard(pending)

    async def drain_calls(self):
        """Await retained calls only after the concrete run has closed admission."""
        if not self.closed:
            raise GitHubNodeAuthorizationError()
        pending = tuple(self.pending)
        if pending:
            await asyncio.shield(asyncio.gather(*pending, return_exceptions=True))
            self.pending.difference_update(pending)

    def _dispatch_read(self, operation):
        """Bridge bounded work without losing coroutines that cannot be submitted."""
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

    def _dispatch_effect(self, operation, attempt, receipt, remaining):
        """Keep a masked receipt when scheduling, waiting or authority fails."""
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
