"""In-memory transport double; touches no filesystem."""

from uuid import UUID

from custody.models import DirectoryObservation, StoreObservation, StoreRole


class FakeTransport:
    """Return configured observations or raise a configured OSError; log calls."""

    def __init__(self, stores, maintenance, failure: OSError | None = None) -> None:
        """Retain synthetic observations keyed by StoreRole."""
        self.stores = dict(stores)
        self.maintenance = maintenance
        self.failure = failure
        self.calls = []

    def observe_store(self, store: StoreRole) -> StoreObservation:
        """Return the configured store observation."""
        self.calls.append(store)
        if self.failure is not None:
            raise self.failure
        return self.stores[store]

    def observe_maintenance(self, operation_id: UUID) -> DirectoryObservation:
        """Return the configured maintenance observation."""
        self.calls.append(operation_id)
        if self.failure is not None:
            raise self.failure
        return self.maintenance
