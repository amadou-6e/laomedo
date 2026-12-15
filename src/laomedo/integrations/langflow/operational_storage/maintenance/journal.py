"""Record offline progress and preserve explicitly abandoned preparation markers."""

import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from typing import BinaryIO
from uuid import UUID

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import (
    prepare_private_directory,
    validate_private_path,
    verify_private_directory,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenanceIntent,
    MaintenancePhase,
    MaintenanceRecord,
    PreparationOrigin,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.restart import (
    CatalogRestartAdmission,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    ABANDONED_INTENT_NAME,
    DIRECTORY_NAME,
    GUARD_RELEASE_INTENT_NAME,
    IDENTITY_STAGE_NAME,
    JOURNAL_NAME,
    MAX_RECORD_BYTES,
    ORIGINAL_PROFILE_MARKER_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarPlacement,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    checked_file,
    flush_directory,
    intent_lock,
    publish_record,
    read_record,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileRename,
)


class MaintenanceJournal:
    """Own one admitted root's intent and compare-and-transition progress records."""

    def __init__(
        self, root: Path, permission_policy: DirectoryPermissionPolicy | None = None
    ) -> None:
        """Retain explicit paths/policy; construction performs no filesystem IO."""
        self.root = root
        self.permission_policy = permission_policy

    def begin(self, operation_id: UUID) -> MaintenanceRecord:
        """Flush exclusive intent first; never clear it after partial preparation."""
        try:
            intent = MaintenanceIntent(version=2, operation_id=operation_id)
            self._admit_root()
            directory = self.root / DIRECTORY_NAME
            validate_private_path(directory)
            operation = directory / str(operation_id)
            if os.path.lexists(operation):
                raise MaintenanceError()
            with (self.root / PENDING_NAME).open("xb") as handle:
                handle.write(intent.model_dump_json().encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            flush_directory(self.root)
            with intent_lock(self.root / PENDING_NAME):
                prepare_private_directory(directory, policy=self.permission_policy)
                # Never adopt even an empty directory from an earlier attempt.
                if os.path.lexists(operation):
                    raise MaintenanceError()
                prepare_private_directory(operation, policy=self.permission_policy)
                record = MaintenanceRecord(
                    version=intent.version,
                    operation_id=operation_id,
                    phase=MaintenancePhase.INTENT,
                )
                publish_record(operation / JOURNAL_NAME, record.model_dump_json())
                return record
        except (OSError, ValidationError, PrivateStateError):
            raise MaintenanceError() from None

    def read(self, operation_id: UUID) -> MaintenanceRecord:
        """Read exactly the bound operation under the same cooperative intent lock."""
        try:
            self._admit_root()
            with intent_lock(self.root / PENDING_NAME) as handle:
                return self._read(operation_id, handle)
        except (OSError, ValidationError, PrivateStateError):
            raise MaintenanceError() from None

    def advance(
        self, expected: MaintenanceRecord, phase: MaintenancePhase
    ) -> MaintenanceRecord:
        """Publish one immediate successor only if the exact prior record remains."""
        if phase is MaintenancePhase.VERIFIED:
            raise MaintenanceError()
        phases = tuple(MaintenancePhase)
        if phase in phases[phases.index(MaintenancePhase.OPERATIONS_WAL_ARCHIVED) :]:
            from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
                ProfileMarkerTransition,
            )

            ProfileMarkerTransition(self).require_published(expected.operation_id)
        return self._advance(expected, phase)

    def abandon_preparation(
        self,
        operation_id: UUID,
        pending: BinaryIO,
        identity: BinaryIO,
        marker: BinaryIO,
        key: BinaryIO,
    ) -> MaintenancePhase:
        """Archive an exclusive pending marker after confirming the pre-cutover origin.

        The operator holds all original files and has checked the legacy layout
        and absence of SQLite sidecars. Keep the pending handle exclusive until
        the move and archive identity confirmation have returned.
        """
        try:
            self._admit_root()
            record = self._read(operation_id, pending)
            if record.phase not in (
                MaintenancePhase.INTENT,
                MaintenancePhase.BACKED_UP,
                MaintenancePhase.STAGED,
            ):
                raise MaintenanceError()
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            origin = PreparationOrigin.model_validate_json(
                read_record(directory / PREPARATION_ORIGIN_NAME)
            )
            if (
                origin.operation_id != record.operation_id
                or origin.version != record.version
                or ColdDatabaseBackup.measure(identity) != origin.source
                or ColdDatabaseBackup.measure(marker) != origin.profile_marker
                or ColdDatabaseBackup.measure(key) != origin.signing_key
            ):
                raise MaintenanceError()
            for name in (
                ORIGINAL_PROFILE_MARKER_NAME,
                SIDECAR_MANIFEST_NAME,
                GUARD_RELEASE_INTENT_NAME,
                ABANDONED_INTENT_NAME,
            ):
                try:
                    (directory / name).lstat()
                except FileNotFoundError:
                    continue
                raise MaintenanceError()
            if self._read(operation_id, pending) != record:
                raise MaintenanceError()
            archive = directory / ABANDONED_INTENT_NAME
            WindowsFileRename.move_without_replacement(pending, archive)
            checked_file(archive, pending)
            assert_startable(self.root)
            return record.phase
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def verify_released(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Publish VERIFIED after fresh paired checks under uninterrupted custody.

        The caller retains both installed handles read-only and excludes writes
        and replacement. SQLite opens private proven copies, so neither installed
        file needs to be reopened. The pending marker remains in place.
        """
        from laomedo.integrations.langflow.operational_storage.maintenance.guard_release import (
            GuardRelease,
        )

        try:
            operation = expected.operation_id
            manifest = (
                self.root / DIRECTORY_NAME / str(operation) / PREPARATION_MANIFEST_NAME
            )
            release = GuardRelease(self)
            first = release.observe(operation, identity, operations)
            if set(first.placements.values()) != {SidecarPlacement.GUARD_RELEASED}:
                raise MaintenanceError()
            payload = read_record(manifest)
            prepared = PreparedDatabases.model_validate_json(payload)
            self._verify_released_stores(manifest.parent, prepared, operations)
            if (
                release.observe(operation, identity, operations) != first
                or read_record(manifest) != payload
            ):
                raise MaintenanceError()
            return self._advance(expected, MaintenancePhase.VERIFIED)
        except (OSError, PrivateStateError, sqlite3.Error, ValidationError):
            raise MaintenanceError() from None

    def _verify_released_stores(
        self, directory: Path, prepared: PreparedDatabases, operations: BinaryIO
    ) -> None:
        """Use the retained identity stage and a streamed copy of the held operations file."""
        identity_stage = directory / IDENTITY_STAGE_NAME
        with TemporaryDirectory(prefix="verification-", dir=directory) as scratch:
            snapshot = Path(scratch) / "flow.db"
            with snapshot.open("x+b", buffering=0) as copied:
                ColdDatabaseBackup.copy(operations, copied)
                checked_file(snapshot, copied)
                measured = ColdDatabaseBackup.measure(copied)
                if (measured.size, measured.sha256) != (
                    prepared.operations.size,
                    prepared.operations.sha256,
                ):
                    raise MaintenanceError()
                CatalogRestartAdmission(self.root).verify_cold_pair(
                    identity_stage, prepared.identity, snapshot, measured
                )
                checked_file(snapshot, copied)
                if ColdDatabaseBackup.measure(copied) != measured:
                    raise MaintenanceError()

    def _advance(
        self, expected: MaintenanceRecord, phase: MaintenancePhase
    ) -> MaintenanceRecord:
        try:
            successor = expected.advance(phase)
            self._admit_root()
            with intent_lock(self.root / PENDING_NAME) as handle:
                if self._read(expected.operation_id, handle) != expected:
                    raise MaintenanceError()
                publish_record(
                    self.root
                    / DIRECTORY_NAME
                    / str(expected.operation_id)
                    / JOURNAL_NAME,
                    successor.model_dump_json(),
                )
                return successor
        except (OSError, ValidationError, PrivateStateError):
            raise MaintenanceError() from None

    def _admit_root(self) -> None:
        """Verify an existing private root without creating it or repairing its ACL."""
        verify_private_directory(self.root, policy=self.permission_policy)

    def _read(self, operation_id: UUID, handle) -> MaintenanceRecord:
        """Validate bounded intent and journal without reopening the locked marker."""
        checked_file(self.root / PENDING_NAME, handle)
        handle.seek(0)
        payload = handle.read(MAX_RECORD_BYTES + 1)
        if len(payload) > MAX_RECORD_BYTES:
            raise MaintenanceError()
        intent = MaintenanceIntent.model_validate_json(payload)
        if intent.operation_id != operation_id:
            raise MaintenanceError()
        operation = self.root / DIRECTORY_NAME / str(operation_id)
        verify_private_directory(operation.parent, policy=self.permission_policy)
        verify_private_directory(operation, policy=self.permission_policy)
        record = MaintenanceRecord.model_validate_json(
            read_record(operation / JOURNAL_NAME)
        )
        if record.operation_id != operation_id:
            raise MaintenanceError()
        return record
