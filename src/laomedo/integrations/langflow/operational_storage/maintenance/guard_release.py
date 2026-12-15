"""Verify exact stopped-state evidence before an operator can consider release."""

from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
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
    ArtifactMeasurement,
    MaintenancePhase,
    MaintenanceRecord,
    PreparationOrigin,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    GUARD_RELEASE_INTENT_NAME,
    IDENTITY_STAGE_NAME,
    PREPARATION_MANIFEST_NAME,
    SIDECAR_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    GuardReleaseIntent,
    SidecarManifest,
    SidecarObservation,
    SidecarPlacement,
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    publish_record,
    read_record,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
    WindowsFileRename,
)


class GuardRelease:
    """Record and observe release eligibility under caller-held cold custody."""

    def __init__(self, journal: MaintenanceJournal) -> None:
        self.journal = journal

    def record(
        self, operation_id: UUID, identity: BinaryIO, operations: BinaryIO
    ) -> None:
        """Bind the verified pair before release without moving a guard."""
        try:
            intent, observed = self._evidence(operation_id, identity, operations)
            if set(observed.placements.values()) != {SidecarPlacement.GUARD_LIVE}:
                raise MaintenanceError()
            publish_record(
                self._directory(operation_id) / GUARD_RELEASE_INTENT_NAME,
                intent.model_dump_json(),
                replace=False,
            )
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def observe(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        operations: BinaryIO,
        *,
        phase: MaintenancePhase = MaintenancePhase.IDENTITY_REWRITTEN,
    ) -> SidecarObservation:
        """Read a partial release without granting authority, replaying, or clearing intent."""
        try:
            if phase not in (
                MaintenancePhase.IDENTITY_REWRITTEN,
                MaintenancePhase.VERIFIED,
                MaintenancePhase.COMPLETED,
            ):
                raise MaintenanceError()
            self.journal.read(operation_id)
            path = self._directory(operation_id) / GUARD_RELEASE_INTENT_NAME
            payload = read_record(path)
            recorded = GuardReleaseIntent.model_validate_json(payload)
            current, observed = self._evidence(
                operation_id,
                identity,
                operations,
                phase=phase,
            )
            if recorded != current or read_record(path) != payload:
                raise MaintenanceError()
            return observed
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def release_all(
        self,
        expected: MaintenanceRecord,
        identity: BinaryIO,
        operations: BinaryIO,
        guards: Mapping[SidecarSlot, BinaryIO],
        *,
        resume: bool = False,
    ) -> None:
        """Release a fresh set or resume only an explicitly selected, recorded release."""
        try:
            operation = expected.operation_id
            if (
                expected.phase is not MaintenancePhase.IDENTITY_REWRITTEN
                or set(guards) != set(SidecarSlot)
                or self.journal.read(operation) != expected
            ):
                raise MaintenanceError()
            directory = self._directory(operation)
            manifest_path = directory / SIDECAR_MANIFEST_NAME
            manifest_bytes = read_record(manifest_path)
            manifest = SidecarManifest.model_validate_json(manifest_bytes)
            intent_path = directory / GUARD_RELEASE_INTENT_NAME
            if not resume:
                for binding in manifest.bindings:
                    slot = binding.slot
                    SidecarCustody.require_held(
                        slot.installed(self.journal.root), guards[slot], binding.guard
                    )
                self.record(operation, identity, operations)
            with WindowsFileAccess.open(intent_path, allow_readers=True):
                first = self.observe(operation, identity, operations)
                if (
                    not resume
                    and set(first.placements.values()) != {SidecarPlacement.GUARD_LIVE}
                ) or read_record(manifest_path) != manifest_bytes:
                    raise MaintenanceError()
                for binding in manifest.bindings:
                    slot = binding.slot
                    path = (
                        slot.released(directory)
                        if first.placements[slot] is SidecarPlacement.GUARD_RELEASED
                        else slot.installed(self.journal.root)
                    )
                    SidecarCustody.require_held(path, guards[slot], binding.guard)
                for binding in manifest.bindings:
                    slot = binding.slot
                    if first.placements[slot] is SidecarPlacement.GUARD_RELEASED:
                        continue
                    handle = guards[slot]
                    live = slot.installed(self.journal.root)
                    destination = slot.released(directory)
                    SidecarCustody.require_held(live, handle, binding.guard)
                    if self.journal.read(operation) != expected:
                        raise MaintenanceError()
                    WindowsFileRename.move_without_replacement(handle, destination)
                    SidecarCustody.require_held(destination, handle, binding.guard)
                last = self.observe(operation, identity, operations)
                if set(last.placements.values()) != {SidecarPlacement.GUARD_RELEASED}:
                    raise MaintenanceError()
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def _evidence(
        self,
        operation_id: UUID,
        identity: BinaryIO,
        operations: BinaryIO,
        *,
        phase: MaintenancePhase = MaintenancePhase.IDENTITY_REWRITTEN,
    ) -> tuple[GuardReleaseIntent, SidecarObservation]:
        record = self.journal.read(operation_id)
        if record.phase is not phase:
            raise MaintenanceError()
        directory = self._directory(operation_id)
        prepared_path = directory / PREPARATION_MANIFEST_NAME
        sidecar_path = directory / SIDECAR_MANIFEST_NAME
        origin_path = directory / PREPARATION_ORIGIN_NAME
        prepared_payload = read_record(prepared_path)
        sidecar_payload = read_record(sidecar_path)
        origin_payload = read_record(origin_path)
        prepared = PreparedDatabases.model_validate_json(prepared_payload)
        origin = PreparationOrigin.model_validate_json(origin_payload)
        if (
            prepared.operation_id != record.operation_id
            or prepared.version != record.version
            or not origin.matches_preparation(prepared)
        ):
            raise MaintenanceError()
        ProfileMarkerTransition(self.journal).require_published(operation_id)
        observed = SidecarCustody(self.journal).observe(operation_id)
        if not set(observed.placements.values()) <= {
            SidecarPlacement.GUARD_LIVE,
            SidecarPlacement.GUARD_RELEASED,
        }:
            raise MaintenanceError()

        identity_path = self.journal.root / "langflow" / "flow.db"
        operations_path = self.journal.root / "operations" / "flow.db"
        current = self._measure_held(identity_path, identity)
        expected = prepared.identity
        if (
            (current.device, current.inode)
            != (prepared.source.device, prepared.source.inode)
            or (current.size, current.sha256) != (expected.size, expected.sha256)
            or self._measure_held(operations_path, operations) != prepared.operations
            or ColdDatabaseBackup.measure_named(directory / IDENTITY_STAGE_NAME)
            != expected
            or ColdDatabaseBackup.measure_named(directory / BACKUP_NAME)
            != prepared.backup
            or ColdDatabaseBackup.measure_named(identity_path.with_name("secret_key"))
            != origin.signing_key
            or self.journal.read(operation_id) != record
            or read_record(prepared_path) != prepared_payload
            or read_record(sidecar_path) != sidecar_payload
            or read_record(origin_path) != origin_payload
        ):
            raise MaintenanceError()
        return (
            GuardReleaseIntent(
                version=record.version,
                operation_id=record.operation_id,
                phase=MaintenancePhase.IDENTITY_REWRITTEN,
                preparation_sha256=sha256(prepared_payload).hexdigest(),
                sidecar_sha256=sha256(sidecar_payload).hexdigest(),
                origin_sha256=sha256(origin_payload).hexdigest(),
            ),
            observed,
        )

    def _directory(self, operation_id: UUID) -> Path:
        return self.journal.root / DIRECTORY_NAME / str(operation_id)

    @staticmethod
    def _measure_held(path: Path, handle: BinaryIO) -> ArtifactMeasurement:
        if handle.writable():
            raise MaintenanceError()
        checked_file(path, handle)
        result = ColdDatabaseBackup.measure(handle)
        checked_file(path, handle)
        return result
