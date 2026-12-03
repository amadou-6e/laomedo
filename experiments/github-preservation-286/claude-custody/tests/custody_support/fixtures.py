"""Pure observation and transport fixtures; no IO."""

from custody.models import JournalPhase, StoreRole
from tests.custody_support.fake_transport import FakeTransport
from tests.custody_support.observations import (
    destination_store,
    maintenance,
    manifest,
    source_store,
    stage,
)


def plan(wal=True, shm=True):
    """Plan over the standard synthetic manifest and stages 40/41."""
    return manifest(wal, shm).publication_plan(
        stage(StoreRole.IDENTITY, 40),
        stage(StoreRole.OPERATIONS, 41),
        JournalPhase.STAGED,
    )


def transport(**changes) -> FakeTransport:
    """Transport reporting the standard admissible observations and stages."""
    values = dict(
        stores={
            StoreRole.IDENTITY: source_store(),
            StoreRole.OPERATIONS: destination_store(),
        },
        maintenance=maintenance(),
        stages={
            StoreRole.IDENTITY: stage(StoreRole.IDENTITY, 40),
            StoreRole.OPERATIONS: stage(StoreRole.OPERATIONS, 41),
        },
    )
    values.update(changes)
    return FakeTransport(**values)
