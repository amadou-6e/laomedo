"""Install/restore and actual native job persistence use separate real SQLite files."""

import os
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from langflow.services.database.models.flow.model import Flow
from langflow.services.database.models.jobs.model import JobStatus
from langflow.services.jobs.service import JobService
from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalDataPresent,
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)
from test_langflow.test_operational_storage.fixtures import StorageResources


class StorageServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = StorageResources()
        self.addAsyncCleanup(self.resources.close)
        await self.resources.open(install=False)

    async def test_native_job_service_persists_status_and_events_in_operations_only(
        self,
    ):
        await self.resources.storage.install(self.resources)
        identifier, owner, flow = uuid4(), uuid4(), uuid4()
        with patch("lfx.services.deps.get_db_service", return_value=self.resources):
            jobs = JobService()
            await jobs.create_job(identifier, flow, user_id=owner)
            await jobs.update_job_status(identifier, JobStatus.COMPLETED)
            await jobs.append_event(identifier, "completed", {"safe": "evidence"})
            self.assertEqual(
                (await jobs.get_job_by_job_id(identifier, owner)).status,
                JobStatus.COMPLETED,
            )
            self.assertIsNone(await jobs.get_job_by_job_id(identifier, uuid4()))
            self.assertEqual(len(await jobs.read_events(identifier)), 1)
        for path, expected in (
            (self.resources.settings.identity_database, 0),
            (self.resources.settings.database, 1),
        ):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM job").fetchone(), (expected,)
                )

    async def test_existing_identity_history_is_retained_and_activation_refused(self):
        async with self.resources.async_session_maker() as session:
            session.add(Flow(name="Retained original", user_id=uuid4()))
            await session.commit()
        with self.assertRaises(OperationalDataPresent):
            await self.resources.storage.install(self.resources)
        self.assertIs(
            self.resources.async_session_maker, self.resources.original_factory
        )
        self.assertFalse(self.resources.settings.database.exists())
        with closing(sqlite3.connect(self.resources.settings.identity_database)) as db:
            self.assertEqual(
                db.execute("SELECT name FROM flow").fetchone(), ("Retained original",)
            )

    async def test_reload_refuses_until_restored_instead_of_resetting_routing(self):
        await self.resources.storage.install(self.resources)
        with self.assertRaises(OperationalStorageError):
            self.resources.reload_engine()
        self.assertEqual(self.resources.reloads, 0)
        self.resources.storage.restore()
        self.resources.reload_engine()
        self.assertEqual(self.resources.reloads, 1)
        self.assertIs(
            self.resources.async_session_maker, self.resources.original_factory
        )

    async def test_failed_schema_admission_leaves_original_factory(self):
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            db.execute("CREATE TABLE user (id TEXT, password TEXT)")
            db.commit()
        with self.assertRaises(OperationalStorageError):
            await self.resources.storage.install(self.resources)
        self.assertIs(
            self.resources.async_session_maker, self.resources.original_factory
        )
        self.assertIsNone(self.resources.storage.engine)

    async def test_paths_are_explicit_and_cannot_alias_identity_storage(self):
        with self.assertRaises(ValidationError):
            OperationalStorageSettings(
                identity_database=self.resources.settings.identity_database,
                database=self.resources.settings.identity_database,
            )
        alias = self.resources.root / "alias.db"
        os.link(self.resources.settings.identity_database, alias)
        with self.assertRaises(ValidationError):
            OperationalStorageSettings(
                identity_database=self.resources.settings.identity_database,
                database=alias,
            )
        with patch.dict(
            os.environ,
            {
                "IDENTITY_DATABASE": str(self.resources.settings.identity_database),
                "DATABASE": str(self.resources.settings.database),
            },
        ):
            with self.assertRaises(ValidationError):
                OperationalStorageSettings()
