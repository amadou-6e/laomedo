"""Actual ORM statements, eager joins and transaction boundaries fail closed."""

import sqlite3
import unittest
from contextlib import closing
from uuid import uuid4

from sqlalchemy import Column, Integer, MetaData, Table, text, update
from sqlalchemy.orm import aliased, joinedload
from sqlmodel import select

from langflow.services.database.models.deployment.model import Deployment
from langflow.services.database.models.deployment.orm_guards import (
    ensure_flow_move_allowed,
)
from langflow.services.database.models.flow.model import Flow
from langflow.services.database.models.folder.model import Folder
from langflow.services.database.models.user.model import User
from laomedo.integrations.langflow.operational_storage.errors import (
    MixedStorageTransaction,
    OperationalStorageError,
)
from test_langflow.test_operational_storage.fixtures import StorageResources


class StorageRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = StorageResources()
        self.addAsyncCleanup(self.resources.close)
        await self.resources.open()

    async def test_canonical_identity_and_flow_rows_land_only_in_their_files(self):
        owner = User(username="synthetic", password="synthetic-hash", is_active=True)
        async with self.resources.async_session_maker() as session:
            session.add(owner)
            await session.commit()
            folder = Folder(name="Owned", user_id=owner.id)
            session.add(folder)
            await session.flush()
            flow = Flow(
                name="Private definition", user_id=owner.id, folder_id=folder.id
            )
            session.add(flow)
            await session.commit()
            session.expunge_all()
            self.assertEqual((await session.get(User, owner.id)).username, "synthetic")
            selected = aliased(Flow)
            self.assertEqual((await session.exec(select(selected))).one().id, flow.id)
        with closing(sqlite3.connect(self.resources.settings.identity_database)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM "user"').fetchone(), (1,))
            self.assertEqual(db.execute("SELECT count(*) FROM flow").fetchone(), (0,))
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(
                db.execute("SELECT name FROM flow").fetchone(), ("Private definition",)
            )
            self.assertIsNone(
                db.execute(
                    "SELECT name FROM sqlite_schema WHERE name='user'"
                ).fetchone()
            )

    async def test_mixed_selects_and_eager_relationships_refuse_before_sql(self):
        for statement in (
            select(Flow, User),
            select(Flow).join(User),
            select(Flow).options(joinedload(Flow.user)),
        ):
            with self.subTest(statement=type(statement).__name__):
                async with self.resources.async_session_maker() as session:
                    with self.assertRaises(MixedStorageTransaction):
                        await session.exec(statement)

    async def test_raw_and_unclassified_statements_are_not_routed_to_identity(self):
        unknown = Table("unknown_storage", MetaData(), Column("id", Integer))
        for statement in (text("SELECT 1"), select(unknown)):
            with self.subTest(statement=type(statement).__name__):
                async with self.resources.async_session_maker() as session:
                    with self.assertRaises(OperationalStorageError):
                        await session.execute(statement)

    async def test_native_flow_move_guard_can_read_without_enabling_deployment(self):
        async with self.resources.async_session_maker() as session:
            await ensure_flow_move_allowed(
                session, flow_id=uuid4(), old_folder_id=None, new_folder_id=uuid4()
            )
            with self.assertRaises(OperationalStorageError):
                await session.exec(select(Deployment.id))
            with self.assertRaises(OperationalStorageError):
                await session.execute(update(Deployment).values(display_name="refused"))

    async def test_separate_flushes_cannot_turn_one_transaction_into_two_store_writes(
        self,
    ):
        owner = User(username="uncommitted", password="synthetic-hash")
        async with self.resources.async_session_maker() as session:
            session.add(owner)
            await session.flush()
            session.add(Folder(name="Uncommitted", user_id=owner.id))
            with self.assertRaises(MixedStorageTransaction):
                await session.flush()
            await session.rollback()
        with closing(sqlite3.connect(self.resources.settings.identity_database)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM "user"').fetchone(), (0,))

    async def test_bulk_dml_cannot_add_a_second_write_store(self):
        async with self.resources.async_session_maker() as session:
            await session.execute(update(User).values(username="not-committed"))
            with self.assertRaises(MixedStorageTransaction):
                await session.execute(update(Flow).values(name="not-committed"))
            await session.rollback()

    async def test_root_transaction_context_resets_write_scope(self):
        async with self.resources.async_session_maker() as session:
            async with session.begin():
                session.add(User(username="committed", password="synthetic-hash"))
            async with session.begin():
                session.add(Folder(name="Separate transaction", user_id=uuid4()))

    async def test_profile_delete_cannot_cascade_into_operational_history(self):
        owner = User(username="retained", password="synthetic-hash")
        async with self.resources.async_session_maker() as session:
            session.add(owner)
            await session.commit()
            session.add(Folder(name="Retained folder", user_id=owner.id))
            await session.commit()
        async with self.resources.async_session_maker() as session:
            selected = await session.get(User, owner.id)
            with self.assertRaises(OperationalStorageError):
                await session.delete(selected)
                await session.flush()
            await session.rollback()
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(
                db.execute("SELECT name FROM folder").fetchone(), ("Retained folder",)
            )
        async with self.resources.async_session_maker() as session:
            self.assertIsNotNone(await session.get(User, owner.id))
