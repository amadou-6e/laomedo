"""Record offline progress without any database publication or marker-clear API."""

import os
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import prepare_private_directory
from laomedo.host.private_state.utils import validate_private_path
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenanceIntent,
    MaintenancePhase,
    MaintenanceRecord,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    DIRECTORY_NAME,
    JOURNAL_NAME,
    MAX_RECORD_BYTES,
    PENDING_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    flush_directory,
    intent_lock,
    publish_record,
    read_record,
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
            with (self.root / PENDING_NAME).open("xb") as handle:
                handle.write(intent.model_dump_json().encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            flush_directory(self.root)
            with intent_lock(self.root / PENDING_NAME):
                directory = self.root / DIRECTORY_NAME
                prepare_private_directory(directory, policy=self.permission_policy)
                operation = directory / str(operation_id)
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
        validate_private_path(self.root)
        if not self.root.is_dir():
            raise MaintenanceError()
        prepare_private_directory(self.root, policy=self.permission_policy)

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
        validate_private_path(operation)
        if not operation.is_dir():
            raise MaintenanceError()
        prepare_private_directory(operation.parent, policy=self.permission_policy)
        prepare_private_directory(operation, policy=self.permission_policy)
        record = MaintenanceRecord.model_validate_json(
            read_record(operation / JOURNAL_NAME)
        )
        if record.operation_id != operation_id:
            raise MaintenanceError()
        return record
