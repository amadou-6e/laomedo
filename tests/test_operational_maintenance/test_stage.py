"""Verify stage population and failure rollback with real disposable SQLite."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    InspectionReport,
)
from laomedo.integrations.langflow.operational_storage.maintenance.stage import (
    OperationalStage,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)


class OperationalStageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name, "snapshot.sqlite")
        self.target = Path(temp.name, "operations.sqlite")
        with closing(sqlite3.connect(self.source, isolation_level=None)) as source:
            self.fixture_schema(source)
            source.execute("CREATE TABLE user(id INTEGER PRIMARY KEY, credential BLOB)")
            source.execute("INSERT INTO user VALUES (1, ?)", (b"synthetic-token",))
            source.execute("INSERT INTO folder VALUES (10, NULL)")
            source.execute("INSERT INTO flow VALUES (20, 7, 10)")
            source.execute("INSERT INTO execution_signals VALUES (23, ?)", ("A\x00b",))
            source.execute("INSERT INTO message VALUES (9, ?)", (b"A\x00b",))
        populated = {"folder", "flow", "message", "execution_signals"}
        self.admission = InspectionReport.admitted(
            {name: int(name in populated) for name in sorted(OPERATIONAL_TABLES)}
        )

    @staticmethod
    def fixture_schema(connection, flow_affinity=""):
        for table in sorted(OPERATIONAL_TABLES):
            if table == "flow":
                connection.execute(
                    f"CREATE TABLE flow(id INTEGER PRIMARY KEY, payload {flow_affinity}, "
                    "folder_id REFERENCES folder(id))"
                )
            else:
                connection.execute(
                    f'CREATE TABLE "{table}"(id INTEGER PRIMARY KEY, payload)'
                )

    def stage(self, affinity=""):
        connection = sqlite3.connect(self.target, isolation_level=None, uri=True)
        self.addCleanup(connection.close)
        self.fixture_schema(connection, affinity)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "ATTACH DATABASE ? AS source_snapshot", (self.source.as_uri() + "?mode=ro",)
        )
        return connection

    def test_moves_only_operational_rows_with_storage_types_preserved(self):
        connection = self.stage()
        OperationalStage.populate(connection, self.admission)
        self.assertFalse(connection.in_transaction)
        self.assertEqual(
            connection.execute("SELECT * FROM main.flow").fetchall(), [(20, 7, 10)]
        )
        self.assertEqual(
            connection.execute("SELECT * FROM main.folder").fetchall(), [(10, None)]
        )
        self.assertEqual(
            connection.execute("SELECT * FROM main.message").fetchall(),
            [(9, b"A\x00b")],
        )
        self.assertEqual(
            connection.execute("SELECT * FROM main.execution_signals").fetchall(),
            [(23, "A\x00b")],
        )
        self.assertIsNone(
            connection.execute(
                "SELECT name FROM main.sqlite_schema WHERE name='user'"
            ).fetchone()
        )
        self.assertEqual(
            connection.execute("SELECT id FROM source_snapshot.user").fetchall(), [(1,)]
        )

    def test_affinity_change_rolls_back_earlier_table_copy(self):
        connection = self.stage("TEXT")
        with self.assertRaises(MaintenanceError):
            OperationalStage.populate(connection, self.admission)
        self.assertFalse(connection.in_transaction)
        self.assertEqual(
            connection.execute(
                "SELECT count(*) FROM main.execution_signals"
            ).fetchone(),
            (0,),
        )
        self.assertEqual(
            connection.execute("SELECT count(*) FROM main.flow").fetchone(), (0,)
        )
