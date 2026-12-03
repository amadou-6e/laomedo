"""In-memory transport double; touches no filesystem."""

from uuid import UUID

from custody.models import (
    DirectoryObservation,
    StageObservation,
    StoreObservation,
    StoreRole,
)


class FakeTransport:
    """Return configured observations or raise a configured exception; log calls."""

    def __init__(
        self, stores, maintenance, stages=None, failure=None, stage_failure=None
    ) -> None:
        """Retain synthetic observations keyed by StoreRole."""
        self.stores = dict(stores)
        self.maintenance = maintenance
        self.stages = dict(stages or {})
        self.failure = failure
        self.stage_failure = stage_failure
        self.calls = []

    def observe_store(self, store: StoreRole) -> StoreObservation:
        """Return the configured store observation."""
        self.calls.append(("store", store))
        self._fail()
        return self.stores[store]

    def observe_maintenance(self, operation_id: UUID) -> DirectoryObservation:
        """Return the configured maintenance observation."""
        self.calls.append(("maintenance", operation_id))
        self._fail()
        return self.maintenance

    def observe_stage(self, store: StoreRole) -> StageObservation:
        """Return the configured stage observation."""
        self.calls.append(("stage", store))
        self._fail()
        if self.stage_failure is not None:
            raise self.stage_failure
        return self.stages[store]

    def _fail(self) -> None:
        """Raise the configured exception, if any."""
        if self.failure is not None:
            raise self.failure
