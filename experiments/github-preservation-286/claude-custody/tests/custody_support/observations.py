"""Synthetic custody observations; identities are numbers, never real objects."""

from uuid import UUID

from custody.models import (
    ArtifactObservation,
    ArtifactRole,
    CustodyManifest,
    DirectoryObservation,
    FileIdentity,
    StoreObservation,
    StoreRole,
)

OPERATION_ID = UUID("00000000-0000-4000-8000-000000000286")


def identity(number: int, volume: int = 7) -> FileIdentity:
    """Distinct synthetic 128-bit identity."""
    return FileIdentity(volume=volume, file_id=f"{number:032x}")


def directory(number: int, **changes) -> DirectoryObservation:
    """Held anchored directory; anchor uses number + 1000."""
    values = dict(
        identity=identity(number),
        reparse=False,
        local_fixed_ntfs=True,
        final_path_matches=True,
        delete_sharing_denied=True,
        anchor=identity(number + 1000),
        anchor_exclusive=True,
    )
    values.update(changes)
    return DirectoryObservation(**values)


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
        directory=directory(10),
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
        directory=directory(20),
        artifacts=tuple(absent(role) for role in ArtifactRole),
    )


def manifest(wal: bool = True, shm: bool = True) -> CustodyManifest:
    """Admissible manifest over synthetic observations."""
    return CustodyManifest(
        operation_id=OPERATION_ID,
        identity=source_store(wal, shm),
        operations=destination_store(),
        maintenance=directory(30),
    )
