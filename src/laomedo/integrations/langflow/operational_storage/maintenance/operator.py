"""Host-only inspection of a stopped Windows maintenance operation."""

from contextlib import contextmanager
import os
from pathlib import Path
import time
from typing import BinaryIO, Iterator
from uuid import UUID

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import validate_private_path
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
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    WINDOWS_OPEN_REPARSE_POINT,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarObservation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    checked_metadata,
    intent_lock,
)


class MaintenanceInspection:
    """Observe a named pending operation without creating or changing files."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def status(self, operation_id: UUID) -> MaintenancePhase:
        """Report the current journal phase while holding the existing broker lock."""
        with self._stopped_journal(operation_id) as journal:
            return journal.read(operation_id).phase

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
        if os.name != "nt":
            raise MaintenanceError()
        policy = DirectoryPermissionPolicy.from_host(deadline=time.monotonic() + 120)
        journal = MaintenanceJournal(self.root, policy)
        journal.read(operation_id)
        broker = self.root / "private-github"
        validate_private_path(broker)
        with intent_lock(broker / "broker.lock"):
            yield journal

    @contextmanager
    def _read_store(self, folder: str) -> Iterator[BinaryIO]:
        import msvcrt
        import pywintypes
        import win32con
        import win32file

        parent = self.root / folder
        validate_private_path(parent)
        path = parent / "flow.db"
        checked_metadata(path)
        try:
            native = win32file.CreateFile(
                str(path),
                win32con.GENERIC_READ,
                0,
                None,
                win32con.OPEN_EXISTING,
                WINDOWS_OPEN_REPARSE_POINT,
                None,
            )
        except pywintypes.error:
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
