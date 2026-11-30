"""Read-only preflight never migrates, prunes or creates operational state."""

from contextlib import closing
from pathlib import Path
import sqlite3
import unittest
from uuid import uuid4

from langflow.services.database.models.flow.model import Flow
from langflow.services.database.models.user.model import User

from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalDataPresent,
)
from laomedo.integrations.langflow.operational_storage.service import OperationalStorage
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)
from test_langflow.test_operational_storage.fixtures import StorageResources


class StoragePreflightTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = StorageResources()
        self.addAsyncCleanup(self.resources.close)
        await self.resources.open(install=False)

    async def test_existing_history_is_refused_with_identical_source_bytes(self):
        async with self.resources.async_session_maker() as session:
            session.add(Flow(name="Retained history", user_id=uuid4()))
            await session.commit()
        await self.resources.engine.dispose()
        before = self.resources.settings.identity_database.read_bytes()
        with self.assertRaises(OperationalDataPresent):
            self.resources.storage.preflight()
        self.assertEqual(self.resources.settings.identity_database.read_bytes(), before)
        self.assertFalse(self.resources.settings.database.exists())

    async def test_missing_files_and_parent_directory_stay_missing(self):
        root = self.resources.root / "not-created"
        settings = OperationalStorageSettings(
            identity_database=root / "identity.db", database=root / "operations.db"
        )
        OperationalStorage(settings).preflight()
        self.assertFalse(root.exists())

    async def test_identity_rows_are_read_only_and_do_not_create_operations_file(self):
        async with self.resources.async_session_maker() as session:
            session.add(User(username="Synthetic", password="synthetic-hash"))
            await session.commit()
        await self.resources.engine.dispose()
        before = self.resources.settings.identity_database.read_bytes()
        self.resources.storage.preflight()
        self.assertEqual(self.resources.settings.identity_database.read_bytes(), before)
        self.assertFalse(self.resources.settings.database.exists())

    async def test_live_and_clean_closed_wal_identity_files_remain_unchanged(self):
        identity = self.resources.settings.identity_database
        wal = Path(f"{identity}-wal")
        await self.resources.engine.dispose()
        with closing(sqlite3.connect(identity)) as writer:
            self.assertEqual(
                writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal"
            )
            async with self.resources.async_session_maker() as session:
                session.add(User(username="WAL identity", password="synthetic-hash"))
                await session.commit()
            before = identity.read_bytes(), wal.read_bytes()
            self.resources.storage.preflight()
            self.assertEqual((identity.read_bytes(), wal.read_bytes()), before)
            await self.resources.engine.dispose()
        self.assertFalse(wal.exists())
        before = identity.read_bytes()
        self.resources.storage.preflight()
        self.assertEqual(identity.read_bytes(), before)
        self.assertFalse(self.resources.settings.database.exists())

    async def test_uncheckpointed_wal_history_is_refused_without_checkpointing(self):
        identity = self.resources.settings.identity_database
        wal = Path(f"{identity}-wal")
        await self.resources.engine.dispose()
        with closing(sqlite3.connect(identity)) as writer:
            self.assertEqual(
                writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal"
            )
            async with self.resources.async_session_maker() as session:
                session.add(Flow(name="Uncheckpointed history", user_id=uuid4()))
                await session.commit()
            before = identity.read_bytes(), wal.read_bytes()
            with self.assertRaises(OperationalDataPresent):
                self.resources.storage.preflight()
            self.assertEqual((identity.read_bytes(), wal.read_bytes()), before)
            self.assertFalse(self.resources.settings.database.exists())
