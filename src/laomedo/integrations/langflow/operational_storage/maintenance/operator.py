"""Host-only inspection of a stopped Windows installation or operation."""

from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import time
from typing import BinaryIO, Iterator
from uuid import UUID

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import (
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
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.preparation import (
    DatabasePreparation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    LEGACY_INSPECTION_MAX_BYTES,
    MAX_RECORD_BYTES,
    PENDING_NAME,
    WINDOWS_OPEN_REPARSE_POINT,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarObservation,
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    checked_file,
    checked_metadata,
    intent_lock,
    read_record,
)


class MaintenanceInspection:
    """Inspect a stopped installation and prepare private recovery files on request."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def status(self, operation_id: UUID) -> MaintenancePhase:
        """Report the current journal phase while holding the existing broker lock."""
        with self._stopped_journal(operation_id) as journal:
            return journal.read(operation_id).phase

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
            self._read_file(marker_path, allow_readers=True) as marker,
            self._read_file(key_path, allow_readers=True) as key,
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

    def abandon_preparation(self, operation_id: UUID) -> MaintenancePhase:
        """Release the pending gate only for a proven, unchanged legacy profile."""
        policy = self._permission_policy()
        verify_private_directory(self.root, policy=policy)
        journal = MaintenanceJournal(self.root, policy)
        marker_path = self.root / PROFILE_RUNTIME_MARKER_NAME
        key_path = self.root / "langflow" / "secret_key"
        with (
            self._broker_lock(),
            self._read_store("langflow") as source,
            self._read_file(marker_path, allow_readers=True) as marker,
            self._read_file(key_path, allow_readers=True) as key,
            self._read_file(self.root / PENDING_NAME, allow_rename=True) as pending,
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
        with self._read_file(
            self.root / folder / "flow.db", allow_readers=allow_readers
        ) as stream:
            yield stream

    @staticmethod
    @contextmanager
    def _read_file(
        path: Path, *, allow_readers: bool = False, allow_rename: bool = False
    ) -> Iterator[BinaryIO]:
        import msvcrt
        import pywintypes
        import win32con
        import win32file

        validate_private_path(path.parent)
        try:
            checked_metadata(path)
            native = win32file.CreateFile(
                str(path),
                win32con.GENERIC_READ | (win32con.DELETE if allow_rename else 0),
                win32con.FILE_SHARE_READ if allow_readers else 0,
                None,
                win32con.OPEN_EXISTING,
                WINDOWS_OPEN_REPARSE_POINT,
                None,
            )
        except (FileNotFoundError, pywintypes.error):
            raise MaintenanceError() from None
        try:
            descriptor = msvcrt.open_osfhandle(int(native), os.O_RDONLY | os.O_BINARY)
        except BaseException:
            native.Close()
            raise
        native.Detach()
        try:
            stream = os.fdopen(descriptor, "rb")
        except BaseException:
            os.close(descriptor)
            raise
        with stream:
            checked_file(path, stream)
            yield stream
