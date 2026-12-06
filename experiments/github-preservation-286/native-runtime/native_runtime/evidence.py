"""Independent inputs of the expected manifest: install evidence, base sets, harness.

Classes only. Every source is re-verified from a caller-pinned SHA and parsed
only by the canonical classes (`ClosureInputs`, `WheelArchive`,
`InstallFrame`, `BuildTransfer`, `BaseView`). Nothing comes from a runtime
candidate; nothing is extracted to disk or executed.
"""

import csv
import hashlib
import io
import json
import os
import posixpath
import tarfile
from pathlib import Path

from catalog.errors import CatalogFailure
from catalog.manifest import BaseView, WheelArchive
from catalog.models import EngineEffect, FileDigest, FileSet, WheelInput
from catalog.records import BaseCacheRecord
from native_install.errors import InstallFailure
from native_install.inputs import ClosureInputs
from native_install.models import ClosureWheel, InstallReceipt
from native_install.output import InstallFrame, ReportCheck, SchemeCheck
from native_install.settings import OUTPUT_BYTES_MAX
from pydantic import ValidationError

from native_runtime.errors import RuntimeFailure
from native_runtime.models import RuntimeBinding
from native_runtime.settings import (
    BASE_ARCHIVE_BYTES,
    BASE_ARCHIVE_SHA256,
    DOCUMENT_BYTES_MAX,
    HARNESS_FILE_BYTES_MAX,
    HARNESS_PREFIX,
    PIP_DIST_INFO,
    PIP_SET,
    PREFIX,
    RECORD_BYTES_MAX,
    SITE,
    UNOWNED_SET,
)


class InstallEvidence:
    """The successful native install, re-verified from its pinned receipt."""

    def __init__(self, binding: RuntimeBinding) -> None:
        """Bind the caller's pins; no I/O."""
        self.binding = binding
        self.wheels: tuple[WheelArchive, ...] = ()
        self.closure: tuple[ClosureWheel, ...] = ()
        self.files: dict[str, bytes] = {}
        self.schemes: dict[str, dict[str, str]] = {}

    def read(self, name: str, limit: int) -> bytes:
        """One regular unlinked workspace file, bounded."""
        try:
            return ClosureInputs.read(
                Path(self.binding.install_workspace, name), limit, "input_unbound"
            )
        except InstallFailure:
            raise RuntimeFailure("install_unbound") from None

    def verify(self) -> None:
        """Receipt, closure, frame, report, schemes and inventory; any gap refuses."""
        try:
            self.verify_all()
        except (
            InstallFailure,
            CatalogFailure,
            ValidationError,
            ValueError,
            KeyError,
            TypeError,
        ):
            raise RuntimeFailure("install_unbound") from None

    def verify_all(self) -> None:
        """The checks in order; canonical classes raise their own fixed failures."""
        raw = self.read("receipt.json", DOCUMENT_BYTES_MAX)
        if hashlib.sha256(raw).hexdigest() != self.binding.install_receipt_sha256:
            raise RuntimeFailure("install_unbound")
        receipt = InstallReceipt.model_validate_json(raw)
        install = self.binding.install
        if (
            receipt.outcome != "installed"
            or receipt.cleanup != "removed"
            or not (
                receipt.report_verified
                and receipt.schemes_verified
                and receipt.lineage_verified
            )
            or receipt.state_sha256 != install.state_sha256
            or receipt.builder_receipt_sha256 != install.builder_receipt_sha256
        ):
            raise RuntimeFailure("install_unbound")
        inputs = ClosureInputs(install)
        inputs.lineage()
        wheels, closure = [], []
        for wheel, data in inputs.wheels():
            closure.append(wheel)
            wheels.append(
                WheelArchive(
                    data,
                    WheelInput(
                        filename=wheel.filename,
                        sha256=wheel.sha256,
                        origin=wheel.origin,
                    ),
                )
            )
        if len(closure) != receipt.wheels_verified:
            raise RuntimeFailure("install_unbound")
        frame_bytes = self.read("output.frame", OUTPUT_BYTES_MAX)
        if (hashlib.sha256(frame_bytes).hexdigest(), len(frame_bytes)) != (
            receipt.output_sha256,
            receipt.output_bytes,
        ):
            raise RuntimeFailure("install_unbound")
        frame = InstallFrame(frame_bytes)
        child = frame.receipt()
        transfer = frame.install()
        if child.outcome != "installed" or child.file_count != len(transfer.files):
            raise RuntimeFailure("install_unbound")
        ReportCheck(tuple(closure)).verify(transfer.report)
        schemes = SchemeCheck(tuple(closure)).verify(
            frame.json("schemes.json", "scheme_invalid")
        )
        inventory_raw = self.read("inventory.json", DOCUMENT_BYTES_MAX * 8)
        if hashlib.sha256(
            inventory_raw
        ).hexdigest() != receipt.inventory_sha256 or receipt.inventory_files != len(
            transfer.files
        ):
            raise RuntimeFailure("install_unbound")
        inventory = json.loads(
            inventory_raw.decode("utf-8"), object_pairs_hook=ClosureInputs.unique_pairs
        )
        expected = {
            path: {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
            for path, content in transfer.files.items()
        }
        if inventory != expected:
            raise RuntimeFailure("install_unbound")
        self.wheels = tuple(wheels)
        self.closure = tuple(closure)
        self.files = dict(transfer.files)
        self.schemes = schemes


class BaseSets:
    """The pinned public base: pip's RECORD set and the unowned site set, as data."""

    def __init__(self, path: Path) -> None:
        """Bind the archive path; no I/O."""
        self.path = Path(path)
        self.entries: tuple = ()
        self.pip: FileSet | None = None
        self.unowned: FileSet | None = None

    def verify(self) -> None:
        """Exact SHA/size, BaseView with the qualified profile, then the two sets."""
        try:
            data = ClosureInputs.read(self.path, BASE_ARCHIVE_BYTES, "input_unbound")
        except InstallFailure:
            raise RuntimeFailure("base_unbound") from None
        if (
            len(data) != BASE_ARCHIVE_BYTES
            or hashlib.sha256(data).hexdigest() != BASE_ARCHIVE_SHA256
        ):
            raise RuntimeFailure("base_unbound")
        try:
            view = BaseView(data, EngineEffect.qualified_profile())
        except CatalogFailure:
            raise RuntimeFailure("base_unbound") from None
        self.entries = view.entries
        self.derive(data, {entry.path: entry for entry in view.entries})

    def derive(self, data: bytes, entries: dict) -> None:
        """Only pip's dist-info in site; RECORD rows resolved lexically under the prefix."""
        site = SITE + "/"
        site_entries = {
            path: entry for path, entry in entries.items() if path.startswith(site)
        }
        dist_infos = {path[len(site) :].split("/")[0] for path in site_entries}
        dist_infos = {
            name for name in dist_infos if name.endswith((".dist-info", ".egg-info"))
        }
        if dist_infos != {PIP_DIST_INFO} or any(
            entry.kind != "regular" for entry in site_entries.values()
        ):
            raise RuntimeFailure("base_unbound")
        record_path = f"{site}{PIP_DIST_INFO}/RECORD"
        record_entry = entries.get(record_path)
        if record_entry is None or record_entry.kind != "regular":
            raise RuntimeFailure("base_unbound")
        record = self.member(data, record_path, record_entry.sha256)
        base_cache_record = (
            hashlib.sha256(record).hexdigest() == BaseCacheRecord.RECORD_SHA256
        )
        owned: dict[str, str] = {}
        seen: set[str] = set()
        try:
            for row in csv.reader(io.StringIO(record.decode("utf-8"), newline="")):
                if (
                    len(row) != 3
                    or not row[0]
                    or row[0].startswith("/")
                    or "\\" in row[0]
                ):
                    raise RuntimeFailure("base_unbound")
                path = posixpath.normpath(posixpath.join(SITE, row[0]))
                entry = entries.get(path)
                if not path.startswith(PREFIX) or path in seen:
                    raise RuntimeFailure("base_unbound")
                seen.add(path)
                if entry is None and base_cache_record and row[1:] == ["", ""]:
                    source = BaseCacheRecord.source(path)
                    if (
                        source is not None
                        and source in entries
                        and entries[source].kind == "regular"
                    ):
                        continue
                if entry is None or entry.kind != "regular":
                    raise RuntimeFailure("base_unbound")
                owned[path] = entry.sha256
        except (UnicodeError, csv.Error):
            raise RuntimeFailure("base_unbound") from None
        if record_path not in owned:
            raise RuntimeFailure("base_unbound")
        unowned = {
            path: entry.sha256
            for path, entry in site_entries.items()
            if path not in owned
        }
        self.pip = self.file_set(PIP_SET, owned)
        self.unowned = self.file_set(UNOWNED_SET, unowned)

    @staticmethod
    def member(data: bytes, name: str, sha256: str) -> bytes:
        """Bytes of one BaseView-verified regular member, looked up as data; SHA re-checked."""
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                stream = archive.extractfile(archive.getmember(name))
                content = stream.read(RECORD_BYTES_MAX + 1) if stream else b""
        except (tarfile.TarError, KeyError, OSError):
            raise RuntimeFailure("base_unbound") from None
        if (
            len(content) > RECORD_BYTES_MAX
            or hashlib.sha256(content).hexdigest() != sha256
        ):
            raise RuntimeFailure("base_unbound")
        return content

    @staticmethod
    def file_set(name: str, files: dict[str, str]) -> FileSet:
        """Prefix-relative sorted FileSet; unsupported paths refuse."""
        try:
            return FileSet(
                name=name,
                files=tuple(
                    FileDigest(path=path[len(PREFIX) :], sha256=sha)
                    for path, sha in sorted(files.items())
                ),
            )
        except ValidationError:
            raise RuntimeFailure("base_unbound") from None


class HarnessSource:
    """Exactly the caller-pinned tracked `catalog/*.py` files, kept as bytes."""

    def __init__(self, directory: Path, pinned: dict[str, str]) -> None:
        """Bind the directory and name -> SHA map; no I/O."""
        self.directory = Path(directory)
        self.pinned = dict(pinned)
        self.files: dict[str, bytes] = {}
        self.file_set: FileSet | None = None

    def verify(self) -> None:
        """Exact entry set (no caches or extras), regular unlinked files, exact SHAs."""
        try:
            names = {entry.name for entry in os.scandir(self.directory)}
        except OSError:
            raise RuntimeFailure("harness_unbound") from None
        if names != set(self.pinned):
            raise RuntimeFailure("harness_unbound")
        for name, sha in sorted(self.pinned.items()):
            try:
                data = ClosureInputs.read(
                    Path(self.directory, name), HARNESS_FILE_BYTES_MAX, "input_unbound"
                )
            except InstallFailure:
                raise RuntimeFailure("harness_unbound") from None
            if hashlib.sha256(data).hexdigest() != sha:
                raise RuntimeFailure("harness_unbound")
            self.files[HARNESS_PREFIX + name] = data
        try:
            self.file_set = FileSet(
                name="harness",
                files=tuple(
                    FileDigest(path=path, sha256=hashlib.sha256(data).hexdigest())
                    for path, data in sorted(self.files.items())
                ),
            )
        except ValidationError:
            raise RuntimeFailure("harness_unbound") from None
