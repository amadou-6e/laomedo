"""Bounded observations of this native child's mapped files, never addresses.

This is diagnostic evidence from trusted pinned application code, not an
attestation against code capable of modifying its own interpreter or observer.
The host must compare the hashes with independently verified base/install bytes.
"""

import hashlib
import json
import os
import stat

from pydantic import ValidationError

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import FileDigest
from catalog.settings import CAPTURE_DIRECTORY, CONTAINER_UID


class RuntimeMappings:
    """Capture native-child mappings; read them only after the child has exited."""

    PATH = CAPTURE_DIRECTORY + "/runtime-files.json"
    MAPS = "/proc/self/maps"
    MAX_MAP_BYTES = 1024 * 1024
    MAX_FILES = 512
    MAX_FILE_BYTES = 128 * 1024 * 1024
    MAX_TOTAL_BYTES = 512 * 1024 * 1024

    @staticmethod
    def refuse():
        """No runtime proof was captured; no native diagnostics are exposed."""
        raise CatalogFailure(CatalogPhase.BINDING, "runtime_mapping_unproven") from None

    @classmethod
    def paths(cls, text: str) -> tuple[str, ...]:
        """Discard address fields and return normalized unique absolute file paths."""
        if len(text.encode("utf-8")) > cls.MAX_MAP_BYTES or not text.endswith("\n"):
            cls.refuse()
        paths = set()
        for line in text.splitlines():
            fields = line.split(maxsplit=5)
            if len(fields) != 6 or not fields[5].startswith("/"):
                continue
            path = fields[5]
            if path.endswith(" (deleted)") or "\\" in path:
                cls.refuse()
            resolved = os.path.realpath(path)
            if not FileDigest.canonical(resolved.lstrip("/")):
                cls.refuse()
            paths.add(resolved)
            if len(paths) > cls.MAX_FILES:
                cls.refuse()
        if not paths:
            cls.refuse()
        return tuple(sorted(paths))

    @classmethod
    def capture(cls) -> None:
        """Hash regular mapped files in this isolated child and save bounded JSON."""
        if os.name != "posix" or os.getuid() != CONTAINER_UID:
            cls.refuse()
        try:
            with open(cls.MAPS, encoding="utf-8") as source:
                text = source.read(cls.MAX_MAP_BYTES + 1)
            files = []
            total = 0
            for path in cls.paths(text):
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(descriptor, "rb") as source:
                    facts = os.fstat(source.fileno())
                    if (
                        not stat.S_ISREG(facts.st_mode)
                        or facts.st_size > cls.MAX_FILE_BYTES
                    ):
                        cls.refuse()
                    digest = hashlib.sha256()
                    size = 0
                    while chunk := source.read(1024 * 1024):
                        size += len(chunk)
                        total += len(chunk)
                        if size > facts.st_size or total > cls.MAX_TOTAL_BYTES:
                            cls.refuse()
                        digest.update(chunk)
                    if size != facts.st_size:
                        cls.refuse()
                files.append(
                    FileDigest(path=path.lstrip("/"), sha256=digest.hexdigest())
                )
            raw = json.dumps([item.model_dump() for item in files], sort_keys=True)
            if len(raw.encode()) > cls.MAX_MAP_BYTES:
                cls.refuse()
            with open(cls.PATH, "x", encoding="utf-8") as output:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
        except (OSError, UnicodeError, ValidationError):
            cls.refuse()

    @staticmethod
    def unique_pairs(pairs):
        """Reject duplicate JSON object keys."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    @classmethod
    def read(cls) -> tuple[FileDigest, ...]:
        """Bound and validate the captured observation without re-opening mapped files."""
        try:
            descriptor = os.open(cls.PATH, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    cls.refuse()
                raw = source.read(cls.MAX_MAP_BYTES + 1)
            if len(raw) > cls.MAX_MAP_BYTES:
                cls.refuse()
            items = json.loads(raw, object_pairs_hook=cls.unique_pairs)
            if type(items) is not list or not 1 <= len(items) <= cls.MAX_FILES:
                cls.refuse()
            files = tuple(FileDigest.model_validate(item) for item in items)
            paths = [item.path for item in files]
            if paths != sorted(set(paths)):
                cls.refuse()
            return files
        except (OSError, UnicodeError, ValueError, RecursionError):
            cls.refuse()

    @classmethod
    def verify(cls, files: tuple[FileDigest, ...], expected: dict[str, str]) -> None:
        """Every observed path/hash must belong to the independently bound runtime."""
        if not files or any(expected.get(item.path) != item.sha256 for item in files):
            cls.refuse()
