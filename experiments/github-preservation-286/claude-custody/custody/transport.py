"""Injected native boundary; no implementation exists in this block."""

from typing import Protocol
from uuid import UUID

from custody.models import (
    DirectoryObservation,
    StageObservation,
    StoreObservation,
    StoreRole,
)


class CustodyTransport(Protocol):
    """Acquire and hold custody handles, then report what those handles see.

    Required semantics for any future native implementation (all unproved):
    open the admitted state root once, then each store and the maintenance
    directory relative to held handles, refusing reparse points; create/hold an
    owned anchor named ANCHOR_NAME inside the directory before reporting it;
    acquire each main denying read/write sharing BEFORE inventorying its
    sidecars, opened relative to the same directory handle. Every call
    re-reads the held handles and re-resolves final paths; returning a cached
    report would make `confirm` meaningless.

    Error contract: domain failures raise OSError only (native errors, or
    CustodyTransportError for unsupported/uncertain results). Never return a
    fallback observation. Never delete or replace data.
    """

    def observe_store(self, store: StoreRole) -> StoreObservation:
        """Report the held store directory and its exact main/WAL/SHM state."""
        ...

    def observe_maintenance(self, operation_id: UUID) -> DirectoryObservation:
        """Report the held private `maintenance/<operation_id>` directory."""
        ...

    def observe_stage(self, store: StoreRole) -> StageObservation:
        """Report the held stage at its fixed name in the maintenance directory."""
        ...
