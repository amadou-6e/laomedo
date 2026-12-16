"""Prepare private recovery artifacts from a caller-held cold SQLite source."""

from contextlib import closing
import os
from pathlib import Path
from shutil import disk_usage
import sqlite3
from typing import BinaryIO
from uuid import UUID

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.utils import validate_private_path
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
    IdentityRewriteMethod,
    InspectionReport,
    MaintenancePhase,
    PreparationOrigin,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    SNAPSHOT_SCHEMA,
)
from laomedo.integrations.langflow.operational_storage.maintenance.stage import (
    IdentityStage,
    OperationalStage,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    flush_directory,
    publish_record,
)


class DatabasePreparation:
    """Verify a backup and paired stages while the caller owns cold exclusion."""

    def __init__(self, journal: MaintenanceJournal) -> None:
        """Use the journal's admitted installation root and permission policy."""
        self.journal = journal

    def prepare(
        self,
        operation_id: UUID,
        source: BinaryIO,
        *,
        identity_rewrite_method: IdentityRewriteMethod = IdentityRewriteMethod.OVERWRITE,
        profile_files: tuple[BinaryIO, BinaryIO] | None = None,
    ) -> InspectionReport:
        """Prepare or refuse, retaining the pending marker and all artifacts.

        The caller holds a read-only handle to the cold, non-WAL main file,
        excludes writers and mappings, and has verified absence of recovery
        sidecars. Keep the custody and exclusive control of the private
        directory for the whole call. A good report alone confers no authority
        to publish. For an installed profile pass the held marker and signing
        key, in that order. The handles remain owned by the caller.
        """
        try:
            if not isinstance(identity_rewrite_method, IdentityRewriteMethod):
                raise MaintenanceError()
            return self._prepare(
                operation_id, source, identity_rewrite_method, profile_files
            )
        except MaintenanceError:
            raise
        except (ImportError, OSError, sqlite3.Error, PrivateStateError, ValueError):
            raise MaintenanceError() from None

    def _prepare(
        self,
        operation_id: UUID,
        source: BinaryIO,
        identity_rewrite_method: IdentityRewriteMethod,
        profile_files: tuple[BinaryIO, BinaryIO] | None,
    ) -> InspectionReport:
        validate_private_path(self.journal.root)
        source.seek(0)
        header = source.read(100)
        if (
            source.writable()
            or len(header) != 100
            or not header.startswith(b"SQLite format 3\x00")
            or header[18:20] != b"\x01\x01"
        ):
            raise MaintenanceError()
        initial_source = ColdDatabaseBackup.measure(source)
        origin = None
        if profile_files is not None:
            marker, key = profile_files
            if marker.writable() or key.writable():
                raise MaintenanceError()
            origin = PreparationOrigin(
                version=2,
                operation_id=operation_id,
                source=initial_source,
                profile_marker=ColdDatabaseBackup.measure(marker),
                signing_key=ColdDatabaseBackup.measure(key),
            )
        if disk_usage(self.journal.root).free < initial_source.size * 3:
            raise MaintenanceError()
        inspector = NativeInstallationInspection()
        record = self.journal.begin(operation_id)
        directory = self.journal.root / DIRECTORY_NAME / str(operation_id)
        if origin is not None:
            publish_record(
                directory / PREPARATION_ORIGIN_NAME,
                origin.model_dump_json(),
                replace=False,
            )
        backup_path = directory / BACKUP_NAME
        with self._create(backup_path) as backup:
            ColdDatabaseBackup.copy(source, backup)
            backup_before = ColdDatabaseBackup.measure(backup)
            checked_file(backup_path, backup)
            flush_directory(directory)
            record = self.journal.advance(record, MaintenancePhase.BACKED_UP)
            backup_uri = backup_path.as_uri() + "?mode=ro&immutable=1"
            self._verify_closed_artifact(backup_path, backup)
            with closing(sqlite3.connect(backup_uri, uri=True)) as snapshot:
                report = inspector.inspect(snapshot)
            if report.status == "refused":
                self._verify_closed_artifact(backup_path, backup)
                if (
                    ColdDatabaseBackup.measure(backup) != backup_before
                    or ColdDatabaseBackup.measure(source) != initial_source
                ):
                    raise MaintenanceError()
                return report
            identity_path = directory / IDENTITY_STAGE_NAME
            operations_path = directory / OPERATIONS_STAGE_NAME
            with (
                self._create(identity_path) as identity,
                self._create(operations_path) as operations,
            ):
                with backup_path.open("rb") as copy_source:
                    checked_file(backup_path, copy_source)
                    ColdDatabaseBackup.copy(copy_source, identity)
                self._create_operations(operations_path)
                checked_file(operations_path, operations)
                self._populate(operations_path, backup_uri, report, identity=False)
                self._populate(identity_path, backup_uri, report, identity=True)
                for path, handle in (
                    (backup_path, backup),
                    (identity_path, identity),
                    (operations_path, operations),
                ):
                    self._verify_closed_artifact(path, handle)
                    os.fsync(handle.fileno())
                current_backup = ColdDatabaseBackup.measure(backup)
                if (
                    current_backup != backup_before
                    or ColdDatabaseBackup.measure(source) != initial_source
                ):
                    raise MaintenanceError()
                manifest = PreparedDatabases(
                    version=record.version,
                    operation_id=operation_id,
                    source=initial_source,
                    backup=current_backup,
                    identity=ColdDatabaseBackup.measure(identity),
                    operations=ColdDatabaseBackup.measure(operations),
                    identity_rewrite_method=identity_rewrite_method,
                )
                flush_directory(directory)
                destination = directory / PREPARATION_MANIFEST_NAME
                if os.path.lexists(destination):
                    raise MaintenanceError()
                publish_record(destination, manifest.model_dump_json())
                self.journal.advance(record, MaintenancePhase.STAGED)
        return report

    @staticmethod
    def _create(path: Path) -> BinaryIO:
        """Hold a new private file without caching bytes across SQLite writes."""
        descriptor = os.open(
            path, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600
        )
        try:
            return os.fdopen(descriptor, "w+b", buffering=0)
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _verify_closed_artifact(path: Path, handle: BinaryIO) -> None:
        """Require the held file at the known name with no pending SQLite state."""
        checked_file(path, handle)
        if any(
            os.path.lexists(f"{path}{suffix}")
            for suffix in ("-wal", "-shm", "-journal")
        ):
            raise MaintenanceError()

    @staticmethod
    def _create_operations(path: Path) -> None:
        """Create the canonical native operations schema in the fresh stage."""
        from sqlalchemy import URL, create_engine
        from sqlalchemy.exc import SQLAlchemyError

        from laomedo.integrations.langflow.operational_storage.errors import (
            OperationalStorageError,
        )
        from laomedo.integrations.langflow.operational_storage.schema import (
            OperationalSchema,
        )

        engine = create_engine(URL.create("sqlite", database=os.fspath(path)))
        try:
            with engine.begin() as connection:
                OperationalSchema.prepare(connection)
        except (OperationalStorageError, SQLAlchemyError):
            raise MaintenanceError() from None
        finally:
            engine.dispose()

    @staticmethod
    def _populate(
        path: Path, backup_uri: str, report: InspectionReport, *, identity: bool
    ) -> None:
        """Use the existing verifiers with an immutable attached backup."""
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
        ) as stage:
            if stage.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise MaintenanceError()
            stage.execute("PRAGMA synchronous=FULL")
            stage.execute(
                "PRAGMA foreign_keys=OFF" if identity else "PRAGMA foreign_keys=ON"
            )
            stage.execute(f"ATTACH DATABASE ? AS {SNAPSHOT_SCHEMA}", (backup_uri,))
            if identity:
                IdentityStage.clear_operations(stage, report)
            else:
                OperationalStage.populate(stage, report)
