"""Bind sidecar identities before publication and observe them after interruption."""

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
    ArtifactMeasurement,
    MaintenancePhase,
    MaintenanceRecord,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    DIRECTORY_NAME,
    PREPARATION_MANIFEST_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    EmptySidecar,
    SidecarBinding,
    SidecarManifest,
    SidecarObservation,
    SidecarPlacement,
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    checked_metadata,
    publish_record,
    read_record,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
    WindowsFileRename,
)


class SidecarCustody:
    """Track only named reserved files under caller-held installation custody."""

    def __init__(self, journal: MaintenanceJournal) -> None:
        self.journal = journal

    def bind(self, operation_id: UUID, *, require_absent: bool = False) -> None:
        """Record existing sidecars and privately staged empty guards once.

        The caller has stopped both stores and excludes writers, mapping
        changes and name changes throughout. The caller creates and flushes each empty
        staged file privately before binding. No installed name is moved by
        this step. A fresh cold preparation requires every installed name to
        remain vacant.
        """
        try:
            record, directory = self._operation(operation_id)
            if record.phase is not MaintenancePhase.STAGED:
                raise MaintenanceError()
            fence = ProfileMarkerTransition(self.journal)
            fence.require_published(operation_id)
            destination = directory / SIDECAR_MANIFEST_NAME
            if self._metadata(destination) is not None:
                raise MaintenanceError()
            manifest = SidecarManifest(
                version=record.version,
                operation_id=record.operation_id,
                bindings=tuple(
                    self._bind_slot(directory, slot) for slot in SidecarSlot
                ),
            )
            if require_absent and any(
                binding.original is not None for binding in manifest.bindings
            ):
                raise MaintenanceError()
            if self.journal.read(operation_id) != record:
                raise MaintenanceError()
            fence.require_published(operation_id)
            publish_record(destination, manifest.model_dump_json(), replace=False)
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def observe(self, operation_id: UUID) -> SidecarObservation:
        """Report known locations under offline custody, without moving any files."""
        try:
            record, directory = self._operation(operation_id)
            path = directory / SIDECAR_MANIFEST_NAME
            payload = read_record(path)
            manifest = SidecarManifest.model_validate_json(payload)
            if (
                manifest.operation_id != record.operation_id
                or manifest.version != record.version
            ):
                raise MaintenanceError()
            placements = {
                binding.slot: self._observe_slot(directory, binding)
                for binding in manifest.bindings
            }
            if (
                self.journal.read(operation_id) != record
                or read_record(path) != payload
            ):
                raise MaintenanceError()
            return SidecarObservation(
                version=record.version,
                operation_id=record.operation_id,
                phase=record.phase,
                placements=placements,
            )
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def publish_guard(
        self, expected: MaintenanceRecord, slot: SidecarSlot, guard: BinaryIO
    ) -> MaintenanceRecord:
        """Publish one exact guard under continuous caller-held installation custody.

        The caller holds the database objects and affected directories against
        mutation or replacement. The guard has DELETE authority on its existing
        handle. A partial effect is left for explicit reconciliation.
        """
        try:
            before, after = slot.checkpoints()
            operation = expected.operation_id
            record, directory = self._operation(operation)
            path = directory / SIDECAR_MANIFEST_NAME
            payload = read_record(path)
            manifest = SidecarManifest.model_validate_json(payload)
            if (
                record != expected
                or record.phase is not before
                or manifest.operation_id != operation
                or manifest.version != record.version
            ):
                raise MaintenanceError()
            binding = next(item for item in manifest.bindings if item.slot is slot)
            staged = slot.staged(directory)
            installed = slot.installed(self.journal.root)
            archived = slot.archived(directory)
            validate_private_path(installed.parent)
            if (
                self._metadata(archived) is not None
                or self._metadata(slot.released(directory)) is not None
            ):
                raise MaintenanceError()
            self.require_held(staged, guard, binding.guard)
            self._require_publication(record, path, payload)

            with ExitStack() as held:
                original = None
                if binding.original is None:
                    if self._metadata(installed) is not None:
                        raise MaintenanceError()
                else:
                    original = held.enter_context(
                        WindowsFileAccess.open(installed, allow_rename=True)
                    )
                    self.require_held(installed, original, binding.original)
                    WindowsFileRename.move_without_replacement(original, archived)

                self._require_publication(record, path, payload)
                self.require_held(staged, guard, binding.guard)
                WindowsFileRename.move_without_replacement(guard, installed)
                self.require_held(installed, guard, binding.guard)
                if original is not None and binding.original is not None:
                    self.require_held(archived, original, binding.original)
                elif self._metadata(archived) is not None:
                    raise MaintenanceError()
                if self._metadata(slot.released(directory)) is not None:
                    raise MaintenanceError()
                self._require_publication(record, path, payload)
                return self.journal.advance(record, after)
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def recover_guard(
        self, expected: MaintenanceRecord, slot: SidecarSlot, guard: BinaryIO
    ) -> None:
        """Complete a recognized guard move under caller-held custody."""
        try:
            record, directory = self._operation(expected.operation_id)
            path = directory / SIDECAR_MANIFEST_NAME
            payload = read_record(path)
            manifest = SidecarManifest.model_validate_json(payload)
            if (
                record != expected
                or record.phase is not slot.checkpoints()[0]
                or manifest.operation_id != record.operation_id
                or manifest.version != record.version
            ):
                raise MaintenanceError()
            binding = next(item for item in manifest.bindings if item.slot is slot)
            installed = slot.installed(self.journal.root)
            self._require_publication(record, path, payload)
            placement = self._observe_slot(directory, binding)
            if placement is SidecarPlacement.VACANT:
                self.require_held(slot.staged(directory), guard, binding.guard)
                WindowsFileRename.move_without_replacement(guard, installed)
            elif placement is not SidecarPlacement.GUARD_LIVE:
                raise MaintenanceError()
            self.require_held(installed, guard, binding.guard)
            if (
                self._observe_slot(directory, binding)
                is not SidecarPlacement.GUARD_LIVE
            ):
                raise MaintenanceError()
            self._require_publication(record, path, payload)
        except (OSError, PrivateStateError, ValidationError):
            raise MaintenanceError() from None

    def _require_publication(
        self, record: MaintenanceRecord, manifest_path: Path, payload: bytes
    ) -> None:
        ProfileMarkerTransition(self.journal).require_published(record.operation_id)
        if (
            self.journal.read(record.operation_id) != record
            or read_record(manifest_path) != payload
        ):
            raise MaintenanceError()

    @staticmethod
    def require_held(
        path: Path, handle: BinaryIO, expected: EmptySidecar | ArtifactMeasurement
    ) -> None:
        """Require the bound sidecar at its original handle and expected name."""
        checked_file(path, handle)
        info = os.fstat(handle.fileno())
        if (info.st_dev, info.st_ino) != (expected.device, expected.inode):
            raise MaintenanceError()
        if isinstance(expected, EmptySidecar):
            if info.st_size:
                raise MaintenanceError()
        elif ColdDatabaseBackup.measure(handle) != expected:
            raise MaintenanceError()

    def _operation(self, operation_id: UUID) -> tuple[MaintenanceRecord, Path]:
        record = self.journal.read(operation_id)
        if record.phase in (MaintenancePhase.INTENT, MaintenancePhase.BACKED_UP):
            raise MaintenanceError()
        directory = self.journal.root / DIRECTORY_NAME / str(operation_id)
        prepared = PreparedDatabases.model_validate_json(
            read_record(directory / PREPARATION_MANIFEST_NAME)
        )
        if (
            prepared.operation_id != record.operation_id
            or prepared.version != record.version
        ):
            raise MaintenanceError()
        return record, directory

    def _bind_slot(self, directory: Path, slot: SidecarSlot) -> SidecarBinding:
        installed = slot.installed(self.journal.root)
        validate_private_path(installed.parent)
        if any(
            self._metadata(path) is not None
            for path in (slot.archived(directory), slot.released(directory))
        ):
            raise MaintenanceError()
        guard_path = slot.staged(directory)
        guard = self._measure(guard_path, checked_metadata(guard_path))
        if (
            not isinstance(guard, EmptySidecar)
            or guard.device != installed.parent.stat().st_dev
        ):
            raise MaintenanceError()
        present = self._metadata(installed)
        if present is not None and present.st_dev != guard.device:
            raise MaintenanceError()
        original = self._measure(installed, present) if present is not None else None
        return SidecarBinding(slot=slot, original=original, guard=guard)

    def _observe_slot(
        self, directory: Path, binding: SidecarBinding
    ) -> SidecarPlacement:
        slot = binding.slot
        installed = slot.installed(self.journal.root)
        validate_private_path(installed.parent)
        original, guard = binding.original, binding.guard
        live = self._at(installed, original, guard)
        archived = self._at(slot.archived(directory), original)
        staged = self._at(slot.staged(directory), guard)
        released = self._at(slot.released(directory), guard)
        if original is not None and (live == original) == (archived == original):
            raise MaintenanceError()
        if sum(item == guard for item in (live, staged, released)) != 1:
            raise MaintenanceError()
        if live == guard:
            return SidecarPlacement.GUARD_LIVE
        if released == guard:
            if live is not None:
                raise MaintenanceError()
            return SidecarPlacement.GUARD_RELEASED
        if live is not None:
            return SidecarPlacement.ORIGINAL_LIVE
        return SidecarPlacement.VACANT

    @classmethod
    def _at(
        cls, path: Path, *allowed: ArtifactMeasurement | EmptySidecar | None
    ) -> ArtifactMeasurement | EmptySidecar | None:
        """Verify contents only after the name's exact identity was recognized."""
        seen = cls._metadata(path)
        if seen is None:
            return None
        for expected in allowed:
            if expected is not None and (seen.st_dev, seen.st_ino) == (
                expected.device,
                expected.inode,
            ):
                if cls._measure(path, seen) == expected:
                    return expected
                break
        raise MaintenanceError()

    @staticmethod
    def _metadata(path: Path) -> os.stat_result | None:
        try:
            return checked_metadata(path)
        except FileNotFoundError:
            return None

    @staticmethod
    def _measure(
        path: Path, seen: os.stat_result
    ) -> ArtifactMeasurement | EmptySidecar:
        if not seen.st_size:
            return EmptySidecar(device=seen.st_dev, inode=seen.st_ino)
        measured = ColdDatabaseBackup.measure_named(path)
        if (measured.device, measured.inode, measured.size) != (
            seen.st_dev,
            seen.st_ino,
            seen.st_size,
        ):
            raise MaintenanceError()
        return measured
