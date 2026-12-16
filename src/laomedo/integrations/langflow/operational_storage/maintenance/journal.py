"""Record offline progress and safely archive pending maintenance markers."""

from contextlib import ExitStack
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
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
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
    BACKUP_NAME,
    DIRECTORY_NAME,
    GUARD_RELEASE_INTENT_NAME,
    IDENTITY_STAGE_NAME,
    JOURNAL_NAME,
    MAX_RECORD_BYTES,
    ORIGINAL_PROFILE_MARKER_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    RELEASED_INTENT_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarPlacement,
    SidecarSlot,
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
    WindowsFileAccess,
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

    def read_abandoned(self, operation_id: UUID) -> MaintenanceRecord:
        """Report an archived preparation without supplying a live intent."""
        try:
            self._admit_root()
            assert_startable(self.root)
            operation = self.root / DIRECTORY_NAME / str(operation_id)
            verify_private_directory(operation.parent, policy=self.permission_policy)
            verify_private_directory(operation, policy=self.permission_policy)
            archive = operation / ABANDONED_INTENT_NAME
            payload = read_record(archive)
            intent = MaintenanceIntent.model_validate_json(payload)
            record = self._record_for_intent(operation_id, intent)
            origin = PreparationOrigin.model_validate_json(
                read_record(operation / PREPARATION_ORIGIN_NAME)
            )
            if record.phase not in (
                MaintenancePhase.INTENT,
                MaintenancePhase.BACKED_UP,
                MaintenancePhase.STAGED,
            ) or (
                origin.operation_id != record.operation_id
                or origin.version != record.version
                or read_record(archive) != payload
            ):
                raise MaintenanceError()
            assert_startable(self.root)
            return record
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
            with ExitStack() as held:
                held.enter_context(WindowsFileAccess.hold_directory(directory.parent))
                held.enter_context(WindowsFileAccess.hold_directory(directory))
                self._hold_unpublished_marker_archive(held, record, directory, origin)
                for name in (
                    SIDECAR_MANIFEST_NAME,
                    GUARD_RELEASE_INTENT_NAME,
                    ABANDONED_INTENT_NAME,
                    RELEASED_INTENT_NAME,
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

    @staticmethod
    def _hold_unpublished_marker_archive(
        held: ExitStack,
        record: MaintenanceRecord,
        directory: Path,
        origin: PreparationOrigin,
    ) -> None:
        """Admit an exact archive copy when the installed legacy marker is still original."""
        archive_path = directory / ORIGINAL_PROFILE_MARKER_NAME
        try:
            archive_path.lstat()
        except FileNotFoundError:
            return
        if record.phase is not MaintenancePhase.STAGED:
            raise MaintenanceError()
        archive = held.enter_context(WindowsFileAccess.open(archive_path))
        manifest_path = directory / PREPARATION_MANIFEST_NAME
        manifest = held.enter_context(WindowsFileAccess.open(manifest_path))
        data = manifest.read(MAX_RECORD_BYTES + 1)
        if len(data) > MAX_RECORD_BYTES:
            raise MaintenanceError()
        prepared = PreparedDatabases.model_validate_json(data)
        if not origin.matches_preparation(prepared) or not origin.matches_marker_bytes(
            archive.read(MAX_RECORD_BYTES + 1)
        ):
            raise MaintenanceError()
        checked_file(archive_path, archive)
        checked_file(manifest_path, manifest)

    def verify_released(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Publish VERIFIED after fresh paired checks under uninterrupted custody.

        The caller retains both installed handles read-only and excludes writes
        and replacement. SQLite opens private proven copies, so neither installed
        file needs to be reopened. The pending marker remains in place.
        """
        try:
            if expected.phase is not MaintenancePhase.IDENTITY_REWRITTEN:
                raise MaintenanceError()
            self._verify_released_evidence(expected, identity, operations)
            return self._advance(expected, MaintenancePhase.VERIFIED)
        except (OSError, PrivateStateError, sqlite3.Error, ValidationError):
            raise MaintenanceError() from None

    def release_startup(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenancePhase:
        """Reverify a completed cutover and archive the exact pending marker."""
        try:
            if expected.phase is not MaintenancePhase.COMPLETED:
                raise MaintenanceError()
            root = self.root
            directory = root / DIRECTORY_NAME / str(expected.operation_id)
            pending_path = root / PENDING_NAME
            marker = ColdDatabaseBackup.measure_named(pending_path)
            with ExitStack() as held:
                for path in (
                    root / PROFILE_RUNTIME_MARKER_NAME,
                    root / "langflow" / "secret_key",
                    directory / JOURNAL_NAME,
                    directory / PREPARATION_MANIFEST_NAME,
                    directory / PREPARATION_ORIGIN_NAME,
                    directory / ORIGINAL_PROFILE_MARKER_NAME,
                    directory / SIDECAR_MANIFEST_NAME,
                    directory / GUARD_RELEASE_INTENT_NAME,
                    directory / BACKUP_NAME,
                    directory / IDENTITY_STAGE_NAME,
                ):
                    held.enter_context(WindowsFileAccess.open(path, allow_readers=True))
                for slot in SidecarSlot:
                    held.enter_context(WindowsFileAccess.open(slot.released(directory)))
                    archived = slot.archived(directory)
                    if os.path.lexists(archived):
                        held.enter_context(
                            WindowsFileAccess.open(archived, allow_readers=True)
                        )
                self._verify_released_evidence(expected, identity, operations)
                archive = directory / RELEASED_INTENT_NAME
                with WindowsFileAccess.open(pending_path, allow_rename=True) as pending:
                    if (
                        self._read(expected.operation_id, pending) != expected
                        or ColdDatabaseBackup.measure(pending) != marker
                    ):
                        raise MaintenanceError()
                    WindowsFileRename.move_without_replacement(pending, archive)
                    checked_file(archive, pending)
                    assert_startable(root)
                    return expected.phase
        except (OSError, PrivateStateError, sqlite3.Error, ValidationError):
            raise MaintenanceError() from None

    def _verify_released_evidence(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> None:
        from laomedo.integrations.langflow.operational_storage.maintenance.guard_release import (
            GuardRelease,
        )

        operation = expected.operation_id
        directory = self.root / DIRECTORY_NAME / str(operation)
        manifest = directory / PREPARATION_MANIFEST_NAME
        release = GuardRelease(self)
        first = release.observe(operation, identity, operations, phase=expected.phase)
        if (
            first.phase is not expected.phase
            or first.version != expected.version
            or set(first.placements.values()) != {SidecarPlacement.GUARD_RELEASED}
        ):
            raise MaintenanceError()
        payload = read_record(manifest)
        prepared = PreparedDatabases.model_validate_json(payload)
        self._verify_released_stores(directory, prepared, operations)
        if (
            release.observe(operation, identity, operations, phase=expected.phase)
            != first
            or read_record(manifest) != payload
        ):
            raise MaintenanceError()

    def complete_verified(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Reverify a cutover interrupted between verification and completion."""
        try:
            if expected.phase is not MaintenancePhase.VERIFIED:
                raise MaintenanceError()
            self._verify_released_evidence(expected, identity, operations)
            return self.advance(expected, MaintenancePhase.COMPLETED)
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
        return self._record_for_intent(operation_id, intent)

    def _record_for_intent(
        self, operation_id: UUID, intent: MaintenanceIntent
    ) -> MaintenanceRecord:
        if intent.operation_id != operation_id:
            raise MaintenanceError()
        operation = self.root / DIRECTORY_NAME / str(operation_id)
        verify_private_directory(operation.parent, policy=self.permission_policy)
        verify_private_directory(operation, policy=self.permission_policy)
        record = MaintenanceRecord.model_validate_json(
            read_record(operation / JOURNAL_NAME)
        )
        if record.operation_id != operation_id or record.version != intent.version:
            raise MaintenanceError()
        return record
