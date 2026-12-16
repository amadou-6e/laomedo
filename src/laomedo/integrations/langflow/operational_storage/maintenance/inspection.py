"""Read-only admission of one SQLite installation against an injected catalog."""

import re
import sqlite3

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObjectType,
    InspectionRefusal,
    InspectionReport,
    InstallationCatalog,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    IDENTIFIER_PATTERN,
    MAX_ROW_COUNT,
    NATIVE_MIGRATION_HEAD,
    PROJECT_AUTH_COLUMN,
    PROJECT_TABLE,
    SEQUENCE_TABLE,
    VERSION_COLUMN,
    VERSION_TABLE,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    matches_native_constraint_order,
)


class InstallationInspection:
    """Inspect one caller-admitted read-only connection; first refusal wins.

    Opens no files or connections, changes no PRAGMA setting or mode and issues
    no DDL or DML. SQL is fixed text plus double-quoted, validated catalog
    identifiers; nothing from the candidate database is interpolated. A driver
    failure or unexpected result shape raises `MaintenanceError` without
    chaining or diagnostics. Read-only SQLite may still touch sidecars and take
    locks; this proves no exclusion, custody or native bootstrap fidelity.
    """

    def __init__(self, catalog: InstallationCatalog) -> None:
        """Retain the trusted, already validated catalog; no IO."""
        if not isinstance(catalog, InstallationCatalog):
            raise MaintenanceError()
        self.catalog = catalog

    def inspect(self, connection: sqlite3.Connection) -> InspectionReport:
        """Run the ordered checks and return a safe report.

        Parameters
        ----------
        connection : sqlite3.Connection
            Read-only standard-library connection opened and admitted by the
            caller, using the default tuple row factory. Other database drivers
            and connection adapters are not supported.

        Returns
        -------
        InspectionReport
            One fixed refusal code, or every catalog table's aggregate count.

        Raises
        ------
        MaintenanceError
            The driver failed or returned an unexpected shape.
        """
        for check in (
            self._inventory,
            self._integrity,
            self._native_version,
            self._foreign_key_violations,
            self._incoming_references,
            self._project_authentication,
        ):
            refusal = check(connection)
            if refusal is not None:
                return InspectionReport.refused(refusal)
        counts = {
            name: self._count(connection, f"SELECT count(*) FROM {self._quote(name)}")
            for name in sorted(self.catalog.tables)
        }
        populated = {name for name, rows in counts.items() if rows}
        stores = self.catalog.operational_tables | self.catalog.identity_tables
        if not self._configuration_classified(connection, populated & stores):
            return InspectionReport.refused(
                InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED
            )
        if populated - stores - {VERSION_TABLE, SEQUENCE_TABLE}:
            # Internal version/sequence state is preserved, never "unsupported".
            return InspectionReport.refused(
                InspectionRefusal.UNSUPPORTED_POPULATED_TABLE
            )
        return InspectionReport.admitted(counts)

    def _configuration_classified(self, connection, tables: set[str]) -> bool:
        """Check the populated store tables against the caller's classification."""
        return tables <= self.catalog.classified_tables

    def _inventory(self, connection) -> InspectionRefusal | None:
        """Check schema rows and grouped foreign keys against the pinned catalog."""
        rows = self._rows(
            connection, "SELECT type, name, tbl_name, sql FROM sqlite_schema"
        )
        actual = {}
        for row in rows:
            if (
                len(row) != 4
                or any(type(value) is not str for value in row[:3])
                or not (row[3] is None or type(row[3]) is str)
            ):
                return InspectionRefusal.UNRECOGNIZED_SCHEMA
            actual[row[1]] = (
                row[0],
                row[2],
                None if row[3] is None else row[3].strip(),
            )
        expected = {item.name: item for item in self.catalog.objects}
        if actual.keys() - expected.keys():
            return InspectionRefusal.EXTRA_OBJECTS
        if actual.keys() != expected.keys():
            return InspectionRefusal.UNRECOGNIZED_SCHEMA
        for name, (kind, table_name, sql) in actual.items():
            item = expected[name]
            if (kind, table_name) != (item.type.value, item.table_name):
                return InspectionRefusal.UNRECOGNIZED_SCHEMA
            if sql == item.sql:
                continue
            if (
                item.type is not CatalogObjectType.TABLE
                or sql is None
                or item.sql is None
                or not matches_native_constraint_order(name, item.sql, sql)
            ):
                return InspectionRefusal.UNRECOGNIZED_SCHEMA
        expected_keys = {
            (key.child_table, key.child_columns, key.parent_table, key.parent_columns)
            for key in self.catalog.foreign_keys
        }
        actual_keys = set()
        for table in sorted(self.catalog.tables):
            constraints = {}
            for row in self._rows(
                connection,
                'SELECT id, seq, "table", "from", "to" '
                "FROM pragma_foreign_key_list(?) ORDER BY id, seq",
                (table,),
            ):
                if (
                    len(row) != 5
                    or type(row[0]) is not int
                    or type(row[2]) is not str
                    or type(row[3]) is not str
                    or not (row[4] is None or type(row[4]) is str)
                ):
                    return InspectionRefusal.UNRECOGNIZED_SCHEMA
                constraints.setdefault(row[0], []).append(row[2:])
            for parts in constraints.values():
                parents = {part[0] for part in parts}
                if len(parents) != 1:
                    return InspectionRefusal.UNRECOGNIZED_SCHEMA
                actual_keys.add(
                    (
                        table,
                        tuple(part[1] for part in parts),
                        parents.pop(),
                        tuple(part[2] for part in parts),
                    )
                )
        if actual_keys != expected_keys:
            return InspectionRefusal.UNRECOGNIZED_SCHEMA
        return None

    def _integrity(self, connection) -> InspectionRefusal | None:
        """`PRAGMA integrity_check` must report exactly `ok`."""
        if self._rows(connection, "PRAGMA integrity_check") != [("ok",)]:
            return InspectionRefusal.CORRUPT
        return None

    def _native_version(self, connection) -> InspectionRefusal | None:
        """The version table holds exactly one row equal to the pinned head."""
        rows = self._rows(
            connection,
            f"SELECT {self._quote(VERSION_COLUMN)} FROM {self._quote(VERSION_TABLE)}",
        )
        if rows != [(NATIVE_MIGRATION_HEAD,)]:
            return InspectionRefusal.UNRECOGNIZED_VERSION
        return None

    def _foreign_key_violations(self, connection) -> InspectionRefusal | None:
        """Any dangling reference refuses before incoming rows are counted."""
        if self._rows(connection, "PRAGMA foreign_key_check"):
            return InspectionRefusal.FOREIGN_KEY_VIOLATION
        return None

    def _incoming_references(self, connection) -> InspectionRefusal | None:
        """Refuse declared keys and pinned native grants targeting operational data."""
        operational = self.catalog.operational_tables
        for key in self.catalog.foreign_keys:
            if key.parent_table not in operational or key.child_table in operational:
                continue
            complete = " AND ".join(
                f"{self._quote(column)} IS NOT NULL" for column in key.child_columns
            )
            sql = (
                f"SELECT count(*) FROM {self._quote(key.child_table)} WHERE {complete}"
            )
            if self._count(connection, sql):
                return InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE
        if "authz_share" in self.catalog.tables - operational:
            # Native authz_shares resolves these resource types to Flow and Folder.
            # Do not require a live parent row for a grant to block preservation.
            for resource_type, parent in (("flow", "flow"), ("project", "folder")):
                if parent in operational and self._count(
                    connection,
                    "SELECT count(*) FROM authz_share WHERE resource_type = ?",
                    (resource_type,),
                ):
                    return InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE
        return None

    def _project_authentication(self, connection) -> InspectionRefusal | None:
        """Only SQL NULL or TEXT JSON minifying to `null`/`{}` is empty."""
        column = self._quote(PROJECT_AUTH_COLUMN)
        sql = (
            f"SELECT count(*) FROM {self._quote(PROJECT_TABLE)} WHERE CASE "
            f"WHEN {column} IS NULL THEN 1 "
            f"WHEN typeof({column}) <> 'text' THEN 0 "
            f"WHEN json_valid({column}) THEN "
            f"CASE WHEN json({column}) IN ('null', '{{}}') THEN 1 ELSE 0 END "
            "ELSE 0 END = 0"
        )
        if self._count(connection, sql):
            return InspectionRefusal.PROJECT_AUTHENTICATION_PRESENT
        return None

    @staticmethod
    def _quote(identifier: str) -> str:
        """Double-quote one validated identifier; anything else is refused."""
        if type(identifier) is not str or not re.fullmatch(
            IDENTIFIER_PATTERN, identifier
        ):
            raise MaintenanceError()
        return f'"{identifier}"'

    @staticmethod
    def _rows(connection, sql: str, parameters: tuple = ()) -> list:
        """Fetch all rows; a driver failure becomes a safe unchained refusal."""
        try:
            rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error:
            raise MaintenanceError() from None
        if not isinstance(rows, list) or any(type(row) is not tuple for row in rows):
            raise MaintenanceError()
        return rows

    @classmethod
    def _count(cls, connection, sql: str, parameters: tuple = ()) -> int:
        """One strict non-bool count in `0..2^63-1`."""
        rows = cls._rows(connection, sql, parameters)
        if (
            len(rows) != 1
            or len(rows[0]) != 1
            or type(rows[0][0]) is not int
            or not 0 <= rows[0][0] <= MAX_ROW_COUNT
        ):
            raise MaintenanceError()
        return rows[0][0]
