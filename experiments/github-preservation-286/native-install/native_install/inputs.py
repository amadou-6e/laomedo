"""Host-side closure lineage, wheel verification and build-context writing.

Classes only. Documents and wheels are read once into bounded buffers and
judged as data; no package code is imported or executed. Wheel identity
comes only from `catalog.manifest.WheelArchive`.
"""

import hashlib
import io
import json
import os
import re
import tarfile
from collections.abc import Iterator
from pathlib import Path

from builder.errors import BuilderFailure
from builder.models import BuildReceipt
from builder.settings import INPUT_PINS
from builder.sources import PathGuard
from catalog.errors import CatalogFailure
from catalog.manifest import WheelArchive
from catalog.models import WheelInput
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from native_install.errors import InstallFailure
from native_install.models import AcquisitionState, ClosureWheel, InstallBinding
from native_install.settings import (
    BUILT_WHEEL_COUNT,
    CHUNK_BYTES,
    CLOSURE_COUNT,
    CONTEXT_BYTES_MAX,
    CORE_METADATA_PINS,
    CORE_METADATA_SOURCE,
    CORE_REQUIREMENTS_SHA256,
    CORE_REVISION,
    DOCUMENT_BYTES_MAX,
    LOCK_SHA256,
    LOCKED_WHEEL_COUNT,
    NATIVE_REVISION,
    STATE_MODE,
    STATE_NAME,
    STATE_STATUS,
    WHEEL_FILE_BYTES_MAX,
)


class ClosureInputs:
    """Both pinned lineage documents, then the 335 wheel files they name."""

    def __init__(self, binding: InstallBinding) -> None:
        """Bind the caller's paths and SHA roots; no I/O."""
        self.binding = binding
        self.planned: list[dict] = []

    @staticmethod
    def unique_pairs(pairs: list) -> dict:
        """JSON hook refusing duplicate keys."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    @staticmethod
    def read(path: Path, limit: int, reason: str) -> bytes:
        """Regular unlinked bounded read through the builder guard; fixed reason."""
        try:
            return PathGuard.read_regular(path, limit, "input_unbound")
        except BuilderFailure:
            raise InstallFailure(reason) from None

    def document(self, path: Path, pinned: str) -> bytes:
        """One pinned document: exact SHA, then strict JSON without duplicate keys."""
        raw = self.read(path, DOCUMENT_BYTES_MAX, "receipt_unbound")
        if hashlib.sha256(raw).hexdigest() != pinned:
            raise InstallFailure("receipt_unbound")
        try:
            json.loads(raw.decode("utf-8"), object_pairs_hook=self.unique_pairs)
        except (UnicodeError, ValueError, RecursionError):
            raise InstallFailure("receipt_unbound") from None
        return raw

    def lineage(self) -> None:
        """Validate the integrated result.json and the builder receipt; plan 328 + 8."""
        binding = self.binding
        acquisition = Path(binding.acquisition_directory)
        raw = self.document(Path(acquisition, STATE_NAME), binding.state_sha256)
        try:
            state = AcquisitionState.model_validate_json(raw)
        except ValidationError:
            raise InstallFailure("receipt_unbound") from None
        if (
            state.status != STATE_STATUS
            or state.mode != STATE_MODE
            or state.lock_sha256 != LOCK_SHA256
            or state.source_revision != NATIVE_REVISION
            or state.plan_sha256 != binding.plan_sha256
            or state.package_execution
            or len(state.artifacts) != LOCKED_WHEEL_COUNT
            or state.core_revision != CORE_REVISION
            or state.core_requirements_sha256 != CORE_REQUIREMENTS_SHA256
        ):
            raise InstallFailure("receipt_unbound")
        lineages = self.core_roots(state)
        raw = self.document(
            Path(binding.builder_receipt), binding.builder_receipt_sha256
        )
        try:
            receipt = BuildReceipt.model_validate_json(raw)
        except ValidationError:
            raise InstallFailure("receipt_unbound") from None
        sdists = {pin[4] for pin in INPUT_PINS if pin[0] == "sdist"}
        if (
            receipt.outcome != "built"
            or receipt.reason is not None
            or receipt.cleanup != "removed"
            or len(receipt.wheels) != BUILT_WHEEL_COUNT
            or receipt.native_manifest_sha256 != binding.native_manifest_sha256
            or receipt.core_manifest_sha256 != binding.core_manifest_sha256
        ):
            raise InstallFailure("receipt_unbound")
        for wheel in receipt.wheels:
            if wheel.source_kind == "sdist":
                bound = wheel.source_identity in sdists
            else:
                bound = (
                    wheel.source_identity.startswith(f"{NATIVE_REVISION}:native/")
                    or wheel.source_identity == f"{CORE_REVISION}:core"
                )
            if not bound:
                raise InstallFailure("receipt_unbound")
        self.planned = [
            {
                "directory": acquisition,
                "filename": item.filename,
                "sha256": item.sha256,
                "size": item.size,
                "name": item.name,
                "version": item.version,
                "origin": "lock",
                "lineage": lineages.get(canonicalize_name(item.name), LOCK_SHA256),
            }
            for item in state.artifacts
        ] + [
            {
                "directory": Path(binding.built_wheels_directory),
                "filename": item.filename,
                "sha256": item.sha256,
                "size": item.size,
                "name": item.dist,
                "version": item.version,
                "origin": "built",
                "lineage": item.source_identity,
            }
            for item in receipt.wheels
        ]
        self.closure_shape()

    @staticmethod
    def core_roots(state: AcquisitionState) -> dict[str, str]:
        """Exactly one metadata record and one PyPI-root artifact per core pin.

        Every other artifact must be native-lock rooted and must not name a
        core pin, so no artifact can masquerade under the wrong root. Returns
        canonical name -> `<core requirements SHA>:<response SHA>` lineage.
        """
        pins = CORE_METADATA_PINS
        records = {canonicalize_name(record.name): record for record in state.metadata}
        if len(records) != len(state.metadata) or set(records) != set(pins):
            raise InstallFailure("receipt_unbound")
        for name, record in records.items():
            if record.version != pins[
                name
            ] or record.source != CORE_METADATA_SOURCE.format(
                name=name, version=pins[name]
            ):
                raise InstallFailure("receipt_unbound")
        pypi = [
            item for item in state.artifacts if item.hash_root == "pypi_https_metadata"
        ]
        native = [item for item in state.artifacts if item.hash_root == "native_lock"]
        pypi_names = [canonicalize_name(item.name) for item in pypi]
        if (
            len(pypi) + len(native) != len(state.artifacts)
            or sorted(pypi_names) != sorted(pins)
            or any(pins[canonicalize_name(item.name)] != item.version for item in pypi)
            or any(canonicalize_name(item.name) in pins for item in native)
        ):
            raise InstallFailure("receipt_unbound")
        return {
            name: f"{CORE_REQUIREMENTS_SHA256}:{record.response_sha256}"
            for name, record in records.items()
        }

    def closure_shape(self) -> None:
        """336 entries, distinct filenames and canonical names; exact directory sets."""
        filenames = [entry["filename"] for entry in self.planned]
        names = [canonicalize_name(entry["name"]) for entry in self.planned]
        if (
            len(self.planned) != CLOSURE_COUNT
            or len(set(filenames)) != len(filenames)
            or len(set(names)) != len(names)
        ):
            raise InstallFailure("closure_invalid")
        for directory in {entry["directory"] for entry in self.planned}:
            expected = {
                e["filename"] for e in self.planned if e["directory"] == directory
            }
            try:
                if PathGuard.linked(directory) or not directory.is_dir():
                    raise InstallFailure("input_unbound")
                present = {
                    entry.name
                    for entry in os.scandir(directory)
                    if entry.name.endswith(".whl")
                }
            except OSError:
                raise InstallFailure("input_unbound") from None
            if present != expected:
                raise InstallFailure("input_unbound")

    def wheels(self) -> Iterator[tuple[ClosureWheel, bytes]]:
        """Read, hash and WheelArchive-verify each planned wheel once, in order."""
        for entry in self.planned:
            data = self.read(
                Path(entry["directory"], entry["filename"]),
                WHEEL_FILE_BYTES_MAX,
                "input_unbound",
            )
            if (
                len(data) != entry["size"]
                or hashlib.sha256(data).hexdigest() != entry["sha256"]
            ):
                raise InstallFailure("input_unbound")
            try:
                archive = WheelArchive(
                    data,
                    WheelInput(
                        filename=entry["filename"],
                        sha256=entry["sha256"],
                        origin=entry["origin"],
                    ),
                )
            except (CatalogFailure, ValidationError):
                raise InstallFailure("wheel_invalid") from None
            try:
                same = canonicalize_name(archive.name) == canonicalize_name(
                    entry["name"]
                ) and Version(archive.version) == Version(entry["version"])
            except InvalidVersion:
                same = False
            if not same:
                raise InstallFailure("closure_invalid")
            try:
                wheel = ClosureWheel(
                    name=canonicalize_name(archive.name),
                    version=archive.version,
                    filename=entry["filename"],
                    sha256=entry["sha256"],
                    size=len(data),
                    origin=entry["origin"],
                    lineage=entry["lineage"],
                )
            except ValidationError:
                raise InstallFailure("closure_invalid") from None
            yield wheel, data


class InstallContext:
    """The owned build-context tar: Dockerfile, child files, requirements, wheels, plan."""

    NAME = re.compile(
        r"Dockerfile|plan\.json|requirements\.txt|native_install/[a-z_]{1,32}\.py|wheels/[A-Za-z0-9_.+!-]{1,250}\.whl"
    )

    def __init__(self, path: Path) -> None:
        """Bind the new output path; no I/O."""
        self.path = Path(path)
        self.handle = None
        self.archive: tarfile.TarFile | None = None
        self.written = 0

    def __enter__(self) -> "InstallContext":
        """Create the tar exclusively with the stdlib PAX writer."""
        try:
            self.handle = open(self.path, "xb")
            self.archive = tarfile.open(
                fileobj=self.handle, mode="w", format=tarfile.PAX_FORMAT
            )
        except OSError:
            raise InstallFailure("transfer_failed") from None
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
            raise InstallFailure("transfer_failed") from None

    def add(self, name: str, data: bytes) -> None:
        """One fixed-name regular member with fixed metadata, within the total bound."""
        self.written += len(data)
        if self.written > CONTEXT_BYTES_MAX or not self.NAME.fullmatch(name):
            raise InstallFailure("transfer_failed")
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        try:
            self.archive.addfile(info, io.BytesIO(data))
        except (OSError, ValueError, tarfile.TarError):
            raise InstallFailure("transfer_failed") from None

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
            raise InstallFailure("transfer_failed") from None
        return digest.hexdigest(), size
