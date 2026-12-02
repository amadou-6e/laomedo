"""Admit and re-confirm filesystem custody through an injected transport."""

from uuid import UUID

from pydantic import ValidationError

from custody.errors import CustodyRefused
from custody.models import CustodyManifest, StoreRole
from custody.transport import CustodyTransport


class CustodyAdmission:
    """Turn held-handle observations into one admitted manifest or a refusal."""

    def __init__(self, transport: CustodyTransport) -> None:
        """Retain the transport; construction performs no IO."""
        self.transport = transport

    def admit(self, operation_id: UUID) -> CustodyManifest:
        """Observe source first, then destination and maintenance; refuse any doubt."""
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
        """Re-observe immediately before publication; any difference refuses."""
        manifest.confirm(self.admit(manifest.operation_id))
