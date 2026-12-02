"""Injected native boundary; no implementation exists in this block."""

from typing import Protocol
from uuid import UUID

from custody.models import DirectoryObservation, StoreObservation, StoreRole


class CustodyTransport(Protocol):
    """Acquire and hold custody handles, then report what those handles see.

    Required semantics for any future native implementation (all unproved):
    open the admitted state root once, then each store and the maintenance
    directory relative to held handles, refusing reparse points; create/hold an
    owned anchor before the directory is reported; acquire each main denying
    read/write sharing BEFORE inventorying its sidecars, opened relative to the
    same directory handle. Repeated calls re-observe the same held handles and
    re-resolve final paths. Unsupported or uncertain results raise OSError,
    never a fallback observation. A transport never deletes or replaces data.
    """

    def observe_store(self, store: StoreRole) -> StoreObservation:
        """Report the held store directory and its exact main/WAL/SHM state."""
        ...

    def observe_maintenance(self, operation_id: UUID) -> DirectoryObservation:
        """Report the held private `maintenance/<operation_id>` directory."""
        ...
