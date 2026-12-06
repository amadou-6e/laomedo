"""The COPY-only runtime build context writer (stdlib PAX, fixed metadata)."""

import hashlib
import io
import os
import tarfile
from pathlib import Path
from catalog.models import FileDigest

from native_runtime.errors import RuntimeFailure
from native_runtime.settings import (
    CHUNK_BYTES,
    CONTEXT_BYTES_MAX,
    CONTEXT_MEMBER_BYTES_MAX,
    CONTEXT_MEMBERS_MAX,
    DOCKERFILE_NAME,
)


class RuntimeContext:
    """One new tar: `Dockerfile`, `prefix/<install path>`, `catalog/<harness file>`."""

    def __init__(self, path: Path) -> None:
        """Bind the new output path; no I/O."""
        self.path = Path(path)
        self.handle = None
        self.archive: tarfile.TarFile | None = None
        self.written = 0
        self.members = 0
        self.names: set[str] = set()

    def __enter__(self) -> "RuntimeContext":
        """Create the tar exclusively with the stdlib PAX writer."""
        try:
            self.handle = open(self.path, "xb")
            self.archive = tarfile.open(
                fileobj=self.handle, mode="w", format=tarfile.PAX_FORMAT
            )
        except OSError:
            raise RuntimeFailure("context_failed") from None
        return self

    def __exit__(self, *details) -> None:
        """Close; while another failure propagates, best effort and never replacing it."""
        if details[0] is not None:
            for close in (
                getattr(self.archive, "close", None),
                getattr(self.handle, "close", None),
            ):
                try:
                    if close is not None:
                        close()
                except Exception:
                    pass
            return
        try:
            self.archive.close()
            self.handle.flush()
            os.fsync(self.handle.fileno())
            self.handle.close()
        except OSError:
            raise RuntimeFailure("context_failed") from None

    def add(self, name: str, data: bytes, mode: int) -> None:
        """One regular member: allowed root, fixed owner/mtime, within every bound."""
        self.written += len(data)
        self.members += 1
        if (
            not (name == DOCKERFILE_NAME or name.startswith(("prefix/", "catalog/")))
            or not FileDigest.canonical(name)
            or name in self.names
            or len(data) > CONTEXT_MEMBER_BYTES_MAX
            or self.written > CONTEXT_BYTES_MAX
            or self.members > CONTEXT_MEMBERS_MAX
        ):
            raise RuntimeFailure("context_failed")
        self.names.add(name)
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = mode
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        try:
            self.archive.addfile(info, io.BytesIO(data))
        except (OSError, ValueError, tarfile.TarError):
            raise RuntimeFailure("context_failed") from None

    def digest(self) -> tuple[str, int]:
        """SHA-256 and size of the finished tar, read back in chunks."""
        digest = hashlib.sha256()
        size = 0
        try:
            with open(self.path, "rb") as handle:
                while chunk := handle.read(CHUNK_BYTES):
                    size += len(chunk)
                    digest.update(chunk)
        except OSError:
            raise RuntimeFailure("context_failed") from None
        return digest.hexdigest(), size
