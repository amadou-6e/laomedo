"""Own installation and restoration of native-compatible separate SQLite sessions."""

import sqlite3
from functools import partial
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.routing import RoutedSession
from laomedo.integrations.langflow.operational_storage.schema import OperationalSchema
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)


class OperationalStorage:
    """Own one broker's operational engine, never the identity engine or its data."""

    def __init__(self, settings: OperationalStorageSettings):
        self.settings = settings
        self.engine = self.service = self.factory = None
        self.original_factory = self.original_reload = None
        self.identity_engine = None
        self._reload_hook = self.refuse_reload

    def preflight(self):
        """Refuse existing history read-only, before any native migration or cleanup."""
        engine = None
        try:
            self.settings.validate_files()
            if not self.settings.identity_database.exists():
                return
            OperationalSchema.build()
            engine = create_engine(
                "sqlite://",
                creator=partial(
                    sqlite3.connect,
                    self.settings.identity_database.as_uri() + "?mode=ro",
                    uri=True,
                ),
                poolclass=NullPool,
            )
            with engine.connect() as connection:
                OperationalSchema.detect_existing(connection)
            self.settings.validate_files()
        except OperationalStorageError:
            raise
        except Exception:
            raise OperationalStorageError() from None
        finally:
            if engine is not None:
                engine.dispose()

    async def provision_owner(self, owner_id: UUID):
        """Commit the native default Folder independently of its future identity."""
        await self._ensure_project(owner_id, require_no_auth_settings=True)

    async def provision_login_project(self, owner_id: UUID):
        """Prepare the authenticated owner's project before native login writes."""
        await self._ensure_project(owner_id, require_no_auth_settings=False)

    async def _ensure_project(self, owner_id: UUID, *, require_no_auth_settings: bool):
        from langflow.initial_setup.setup import get_or_create_default_folder
        from langflow.services.database.models.folder.model import Folder

        if not isinstance(owner_id, UUID):
            raise OperationalStorageError()
        async with self.session() as session:
            prepared = await get_or_create_default_folder(session, owner_id)
            folder = await session.get(Folder, prepared.id)
            if (
                folder is None
                or folder.user_id != owner_id
                or (require_no_auth_settings and folder.auth_settings)
            ):
                raise OperationalStorageError()
            await session.commit()

    def _admit(self, service):
        try:
            self.settings.validate_files()
            url = service.engine.url
            if (
                url.get_backend_name() != "sqlite"
                or not url.database
                or (
                    Path(url.database).resolve()
                    != self.settings.identity_database.resolve()
                )
            ):
                raise OperationalStorageError()
        except (OSError, ValueError):
            raise OperationalStorageError() from None

    async def install(self, service):
        """Admit separate files and schema before replacing the native session maker."""
        try:
            return await self._install(service)
        except OperationalStorageError:
            raise
        except Exception:
            raise OperationalStorageError() from None

    async def _install(self, service):
        """Keep the original factory intact until all asynchronous admission succeeds."""
        if self.service is not None or self.engine is not None:
            raise OperationalStorageError()
        self._admit(service)
        async with service.engine.connect() as connection:
            await connection.run_sync(OperationalSchema.detect_existing)
        self.settings.database.parent.mkdir(parents=True, exist_ok=True)
        self.settings.validate_files()
        engine = create_async_engine(
            "sqlite+aiosqlite:///" + self.settings.database.as_posix(),
            hide_parameters=True,
        )
        event.listen(engine.sync_engine, "connect", self.configure_connection)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(OperationalSchema.prepare)
            self.settings.validate_files()
            factory = async_sessionmaker(
                class_=AsyncSession,
                sync_session_class=RoutedSession,
                identity_engine=service.engine.sync_engine,
                operational_engine=engine.sync_engine,
                expire_on_commit=False,
            )
        except BaseException:
            await engine.dispose()
            raise
        self.original_factory, self.original_reload = (
            service.async_session_maker,
            service.reload_engine,
        )
        self.factory, self.engine, self.service = factory, engine, service
        self.identity_engine = service.engine
        service.async_session_maker = self.session
        service.reload_engine = self._reload_hook
        return self

    @staticmethod
    def configure_connection(connection, record):
        """Enforce the retained operational foreign keys on every SQLite connection."""
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    def session(self, **kwargs):
        """Produce a canonical async session only while installed bindings remain owned."""
        if (
            self.service is None
            or self.service.engine is not self.identity_engine
            or (self.service.async_session_maker != self.session)
        ):
            raise OperationalStorageError()
        self._admit(self.service)
        return self.factory(**kwargs)

    def refuse_reload(self, *args, **kwargs):
        """Refuse hot engine replacement; restore and explicitly reinstall first."""
        raise OperationalStorageError()

    def restore(self):
        """Restore only this instance's hooks; never overwrite another installer's work."""
        if self.service is None:
            return
        if self.service.async_session_maker != self.session or (
            self.service.reload_engine != self._reload_hook
        ):
            raise OperationalStorageError()
        self.service.async_session_maker = self.original_factory
        self.service.reload_engine = self.original_reload
        self.service = None

    async def close(self):
        """Restore owned hooks and dispose only the operational engine, retaining files."""
        self.restore()
        if self.engine is not None:
            await self.engine.dispose()
            self.engine = None
