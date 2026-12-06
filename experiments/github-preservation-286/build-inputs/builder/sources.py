"""Host-side input verification and transfer-tar assembly (no package code runs).

Classes only. Reads files once into verified buffers, writes one new owned tar
with the stdlib writer. No extraction, import or execution of any input.
"""

import hashlib
import io
import json
import os
import stat
import tarfile
from collections.abc import Iterator
from pathlib import Path

from pydantic import ValidationError

from builder.errors import BuilderFailure
from builder.models import ArtifactPin, BuildTarget, SourceFile
from builder.settings import (
    CHUNK_BYTES,
    MANIFEST_BYTES_MAX,
    SOURCE_DATE_EPOCH,
    STEP_TIMEOUT_SECONDS,
    TRANSFER_BYTES_MAX,
)


class PathGuard:
    """Shared link/junction/regular-file checks for verified reads."""

    @staticmethod
    def linked(path: Path) -> bool:
        """True for a symlink or Windows junction (reparse point)."""
        return path.is_symlink() or (
            hasattr(path, "is_junction") and path.is_junction()
        )

    @classmethod
    def read_regular(cls, path: Path, limit: int, reason: str) -> bytes:
        """Read one regular, unlinked file once, bounded; any deviation refuses."""
        try:
            if cls.linked(path):
                raise BuilderFailure(reason)
            details = os.lstat(path)
            if not stat.S_ISREG(details.st_mode) or details.st_size > limit:
                raise BuilderFailure(reason)
            with open(path, "rb") as handle:
                data = handle.read(limit + 1)
        except OSError:
            raise BuilderFailure(reason) from None
        if len(data) > limit:
            raise BuilderFailure(reason)
        return data


class PublicInputs:
    """The eleven fixed R2 files, read once and verified by name, size and SHA-256."""

    def __init__(self, directory: Path) -> None:
        """Bind the directory; no I/O."""
        self.directory = Path(directory)
        self.pins = ArtifactPin.fixed()

    def verify(self) -> dict[str, bytes]:
        """Return verified buffers by filename; extra package files or links refuse."""
        try:
            if PathGuard.linked(self.directory) or not self.directory.is_dir():
                raise BuilderFailure("input_unbound")
            names = {entry.name for entry in os.scandir(self.directory)}
        except OSError:
            raise BuilderFailure("input_unbound") from None
        expected = {pin.filename for pin in self.pins}
        packages = {
            name for name in names if name.endswith((".whl", ".tar.gz", ".zip"))
        }
        if packages != expected:
            raise BuilderFailure("input_unbound")
        buffers = {}
        for pin in self.pins:
            data = PathGuard.read_regular(
                Path(self.directory, pin.filename), pin.size, "input_unbound"
            )
            if len(data) != pin.size or hashlib.sha256(data).hexdigest() != pin.sha256:
                raise BuilderFailure("input_unbound")
            buffers[pin.filename] = data
        return buffers


class SourceTree:
    """One Git export: strict manifest, every file verified, exact tree equality."""

    def __init__(
        self,
        root: Path,
        manifest: Path,
        revision: str,
        revision_key: str,
        size_key: str,
        file_count: int,
        total_bytes: int,
        pinned: tuple[tuple[str, str], ...] = (),
    ) -> None:
        """Bind the export, its manifest shape and expected totals; no I/O."""
        self.root = Path(root)
        self.manifest = Path(manifest)
        self.revision = revision
        self.revision_key = revision_key
        self.size_key = size_key
        self.file_count = file_count
        self.total_bytes = total_bytes
        self.pinned = dict(pinned)
        self.files: dict[str, SourceFile] = {}
        self.manifest_sha256: str | None = None

    @staticmethod
    def unique_pairs(pairs: list) -> dict:
        """JSON hook refusing duplicate keys."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def load(self) -> None:
        """Parse the manifest strictly into `SourceFile` records."""
        raw = PathGuard.read_regular(
            self.manifest, MANIFEST_BYTES_MAX, "source_unbound"
        )
        # Recorded for the receipt only; revision and counts do not authenticate.
        self.manifest_sha256 = hashlib.sha256(raw).hexdigest()
        try:
            document = json.loads(
                raw.decode("utf-8"), object_pairs_hook=self.unique_pairs
            )
            if document[self.revision_key] != self.revision:
                raise ValueError("revision")
            files = {}
            for entry in document["files"]:
                record = SourceFile(
                    path=entry["path"],
                    mode=entry["mode"],
                    sha256=entry["sha256"],
                    size=entry[self.size_key],
                )
                if record.path in files:
                    raise ValueError("duplicate path")
                files[record.path] = record
        except (UnicodeError, ValueError, KeyError, TypeError, ValidationError):
            raise BuilderFailure("source_unbound") from None
        if (
            len(files) != self.file_count
            or sum(record.size for record in files.values()) != self.total_bytes
            or any(
                files.get(path) is None or files[path].sha256 != sha
                for path, sha in self.pinned.items()
            )
        ):
            raise BuilderFailure("source_unbound")
        self.files = files

    def tree(self) -> set[str]:
        """Every file under the root, without following links; links refuse."""
        found = set()
        try:
            if PathGuard.linked(self.root) or not self.root.is_dir():
                raise BuilderFailure("source_unbound")
            for current, directories, names in os.walk(self.root, followlinks=False):
                base = Path(current)
                for name in directories + names:
                    if PathGuard.linked(Path(base, name)):
                        raise BuilderFailure("source_unbound")
                for name in names:
                    found.add(Path(base, name).relative_to(self.root).as_posix())
        except OSError:
            raise BuilderFailure("source_unbound") from None
        return found

    def verify(
        self, prefixes: tuple[str, ...] | None
    ) -> Iterator[tuple[SourceFile, bytes]]:
        """Verify every file; yield (record, bytes) for selected files only.

        `prefixes=None` selects every file. Non-selected files are hashed in
        chunks and not retained. The tree must equal the manifest exactly.
        """
        self.load()
        if self.tree() != set(self.files):
            raise BuilderFailure("source_unbound")
        for path in sorted(self.files):
            record = self.files[path]
            target = Path(self.root, *path.split("/"))
            selected = prefixes is None or path.startswith(prefixes)
            if selected:
                data = PathGuard.read_regular(target, record.size, "source_unbound")
                digest = hashlib.sha256(data).hexdigest()
                size = len(data)
            else:
                digest, size = self.stream_hash(target, record.size)
            if size != record.size or digest != record.sha256:
                raise BuilderFailure("source_unbound")
            if selected:
                yield record, data

    @staticmethod
    def stream_hash(path: Path, limit: int) -> tuple[str, int]:
        """Hash a regular unlinked file in chunks, bounded by `limit + 1` bytes."""
        digest = hashlib.sha256()
        size = 0
        try:
            if PathGuard.linked(path) or not stat.S_ISREG(os.lstat(path).st_mode):
                raise BuilderFailure("source_unbound")
            with open(path, "rb") as handle:
                while chunk := handle.read(CHUNK_BYTES):
                    size += len(chunk)
                    if size > limit:
                        raise BuilderFailure("source_unbound")
                    digest.update(chunk)
        except OSError:
            raise BuilderFailure("source_unbound") from None
        return digest.hexdigest(), size


class TransferArchive:
    """The owned build context tar: Dockerfile, builder files, inputs and sources."""

    def __init__(self, path: Path) -> None:
        """Bind the new output path; no I/O."""
        self.path = Path(path)
        self.handle = None
        self.archive: tarfile.TarFile | None = None
        self.written = 0

    def __enter__(self) -> "TransferArchive":
        """Create the tar exclusively with the stdlib PAX writer."""
        try:
            self.handle = open(self.path, "xb")
            self.archive = tarfile.open(
                fileobj=self.handle, mode="w", format=tarfile.PAX_FORMAT
            )
        except OSError:
            raise BuilderFailure("transfer_failed") from None
        return self

    def __exit__(self, *details) -> None:
        """Close the archive and file; errors become `transfer_failed`.

        While another failure is propagating, closing is best effort and never
        replaces that failure; the partial tar is never transferred.
        """
        if details[0] is not None:
            try:
                if self.archive is not None:
                    self.archive.close()
            except Exception:
                pass
            try:
                if self.handle is not None:
                    self.handle.close()
            except Exception:
                pass
            return
        try:
            if self.archive is not None:
                self.archive.close()
            if self.handle is not None:
                self.handle.flush()
                os.fsync(self.handle.fileno())
                self.handle.close()
        except OSError:
            raise BuilderFailure("transfer_failed") from None

    def add(self, name: str, data: bytes, mode: int = 0o644) -> None:
        """Add one regular member with fixed metadata, within the total bound."""
        self.written += len(data)
        if self.written > TRANSFER_BYTES_MAX:
            raise BuilderFailure("transfer_failed")
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = mode
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        try:
            self.archive.addfile(info, io.BytesIO(data))
        except (OSError, ValueError, tarfile.TarError):
            raise BuilderFailure("transfer_failed") from None

    @staticmethod
    def requirements(pins: tuple[ArtifactPin, ...]) -> bytes:
        """Hash-pinned backend requirements for `pip install --require-hashes`."""
        lines = [
            f"{pin.name}=={pin.version} --hash=sha256:{pin.sha256}"
            for pin in pins
            if pin.role == "backend"
        ]
        return ("\n".join(lines) + "\n").encode("ascii")

    @staticmethod
    def plan(
        pins: tuple[ArtifactPin, ...],
        targets: tuple[BuildTarget, ...],
        files: dict[str, str],
    ) -> bytes:
        """The child's plan: exact transferred files, backends and targets."""
        document = {
            "schema_version": 1,
            "files": files,
            "backends": sorted(pin.name for pin in pins if pin.role == "backend"),
            "targets": [target.model_dump() for target in targets],
            "source_date_epoch": SOURCE_DATE_EPOCH,
            "step_timeout": STEP_TIMEOUT_SECONDS,
        }
        return json.dumps(document, sort_keys=True).encode("utf-8")

    def digest(self) -> tuple[str, int]:
        """SHA-256 and size of the finished tar, read back once in chunks."""
        digest = hashlib.sha256()
        size = 0
        try:
            with open(self.path, "rb") as handle:
                while chunk := handle.read(CHUNK_BYTES):
                    size += len(chunk)
                    digest.update(chunk)
        except OSError:
            raise BuilderFailure("transfer_failed") from None
        return digest.hexdigest(), size
