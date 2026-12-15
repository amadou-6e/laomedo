"""Prepare two private staging databases from an admitted SQLite snapshot."""

from collections.abc import Iterator
from contextlib import contextmanager
import re
import sqlite3

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    InspectionReport,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    IDENTIFIER_PATTERN,
    SNAPSHOT_SCHEMA,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)


class StageDatabase:
    """Shared transaction and row checks for the two private staging files."""

    @staticmethod
    @contextmanager
    def transaction(
        connection: sqlite3.Connection, admission: InspectionReport, foreign_keys: int
    ) -> Iterator[dict[str, int]]:
        """Commit a verified stage or roll back changes made by this operation."""
        try:
            if (
                admission.status != "admitted"
                or connection.in_transaction
                or connection.execute("PRAGMA foreign_keys").fetchone()
                != (foreign_keys,)
                or {row[1] for row in connection.execute("PRAGMA database_list")}
                - {"temp"}
                != {"main", SNAPSHOT_SCHEMA}
                or connection.execute(
                    "SELECT 1 FROM temp.sqlite_schema LIMIT 1"
                ).fetchone()
                is not None
            ):
                raise MaintenanceError()
            counts = {table.name: table.rows for table in admission.tables}
            if not OPERATIONAL_TABLES <= counts.keys():
                raise MaintenanceError()
            connection.execute("BEGIN")
        except sqlite3.Error:
            raise MaintenanceError() from None
        try:
            yield counts
            if (
                connection.execute("PRAGMA main.integrity_check").fetchall()
                != [("ok",)]
                or connection.execute("PRAGMA main.foreign_key_check").fetchone()
                is not None
            ):
                raise MaintenanceError()
            connection.execute("COMMIT")
        except BaseException as error:
            try:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            except sqlite3.Error:
                raise MaintenanceError() from None
            if isinstance(error, sqlite3.Error):
                raise MaintenanceError() from None
            raise

    @classmethod
    def verify_rows(
        cls, connection: sqlite3.Connection, name: str, expected: int
    ) -> None:
        """Check storage types and exact values without projecting values to Python."""
        table = cls.quote(name)
        source = f"{SNAPSHOT_SCHEMA}.{table}"
        destination = f"main.{table}"
        columns = cls.columns(connection, SNAPSHOT_SCHEMA, name)
        if (
            set(columns) != set(cls.columns(connection, "main", name))
            or cls.count(connection, source) != expected
            or cls.count(connection, destination) != expected
        ):
            raise MaintenanceError()
        differences = " OR ".join(
            cls._difference(cls.quote(column)) for column in columns
        )
        if (
            connection.execute(
                f"SELECT 1 FROM {source} AS before "
                f"LEFT JOIN {destination} AS after ON before._rowid_ = after._rowid_ "
                f"WHERE after._rowid_ IS NULL OR {differences} LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise MaintenanceError()

    @staticmethod
    def count(connection: sqlite3.Connection, table: str) -> int:
        """Count a reference built from a fixed schema and validated table name."""
        return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    @staticmethod
    def columns(
        connection: sqlite3.Connection, schema: str, table: str
    ) -> tuple[str, ...]:
        """Get ordinary rowid-table columns without reading values."""
        if connection.execute(
            "SELECT type, wr FROM pragma_table_list(?) WHERE schema = ?",
            (table, schema),
        ).fetchall() != [("table", 0)]:
            raise MaintenanceError()
        rows = connection.execute(
            "SELECT name, hidden FROM pragma_table_xinfo(?, ?) ORDER BY cid",
            (table, schema),
        ).fetchall()
        if not rows or any(
            hidden or name.lower() in {"rowid", "_rowid_", "oid"}
            for name, hidden in rows
        ):
            raise MaintenanceError()
        return tuple(name for name, _ in rows)

    @staticmethod
    def quote(identifier: str) -> str:
        """Quote only identifiers in the admitted SQLite naming contract."""
        if re.fullmatch(IDENTIFIER_PATTERN, identifier) is None:
            raise MaintenanceError()
        return f'"{identifier}"'

    @staticmethod
    def _difference(column: str) -> str:
        source, destination = f"before.{column}", f"after.{column}"
        return (
            f"(typeof({source}) <> typeof({destination}) OR CASE typeof({source}) "
            f"WHEN 'text' THEN CAST({source} AS BLOB) IS NOT CAST({destination} AS BLOB) "
            f"ELSE {source} IS NOT {destination} END)"
        )


class OperationalStage:
    """Populate only the private canonical operations stage in one transaction."""

    @classmethod
    def populate(
        cls, connection: sqlite3.Connection, admission: InspectionReport
    ) -> None:
        """Copy the admitted snapshot; commit only after paired row verification."""
        with StageDatabase.transaction(connection, admission, foreign_keys=1) as counts:
            objects = connection.execute(
                "SELECT type, name FROM main.sqlite_schema WHERE type != 'index'"
            ).fetchall()
            if set(objects) != {("table", name) for name in OPERATIONAL_TABLES}:
                raise MaintenanceError()
            connection.execute("PRAGMA defer_foreign_keys = ON")
            for name in sorted(OPERATIONAL_TABLES):
                cls._transfer(connection, name, counts[name])

    @staticmethod
    def _transfer(connection: sqlite3.Connection, name: str, expected: int) -> None:
        table = StageDatabase.quote(name)
        source = f"{SNAPSHOT_SCHEMA}.{table}"
        destination = f"main.{table}"
        columns = StageDatabase.columns(connection, SNAPSHOT_SCHEMA, name)
        if (
            set(columns) != set(StageDatabase.columns(connection, "main", name))
            or StageDatabase.count(connection, source) != expected
            or StageDatabase.count(connection, destination)
        ):
            raise MaintenanceError()
        identifiers = ", ".join(
            ("_rowid_", *(StageDatabase.quote(column) for column in columns))
        )
        connection.execute(
            f"INSERT INTO {destination} ({identifiers}) "
            f"SELECT {identifiers} FROM {source}"
        )
        StageDatabase.verify_rows(connection, name, expected)


class IdentityStage:
    """Remove operational rows from an opaque private copy of the snapshot."""

    @classmethod
    def clear_operations(
        cls, connection: sqlite3.Connection, admission: InspectionReport
    ) -> None:
        """Verify original rows, clear operations without cascades, then verify the result."""
        with StageDatabase.transaction(connection, admission, foreign_keys=0) as counts:
            cls._verify_schema(connection, set(counts))
            for name in sorted(OPERATIONAL_TABLES):
                StageDatabase.verify_rows(connection, name, counts[name])
            if connection.execute("PRAGMA main.secure_delete = ON").fetchone() != (1,):
                raise MaintenanceError()
            for name in sorted(OPERATIONAL_TABLES):
                table = f"main.{StageDatabase.quote(name)}"
                if connection.execute(f"DELETE FROM {table}").rowcount != counts[name]:
                    raise MaintenanceError()
                if StageDatabase.count(connection, table):
                    raise MaintenanceError()
            for name in sorted(counts.keys() - OPERATIONAL_TABLES):
                StageDatabase.verify_rows(connection, name, counts[name])

    @staticmethod
    def _verify_schema(connection: sqlite3.Connection, tables: set[str]) -> None:
        query = (
            "SELECT type, name, tbl_name, sql FROM {}.sqlite_schema ORDER BY type, name"
        )
        rows = connection.execute(query.format("main")).fetchall()
        if (
            rows != connection.execute(query.format(SNAPSHOT_SCHEMA)).fetchall()
            or {name for kind, name, _, _ in rows if kind == "table"} != tables
            or any(
                kind == "trigger" and table in OPERATIONAL_TABLES
                for kind, _, table, _ in rows
            )
        ):
            raise MaintenanceError()
