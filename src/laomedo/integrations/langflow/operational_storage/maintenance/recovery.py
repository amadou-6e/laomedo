"""Reconcile stopped publication facts without changing installation state."""

from contextlib import ExitStack
import os
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from pydantic import ValidationError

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
    IdentityRecoveryState,
    IdentityRewriteMethod,
    MaintenancePhase,
    OperationsRecoveryState,
    PreparationOrigin,
    PreparedDatabases,
    RecoveryObservation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_CHUNK_BYTES,
    BACKUP_NAME,
    DIRECTORY_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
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
    checked_file,
    checked_metadata,
    read_record,
)


class DatabaseRecovery:
    """Compare exact staged and installed objects under caller-held cold custody."""

    def __init__(self, journal: MaintenanceJournal) -> None:
        self.journal = journal

    def observe(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        published_operations: BinaryIO | None = None,
    ) -> RecoveryObservation:
        """Return stopped-state facts, preserving all files and caller handles.

        The caller holds read-only handles for the installed names under
        installation-wide exclusion of writers, mappings and sidecar changes.
        No result grants recovery authority or permits startup.
        """
        try:
            return self._observe(operation_id, identity, published_operations)
        except (OSError, PrivateStateError, ValidationError, ValueError):
            raise MaintenanceError() from None

    def observe_guarded(
        self, operation_id: UUID, identity: BinaryIO, published_operations: BinaryIO
    ) -> RecoveryObservation:
        """Classify a stopped rewrite with all operation-bound guards still installed.

        The caller holds the database pair and exact guards read-only, excluding
        mutation or replacement while the bound manifests and files are checked.
        """
        return self._observe_guarded(
            operation_id,
            identity,
            published_operations,
            phases=(
                MaintenancePhase.IDENTITY_REWRITE_PENDING,
                MaintenancePhase.IDENTITY_REWRITTEN,
            ),
        )

    def observe_publication(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        published_operations: BinaryIO | None,
        *,
        staged_operations: BinaryIO | None = None,
    ) -> RecoveryObservation:
        """Classify the exact operations object at the guarded publication boundary."""
        return self._observe_guarded(
            operation_id,
            identity,
            published_operations,
            phases=(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING,),
            staged_operations=staged_operations,
        )

    def observe_sidecar(
        self,
        operation_id: UUID,
        slot: SidecarSlot,
        identity: BinaryIO,
        published_operations: BinaryIO | None,
        *,
        staged_operations: BinaryIO | None = None,
    ) -> RecoveryObservation:
        """Verify where the next guard can be recovered with the exact database pair."""
        return self._observe_guarded(
            operation_id,
            identity,
            published_operations,
            phases=(slot.checkpoints()[0],),
            staged_operations=staged_operations,
            sidecar=slot,
        )

    def _observe_guarded(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        published_operations: BinaryIO | None,
        *,
        phases: tuple[MaintenancePhase, ...],
        staged_operations: BinaryIO | None = None,
        sidecar: SidecarSlot | None = None,
    ) -> RecoveryObservation:
        try:
            record = self.journal.read(operation_id)
            if record.phase not in phases:
                raise MaintenanceError()
            root = self.journal.root
            directory = root / DIRECTORY_NAME / str(operation_id)
            sidecars = directory / SIDECAR_MANIFEST_NAME
            origin_path = directory / PREPARATION_ORIGIN_NAME
            manifest = read_record(sidecars)
            origin_payload = read_record(origin_path)
            origin = PreparationOrigin.model_validate_json(origin_payload)
            key = root / "langflow" / "secret_key"
            fence = ProfileMarkerTransition(self.journal)
            fence.require_published(operation_id)
            custody = SidecarCustody(self.journal)
            guards = custody.observe(operation_id)
            if (
                guards.phase is not record.phase
                or ColdDatabaseBackup.measure_named(key) != origin.signing_key
            ):
                raise MaintenanceError()
            self._verify_guards(guards, directory, sidecar)

            observation = self._observe(
                operation_id,
                identity,
                published_operations,
                guarded=True,
                staged_operations=staged_operations,
            )
            fence.require_published(operation_id)
            self._verify_guards(guards, directory, sidecar)
            if (
                observation.phase is not record.phase
                or custody.observe(operation_id) != guards
                or read_record(sidecars) != manifest
                or read_record(origin_path) != origin_payload
                or ColdDatabaseBackup.measure_named(key) != origin.signing_key
            ):
                raise MaintenanceError()
            return observation
        except (OSError, PrivateStateError, ValidationError, ValueError):
            raise MaintenanceError() from None

    @classmethod
    def _verify_guards(
        cls, observed: SidecarObservation, directory: Path, sidecar: SidecarSlot | None
    ) -> None:
        slots = tuple(SidecarSlot)
        if sidecar is not None:
            guarded = slots.index(sidecar)
        elif observed.phase is MaintenancePhase.OPERATIONS_PUBLICATION_PENDING:
            guarded = slots.index(SidecarSlot.IDENTITY_WAL)
        else:
            guarded = len(slots)
        for index, slot in enumerate(slots):
            placement = observed.placements[slot]
            if slot is sidecar:
                if placement not in (
                    SidecarPlacement.GUARD_LIVE,
                    SidecarPlacement.VACANT,
                ):
                    raise MaintenanceError()
            elif index >= guarded:
                if placement not in (
                    SidecarPlacement.ORIGINAL_LIVE,
                    SidecarPlacement.VACANT,
                ):
                    raise MaintenanceError()
                cls._require_absent(slot.archived(directory))
            elif placement is not SidecarPlacement.GUARD_LIVE:
                raise MaintenanceError()

    def _observe(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        published_operations: BinaryIO | None,
        *,
        guarded: bool = False,
        staged_operations: BinaryIO | None = None,
    ) -> RecoveryObservation:
        record = self.journal.read(operation_id)
        phases = tuple(MaintenancePhase)
        phase = phases.index(record.phase)
        if phase < phases.index(MaintenancePhase.STAGED):
            raise MaintenanceError()
        root = self.journal.root
        directory = root / DIRECTORY_NAME / str(operation_id)
        manifest_path = directory / PREPARATION_MANIFEST_NAME
        manifest_bytes = read_record(manifest_path)
        prepared = PreparedDatabases.model_validate_json(manifest_bytes)
        if (
            prepared.operation_id != record.operation_id
            or prepared.version != record.version
        ):
            raise MaintenanceError()

        identity_path = root / "langflow" / "flow.db"
        destination = root / "operations" / "flow.db"
        operations_stage = directory / OPERATIONS_STAGE_NAME
        identity_stage = directory / IDENTITY_STAGE_NAME
        backup_path = directory / BACKUP_NAME
        paths = (operations_stage, identity_stage, backup_path)
        if not guarded:
            paths += (identity_path, destination)
        self._verify_sidecar_absence(paths)
        with ExitStack() as stack:
            backup = self._open(stack, backup_path)
            stage = self._open(stack, identity_stage)
            if published_operations is None:
                self._require_absent(destination)
                operations = (
                    staged_operations
                    if staged_operations is not None
                    else self._open(stack, operations_stage)
                )
                operations_path = operations_stage
                location = OperationsRecoveryState.STAGED
            else:
                if staged_operations is not None:
                    raise MaintenanceError()
                self._require_absent(operations_stage)
                operations = published_operations
                operations_path = destination
                location = OperationsRecoveryState.PUBLISHED
            held_files = (
                (identity_path, identity),
                (backup_path, backup),
                (identity_stage, stage),
                (operations_path, operations),
            )
            for path, handle in held_files:
                if handle.writable():
                    raise MaintenanceError()
                checked_file(path, handle)
            if (
                ColdDatabaseBackup.measure(backup) != prepared.backup
                or ColdDatabaseBackup.measure(stage) != prepared.identity
                or ColdDatabaseBackup.measure(operations) != prepared.operations
            ):
                raise MaintenanceError()
            metadata = os.fstat(identity.fileno())
            if (metadata.st_dev, metadata.st_ino) != (
                prepared.source.device,
                prepared.source.inode,
            ):
                raise MaintenanceError()
            content = self._identity_state(identity, backup, stage, metadata, prepared)
            self._verify_phase(phase, phases, location, content)
            for path, handle in held_files:
                checked_file(path, handle)
            self._require_absent(
                destination if published_operations is None else operations_stage
            )
            self._verify_sidecar_absence(paths)
            if (
                self.journal.read(operation_id) != record
                or read_record(manifest_path) != manifest_bytes
            ):
                raise MaintenanceError()
        return RecoveryObservation(
            version=record.version,
            operation_id=record.operation_id,
            phase=record.phase,
            identity=content,
            operations=location,
        )

    @classmethod
    def _identity_state(
        cls,
        identity: BinaryIO,
        backup: BinaryIO,
        stage: BinaryIO,
        metadata: os.stat_result,
        prepared: PreparedDatabases,
    ) -> IdentityRecoveryState:
        truncate = (
            prepared.identity_rewrite_method is IdentityRewriteMethod.TRUNCATE_AND_COPY
        )
        if not metadata.st_size:
            if truncate:
                if os.fstat(identity.fileno()) != metadata:
                    raise MaintenanceError()
                return IdentityRecoveryState.POSSIBLE_INTERRUPTED_TRUNCATION
            return IdentityRecoveryState.UNRECOGNIZED
        measured = ColdDatabaseBackup.measure(identity)
        if (measured.device, measured.inode) != (metadata.st_dev, metadata.st_ino):
            raise MaintenanceError()
        complete = (measured.size, measured.sha256) == (
            prepared.identity.size,
            prepared.identity.sha256,
        )
        if measured == prepared.source:
            return (
                IdentityRecoveryState.ORIGINAL_AND_COMPLETE
                if complete
                else IdentityRecoveryState.ORIGINAL
            )
        if complete:
            return IdentityRecoveryState.COMPLETE
        if truncate:
            partial = (
                measured.size < prepared.identity.size
                and cls._matches_stage_prefix(identity, stage, measured.size)
            )
            state = IdentityRecoveryState.POSSIBLE_INTERRUPTED_TRUNCATION
        else:
            partial = cls._matches_overwrite(
                identity, backup, stage, measured.size, prepared
            )
            state = IdentityRecoveryState.POSSIBLE_PARTIAL_REWRITE
        if partial:
            if ColdDatabaseBackup.measure(identity) != measured:
                raise MaintenanceError()
            return state
        return IdentityRecoveryState.UNRECOGNIZED

    @staticmethod
    def _verify_phase(
        phase: int,
        phases: tuple[MaintenancePhase, ...],
        location: OperationsRecoveryState,
        identity: IdentityRecoveryState,
    ) -> None:
        """Check placement around operations publication and identity rewriting."""
        publication = phases.index(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING)
        rewriting = phases.index(MaintenancePhase.IDENTITY_REWRITE_PENDING)
        if (
            (phase < publication and location is OperationsRecoveryState.PUBLISHED)
            or (phase > publication and location is OperationsRecoveryState.STAGED)
            or (
                phase < rewriting
                and identity
                not in (
                    IdentityRecoveryState.ORIGINAL,
                    IdentityRecoveryState.ORIGINAL_AND_COMPLETE,
                )
            )
            or (
                phase > rewriting
                and identity
                not in (
                    IdentityRecoveryState.COMPLETE,
                    IdentityRecoveryState.ORIGINAL_AND_COMPLETE,
                )
            )
        ):
            raise MaintenanceError()

    @staticmethod
    def _open(stack: ExitStack, path: Path) -> BinaryIO:
        checked_metadata(path)
        return stack.enter_context(path.open("rb"))

    @classmethod
    def _verify_sidecar_absence(cls, paths: tuple[Path, ...]) -> None:
        for path in paths:
            validate_private_path(path.parent)
            for suffix in ("-wal", "-shm", "-journal"):
                cls._require_absent(path.with_name(path.name + suffix))

    @staticmethod
    def _require_absent(path: Path) -> None:
        try:
            path.lstat()
        except FileNotFoundError:
            return
        raise MaintenanceError()

    @staticmethod
    def _matches_stage_prefix(identity: BinaryIO, stage: BinaryIO, size: int) -> bool:
        """Check that the shortened original object contains only staged bytes."""
        identity.seek(0)
        stage.seek(0)
        for offset in range(0, size, BACKUP_CHUNK_BYTES):
            length = min(BACKUP_CHUNK_BYTES, size - offset)
            observed = identity.read(length)
            replacement = stage.read(length)
            if len(observed) != length or len(replacement) != length:
                raise MaintenanceError()
            if observed != replacement:
                return False
        return True

    @staticmethod
    def _matches_overwrite(
        identity: BinaryIO,
        backup: BinaryIO,
        stage: BinaryIO,
        size: int,
        prepared: PreparedDatabases,
    ) -> bool:
        """Check whether one staged prefix plus the original suffix explains the bytes."""
        old_size, new_size = prepared.source.size, prepared.identity.size
        if not old_size <= size <= max(old_size, new_size):
            return False
        for handle in (identity, backup, stage):
            handle.seek(0)
        seen_stage = False
        reached_suffix = False
        for offset in range(0, size, BACKUP_CHUNK_BYTES):
            length = min(BACKUP_CHUNK_BYTES, size - offset)
            observed = identity.read(length)
            original = backup.read(length)
            replacement = stage.read(length)
            if len(observed) != length:
                raise MaintenanceError()
            if observed == original == replacement:
                continue
            for index, value in enumerate(observed):
                matches_original = index < len(original) and value == original[index]
                matches_stage = index < len(replacement) and value == replacement[index]
                if matches_original and matches_stage:
                    continue
                if matches_original:
                    reached_suffix = True
                elif not matches_stage or reached_suffix:
                    return False
                else:
                    seen_stage = True
        return seen_stage
