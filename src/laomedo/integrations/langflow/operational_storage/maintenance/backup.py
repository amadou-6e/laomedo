"""Verify an opaque backup of an already admitted cold SQLite main file."""

import os
import stat
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    ArtifactMeasurement,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_CHUNK_BYTES,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    checked_metadata,
)


class ColdDatabaseBackup:
    """Copy and verify a cold main file while caller-owned exclusion remains held."""

    @classmethod
    def copy(cls, source: BinaryIO, destination: BinaryIO) -> int:
        """Return the verified byte count; keep either file open on all outcomes."""
        try:
            original = cls._metadata(source)
            empty = cls._metadata(destination)
            if (
                os.path.samestat(original, empty)
                or empty.st_size
                or original.st_size <= 0
                or source.writable()
                or not destination.readable()
                or not destination.writable()
            ):
                raise MaintenanceError()
            source.seek(0)
            destination.seek(0)
            remaining = original.st_size
            while remaining:
                size = min(remaining, BACKUP_CHUNK_BYTES)
                chunk = source.read(size)
                if (
                    type(chunk) is not bytes
                    or len(chunk) != size
                    or destination.write(chunk) != size
                ):
                    raise MaintenanceError()
                remaining -= size
            destination.flush()
            os.fsync(destination.fileno())
            cls._verify_bytes(source, destination, original.st_size)
            current = cls._metadata(source)
            backup = cls._metadata(destination)
            if (
                not os.path.samestat(original, current)
                or current.st_size != original.st_size
                or current.st_mtime_ns != original.st_mtime_ns
                or not os.path.samestat(empty, backup)
                or backup.st_size != original.st_size
            ):
                raise MaintenanceError()
        except MaintenanceError:
            raise
        except (OSError, TypeError, ValueError):
            raise MaintenanceError() from None
        return original.st_size

    @staticmethod
    def _metadata(handle: BinaryIO) -> os.stat_result:
        """Require a regular, unaliased file at the already-held handle."""
        metadata = os.fstat(handle.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise MaintenanceError()
        return metadata

    @classmethod
    def measure(cls, handle: BinaryIO) -> ArtifactMeasurement:
        """Privately bind byte contents and file identity at a held handle."""
        before = cls._metadata(handle)
        handle.seek(0)
        digest = sha256()
        size = 0
        for chunk in iter(lambda: handle.read(BACKUP_CHUNK_BYTES), b""):
            digest.update(chunk)
            size += len(chunk)
        after = cls._metadata(handle)
        if (
            not os.path.samestat(before, after)
            or before.st_size != size
            or after.st_size != size
            or not size
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            raise MaintenanceError()
        return ArtifactMeasurement(
            device=after.st_dev,
            inode=after.st_ino,
            size=size,
            sha256=digest.hexdigest(),
        )

    @classmethod
    def measure_named(cls, path: Path) -> ArtifactMeasurement:
        """Bind a private regular file without following redirects or reporting bytes."""
        checked_metadata(path)
        with path.open("rb") as handle:
            checked_file(path, handle)
            measured = cls.measure(handle)
            checked_file(path, handle)
            return measured

    @staticmethod
    def _verify_bytes(source: BinaryIO, destination: BinaryIO, size: int) -> None:
        """Read both held files back and require exact length and contents."""
        source.seek(0)
        destination.seek(0)
        remaining = size
        while remaining:
            length = min(remaining, BACKUP_CHUNK_BYTES)
            expected = source.read(length)
            if len(expected) != length or destination.read(length) != expected:
                raise MaintenanceError()
            remaining -= length
        if source.read(1) or destination.read(1):
            raise MaintenanceError()
