"""Preparation interruption and refusal with owned disposable SQLite files."""

from contextlib import closing
from hashlib import sha256
from importlib.util import find_spec
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import prepare_private_directory
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObjectType,
    InspectionRefusal,
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.preparation import (
    DatabasePreparation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)


class DatabasePreparationTests(unittest.TestCase):
    """Keep the caller's fixture file open and run only against a fresh owned root."""

    def setUp(self):
        temporary = TemporaryDirectory(prefix="laomedo-preparation-test-")
        self.addCleanup(temporary.cleanup)
        if os.name == "nt" and find_spec("win32api") is None:
            self.skipTest("Install the runner extra for Windows ACL/journal operations")
        self.root = Path(temporary.name) / "state"
        policy = DirectoryPermissionPolicy.from_host(deadline=time.monotonic() + 120)
        prepare_private_directory(self.root, policy=policy)
        self.journal = MaintenanceJournal(self.root, policy)
        self.preparation = DatabasePreparation(self.journal)
        self.operation_id = uuid4()
        self.operation = self.root / DIRECTORY_NAME / str(self.operation_id)
        self.source = self.root / "fixture.db"

    def _create_source(self, *, extra_table=False):
        catalog = NativeInstallationInspection().catalog
        with closing(sqlite3.connect(self.source)) as connection, connection:
            for item in catalog.objects:
                if (
                    item.type is CatalogObjectType.TABLE
                    and item.name != "sqlite_sequence"
                ):
                    connection.execute(item.sql)
            for item in catalog.objects:
                if item.type is not CatalogObjectType.TABLE and item.sql is not None:
                    connection.execute(item.sql)
            connection.execute(
                "INSERT INTO alembic_version VALUES (?)", (catalog.native_revision,)
            )
            if extra_table:
                connection.execute(
                    "CREATE TABLE fixture_extra (id INTEGER PRIMARY KEY)"
                )

    def test_refused_schema_keeps_a_verified_backup_and_no_stages(self):
        self._create_source(extra_table=True)
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            report = self.preparation.prepare(self.operation_id, source)
            self.assertFalse(source.closed)
        self.assertEqual(report.refusal, InspectionRefusal.EXTRA_OBJECTS)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        self.assertEqual(
            self.journal.read(self.operation_id).phase, MaintenancePhase.BACKED_UP
        )
        self.assertFalse((self.operation / IDENTITY_STAGE_NAME).exists())
        self.assertFalse((self.operation / OPERATIONS_STAGE_NAME).exists())
        self.assertFalse((self.operation / PREPARATION_MANIFEST_NAME).exists())
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_interruption_during_stage_creation_retains_preparation_artifacts(self):
        self._create_source()
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            with patch.object(
                DatabasePreparation, "_create_operations", side_effect=OSError
            ):
                with self.assertRaises(MaintenanceError):
                    self.preparation.prepare(self.operation_id, source)
            with self.assertRaises(MaintenanceError):
                self.preparation.prepare(self.operation_id, source)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        self.assertEqual((self.operation / IDENTITY_STAGE_NAME).read_bytes(), original)
        self.assertTrue((self.operation / OPERATIONS_STAGE_NAME).is_file())
        self.assertFalse((self.operation / PREPARATION_MANIFEST_NAME).exists())
        self.assertEqual(
            self.journal.read(self.operation_id).phase, MaintenancePhase.BACKED_UP
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_nonrollback_header_refuses_before_creating_intent(self):
        self._create_source()
        with self.source.open("r+b") as fixture:
            fixture.seek(18)
            fixture.write(b"")
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            with self.assertRaises(MaintenanceError):
                self.preparation.prepare(self.operation_id, source)
        self.assertFalse((self.root / PENDING_NAME).exists())
        self.assertEqual(self.source.read_bytes(), original)

    def test_stage_measurement_reads_bytes_after_sqlite_rewrites_the_file(self):
        with closing(sqlite3.connect(self.source)) as connection, connection:
            connection.execute("PRAGMA page_size=512")
            connection.execute("CREATE TABLE fixture (value TEXT)")
            connection.execute("INSERT INTO fixture VALUES ('before')")
        staged = self.root / "stage.db"
        with (
            self.source.open("rb") as source,
            self.preparation._create(staged) as identity,
        ):
            ColdDatabaseBackup.copy(source, identity)
            identity.seek(0)
            self.assertEqual(identity.read(1), b"S")
            with closing(sqlite3.connect(staged)) as connection, connection:
                connection.execute("UPDATE fixture SET value = 'after!'")
            current = staged.read_bytes()
            original = self.source.read_bytes()
            self.assertEqual(len(current), len(original))
            self.assertNotEqual(current, original)
            self.assertEqual(
                ColdDatabaseBackup.measure(identity).sha256, sha256(current).hexdigest()
            )
