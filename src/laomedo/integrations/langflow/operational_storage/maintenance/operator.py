"""Host-only inspection of a stopped Windows installation or operation."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import time
from typing import BinaryIO, Iterator
from uuid import UUID

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import (
    prepare_private_directory,
    validate_private_path,
    verify_private_directory,
)
from laomedo.integrations.langflow.local_profiles.models import ProfileRuntimeMarker
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.cutover import (
    DatabaseCutover,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.guard_release import (
    GuardRelease,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    IdentityRewriteMethod,
    InspectionReport,
    MaintenancePhase,
    MaintenanceStatus,
    OperationsRecoveryState,
    RecoveryObservation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.preparation import (
    DatabasePreparation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.recovery import (
    DatabaseRecovery,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    GUARD_RELEASE_INTENT_NAME,
    IDENTITY_STAGE_NAME,
    LEGACY_INSPECTION_MAX_BYTES,
    MAX_RECORD_BYTES,
    OPERATIONS_STAGE_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarObservation,
    SidecarPlacement,
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    checked_file,
    intent_lock,
    read_record,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
)


class MaintenanceInspection:
    """Inspect a stopped installation and prepare private recovery files on request."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def status(self, operation_id: UUID) -> MaintenancePhase:
        """Report the last recorded journal phase."""
        return self.status_report(operation_id).phase

    def status_report(self, operation_id: UUID) -> MaintenanceStatus:
        """Distinguish a live checkpoint from a confirmed archived preparation."""
        policy = self._permission_policy()
        verify_private_directory(self.root, policy=policy)
        journal = MaintenanceJournal(self.root, policy)
        with self._broker_lock():
            try:
                (self.root / PENDING_NAME).lstat()
            except FileNotFoundError:
                return MaintenanceStatus(
                    status="abandoned", phase=journal.read_abandoned(operation_id).phase
                )
            return MaintenanceStatus(
                status="observed", phase=journal.read(operation_id).phase
            )

    def inspect_legacy(self) -> InspectionReport:
        """Inspect an in-memory copy from the held cold legacy main file."""
        policy = self._permission_policy()
        if not hasattr(sqlite3.Connection, "deserialize"):
            raise MaintenanceError()
        verify_private_directory(self.root, policy=policy)
        with self._read_store("langflow") as source:
            marker = self._legacy_marker()
            size = os.fstat(source.fileno()).st_size
            if not 100 <= size <= LEGACY_INSPECTION_MAX_BYTES:
                raise MaintenanceError()
            snapshot = source.read(size + 1)
            if (
                len(snapshot) != size
                or not snapshot.startswith(b"SQLite format 3\x00")
                or snapshot[18:20] != b"\x01\x01"
            ):
                raise MaintenanceError()
            digest = sha256(snapshot).hexdigest()
            with closing(sqlite3.connect(":memory:")) as connection:
                connection.deserialize(snapshot)
                del snapshot
                connection.execute("PRAGMA trusted_schema=OFF")
                connection.execute("PRAGMA temp_store=MEMORY")
                connection.execute("PRAGMA query_only=ON")
                report = NativeInstallationInspection().inspect(connection)
            checked_file(self.root / "langflow" / "flow.db", source)
            if (
                ColdDatabaseBackup.measure(source).sha256 != digest
                or self._legacy_marker() != marker
            ):
                raise MaintenanceError()
        return report

    def prepare(self, operation_id: UUID) -> InspectionReport:
        """Stage a verified backup and both stores while the installed source stays read-only."""
        policy = self._permission_policy()
        verify_private_directory(self.root, policy=policy)
        marker_path = self.root / PROFILE_RUNTIME_MARKER_NAME
        key_path = self.root / "langflow" / "secret_key"
        with (
            self._broker_lock(),
            self._read_store("langflow") as source,
            WindowsFileAccess.open(marker_path, allow_readers=True) as marker,
            WindowsFileAccess.open(key_path, allow_readers=True) as key,
        ):
            expected_marker = self._legacy_marker()
            if (
                marker.read(MAX_RECORD_BYTES + 1) != expected_marker
                or not os.fstat(key.fileno()).st_size
            ):
                raise MaintenanceError()
            journal = MaintenanceJournal(self.root, policy)
            report = DatabasePreparation(journal).prepare(
                operation_id,
                source,
                identity_rewrite_method=IdentityRewriteMethod.TRUNCATE_AND_COPY,
                profile_files=(marker, key),
            )
            checked_file(self.root / "langflow" / "flow.db", source)
            checked_file(marker_path, marker)
            checked_file(key_path, key)
            self._verify_legacy_layout()
        return report

    def run_cutover(self, operation_id: UUID) -> InspectionReport:
        """Run a new cutover under continuous custody of an admitted cold root.

        This entry requires a stopped installation with independent mapping
        exclusion. It does not resume a standalone preparation or permit startup.
        """
        policy = self._permission_policy()
        verify_private_directory(self.root, policy=policy)
        journal = MaintenanceJournal(self.root, policy)
        identity_path = self.root / "langflow" / "flow.db"
        marker_path = self.root / PROFILE_RUNTIME_MARKER_NAME
        key_path = identity_path.with_name("secret_key")
        with (
            self._broker_lock(),
            WindowsFileAccess.hold_directory(self.root),
            WindowsFileAccess.hold_directory(identity_path.parent),
            WindowsFileAccess.open(identity_path, writable=True) as identity,
            WindowsFileAccess.open(key_path, allow_readers=True) as key,
            ExitStack() as held,
        ):
            expected_marker = self._legacy_marker()
            with (
                WindowsFileAccess.open(marker_path, allow_readers=True) as marker,
                WindowsFileAccess.readonly_view(identity) as source,
            ):
                if marker.read(MAX_RECORD_BYTES + 1) != expected_marker:
                    raise MaintenanceError()
                report = DatabasePreparation(journal).prepare(
                    operation_id,
                    source,
                    identity_rewrite_method=IdentityRewriteMethod.TRUNCATE_AND_COPY,
                    profile_files=(marker, key),
                )
                if report.status == "refused":
                    return report

            self._verify_legacy_layout()
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            operations_root = self.root / "operations"
            prepare_private_directory(operations_root, policy=policy)
            for path in (directory.parent, directory, operations_root):
                held.enter_context(WindowsFileAccess.hold_directory(path))
            operations = held.enter_context(
                WindowsFileAccess.open(
                    directory / OPERATIONS_STAGE_NAME, allow_rename=True
                )
            )
            ProfileMarkerTransition(journal).publish(operation_id)
            held.enter_context(WindowsFileAccess.open(marker_path, allow_readers=True))
            guards = {}
            for slot in SidecarSlot:
                guard = held.enter_context(
                    WindowsFileAccess.open(
                        slot.staged(directory),
                        writable=True,
                        allow_rename=True,
                        create=True,
                    )
                )
                os.fsync(guard.fileno())
                guards[slot] = guard
            custody = SidecarCustody(journal)
            custody.bind(operation_id, require_absent=True)
            record = journal.read(operation_id)
            for slot in (
                SidecarSlot.OPERATIONS_WAL,
                SidecarSlot.OPERATIONS_SHM,
                SidecarSlot.OPERATIONS_JOURNAL,
            ):
                record = custody.publish_guard(record, slot, guards[slot])
            cutover = DatabaseCutover(journal)
            record = cutover.publish_operations(record, identity, operations)
            for slot in (
                SidecarSlot.IDENTITY_WAL,
                SidecarSlot.IDENTITY_SHM,
                SidecarSlot.IDENTITY_JOURNAL,
            ):
                record = custody.publish_guard(record, slot, guards[slot])
            record = cutover.rewrite_identity(record, identity, operations)
            cutover.finish(record, identity, operations, guards)
        return report

    def abandon_preparation(self, operation_id: UUID) -> MaintenancePhase:
        """Release the pending gate only for a proven, unchanged legacy profile."""
        policy = self._permission_policy()
        verify_private_directory(self.root, policy=policy)
        journal = MaintenanceJournal(self.root, policy)
        marker_path = self.root / PROFILE_RUNTIME_MARKER_NAME
        key_path = self.root / "langflow" / "secret_key"
        with (
            self._broker_lock(),
            WindowsFileAccess.hold_directory(self.root),
            WindowsFileAccess.hold_directory(key_path.parent),
            self._read_store("langflow") as source,
            WindowsFileAccess.open(marker_path, allow_readers=True) as marker,
            WindowsFileAccess.open(key_path, allow_readers=True) as key,
            WindowsFileAccess.open(
                self.root / PENDING_NAME, allow_rename=True
            ) as pending,
        ):
            self._verify_legacy_layout()
            ProfileRuntimeMarker.model_validate_json(
                marker.read(MAX_RECORD_BYTES + 1).decode("utf-8-sig"), strict=True
            )
            checked_file(self.root / "langflow" / "flow.db", source)
            checked_file(marker_path, marker)
            checked_file(key_path, key)
            return journal.abandon_preparation(
                operation_id, pending, source, marker, key
            )

    def _legacy_marker(self) -> bytes:
        """Require a legacy marker and an installation free of recovery files."""
        assert_startable(self.root)
        self._verify_legacy_layout()
        marker = read_record(self.root / PROFILE_RUNTIME_MARKER_NAME)
        ProfileRuntimeMarker.model_validate_json(
            marker.decode("utf-8-sig"), strict=True
        )
        return marker

    def _verify_legacy_layout(self) -> None:
        """Require the untouched pre-cutover store layout and no recovery sidecars."""
        validate_private_path(self.root / "operations")
        for path in (
            self.root / "operations" / "flow.db",
            *(slot.installed(self.root) for slot in SidecarSlot),
        ):
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            raise MaintenanceError()

    def check_release(self, operation_id: UUID) -> SidecarObservation:
        """Verify release evidence with both databases open exclusively for reading."""
        with (
            self._stopped_journal(operation_id) as journal,
            self._read_store("langflow") as identity,
            self._read_store("operations") as operations,
        ):
            return GuardRelease(journal).observe(operation_id, identity, operations)

    def release_startup(self, operation_id: UUID) -> MaintenancePhase:
        """Verify and archive the completed operation without starting the broker."""
        with (
            self._stopped_journal(operation_id) as journal,
            ExitStack() as held,
        ):
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            self._hold_cutover_directories(held, directory)
            identity = held.enter_context(self._read_store("langflow"))
            operations = held.enter_context(self._read_store("operations"))
            record = journal.read(operation_id)
            return journal.release_startup(record, identity, operations)

    def recover_release(self, operation_id: UUID) -> MaintenancePhase:
        """Complete an interrupted, recorded release while retaining startup intent."""
        with (
            self._stopped_journal(operation_id) as journal,
            ExitStack() as held,
        ):
            record = journal.read(operation_id)
            if record.phase not in (
                MaintenancePhase.IDENTITY_REWRITTEN,
                MaintenancePhase.VERIFIED,
            ):
                raise MaintenanceError()
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            self._hold_cutover_directories(held, directory)
            identity = held.enter_context(self._read_store("langflow"))
            operations = held.enter_context(self._read_store("operations"))
            observation = GuardRelease(journal).observe(
                operation_id, identity, operations, phase=record.phase
            )
            guards = {}
            for slot, placement in observation.placements.items():
                live = placement is SidecarPlacement.GUARD_LIVE
                path = slot.installed(self.root) if live else slot.released(directory)
                guards[slot] = held.enter_context(
                    WindowsFileAccess.open(path, allow_rename=live)
                )
            return (
                DatabaseCutover(journal)
                .finish(record, identity, operations, guards, resume=True)
                .phase
            )

    def recover_sidecar(
        self, operation_id: UUID, slot: SidecarSlot
    ) -> MaintenancePhase:
        """Recover the selected sidecar without writing either database."""
        with (
            self._stopped_journal(operation_id) as journal,
            ExitStack() as held,
        ):
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            self._hold_cutover_directories(held, directory)
            record = journal.read(operation_id)
            identity = held.enter_context(self._read_store("langflow"))
            return (
                DatabaseCutover(journal).recover_sidecar(record, slot, identity).phase
            )

    def recover_rewrite(self, operation_id: UUID) -> MaintenancePhase:
        """Recover an exact interrupted identity rewrite before release has started."""
        with (
            self._stopped_journal(operation_id) as journal,
            ExitStack() as held,
        ):
            record = journal.read(operation_id)
            if record.phase not in (
                MaintenancePhase.IDENTITY_REWRITE_PENDING,
                MaintenancePhase.IDENTITY_REWRITTEN,
            ):
                raise MaintenanceError()
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            self._hold_cutover_directories(held, directory)
            if os.path.lexists(directory / GUARD_RELEASE_INTENT_NAME):
                raise MaintenanceError()
            pending = record.phase is MaintenancePhase.IDENTITY_REWRITE_PENDING
            identity = held.enter_context(
                WindowsFileAccess.open(
                    self.root / "langflow" / "flow.db", writable=pending
                )
            )
            operations = held.enter_context(self._read_store("operations"))
            guards = {
                slot: held.enter_context(
                    WindowsFileAccess.open(slot.installed(self.root), allow_rename=True)
                )
                for slot in SidecarSlot
            }
            cutover = DatabaseCutover(journal)
            if pending:
                record = cutover.recover_identity(record, identity, operations)
            return cutover.finish(record, identity, operations, guards).phase

    def _hold_cutover_directories(self, held: ExitStack, directory: Path) -> None:
        for path in (
            self.root,
            directory.parent,
            directory,
            self.root / "langflow",
            self.root / "operations",
        ):
            held.enter_context(WindowsFileAccess.hold_directory(path))

    def check_rewrite(self, operation_id: UUID) -> RecoveryObservation:
        """Observe the held database pair while all six live guards remain fenced."""
        with self._guarded_observation(operation_id, publication=False) as (_, report):
            return report

    def check_publication(self, operation_id: UUID) -> RecoveryObservation:
        """Report which name holds the exact operations object at publication."""
        with self._guarded_observation(operation_id, publication=True) as (_, report):
            return report

    def record_publication(self, operation_id: UUID) -> MaintenancePhase:
        """Record a completed operations move while its evidence remains held."""
        with self._guarded_observation(operation_id, publication=True) as (
            journal,
            report,
        ):
            record = journal.read(operation_id)
            if (
                record.phase is not report.phase
                or report.operations is not OperationsRecoveryState.PUBLISHED
            ):
                raise MaintenanceError()
            return journal.advance(record, MaintenancePhase.OPERATIONS_PUBLISHED).phase

    @contextmanager
    def _guarded_observation(
        self, operation_id: UUID, *, publication: bool
    ) -> Iterator[tuple[MaintenanceJournal, RecoveryObservation]]:
        with (
            self._stopped_journal(operation_id) as journal,
            ExitStack() as held,
        ):
            directory = self.root / DIRECTORY_NAME / str(operation_id)
            self._hold_cutover_directories(held, directory)
            identity = held.enter_context(self._read_store("langflow"))
            operations = None
            if publication and not os.path.lexists(
                self.root / "operations" / "flow.db"
            ):
                held.enter_context(
                    WindowsFileAccess.open(
                        directory / OPERATIONS_STAGE_NAME, allow_readers=True
                    )
                )
            else:
                operations = held.enter_context(self._read_store("operations"))
            for path in (
                self.root / PROFILE_RUNTIME_MARKER_NAME,
                self.root / "langflow" / "secret_key",
                directory / PREPARATION_MANIFEST_NAME,
                directory / PREPARATION_ORIGIN_NAME,
                directory / SIDECAR_MANIFEST_NAME,
                directory / BACKUP_NAME,
                directory / IDENTITY_STAGE_NAME,
            ):
                held.enter_context(WindowsFileAccess.open(path, allow_readers=True))
            for slot in SidecarSlot:
                path = slot.installed(self.root)
                if not publication or os.path.lexists(path):
                    held.enter_context(
                        WindowsFileAccess.open(path, allow_readers=publication)
                    )
            recovery = DatabaseRecovery(journal)
            if publication:
                report = recovery.observe_publication(
                    operation_id, identity, operations
                )
            else:
                if operations is None:
                    raise MaintenanceError()
                report = recovery.observe_guarded(operation_id, identity, operations)
            yield journal, report

    @contextmanager
    def _stopped_journal(self, operation_id: UUID) -> Iterator[MaintenanceJournal]:
        journal = MaintenanceJournal(self.root, self._permission_policy())
        journal.read(operation_id)
        with self._broker_lock():
            yield journal

    @contextmanager
    def _broker_lock(self) -> Iterator[None]:
        """Claim the broker lock when present without creating a runtime directory."""
        broker = self.root / "private-github"
        validate_private_path(broker)
        lock = broker / "broker.lock"
        try:
            lock.lstat()
        except FileNotFoundError:
            yield
        else:
            with intent_lock(lock):
                yield

    @staticmethod
    def _permission_policy() -> DirectoryPermissionPolicy:
        if os.name != "nt":
            raise MaintenanceError()
        return DirectoryPermissionPolicy.from_host(deadline=time.monotonic() + 120)

    @contextmanager
    def _read_store(
        self, folder: str, *, allow_readers: bool = False
    ) -> Iterator[BinaryIO]:
        with WindowsFileAccess.open(
            self.root / folder / "flow.db", allow_readers=allow_readers
        ) as stream:
            yield stream
