"""Verify the cold backup primitive with disposable SQLite and files."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_CHUNK_BYTES,
)


class ColdBackupTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name, "source.sqlite")
        self.destination = Path(directory.name, "backup.sqlite")

    def test_backup_copies_all_original_tables_and_values(self):
        """A closed test database is recoverable from the independent copy."""
        with closing(sqlite3.connect(self.source)) as database:
            database.executescript(
                "CREATE TABLE account(id INTEGER PRIMARY KEY, credential BLOB);"
                "CREATE TABLE flow(id INTEGER PRIMARY KEY, owner REFERENCES account);"
                "CREATE TABLE run(id INTEGER PRIMARY KEY, data BLOB);"
            )
            database.execute("INSERT INTO account VALUES (1, ?)", (b"\x00fixture",))
            database.execute("INSERT INTO flow VALUES (1, 1)")
            database.execute(
                "INSERT INTO run VALUES (2, zeroblob(?))", (BACKUP_CHUNK_BYTES + 3,)
            )
            database.commit()
        with self.source.open("rb") as source, self.destination.open("x+b") as backup:
            self.assertEqual(
                ColdDatabaseBackup.copy(source, backup), self.source.stat().st_size
            )
        self.assertEqual(self.source.read_bytes(), self.destination.read_bytes())
        with closing(
            sqlite3.connect(self.destination.as_uri() + "?mode=ro", uri=True)
        ) as database:
            self.assertEqual(
                database.execute("PRAGMA integrity_check").fetchall(), [("ok",)]
            )
            self.assertEqual(
                database.execute("PRAGMA foreign_key_check").fetchall(), []
            )
            self.assertEqual(
                database.execute("SELECT id, owner FROM flow").fetchall(), [(1, 1)]
            )

    def test_existing_destination_is_unchanged(self):
        self.source.write_bytes(b"cold source")
        self.destination.write_bytes(b"retained backup")
        with self.source.open("rb") as source, self.destination.open("r+b") as backup:
            with self.assertRaises(MaintenanceError):
                ColdDatabaseBackup.copy(source, backup)
        self.assertEqual(self.destination.read_bytes(), b"retained backup")

    def test_corrupted_readback_cannot_report_success(self):
        self.source.write_bytes(b"cold source")
        flush = os.fsync
        with self.source.open("rb") as source, self.destination.open("x+b") as backup:

            def damage_after_flush(descriptor):
                flush(descriptor)
                backup.seek(0)
                backup.write(b"x")
                backup.flush()

            with patch(
                "laomedo.integrations.langflow.operational_storage.maintenance.backup.os.fsync",
                side_effect=damage_after_flush,
            ):
                with self.assertRaises(MaintenanceError) as refusal:
                    ColdDatabaseBackup.copy(source, backup)
        self.assertEqual(str(refusal.exception), MaintenanceError.code)
        self.assertEqual(self.source.read_bytes(), b"cold source")
        self.assertEqual(self.destination.read_bytes(), b"xold source")
