"""Operation-bound measurements and recognized SQLite sidecar locations."""

from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    ArtifactMeasurement,
    MaintenanceIntent,
    MaintenancePhase,
    MaintenanceRecord,
)


class SidecarSlot(str, Enum):
    """Fixed names for the operations and identity database sidecars."""

    OPERATIONS_WAL = "operations-wal"
    OPERATIONS_SHM = "operations-shm"
    OPERATIONS_JOURNAL = "operations-journal"
    IDENTITY_WAL = "identity-wal"
    IDENTITY_SHM = "identity-shm"
    IDENTITY_JOURNAL = "identity-journal"

    def checkpoints(self) -> tuple[MaintenancePhase, MaintenancePhase]:
        """Return the two ordered journal phases around this guard's move."""
        return SIDECAR_CHECKPOINTS[self]

    def installed(self, root: Path) -> Path:
        store, suffix = self.value.split("-", 1)
        folder = "langflow" if store == "identity" else "operations"
        return root / folder / f"flow.db-{suffix}"

    def archived(self, directory: Path) -> Path:
        return directory / f"{self.value}.original"

    def staged(self, directory: Path) -> Path:
        return directory / f"{self.value}.guard"

    def released(self, directory: Path) -> Path:
        return directory / f"{self.value}.released"


SIDECAR_CHECKPOINTS = {
    SidecarSlot.OPERATIONS_WAL: (
        MaintenancePhase.STAGED,
        MaintenancePhase.OPERATIONS_WAL_ARCHIVED,
    ),
    SidecarSlot.OPERATIONS_SHM: (
        MaintenancePhase.OPERATIONS_WAL_ARCHIVED,
        MaintenancePhase.OPERATIONS_SHM_ARCHIVED,
    ),
    SidecarSlot.OPERATIONS_JOURNAL: (
        MaintenancePhase.OPERATIONS_SHM_ARCHIVED,
        MaintenancePhase.OPERATIONS_ROLLBACK_JOURNAL_ARCHIVED,
    ),
    SidecarSlot.IDENTITY_WAL: (
        MaintenancePhase.OPERATIONS_PUBLISHED,
        MaintenancePhase.IDENTITY_WAL_ARCHIVED,
    ),
    SidecarSlot.IDENTITY_SHM: (
        MaintenancePhase.IDENTITY_WAL_ARCHIVED,
        MaintenancePhase.IDENTITY_SHM_ARCHIVED,
    ),
    SidecarSlot.IDENTITY_JOURNAL: (
        MaintenancePhase.IDENTITY_SHM_ARCHIVED,
        MaintenancePhase.IDENTITY_ROLLBACK_JOURNAL_ARCHIVED,
    ),
}


class EmptySidecar(BaseModel):
    """A regular empty sidecar identified by its device and file ID."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    device: int = Field(ge=0, repr=False)
    inode: int = Field(gt=0, repr=False)


class SidecarBinding(BaseModel):
    """The original sidecar and the fresh guard for one fixed installed name."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    slot: SidecarSlot
    original: ArtifactMeasurement | EmptySidecar | None = Field(repr=False)
    guard: EmptySidecar = Field(repr=False)


class SidecarManifest(MaintenanceIntent):
    """Bind the preceding sidecars and guards to the exact pending operation."""

    bindings: tuple[SidecarBinding, ...] = Field(repr=False)

    @model_validator(mode="after")
    def verify_bindings(self) -> "SidecarManifest":
        if tuple(binding.slot for binding in self.bindings) != tuple(SidecarSlot):
            raise ValueError("maintenance_sidecar_manifest_invalid")
        artifacts = tuple(
            item
            for binding in self.bindings
            for item in (binding.original, binding.guard)
            if item is not None
        )
        if len({(item.device, item.inode) for item in artifacts}) != len(artifacts):
            raise ValueError("maintenance_sidecar_manifest_invalid")
        return self


class SidecarPlacement(str, Enum):
    """Recognized physical placement, without permission to act on it."""

    ORIGINAL_LIVE = "original_live"
    VACANT = "vacant"
    GUARD_LIVE = "guard_live"
    GUARD_RELEASED = "guard_released"


class SidecarObservation(MaintenanceRecord):
    """An operation's current sidecar placements without IDs or digests."""

    placements: dict[SidecarSlot, SidecarPlacement]


class GuardReleaseIntent(MaintenanceRecord):
    """Private bindings written before the first verified guard can be moved."""

    phase: Literal[MaintenancePhase.IDENTITY_REWRITTEN]
    preparation_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    sidecar_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    origin_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
