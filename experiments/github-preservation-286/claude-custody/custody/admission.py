"""Admit, re-confirm and plan filesystem custody through an injected transport."""

from uuid import UUID

from pydantic import ValidationError

from custody.errors import CustodyRefused
from custody.models import (
    CustodyManifest,
    JournalPhase,
    PublicationStep,
    StoreRole,
)
from custody.transport import CustodyTransport


class CustodyAdmission:
    """Turn transport reports into one admitted manifest, plan or refusal.

    Translates only the transport domain (OSError, including
    CustodyTransportError) and invalid observations (ValidationError). Other
    exceptions are defects and propagate deliberately; the pending journal
    still blocks startup, and the future CLI boundary owns presentation.
    """

    def __init__(self, transport: CustodyTransport) -> None:
        """Retain the transport; construction performs no IO."""
        self.transport = transport

    def admit(self, operation_id: UUID) -> CustodyManifest:
        """Observe source first, then destination and maintenance."""
        try:
            return CustodyManifest(
                operation_id=operation_id,
                identity=self.transport.observe_store(StoreRole.IDENTITY),
                operations=self.transport.observe_store(StoreRole.OPERATIONS),
                maintenance=self.transport.observe_maintenance(operation_id),
            )
        except (OSError, ValidationError):
            raise CustodyRefused() from None

    def confirm(self, manifest: CustodyManifest) -> None:
        """Require a new re-observation equal to the manifest; only before step one."""
        manifest.confirm(self.admit(manifest.operation_id))

    def plan(
        self,
        manifest: CustodyManifest,
        operation_id: UUID,
        journal_phase: JournalPhase,
    ) -> tuple[PublicationStep, ...]:
        """Describe publication from the bound STAGED journal after re-confirmation.

        On extraction the operation and phase come from MaintenanceRecord. The
        result describes required effects; it does not authorize them.
        """
        if operation_id != manifest.operation_id:
            raise CustodyRefused()
        if journal_phase is not JournalPhase.STAGED:
            raise CustodyRefused()
        self.confirm(manifest)
        try:
            identity_stage = self.transport.observe_stage(StoreRole.IDENTITY)
            operations_stage = self.transport.observe_stage(StoreRole.OPERATIONS)
        except (OSError, ValidationError):
            raise CustodyRefused() from None
        return manifest.publication_plan(
            identity_stage, operations_stage, journal_phase
        )
