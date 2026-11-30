"""Real canonical DDL remains separate, constrained and free of identity tables."""

import sqlite3
import unittest
from contextlib import closing

from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.schema import OperationalSchema
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)
from test_langflow.test_operational_storage.fixtures import StorageResources


class OperationalSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = StorageResources()
        self.addAsyncCleanup(self.resources.close)
        await self.resources.open()

    async def test_clone_preserves_canonical_metadata_and_internal_foreign_keys(self):
        source = self.resources.metadata
        before = {
            name: str(CreateTable(table)) for name, table in source.tables.items()
        }
        clone = OperationalSchema.build()
        self.assertEqual(
            before,
            {name: str(CreateTable(table)) for name, table in source.tables.items()},
        )
        self.assertEqual(set(clone.tables), OPERATIONAL_TABLES)
        self.assertNotIn("user", clone.tables)
        self.assertEqual(
            {key.target_fullname for key in clone.tables["flow"].foreign_keys},
            {"folder.id"},
        )
        self.assertIn(
            "user.id",
            {key.target_fullname for key in source.tables["flow"].foreign_keys},
        )
        async with self.resources.storage.engine.connect() as connection:
            names = await connection.run_sync(
                lambda selected: inspect(selected).get_table_names()
            )
        self.assertEqual(set(names), OPERATIONAL_TABLES)

    async def test_restart_accepts_unchanged_schema_and_preserves_rows(self):
        from langflow.services.database.models.folder.model import Folder
        from uuid import uuid4

        owner = uuid4()
        async with self.resources.async_session_maker() as session:
            folder = Folder(name="Owned", user_id=owner)
            session.add(folder)
            await session.commit()
        await self.resources.storage.close()
        await self.resources.storage.install(self.resources)
        async with self.resources.async_session_maker() as session:
            self.assertEqual((await session.get(Folder, folder.id)).user_id, owner)

    async def test_unreviewed_trigger_is_refused_without_deleting_history(self):
        await self.resources.storage.close()
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            db.execute(
                "CREATE TRIGGER extra_job_effect AFTER INSERT ON job BEGIN SELECT 1; END"
            )
            db.commit()
        with self.assertRaises(OperationalStorageError):
            await self.resources.storage.install(self.resources)
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertIsNotNone(
                db.execute(
                    "SELECT name FROM sqlite_schema WHERE name='extra_job_effect'"
                ).fetchone()
            )

    async def test_retained_operational_foreign_keys_are_enforced(self):
        from langflow.services.database.models.flow.model import Flow
        from uuid import uuid4

        async with self.resources.async_session_maker() as session:
            session.add(Flow(name="Invalid folder", user_id=uuid4(), folder_id=uuid4()))
            with self.assertRaises(IntegrityError):
                await session.commit()
            await session.rollback()
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM flow").fetchone(), (0,))
