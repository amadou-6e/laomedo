"""Fresh real-SQLite resources; no personal state, graph code or model calls."""

from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from laomedo.integrations.langflow.operational_storage.service import OperationalStorage
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)


class StorageResources:
    """Own both temporary files and native-shaped database service bindings."""

    def __init__(self):
        from langflow.services.database.models.user.model import User
        from langflow.services.database.models.vertex_builds.model import (
            VertexBuildTable,
        )

        self.temporary = TemporaryDirectory(prefix="laomedo-storage-")
        self.root = Path(self.temporary.name)
        self.settings = OperationalStorageSettings(
            identity_database=self.root / "identity.db",
            database=self.root / "operations.db",
        )
        self.metadata = User.metadata
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + self.settings.identity_database.as_posix()
        )
        self.async_session_maker = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )
        self.original_factory = self.async_session_maker
        self.storage = OperationalStorage(self.settings)
        self.reloads = 0

    async def open(self, *, install=True):
        """Create the canonical identity schema, initially containing no data."""
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        if install:
            await self.storage.install(self)
        return self

    @asynccontextmanager
    async def _with_session(self):
        """The same factory hook consumed by native lfx.session_scope."""
        async with self.async_session_maker() as session:
            yield session

    def reload_engine(self):
        """Expose a detectable native-shaped reload operation, never launch a process."""
        self.reloads += 1
        self.async_session_maker = self.original_factory

    async def close(self):
        """Restore owned bindings and remove only this fixture's temporary files."""
        try:
            await self.storage.close()
        finally:
            await self.engine.dispose()
            self.temporary.cleanup()
