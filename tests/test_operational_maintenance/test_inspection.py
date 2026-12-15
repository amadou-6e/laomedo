"""Injected-catalog installation inspection: order, SQL behavior and safe reports.

Memory-only SQLite fixtures use hand-written miniature schemas; they are SQLite
behavior checks, not native Langflow bootstrap, exclusion or personal-data
acceptance.
"""

import sqlite3
import unittest

from pydantic import ValidationError

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.inspection import (
    InstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogForeignKey,
    CatalogObject,
    CatalogObjectType,
    InspectionRefusal,
    InspectionReport,
    InstallationCatalog,
    TableCount,
)

HEAD = "386662af02e9"
SQLITE = f"sqlite {sqlite3.sqlite_version}"


class MiniatureInstallation:
    """Literal miniature schema and its hand-written catalog, in memory only."""

    TABLES = {
        "alembic_version": (
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL, "
            "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
        ),
        "folder": (
            "CREATE TABLE folder (id INTEGER NOT NULL PRIMARY KEY, auth_settings JSON)"
        ),
        "flow": (
            "CREATE TABLE flow (id INTEGER NOT NULL PRIMARY KEY, "
            "folder_id INTEGER REFERENCES folder (id))"
        ),
        "run": (
            "CREATE TABLE run (flow_id INTEGER NOT NULL, folder_id INTEGER NOT NULL, "
            "PRIMARY KEY (flow_id, folder_id))"
        ),
        "account": (
            "CREATE TABLE account (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT)"
        ),
        "bookmark": (
            "CREATE TABLE bookmark (id INTEGER NOT NULL PRIMARY KEY, "
            "run_flow INTEGER, run_folder INTEGER, FOREIGN KEY (run_flow, run_folder) "
            "REFERENCES run (flow_id, folder_id))"
        ),
        "archive": "CREATE TABLE archive (id INTEGER NOT NULL PRIMARY KEY)",
    }

    def __init__(self) -> None:
        """Create the literal schema and head stamp in a fresh memory database."""
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA temp_store=MEMORY")
        for sql in self.TABLES.values():
            self.connection.execute(sql)
        self.connection.execute("INSERT INTO alembic_version VALUES (?)", (HEAD,))
        self.connection.commit()

    @classmethod
    def catalog(cls, **changes) -> InstallationCatalog:
        """Hand-written catalog of the literal schema, with explicit overrides."""
        table = CatalogObjectType.TABLE
        objects = tuple(
            CatalogObject(type=table, name=name, table_name=name, sql=sql)
            for name, sql in cls.TABLES.items()
        ) + (
            CatalogObject(
                type=table,
                name="sqlite_sequence",
                table_name="sqlite_sequence",
                sql="CREATE TABLE sqlite_sequence(name,seq)",
            ),
            CatalogObject(
                type=CatalogObjectType.INDEX,
                name="sqlite_autoindex_alembic_version_1",
                table_name="alembic_version",
                sql=None,
            ),
            CatalogObject(
                type=CatalogObjectType.INDEX,
                name="sqlite_autoindex_run_1",
                table_name="run",
                sql=None,
            ),
        )
        fields = {
            "native_revision": HEAD,
            "objects": objects,
            "foreign_keys": (
                CatalogForeignKey(
                    child_table="flow",
                    child_columns=("folder_id",),
                    parent_table="folder",
                    parent_columns=("id",),
                ),
                CatalogForeignKey(
                    child_table="bookmark",
                    child_columns=("run_flow", "run_folder"),
                    parent_table="run",
                    parent_columns=("flow_id", "folder_id"),
                ),
            ),
            "operational_tables": frozenset({"folder", "flow", "run"}),
            "identity_tables": frozenset({"account", "bookmark"}),
            "classified_tables": frozenset(
                {"folder", "flow", "run", "account", "bookmark"}
            ),
            "autoincrement_tables": frozenset({"account"}),
        }
        fields.update(changes)
        return InstallationCatalog(**fields)

    def execute(self, sql: str, parameters: tuple = ()) -> None:
        """Apply one literal fixture statement."""
        self.connection.execute(sql, parameters)
        self.connection.commit()

    def inspect(self, catalog: InstallationCatalog | None = None) -> InspectionReport:
        """Inspect and prove the inspector itself changed no rows."""
        before = self.connection.total_changes
        report = InstallationInspection(catalog or self.catalog()).inspect(
            self.connection
        )
        assert self.connection.total_changes == before
        return report

    def close(self) -> None:
        """Release the memory database."""
        self.connection.close()


class FakeConnection:
    """Literal responses keyed by a fixed SQL marker; records statement order."""

    MARKERS = (
        "count(*)",
        "sqlite_schema",
        "pragma_foreign_key_list",
        "integrity_check",
        "foreign_key_check",
        "alembic_version",
    )

    def __init__(self, responses: dict) -> None:
        """Retain literal responses; markers without one return no rows."""
        self.responses = responses
        self.executed = []

    def execute(self, sql: str, parameters: tuple = ()):
        """Answer the first matching marker, or raise its literal exception."""
        marker = next(item for item in self.MARKERS if item in sql)
        self.executed.append(marker)
        response = self.responses.get(marker, [])
        if isinstance(response, Exception):
            raise response
        return FakeResult(response)


class FakeResult:
    """One literal fetched result."""

    def __init__(self, rows) -> None:
        """Retain the literal rows."""
        self.rows = rows

    def fetchall(self):
        """Return the literal rows unchanged."""
        return self.rows


class InspectionOrderTests(unittest.TestCase):
    """Fake connections pin order, stopping and safe failures, not SQL semantics."""

    def setUp(self) -> None:
        """Catalog without FKs so the fake inventory needs no FK rows."""
        self.catalog = MiniatureInstallation.catalog(foreign_keys=())
        self.schema = [
            (item.type.value, item.name, item.table_name, item.sql)
            for item in self.catalog.objects
        ]

    def test_unknown_object_stops_before_integrity(self):
        connection = FakeConnection(
            {
                "sqlite_schema": [
                    *self.schema,
                    ("view", "v", "v", "CREATE VIEW v AS SELECT 1"),
                ]
            }
        )
        report = InstallationInspection(self.catalog).inspect(connection)
        self.assertEqual(report.refusal, InspectionRefusal.EXTRA_OBJECTS)
        self.assertEqual(connection.executed, ["sqlite_schema"])

    def test_corruption_stops_before_version_read(self):
        connection = FakeConnection(
            {"sqlite_schema": self.schema, "integrity_check": [("page 2 bad",)]}
        )
        report = InstallationInspection(self.catalog).inspect(connection)
        self.assertEqual(report.refusal, InspectionRefusal.CORRUPT)
        self.assertNotIn("alembic_version", connection.executed)
        self.assertEqual(report.tables, ())

    def test_driver_failure_is_fixed_and_unchained(self):
        connection = FakeConnection(
            {
                "sqlite_schema": self.schema,
                "integrity_check": sqlite3.DatabaseError("private-sentinel"),
            }
        )
        with self.assertRaises(MaintenanceError) as caught:
            InstallationInspection(self.catalog).inspect(connection)
        error = caught.exception
        self.assertEqual(str(error), "operational_maintenance_refused")
        self.assertIsNone(error.__cause__)
        self.assertTrue(error.__suppress_context__)
        self.assertNotIn("private-sentinel", repr(error))

    def test_non_integer_count_is_refused_as_driver_shape(self):
        connection = FakeConnection(
            {
                "sqlite_schema": self.schema,
                "integrity_check": [("ok",)],
                "alembic_version": [(HEAD,)],
                "count(*)": [(True,)],
            }
        )
        with self.assertRaises(MaintenanceError):
            InstallationInspection(self.catalog).inspect(connection)


class CatalogAndReportModelTests(unittest.TestCase):
    """Strict catalog relationships and report shape, before any SQL."""

    def test_reserved_internal_objects_are_refused_even_if_listed(self):
        for name, table, sql in (
            ("sqlite_stat1", "sqlite_stat1", "CREATE TABLE sqlite_stat1(tbl,idx,stat)"),
            ("sqlite_autoindex_run_1", "flow", None),
            ("sqlite_autoindex_run_x", "run", None),
            ("sqlite_autoindex_run_1", "run", "CREATE INDEX x ON run (flow_id)"),
        ):
            kind = CatalogObjectType.TABLE if name == table else CatalogObjectType.INDEX
            with self.subTest(name=name), self.assertRaises(ValidationError):
                CatalogObject(type=kind, name=name, table_name=table, sql=sql)

    def test_inconsistent_catalogs_are_refused(self):
        for changes in (
            {"identity_tables": frozenset({"account", "bookmark", "flow"})},
            {"classified_tables": frozenset({"archive"})},
            {"operational_tables": frozenset({"flow", "run"})},
            {"autoincrement_tables": frozenset()},
            {"native_revision": "000000000000"},
            {"identity_tables": frozenset({"account", "sqlite_sequence"})},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                MiniatureInstallation.catalog(**changes)
        with self.assertRaises(ValidationError):
            CatalogObject(
                type=CatalogObjectType.TABLE,
                name="bad name",
                table_name="bad name",
                sql="CREATE TABLE x (id)",
            )

    def test_counts_and_outcomes_are_strict(self):
        for rows in (True, -1, 1 << 63):
            with self.subTest(rows=rows), self.assertRaises(ValidationError):
                TableCount(name="flow", rows=rows)
        with self.assertRaises(ValidationError):
            InspectionReport(
                status="admitted",
                refusal=InspectionRefusal.CORRUPT,
                native_revision=HEAD,
                tables=(),
            )
        with self.assertRaises(ValidationError):
            InspectionReport(
                status="refused",
                refusal=InspectionRefusal.CORRUPT,
                native_revision=None,
                tables=(TableCount(name="flow", rows=1),),
            )


class MemorySqliteInspectionTests(unittest.TestCase):
    """Actual SQLite predicates against literal miniature schemas."""

    def setUp(self) -> None:
        """Fresh memory-only installation per test."""
        self.installation = MiniatureInstallation()
        self.addCleanup(self.installation.close)

    def test_clean_installation_is_admitted_with_internal_counts(self):
        self.installation.execute("INSERT INTO account (label) VALUES ('a')")
        report = self.installation.inspect()
        self.assertEqual(report.status, "admitted", SQLITE)
        self.assertEqual(report.native_revision, HEAD)
        self.assertEqual(
            [(item.name, item.rows) for item in report.tables],
            [
                ("account", 1),
                ("alembic_version", 1),
                ("archive", 0),
                ("bookmark", 0),
                ("flow", 0),
                ("folder", 0),
                ("run", 0),
                ("sqlite_sequence", 1),
            ],
        )

    def test_native_constraint_order_admits_only_the_pinned_clauses(self):
        prefix = (
            "CREATE TABLE flow (\n\tid CHAR(32) NOT NULL, user_id INTEGER, "
            "name TEXT, endpoint_name TEXT, folder_id INTEGER"
        )
        clauses = (
            "CONSTRAINT unique_flow_endpoint_name UNIQUE (user_id, endpoint_name)",
            "CONSTRAINT unique_flow_name UNIQUE (user_id, name)",
            "CONSTRAINT fk_flow_user_id_user FOREIGN KEY(user_id) REFERENCES user (id)",
            "FOREIGN KEY(folder_id) REFERENCES folder (id)",
            "UNIQUE (id)",
        )
        separator = ", \n\t"
        baseline = separator.join((prefix, *clauses)) + "\n)"
        user_sql = "CREATE TABLE user (id INTEGER PRIMARY KEY)"
        original = self.installation.catalog()
        objects = tuple(
            item.model_copy(update={"sql": baseline}) if item.name == "flow" else item
            for item in original.objects
        ) + (
            CatalogObject(
                type=CatalogObjectType.TABLE,
                name="user",
                table_name="user",
                sql=user_sql,
            ),
            *(
                CatalogObject(
                    type=CatalogObjectType.INDEX,
                    name=f"sqlite_autoindex_flow_{number}",
                    table_name="flow",
                    sql=None,
                )
                for number in range(1, 4)
            ),
        )
        catalog = self.installation.catalog(
            objects=objects,
            foreign_keys=original.foreign_keys
            + (
                CatalogForeignKey(
                    child_table="flow",
                    child_columns=("user_id",),
                    parent_table="user",
                    parent_columns=("id",),
                ),
            ),
        )
        reordered = (clauses[2], clauses[0], clauses[3], clauses[4], clauses[1])
        self.installation.execute(user_sql)
        cases = (
            (prefix, reordered, None),
            (
                prefix,
                (reordered[0] + " ON DELETE CASCADE", *reordered[1:]),
                InspectionRefusal.UNRECOGNIZED_SCHEMA,
            ),
            (
                prefix,
                (*reordered, "CHECK (1)"),
                InspectionRefusal.UNRECOGNIZED_SCHEMA,
            ),
            (
                prefix.replace("name TEXT", "name BLOB"),
                reordered,
                InspectionRefusal.UNRECOGNIZED_SCHEMA,
            ),
        )
        for observed_prefix, observed_clauses, refusal in cases:
            with self.subTest(sql_prefix=observed_prefix, clauses=observed_clauses):
                self.installation.execute("DROP TABLE flow")
                self.installation.execute(
                    separator.join((observed_prefix, *observed_clauses)) + "\n)"
                )
                report = self.installation.inspect(catalog)
                self.assertEqual(report.refusal, refusal)
                if refusal is None:
                    self.assertEqual(report.status, "admitted")

    def test_project_authentication_emptiness(self):
        cases = (
            ("NULL", True),
            ("'null'", True),
            ("'{}'", True),
            ("' { } '", True),
            ("' null '", True),
            ("'{\"x\":1}'", False),
            ("'{'", False),
            ("'[]'", False),
            ("'1'", False),
            ("'\"text\"'", False),
            ("X'7B7D'", False),
            ("X'6E756C6C'", False),
        )
        for literal, empty in cases:
            installation = MiniatureInstallation()
            self.addCleanup(installation.close)
            installation.execute(f"INSERT INTO folder VALUES (1, {literal})")
            expected = (
                None if empty else InspectionRefusal.PROJECT_AUTHENTICATION_PRESENT
            )
            with self.subTest(value=literal):
                self.assertEqual(
                    installation.inspect().refusal, expected, f"{literal} on {SQLITE}"
                )

    def test_composite_references(self):
        self.installation.execute("INSERT INTO run VALUES (7, 8)")
        self.installation.execute("INSERT INTO bookmark VALUES (1, 7, NULL)")
        self.assertIsNone(self.installation.inspect().refusal)
        self.installation.execute("INSERT INTO bookmark VALUES (2, 7, 8)")
        self.assertEqual(
            self.installation.inspect().refusal,
            InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE,
        )
        self.installation.execute("INSERT INTO bookmark VALUES (3, 9, 9)")
        self.assertEqual(
            self.installation.inspect().refusal,
            InspectionRefusal.FOREIGN_KEY_VIOLATION,
        )

    def test_native_flow_and_project_shares_refuse_without_declared_foreign_keys(self):
        shares = (
            "CREATE TABLE authz_share (resource_type TEXT NOT NULL, "
            "resource_id TEXT NOT NULL)"
        )
        self.installation.execute(shares)
        original = self.installation.catalog()
        catalog = self.installation.catalog(
            objects=original.objects
            + (
                CatalogObject(
                    type=CatalogObjectType.TABLE,
                    name="authz_share",
                    table_name="authz_share",
                    sql=shares,
                ),
            ),
            identity_tables=original.identity_tables | {"authz_share"},
        )
        for resource_type, expected in (
            ("flow", InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE),
            ("project", InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE),
            ("deployment", InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED),
        ):
            with self.subTest(resource_type=resource_type):
                self.installation.execute(
                    "INSERT INTO authz_share VALUES (?, ?)", (resource_type, "dangling")
                )
                self.assertEqual(self.installation.inspect(catalog).refusal, expected)
                self.installation.execute("DELETE FROM authz_share")
        self.assertEqual(self.installation.inspect(catalog).status, "admitted")

    def test_unknown_internal_and_altered_objects(self):
        catalog = MiniatureInstallation.catalog()
        altered = tuple(
            (
                item.model_copy(update={"sql": item.sql.replace(", label", ",  label")})
                if item.name == "account"
                else item
            )
            for item in catalog.objects
        )
        self.assertEqual(
            self.installation.inspect(
                MiniatureInstallation.catalog(objects=altered)
            ).refusal,
            InspectionRefusal.UNRECOGNIZED_SCHEMA,
        )
        self.assertEqual(
            self.installation.inspect(
                MiniatureInstallation.catalog(foreign_keys=catalog.foreign_keys[:1])
            ).refusal,
            InspectionRefusal.UNRECOGNIZED_SCHEMA,
        )
        for statement in (
            "CREATE VIEW v AS SELECT 1",
            "CREATE INDEX folder_auth ON folder (auth_settings)",
            "ANALYZE",
        ):
            installation = MiniatureInstallation()
            self.addCleanup(installation.close)
            installation.execute(statement)
            with self.subTest(statement=statement):
                self.assertEqual(
                    installation.inspect().refusal, InspectionRefusal.EXTRA_OBJECTS
                )

    def test_native_version_must_be_exactly_the_head(self):
        for statement in (
            "UPDATE alembic_version SET version_num = 'aaaaaaaaaaaa'",
            "INSERT INTO alembic_version VALUES ('bbbbbbbbbbbb')",
            "DELETE FROM alembic_version",
        ):
            installation = MiniatureInstallation()
            self.addCleanup(installation.close)
            installation.execute(statement)
            with self.subTest(statement=statement):
                self.assertEqual(
                    installation.inspect().refusal,
                    InspectionRefusal.UNRECOGNIZED_VERSION,
                )

    def test_sql_literal_line_endings_are_significant(self):
        sql = "CREATE TABLE note (body TEXT DEFAULT 'first\r\nsecond')"
        self.installation.execute(sql)
        catalog = MiniatureInstallation.catalog()
        exact = CatalogObject(
            type=CatalogObjectType.TABLE,
            name="note",
            table_name="note",
            sql=sql,
        )
        self.assertIsNone(
            self.installation.inspect(
                MiniatureInstallation.catalog(objects=(*catalog.objects, exact))
            ).refusal
        )
        changed = CatalogObject(
            type=CatalogObjectType.TABLE,
            name="note",
            table_name="note",
            sql=sql.replace("\r\n", "\n"),
        )
        self.assertEqual(
            self.installation.inspect(
                MiniatureInstallation.catalog(objects=(*catalog.objects, changed))
            ).refusal,
            InspectionRefusal.UNRECOGNIZED_SCHEMA,
        )

    def test_catalog_views_and_their_triggers_have_recognized_parents(self):
        view = "CREATE VIEW project_ids AS SELECT id FROM folder"
        trigger = (
            "CREATE TRIGGER project_insert INSTEAD OF INSERT ON project_ids "
            "BEGIN SELECT 1; END"
        )
        self.installation.execute(view)
        self.installation.execute(trigger)
        catalog = MiniatureInstallation.catalog()
        report = self.installation.inspect(
            MiniatureInstallation.catalog(
                objects=(
                    *catalog.objects,
                    CatalogObject(
                        type=CatalogObjectType.VIEW,
                        name="project_ids",
                        table_name="project_ids",
                        sql=view,
                    ),
                    CatalogObject(
                        type=CatalogObjectType.TRIGGER,
                        name="project_insert",
                        table_name="project_ids",
                        sql=trigger,
                    ),
                )
            )
        )
        self.assertEqual(report.status, "admitted", SQLITE)
        self.assertNotIn("project_ids", {item.name for item in report.tables})

    def test_populated_data_needs_classification_or_membership(self):
        self.installation.execute("INSERT INTO flow VALUES (1, NULL)")
        unclassified = MiniatureInstallation.catalog(classified_tables=frozenset())
        self.assertEqual(
            self.installation.inspect(unclassified).refusal,
            InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
        )
        self.assertIsNone(self.installation.inspect().refusal)
        self.installation.execute("INSERT INTO archive VALUES (1)")
        self.assertEqual(
            self.installation.inspect().refusal,
            InspectionRefusal.UNSUPPORTED_POPULATED_TABLE,
        )


if __name__ == "__main__":
    unittest.main()
