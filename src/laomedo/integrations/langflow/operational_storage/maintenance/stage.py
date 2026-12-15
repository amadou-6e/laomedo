"""Transfer admitted operational rows between caller-owned SQLite files."""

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


class OperationalStage:
    """Populate only the private canonical operations stage in one transaction."""

    @classmethod
    def populate(
        cls, connection: sqlite3.Connection, admission: InspectionReport
    ) -> None:
        """Copy the admitted snapshot; commit only after paired row verification."""
        try:
            if (
                admission.status != "admitted"
                or connection.in_transaction
                or connection.execute("PRAGMA foreign_keys").fetchone() != (1,)
                or {row[1] for row in connection.execute("PRAGMA database_list")}
                - {"temp"}
                != {"main", SNAPSHOT_SCHEMA}
            ):
                raise MaintenanceError()
            counts = {table.name: table.rows for table in admission.tables}
            if not OPERATIONAL_TABLES <= counts.keys():
                raise MaintenanceError()
            connection.execute("BEGIN")
        except sqlite3.Error:
            raise MaintenanceError() from None
        try:
            if {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM main.sqlite_schema WHERE type = 'table'"
                )
            } != OPERATIONAL_TABLES:
                raise MaintenanceError()
            if (
                connection.execute(
                    "SELECT 1 FROM main.sqlite_schema WHERE type IN ('trigger', 'view') LIMIT 1"
                ).fetchone()
                is not None
            ):
                raise MaintenanceError()
            connection.execute("PRAGMA defer_foreign_keys = ON")
            for name in sorted(OPERATIONAL_TABLES):
                cls._transfer(connection, name, counts[name])
            if (
                connection.execute("PRAGMA main.integrity_check").fetchall()
                != [("ok",)]
                or connection.execute("PRAGMA main.foreign_key_check").fetchone()
                is not None
            ):
                raise MaintenanceError()
            connection.execute("COMMIT")
        except (sqlite3.Error, MaintenanceError):
            try:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise MaintenanceError() from None

    @classmethod
    def _transfer(
        cls, connection: sqlite3.Connection, name: str, expected: int
    ) -> None:
        table = cls._quote(name)
        source = f"{SNAPSHOT_SCHEMA}.{table}"
        destination = f"main.{table}"
        columns = cls._columns(connection, SNAPSHOT_SCHEMA, name)
        if (
            set(columns) != set(cls._columns(connection, "main", name))
            or cls._count(connection, source) != expected
            or cls._count(connection, destination)
        ):
            raise MaintenanceError()
        identifiers = ", ".join(
            ("_rowid_", *(cls._quote(column) for column in columns))
        )
        connection.execute(
            f"INSERT INTO {destination} ({identifiers}) "
            f"SELECT {identifiers} FROM {source}"
        )
        differences = " OR ".join(
            cls._difference(cls._quote(column)) for column in columns
        )
        if (
            cls._count(connection, destination) != expected
            or connection.execute(
                f"SELECT 1 FROM {source} AS before "
                f"LEFT JOIN {destination} AS after ON before._rowid_ = after._rowid_ "
                f"WHERE after._rowid_ IS NULL OR {differences} LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise MaintenanceError()

    @staticmethod
    def _count(connection: sqlite3.Connection, table: str) -> int:
        return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    @staticmethod
    def _columns(
        connection: sqlite3.Connection, schema: str, table: str
    ) -> tuple[str, ...]:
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
    def _quote(identifier: str) -> str:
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
