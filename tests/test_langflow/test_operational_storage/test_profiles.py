"""Native registration, hashing, audit and failure outcomes across separate stores."""

from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from langflow.api.v1.users import add_user
from langflow.initial_setup.setup import get_or_create_default_folder
from langflow.services.database.models.user.model import User
from sqlmodel import select

from laomedo.integrations.langflow.local_profiles.errors import ProfileError
from laomedo.integrations.langflow.local_profiles.models import ProfileCreateRequest
from laomedo.integrations.langflow.local_profiles.registry import LocalProfileRegistry
from laomedo.integrations.langflow.local_profiles.settings import SYSTEM_PROFILE_NAME
from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.models import ProfileUserCreate
from test_langflow.test_operational_storage.native_fixtures import (
    NativeStorageResources,
)


class ProfileStorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.resources = NativeStorageResources()
        self.addAsyncCleanup(self.resources.close)
        await self.resources.open()
        self.request = ProfileCreateRequest(
            name="Work", pin="001234", confirmation="001234"
        )
        self.attempts = 0

    async def test_native_registration_keeps_uuid_hash_authentication_and_audit(self):
        case = self.resources
        created = await case.registry.create_profile(self.request)
        self.assertEqual(case.provisioned, [created.id])
        async with case.database._with_session() as session:
            user = await session.get(User, created.id)
            self.assertNotEqual(user.password, "001234")
            self.assertFalse(user.is_superuser)
            self.assertEqual(
                (await case.auth.authenticate_user("Work", "001234", session)).id,
                created.id,
            )
            self.assertIsNone(
                await case.auth.authenticate_user("Work", "999999", session)
            )
            self.assertIsNone(
                await case.auth.authenticate_user(
                    SYSTEM_PROFILE_NAME, "synthetic-bootstrap-password", session
                )
            )
        with closing(sqlite3.connect(case.settings.identity_database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM folder").fetchone(), (0,))
            self.assertEqual(
                db.execute("SELECT action, result FROM authz_audit_log").fetchall(),
                [("user:create", "allow")],
            )
        with closing(sqlite3.connect(case.settings.database)) as db:
            owner, auth = db.execute(
                "SELECT user_id, auth_settings FROM folder"
            ).fetchone()
            self.assertEqual(owner, created.id.hex)
            self.assertIn(auth, (None, "null"))
            self.assertIsNone(
                db.execute(
                    "SELECT name FROM sqlite_schema WHERE name='user'"
                ).fetchone()
            )
            self.assertIsNone(
                db.execute(
                    "SELECT name FROM sqlite_schema WHERE name='authz_audit_log'"
                ).fetchone()
            )

    async def test_duplicate_name_and_inactive_actor_do_not_provision(self):
        case = self.resources
        await case.registry.create_profile(self.request)
        with self.assertRaises(ProfileError) as duplicate:
            await case.registry.create_profile(
                ProfileCreateRequest(name="WORK", pin="001234", confirmation="001234")
            )
        self.assertEqual(duplicate.exception.code, "profile_name_unavailable")
        self.assertEqual(len(case.provisioned), 1)
        async with case.database._with_session() as session:
            actor = (
                await session.exec(
                    select(User).where(User.username == SYSTEM_PROFILE_NAME)
                )
            ).one()
            actor.is_active = False
            session.add(actor)
            await session.commit()
        with self.assertRaises(ProfileError) as missing:
            await case.registry.create_profile(
                ProfileCreateRequest(name="Other", pin="001234", confirmation="001234")
            )
        self.assertEqual(missing.exception.code, "profile_setup_unavailable")
        self.assertEqual(len(case.provisioned), 1)
        with closing(sqlite3.connect(case.settings.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM folder").fetchone(), (1,))

    async def test_failure_before_folder_commit_leaves_no_profile_or_folder(self):
        with patch(
            "langflow.initial_setup.setup.get_or_create_default_folder",
            side_effect=self._stage_folder_then_fail,
        ):
            with self.assertRaises(ProfileError) as error:
                await self.resources.registry.create_profile(self.request)
        self.assertEqual(error.exception.code, "profile_creation_unconfirmed")
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM folder").fetchone(), (0,))
        async with self.resources.database._with_session() as session:
            self.assertIsNone(
                (
                    await session.exec(select(User).where(User.username == "Work"))
                ).first()
            )

    async def _stage_folder_then_fail(self, session, owner_id):
        await get_or_create_default_folder(session, owner_id)
        raise OperationalStorageError()

    async def _provision_then_fail(self, owner_id):
        await self.resources.provision_owner(owner_id)
        raise OSError("synthetic failure after folder commit")

    async def test_failure_after_folder_commit_retains_empty_owner_reference(self):
        registry = LocalProfileRegistry(provision_owner=self._provision_then_fail)
        with patch(
            "laomedo.integrations.langflow.local_profiles.registry.add_user",
            wraps=add_user,
        ) as creation:
            with self.assertRaises(ProfileError) as error:
                await registry.create_profile(self.request)
        self.assertEqual(error.exception.code, "profile_creation_unconfirmed")
        creation.assert_not_awaited()
        identifier = self.resources.provisioned[0]
        async with self.resources.database._with_session() as session:
            self.assertIsNone(await session.get(User, identifier))
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(
                db.execute("SELECT user_id FROM folder").fetchone(), (identifier.hex,)
            )

    async def _create_then_lose_acknowledgement(self, **kwargs):
        self.attempts += 1
        await add_user(**kwargs)
        raise OSError("synthetic acknowledgement loss after identity commit")

    async def test_lost_identity_acknowledgement_never_replays_or_deletes(self):
        with patch(
            "laomedo.integrations.langflow.local_profiles.registry.add_user",
            side_effect=self._create_then_lose_acknowledgement,
        ):
            with self.assertRaises(ProfileError) as error:
                await self.resources.registry.create_profile(self.request)
        self.assertEqual(error.exception.code, "profile_creation_unconfirmed")
        self.assertEqual(self.attempts, 1)
        self.assertEqual(len(self.resources.provisioned), 1)
        identifier = self.resources.provisioned[0]
        async with self.resources.database._with_session() as session:
            persisted = await session.get(User, identifier)
            self.assertEqual(persisted.username, "Work")
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(
                db.execute("SELECT user_id FROM folder").fetchone(), (identifier.hex,)
            )

    async def _return_wrong_identity(self, **kwargs):
        created = await add_user(**kwargs)
        return created.model_copy(update={"id": uuid4()})

    async def test_identity_acknowledgement_must_match_prepared_owner(self):
        with patch(
            "laomedo.integrations.langflow.local_profiles.registry.add_user",
            side_effect=self._return_wrong_identity,
        ):
            with self.assertRaises(ProfileError) as error:
                await self.resources.registry.create_profile(self.request)
        self.assertEqual(error.exception.code, "profile_creation_unconfirmed")
        identifier = self.resources.provisioned[0]
        async with self.resources.database._with_session() as session:
            self.assertEqual((await session.get(User, identifier)).username, "Work")

    async def test_public_registry_retains_native_single_database_creation(self):
        await self.resources.storage.close()
        created = await LocalProfileRegistry().create_profile(self.request)
        self.assertEqual(self.resources.provisioned, [])
        with closing(sqlite3.connect(self.resources.settings.identity_database)) as db:
            self.assertEqual(
                db.execute("SELECT user_id FROM folder").fetchone(), (created.id.hex,)
            )
        with closing(sqlite3.connect(self.resources.settings.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM folder").fetchone(), (0,))

    async def test_native_system_bootstrap_writes_only_identity(self):
        async with self.resources.database._with_session() as session:
            actor = (await session.exec(select(User))).one()
            self.assertEqual(actor.username, SYSTEM_PROFILE_NAME)
            self.assertTrue(actor.is_superuser and actor.is_active)
        for path in (
            self.resources.settings.identity_database,
            self.resources.settings.database,
        ):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM folder").fetchone(), (0,)
                )

    def test_native_request_keeps_uuid_but_never_dumps_the_pin(self):
        prepared = ProfileUserCreate(username="Synthetic", password="001234")
        self.assertEqual(
            User.model_validate(prepared, from_attributes=True).id, prepared.id
        )
        self.assertNotIn("001234", repr(prepared))
        self.assertNotIn("password", prepared.model_dump())
