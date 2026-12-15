"""Publish the paired databases under continuous Windows maintenance custody."""

from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
import os
from typing import BinaryIO, Iterator
from uuid import UUID

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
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
    IdentityRecoveryState,
    IdentityRewriteMethod,
    MaintenancePhase,
    MaintenanceRecord,
    OperationsRecoveryState,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.recovery import (
    DatabaseRecovery,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    GUARD_RELEASE_INTENT_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
    ORIGINAL_PROFILE_MARKER_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    read_record,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
    WindowsFileRename,
)


class DatabaseCutover:
    """Apply one ordered cutover under caller-held database, directory and guard custody.

    The caller keeps the original database and operations stage held through
    preparation, publication and rewrite. Operations has rename authority.
    Explicit recovery admits only a matching guarded rewrite or release.
    """

    def __init__(self, journal: MaintenanceJournal) -> None:
        self.journal = journal
        self.recovery = DatabaseRecovery(journal)

    def publish_operations(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Publish the exact held operations stage and verify its installed name."""
        if expected.phase is not MaintenancePhase.OPERATIONS_ROLLBACK_JOURNAL_ARCHIVED:
            raise MaintenanceError()
        operation = expected.operation_id
        with (
            self._hold_evidence(operation),
            WindowsFileAccess.readonly_view(identity) as original,
            WindowsFileAccess.readonly_view(operations) as held_operations,
        ):
            pending = self.journal.advance(
                expected, MaintenancePhase.OPERATIONS_PUBLICATION_PENDING
            )
            before = self.recovery.observe_publication(
                operation, original, None, staged_operations=held_operations
            )
            if before.operations is not OperationsRecoveryState.STAGED:
                raise MaintenanceError()
            destination = self.journal.root / "operations" / "flow.db"
            WindowsFileRename.move_without_replacement(operations, destination)
            after = self.recovery.observe_publication(
                operation, original, held_operations
            )
            if after.operations is not OperationsRecoveryState.PUBLISHED:
                raise MaintenanceError()
            return self.journal.advance(pending, MaintenancePhase.OPERATIONS_PUBLISHED)

    def rewrite_identity(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Rewrite the same held original and verify both installed databases."""
        return self._rewrite_identity(expected, identity, operations, resume=False)

    def recover_sidecar(
        self, expected: MaintenanceRecord, slot: SidecarSlot, identity: BinaryIO
    ) -> MaintenanceRecord:
        """Recover exactly the selected next guard before recording its checkpoint."""
        before, after = slot.checkpoints()
        if expected.phase is not before:
            raise MaintenanceError()
        root = self.journal.root
        operation = expected.operation_id
        directory = root / DIRECTORY_NAME / str(operation)
        with self._hold_evidence(operation), ExitStack() as held:
            if os.path.lexists(directory / GUARD_RELEASE_INTENT_NAME):
                raise MaintenanceError()
            staged = published = None
            if slot.installed(root).parent.name == "operations":
                staged = held.enter_context(
                    WindowsFileAccess.open(directory / OPERATIONS_STAGE_NAME)
                )
            else:
                published = held.enter_context(
                    WindowsFileAccess.open(root / "operations" / "flow.db")
                )
            installed = slot.installed(root)
            moving = not os.path.lexists(installed)
            guard_path = slot.staged(directory) if moving else installed
            guard = held.enter_context(
                WindowsFileAccess.open(
                    guard_path, allow_rename=moving, allow_readers=not moving
                )
            )
            for other in SidecarSlot:
                for path in (
                    other.installed(root),
                    other.archived(directory),
                    other.staged(directory),
                ):
                    if path != guard_path and os.path.lexists(path):
                        held.enter_context(
                            WindowsFileAccess.open(path, allow_readers=True)
                        )
            self.recovery.observe_sidecar(
                operation, slot, identity, published, staged_operations=staged
            )
            SidecarCustody(self.journal).recover_guard(expected, slot, guard)
            self.recovery.observe_sidecar(
                operation, slot, identity, published, staged_operations=staged
            )
            return self.journal.advance(expected, after)

    def recover_identity(
        self, expected: MaintenanceRecord, identity: BinaryIO, operations: BinaryIO
    ) -> MaintenanceRecord:
        """Recover an explicitly selected rewrite after verifying its exact bytes."""
        return self._rewrite_identity(expected, identity, operations, resume=True)

    def _rewrite_identity(
        self,
        expected: MaintenanceRecord,
        identity: BinaryIO,
        operations: BinaryIO,
        *,
        resume: bool,
    ) -> MaintenanceRecord:
        phase = (
            MaintenancePhase.IDENTITY_REWRITE_PENDING
            if resume
            else MaintenancePhase.IDENTITY_ROLLBACK_JOURNAL_ARCHIVED
        )
        if expected.phase is not phase or not identity.writable():
            raise MaintenanceError()
        operation = expected.operation_id
        with (
            self._hold_evidence(operation) as (prepared, stage),
            WindowsFileAccess.readonly_view(identity) as original,
            WindowsFileAccess.readonly_view(operations) as published,
        ):
            if self.journal.read(operation) != expected:
                raise MaintenanceError()
            pending = (
                expected
                if resume
                else self.journal.advance(
                    expected, MaintenancePhase.IDENTITY_REWRITE_PENDING
                )
            )
            before = self.recovery.observe_guarded(operation, original, published)
            if before.phase is not MaintenancePhase.IDENTITY_REWRITE_PENDING:
                raise MaintenanceError()
            complete = (
                IdentityRecoveryState.COMPLETE,
                IdentityRecoveryState.ORIGINAL_AND_COMPLETE,
            )
            if resume and before.identity in complete:
                return self.journal.advance(
                    pending, MaintenancePhase.IDENTITY_REWRITTEN
                )
            allowed = (
                IdentityRecoveryState.ORIGINAL,
                IdentityRecoveryState.ORIGINAL_AND_COMPLETE,
            )
            if resume:
                allowed += (IdentityRecoveryState.POSSIBLE_INTERRUPTED_TRUNCATION,)
            if (
                before.identity not in allowed
                or ColdDatabaseBackup.measure(stage) != prepared.identity
            ):
                raise MaintenanceError()
            WindowsFileAccess.truncate(identity)
            ColdDatabaseBackup.copy(stage, identity)
            after = self.recovery.observe_guarded(operation, original, published)
            if after.identity not in complete or after.phase is not pending.phase:
                raise MaintenanceError()
            return self.journal.advance(pending, MaintenancePhase.IDENTITY_REWRITTEN)

    def finish(
        self,
        expected: MaintenanceRecord,
        identity: BinaryIO,
        operations: BinaryIO,
        guards: Mapping[SidecarSlot, BinaryIO],
        *,
        resume: bool = False,
    ) -> MaintenanceRecord:
        """Release only this cutover's guards and verify the pair before completion."""
        operation = expected.operation_id
        directory = self.journal.root / DIRECTORY_NAME / str(operation)
        with (
            self._hold_evidence(operation),
            WindowsFileAccess.readonly_view(identity) as rewritten,
            WindowsFileAccess.readonly_view(operations) as published,
        ):
            intent = directory / GUARD_RELEASE_INTENT_NAME
            if resume and expected.phase is MaintenancePhase.VERIFIED:
                with WindowsFileAccess.open(intent, allow_readers=True):
                    return self.journal.complete_verified(
                        expected, rewritten, published
                    )
            GuardRelease(self.journal).release_all(
                expected, rewritten, published, guards, resume=resume
            )
            with WindowsFileAccess.open(intent, allow_readers=True):
                verified = self.journal.verify_released(expected, rewritten, published)
                return self.journal.advance(verified, MaintenancePhase.COMPLETED)

    @contextmanager
    def _hold_evidence(
        self, operation: UUID
    ) -> Iterator[tuple[PreparedDatabases, BinaryIO]]:
        """Fence the named records and retained stages through each database effect."""
        root = self.journal.root
        directory = root / DIRECTORY_NAME / str(operation)
        try:
            with ExitStack() as held:
                for path in (
                    root / PROFILE_RUNTIME_MARKER_NAME,
                    root / "langflow" / "secret_key",
                    directory / PREPARATION_MANIFEST_NAME,
                    directory / PREPARATION_ORIGIN_NAME,
                    directory / ORIGINAL_PROFILE_MARKER_NAME,
                    directory / SIDECAR_MANIFEST_NAME,
                    directory / BACKUP_NAME,
                ):
                    held.enter_context(WindowsFileAccess.open(path, allow_readers=True))
                stage = held.enter_context(
                    WindowsFileAccess.open(
                        directory / IDENTITY_STAGE_NAME, allow_readers=True
                    )
                )
                prepared = PreparedDatabases.model_validate_json(
                    read_record(directory / PREPARATION_MANIFEST_NAME)
                )
                if (
                    prepared.operation_id != operation
                    or prepared.identity_rewrite_method
                    is not IdentityRewriteMethod.TRUNCATE_AND_COPY
                ):
                    raise MaintenanceError()
                yield prepared, stage
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None
