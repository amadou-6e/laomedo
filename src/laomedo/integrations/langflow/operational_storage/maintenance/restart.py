"""Verify the preserved profile and both stores before broker startup."""

from contextlib import closing
from pathlib import Path
import sqlite3

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.utils import validate_private_path
from laomedo.integrations.langflow.local_profiles.models import (
    CatalogProfileMarker,
    ProfileRuntimeMarker,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    ArtifactMeasurement,
    MaintenanceIntent,
    MaintenancePhase,
    MaintenanceRecord,
    PreparationOrigin,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    DIRECTORY_NAME,
    JOURNAL_NAME,
    ORIGINAL_PROFILE_MARKER_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    RELEASED_INTENT_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    checked_metadata,
    read_record,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)


class CatalogRestartAdmission:
    """Admit only the completed, distinct stores and their preserved signing key."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def verify(self, marker: CatalogProfileMarker) -> None:
        """Check recognized restart state without repairing or creating stores."""
        try:
            self._verify(marker)
        except (
            OSError,
            PrivateStateError,
            sqlite3.Error,
            ValidationError,
            UnicodeError,
        ):
            raise MaintenanceError() from None

    def _verify(self, marker: CatalogProfileMarker) -> None:
        assert_startable(self.root)
        operation = self.root / DIRECTORY_NAME / str(marker.operation_id)
        validate_private_path(operation)
        record = MaintenanceRecord.model_validate_json(
            read_record(operation / JOURNAL_NAME)
        )
        released = MaintenanceIntent.model_validate_json(
            read_record(operation / RELEASED_INTENT_NAME)
        )
        prepared = PreparedDatabases.model_validate_json(
            read_record(operation / PREPARATION_MANIFEST_NAME)
        )
        origin = PreparationOrigin.model_validate_json(
            read_record(operation / PREPARATION_ORIGIN_NAME)
        )
        archived = read_record(operation / ORIGINAL_PROFILE_MARKER_NAME)
        original = ProfileRuntimeMarker.model_validate_json(
            archived.decode("utf-8-sig"), strict=True
        )
        if (
            record.operation_id != marker.operation_id
            or released.operation_id != record.operation_id
            or released.version != record.version
            or prepared.operation_id != record.operation_id
            or record.version != prepared.version
            or record.phase is not MaintenancePhase.COMPLETED
            or not origin.matches_preparation(prepared)
            or not origin.matches_marker_bytes(archived)
            or CatalogProfileMarker.from_previous(original, record.operation_id)
            != marker
        ):
            raise MaintenanceError()

        identity = self.root / "langflow" / "flow.db"
        validate_private_path(identity.parent)
        expected_key = origin.signing_key
        signing_key = identity.with_name("secret_key")
        if ColdDatabaseBackup.measure_named(signing_key) != expected_key:
            raise MaintenanceError()
        self.verify_pair(prepared)
        if ColdDatabaseBackup.measure_named(signing_key) != expected_key:
            raise MaintenanceError()
        assert_startable(self.root)

    def verify_pair(self, prepared: PreparedDatabases) -> None:
        """Verify installed stores at restart, including SQLite recovery state."""
        identity = self.root / "langflow" / "flow.db"
        operations = self.root / "operations" / "flow.db"
        validate_private_path(identity.parent)
        validate_private_path(operations.parent)
        self._verify_store(identity, prepared.source, operational=False, cold=False)
        self._verify_store(
            operations, prepared.operations, operational=True, cold=False
        )

    def verify_cold_pair(
        self,
        identity: Path,
        identity_measurement: ArtifactMeasurement,
        operations: Path,
        operations_measurement: ArtifactMeasurement,
    ) -> None:
        """Verify proven copies while the caller retains both installed handles."""
        self._verify_store(identity, identity_measurement, operational=False, cold=True)
        self._verify_store(
            operations, operations_measurement, operational=True, cold=True
        )

    @staticmethod
    def _verify_store(
        path: Path, expected: ArtifactMeasurement, *, operational: bool, cold: bool
    ) -> None:
        original = checked_metadata(path)
        if (original.st_dev, original.st_ino) != (expected.device, expected.inode):
            raise MaintenanceError()
        suffix = "?mode=ro&immutable=1" if cold else "?mode=ro"
        with closing(sqlite3.connect(path.as_uri() + suffix, uri=True)) as database:
            check = "PRAGMA integrity_check" if cold else "PRAGMA quick_check"
            if database.execute(check).fetchall() != [("ok",)]:
                raise MaintenanceError()
            if cold and database.execute("PRAGMA foreign_key_check").fetchone():
                raise MaintenanceError()
            tables = {
                row[0]
                for row in database.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if operational:
                if tables != OPERATIONAL_TABLES:
                    raise MaintenanceError()
            elif not {"user", "alembic_version"} <= tables or any(
                database.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone()
                for name in sorted(tables & OPERATIONAL_TABLES)
            ):
                raise MaintenanceError()
        observed = checked_metadata(path)
        if (observed.st_dev, observed.st_ino) != (original.st_dev, original.st_ino):
            raise MaintenanceError()
