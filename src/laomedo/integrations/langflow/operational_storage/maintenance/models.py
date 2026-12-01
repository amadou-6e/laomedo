"""Canonical nonsecret intent and ordered preservation checkpoints."""

from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)


class MaintenancePhase(str, Enum):
    """Ordered observed checkpoints; none independently authorizes database effects."""

    INTENT = "intent"
    BACKED_UP = "backed_up"
    STAGED = "staged"
    OPERATIONS_WAL_ARCHIVED = "operations_wal_archived"
    OPERATIONS_SHM_ARCHIVED = "operations_shm_archived"
    OPERATIONS_PUBLISHED = "operations_published"
    IDENTITY_WAL_ARCHIVED = "identity_wal_archived"
    IDENTITY_SHM_ARCHIVED = "identity_shm_archived"
    IDENTITY_PUBLISHED = "identity_published"
    VERIFIED = "verified"
    COMPLETED = "completed"


class MaintenanceIntent(BaseModel):
    """Identify one operation without paths, row data or credential authority."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    version: Literal[1] = Field(
        default=1, description="Fixed journal protocol version."
    )
    operation_id: UUID = Field(
        description="Exact offline operation UUID, never a user ID."
    )


class MaintenanceRecord(MaintenanceIntent):
    """One reported checkpoint; completion does not clear the startup marker."""

    phase: MaintenancePhase = Field(
        description="Last explicitly recorded ordered checkpoint."
    )

    def advance(self, phase: MaintenancePhase) -> "MaintenanceRecord":
        """Produce only the immediate successor; reject repeats, jumps and completion."""
        phases = tuple(MaintenancePhase)
        index = phases.index(self.phase) + 1
        if index == len(phases) or phases[index] != phase:
            raise MaintenanceError()
        return MaintenanceRecord(operation_id=self.operation_id, phase=phase)
