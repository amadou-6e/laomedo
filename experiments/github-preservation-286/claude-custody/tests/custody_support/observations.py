"""Synthetic custody observations; identities are numbers, never real objects."""

from uuid import UUID

from custody.models import (
    ArtifactObservation,
    ArtifactRole,
    CustodyManifest,
    DirectoryObservation,
    FileIdentity,
    PublicationRecord,
    StageObservation,
    StoreObservation,
    StoreRole,
)
from custody.settings import ANCHOR_NAME

OPERATION_ID = UUID("abcdef00-0000-4000-8000-000000000286")


def identity(number: int, volume: int = 7) -> FileIdentity:
    """Distinct synthetic 128-bit identity."""
    return FileIdentity(volume=volume, file_id=f"{number:032x}")


def directory(number: int, name: str, **changes) -> DirectoryObservation:
    """Held directory anchored in place; anchor uses number + 1000."""
    values = dict(
        identity=identity(number),
        name=name,
        reparse=False,
        local_fixed_ntfs=True,
        final_path_matches=True,
        delete_sharing_denied=True,
        anchor=identity(number + 1000),
        anchor_parent=identity(number),
        anchor_name=ANCHOR_NAME,
        anchor_exclusive=True,
    )
    values.update(changes)
    return DirectoryObservation(**values)


def maintenance(
    number: int = 30, name: str = str(OPERATION_ID), **changes
) -> DirectoryObservation:
    """Held `maintenance/<OPERATION_ID>` directory."""
    return directory(number, name, **changes)


def present(role: ArtifactRole, number: int, volume: int = 7) -> ArtifactObservation:
    """Held, unaliased regular artifact."""
    return ArtifactObservation(
        role=role,
        identity=identity(number, volume),
        regular=True,
        links=1,
        exclusive=True,
    )


def absent(role: ArtifactRole) -> ArtifactObservation:
    """Explicitly absent artifact."""
    return ArtifactObservation(role=role, identity=None)


def source_store(wal: bool = True, shm: bool = True) -> StoreObservation:
    """Identity source with a present main and selected sidecars."""
    return StoreObservation(
        store=StoreRole.IDENTITY,
        directory=directory(10, StoreRole.IDENTITY.directory_name()),
        artifacts=(
            present(ArtifactRole.MAIN, 11),
            present(ArtifactRole.WAL, 12) if wal else absent(ArtifactRole.WAL),
            present(ArtifactRole.SHM, 13) if shm else absent(ArtifactRole.SHM),
        ),
    )


def destination_store() -> StoreObservation:
    """Empty operations destination."""
    return StoreObservation(
        store=StoreRole.OPERATIONS,
        directory=directory(20, StoreRole.OPERATIONS.directory_name()),
        artifacts=tuple(absent(role) for role in ArtifactRole),
    )


def manifest(wal: bool = True, shm: bool = True) -> CustodyManifest:
    """Admissible manifest over synthetic observations."""
    return CustodyManifest(
        operation_id=OPERATION_ID,
        identity=source_store(wal, shm),
        operations=destination_store(),
        maintenance=maintenance(),
    )


def stage(store: StoreRole, number: int, **changes) -> StageObservation:
    """Held stage at its fixed name inside the maintenance directory (30)."""
    values = dict(
        store=store,
        identity=identity(number),
        parent=identity(30),
        name=store.stage_name(),
        regular=True,
        reparse=False,
        links=1,
        exclusive=True,
    )
    values.update(changes)
    return StageObservation(**values)


def publication_record(
    wal: bool = True, shm: bool = True, **changes
) -> PublicationRecord:
    """Record over manifest(wal, shm), stages 40/41 and record identity 50."""
    values = dict(
        version=2,
        operation_id=OPERATION_ID,
        manifest=manifest(wal, shm),
        identity_stage=stage(StoreRole.IDENTITY, 40),
        operations_stage=stage(StoreRole.OPERATIONS, 41),
        record_identity=identity(50),
    )
    values.update(changes)
    return PublicationRecord(**values)


def optional_identity(number):
    """Synthetic identity for a literal table entry; None stays absent."""
    return None if number is None else identity(number)
