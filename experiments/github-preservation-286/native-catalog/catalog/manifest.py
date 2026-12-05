"""Pure manifest data parsing: verified wheel bytes, builder transfer, attribution.

Accepts only bytes and typed data. Opens no paths, executes nothing, writes
nothing and binds no runtime. The installed inventory, scheme paths, base sets
and harness set are injected; this module cannot prove where they came from.
"""

import base64
import configparser
import csv
import hashlib
import io
import posixpath
import re
import stat
import tarfile
import zipfile
import zlib
from collections.abc import Mapping
from email.parser import BytesParser
from types import MappingProxyType

from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import (
    FileAttribution,
    FileDigest,
    FileSet,
    RuntimeEntry,
    WheelInput,
)
from catalog.settings import (
    BASE_ENGINE_ALLOWLIST,
    BASE_ENGINE_PATHS,
    ENTRY_POINT_GROUPS,
    ENTRY_POINT_NAME,
    GENERATED_OPTIONAL,
    GENERATED_REQUIRED,
    HASH_CHUNK_BYTES,
    MAX_BASE_BYTES,
    MAX_BASE_ENTRIES,
    MAX_BASE_MEMBER_BYTES,
    MAX_COMPRESSION_RATIO,
    MAX_SCRIPT_BYTES,
    MAX_SHEBANG_BYTES,
    MAX_TRANSFER_BYTES,
    MAX_TRANSFER_ENTRIES,
    MAX_TRANSFER_MEMBER_BYTES,
    MAX_WHEEL_BYTES,
    MAX_WHEEL_EXPANDED_BYTES,
    MAX_WHEEL_MEMBER_BYTES,
    MAX_WHEEL_MEMBERS,
    MAX_WHEEL_METADATA_BYTES,
    RECORD_SIGNATURES,
    SCHEME_KEYS,
    SUPPORTED_WHEEL_MAJOR,
    TRANSFER_INSTALL_DIRECTORIES,
    TRANSFER_INSTALL_ROOT,
    TRANSFER_REPORT_NAME,
    TRANSFER_WHEEL_NAME,
    WHEEL_VERSION_PATTERN,
    WHITEOUT_PREFIX,
)


class WheelArchive:
    """One wheel whose whole-file SHA-256 matched before any parsing.

    Directory entries are accepted only as empty directories and contribute no
    file. Links, special files, encryption, unsupported compression, unsafe or
    duplicate names, and size, count or ratio overruns refuse. Every file is
    closed against RECORD (signature files may be omitted from RECORD, per the
    wheel format) and hashed streamed. Signatures are never trusted: the
    whole-wheel hash binds their bytes. Nothing is extracted or executed.
    """

    def __init__(self, data: bytes, wheel: WheelInput) -> None:
        """Verify the whole wheel, then its identity, metadata and RECORD."""
        if len(data) > MAX_WHEEL_BYTES:
            self.refuse("wheel_too_large")
        if hashlib.sha256(data).hexdigest() != wheel.sha256:
            self.refuse("wheel_hash_mismatch")
        self.wheel = wheel
        try:
            name, version, _, _ = parse_wheel_filename(wheel.filename)
        except (InvalidWheelFilename, InvalidVersion):
            self.refuse("wheel_name_invalid")
        self.members: dict[str, tuple[str, int]] = {}
        self.scripts: dict[str, bytes] = {}
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files = self.entries(archive)
                self.stem = self.identity(files, name, version)
                self.dist_info = f"{self.stem}.dist-info"
                self.data_dir = f"{self.stem}.data"
                self.check_data(files)
                self.root_is_purelib = self.read_wheel(archive, files)
                self.name, self.version = self.read_metadata(
                    archive, files, name, version
                )
                self.set_name = f"{self.name}=={self.version}"
                self.record_path = f"{self.dist_info}/RECORD"
                record = self.read_record(archive, files)
                self.hash_members(archive, files, record)
                self.entry_points = self.read_entry_points(archive, files)
        except (
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
            EOFError,
            OSError,
        ):
            self.refuse("wheel_archive_invalid")
        # Expose only read-only views of the verified results.
        self.members = MappingProxyType(self.members)
        self.scripts = MappingProxyType(self.scripts)

    @staticmethod
    def refuse(code: str):
        """Fixed binding failure; no diagnostics."""
        raise CatalogFailure(CatalogPhase.BINDING, code) from None

    @staticmethod
    def safe(name: str) -> bool:
        """Relative POSIX name without empty, `.` or `..` segments or backslashes."""
        parts = name.split("/")
        return (
            bool(name)
            and not name.startswith("/")
            and "\\" not in name
            and "\x00" not in name
            and all(part not in ("", ".", "..") for part in parts)
        )

    @staticmethod
    def shadowed(names, files) -> bool:
        """True when any name has a file as an ancestor, at any depth."""
        for name in names:
            parts = name.split("/")
            if any("/".join(parts[:depth]) in files for depth in range(1, len(parts))):
                return True
        return False

    def entries(self, archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
        """Validate every entry; return file entries by name."""
        infos = archive.infolist()
        if len(infos) > MAX_WHEEL_MEMBERS:
            self.refuse("wheel_too_many_members")
        methods = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        files: dict[str, zipfile.ZipInfo] = {}
        directories: set[str] = set()
        seen: set[str] = set()
        expanded = 0
        for info in infos:
            raw = info.orig_filename
            directory = raw.endswith("/")
            name = raw[:-1] if directory else raw
            mode = info.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if (
                not self.safe(name)
                or raw in seen
                or info.flag_bits & 0x1
                or info.compress_type not in methods
            ):
                self.refuse("wheel_member_unsafe")
            seen.add(raw)
            if directory:
                if kind not in (0, stat.S_IFDIR) or info.file_size != 0:
                    self.refuse("wheel_member_unsafe")
                directories.add(name)
                continue
            if kind not in (0, stat.S_IFREG):
                self.refuse("wheel_member_unsafe")
            if info.file_size > MAX_WHEEL_MEMBER_BYTES or (
                info.compress_size
                and info.file_size > info.compress_size * MAX_COMPRESSION_RATIO
            ):
                self.refuse("wheel_member_too_large")
            expanded += info.file_size
            if expanded > MAX_WHEEL_EXPANDED_BYTES:
                self.refuse("wheel_member_too_large")
            files[name] = info
        if directories & set(files) or self.shadowed([*files, *directories], files):
            self.refuse("wheel_member_unsafe")
        return files

    def identity(self, files: dict, name: str, version: Version) -> str:
        """Exactly one top-level `.dist-info` matching the file name's identity."""
        tops = {path.split("/")[0] for path in files if "/" in path}
        dist_infos = [top for top in tops if top.endswith(".dist-info")]
        if len(dist_infos) != 1:
            self.refuse("wheel_identity_invalid")
        stem = dist_infos[0][: -len(".dist-info")]
        project, _, text = stem.rpartition("-")
        try:
            matches = canonicalize_name(project) == name and Version(text) == version
        except InvalidVersion:
            matches = False
        if not project or not matches:
            self.refuse("wheel_identity_invalid")
        return stem

    def check_data(self, files: dict) -> None:
        """Only this wheel's `.data/<scheme key>/<path>` members; other keys refuse."""
        for path in files:
            top = path.split("/")[0]
            if top.endswith(".data") and top != self.data_dir:
                self.refuse("wheel_scheme_unknown")
            if top == self.data_dir:
                parts = path.split("/")
                if len(parts) < 3 or parts[1] not in SCHEME_KEYS:
                    self.refuse("wheel_scheme_unknown")

    def read_small(self, archive, files: dict, name: str) -> bytes | None:
        """Bounded read of one metadata member, or None when absent."""
        info = files.get(name)
        if info is None:
            return None
        if info.file_size > MAX_WHEEL_METADATA_BYTES:
            self.refuse("wheel_metadata_invalid")
        with archive.open(info) as stream:
            data = stream.read(MAX_WHEEL_METADATA_BYTES + 1)
        if len(data) != info.file_size:
            self.refuse("wheel_metadata_invalid")
        return data

    def headers(self, archive, files: dict, name: str):
        """Parse an email-header metadata member; absence refuses."""
        data = self.read_small(archive, files, f"{self.dist_info}/{name}")
        if data is None:
            self.refuse("wheel_metadata_invalid")
        return BytesParser().parsebytes(data, headersonly=True)

    def single(self, message, field: str) -> str:
        """Exactly one value for a header field."""
        values = message.get_all(field) or []
        if len(values) != 1:
            self.refuse("wheel_metadata_invalid")
        return str(values[0]).strip()

    def read_wheel(self, archive, files: dict) -> bool:
        """ASCII `Wheel-Version` major 1 (any minor), and explicit `Root-Is-Purelib`."""
        message = self.headers(archive, files, "WHEEL")
        match = re.fullmatch(
            WHEEL_VERSION_PATTERN, self.single(message, "Wheel-Version"), re.ASCII
        )
        if match is None or int(match.group(1)) != SUPPORTED_WHEEL_MAJOR:
            self.refuse("wheel_metadata_invalid")
        purelib = self.single(message, "Root-Is-Purelib").lower()
        if purelib not in ("true", "false"):
            self.refuse("wheel_metadata_invalid")
        return purelib == "true"

    def read_metadata(self, archive, files: dict, name: str, version: Version):
        """Raw `Name`/`Version`, which must agree with the file name identity."""
        message = self.headers(archive, files, "METADATA")
        project = self.single(message, "Name")
        text = self.single(message, "Version")
        try:
            matches = canonicalize_name(project) == name and Version(text) == version
        except InvalidVersion:
            matches = False
        if not matches:
            self.refuse("wheel_identity_invalid")
        return project, text

    def read_record(self, archive, files: dict) -> dict[str, tuple[str, int] | None]:
        """RECORD rows: path -> (hex sha256, size), or None for hashless rows."""
        data = self.read_small(archive, files, self.record_path)
        if data is None:
            self.refuse("wheel_record_invalid")
        hashless = {self.record_path} | {
            f"{self.dist_info}/{name}" for name in RECORD_SIGNATURES
        }
        rows: dict[str, tuple[str, int] | None] = {}
        try:
            reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""))
            for row in reader:
                if len(row) != 3 or row[0] in rows or not self.safe(row[0]):
                    self.refuse("wheel_record_invalid")
                path, digest, size = row
                if not digest and not size and path in hashless:
                    rows[path] = None
                    continue
                algorithm, _, value = digest.partition("=")
                if algorithm != "sha256" or not size.isdigit():
                    self.refuse("wheel_record_invalid")
                raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
                if len(raw) != 32 or base64.urlsafe_b64encode(raw).rstrip(
                    b"="
                ) != value.encode("ascii"):
                    self.refuse("wheel_record_invalid")
                rows[path] = (raw.hex(), int(size))
        except (UnicodeError, csv.Error, ValueError):
            self.refuse("wheel_record_invalid")
        if rows.get(self.record_path, ()) is not None:
            self.refuse("wheel_record_invalid")
        signatures = hashless - {self.record_path}
        if set(rows) - set(files) or set(files) - signatures - set(rows):
            self.refuse("wheel_record_mismatch")
        return rows

    def hash_members(self, archive, files: dict, record: dict) -> None:
        """Stream every file within its declared size; compare with RECORD rows."""
        scripts = f"{self.data_dir}/scripts/"
        for path, info in sorted(files.items()):
            digest = hashlib.sha256()
            size = 0
            kept = bytearray() if path.startswith(scripts) else None
            with archive.open(info) as stream:
                while chunk := stream.read(HASH_CHUNK_BYTES):
                    size += len(chunk)
                    if size > info.file_size:
                        self.refuse("wheel_member_too_large")
                    digest.update(chunk)
                    if kept is not None:
                        kept += chunk
                        if len(kept) > MAX_SCRIPT_BYTES:
                            self.refuse("wheel_member_too_large")
            if size != info.file_size:
                self.refuse("wheel_member_mismatch")
            expected = record.get(path)
            if expected is not None and expected != (digest.hexdigest(), size):
                self.refuse("wheel_member_mismatch")
            self.members[path] = (digest.hexdigest(), size)
            if kept is not None:
                self.scripts[path] = bytes(kept)

    def read_entry_points(self, archive, files: dict) -> frozenset[str]:
        """Console/GUI script names from `entry_points.txt` (absent means none)."""
        data = self.read_small(archive, files, f"{self.dist_info}/entry_points.txt")
        if data is None:
            return frozenset()
        parser = configparser.ConfigParser(
            delimiters=("=",), interpolation=None, strict=True
        )
        parser.optionxform = str
        try:
            parser.read_string(data.decode("utf-8"))
        except (UnicodeError, configparser.Error):
            self.refuse("wheel_metadata_invalid")
        names = {
            name
            for group in ENTRY_POINT_GROUPS
            if parser.has_section(group)
            for name in parser.options(group)
        }
        if any(not re.fullmatch(ENTRY_POINT_NAME, name) for name in names):
            self.refuse("wheel_metadata_invalid")
        return frozenset(names)

    def destination(self, member: str) -> tuple[str, str]:
        """Scheme key and key-relative path of one member (wheel format rule)."""
        if member.startswith(f"{self.data_dir}/"):
            _, key, rest = member.split("/", 2)
            return key, rest
        return ("purelib" if self.root_is_purelib else "platlib"), member


class BuildTransfer:
    """Bounded in-memory parse of one plain tar emitted by the future builder.

    `wheels`: top-level `*.whl` files only. `install`: `report.json` and files
    under `root/usr/local/`, keyed relative to the prefix. Directory entries
    are allowed only on the expected roots and are not files. Refused: PAX or
    GNU extended headers (detected through the public offsets), links, devices,
    FIFOs, unsafe or duplicate names, a file that is also an ancestor at any
    depth, a tail after the last member that is not a complete zero trailer,
    and every bound overrun. Nothing is written to disk.
    """

    def __init__(self, data: bytes, kind: str) -> None:
        """Parse fully, or refuse with a fixed code."""
        if kind not in ("wheels", "install") or len(data) > MAX_TRANSFER_BYTES:
            self.refuse("transfer_too_large")
        self.kind = kind
        self.files: dict[str, bytes] = {}
        self.report: bytes | None = None
        self.directories: set[str] = set()
        self.regular: set[str] = set()
        names: set[str] = set()
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                if archive.pax_headers:
                    self.refuse("transfer_entry_unsafe")
                for count, member in enumerate(archive, start=1):
                    if count > MAX_TRANSFER_ENTRIES:
                        self.refuse("transfer_too_large")
                    if member.name in names:
                        self.refuse("transfer_entry_unsafe")
                    names.add(member.name)
                    self.accept(archive, member)
                self.require_end(data, archive.offset)
        except (tarfile.TarError, EOFError, OSError):
            self.refuse("transfer_entry_unsafe")
        if (
            not self.files
            or self.directories & self.regular
            or WheelArchive.shadowed(self.regular | self.directories, self.regular)
        ):
            self.refuse("transfer_entry_unsafe")

    @staticmethod
    def refuse(code: str):
        """Fixed binding failure; no diagnostics."""
        raise CatalogFailure(CatalogPhase.BINDING, code) from None

    def require_end(self, data: bytes, offset: int) -> None:
        """Everything after the last parsed member is a complete zero trailer.

        CPython's `TarFile.next()` stops quietly at a zero, empty, truncated or
        invalid header after offset 0, leaving `offset` at that header. So the
        unparsed tail starts at `offset`. It must be block aligned, at least the
        two-block end marker, and contain only zeros. That refuses truncation,
        a missing marker, trailing or concatenated data and partial headers.
        """
        if not self.complete_end(data, offset):
            self.refuse("transfer_entry_unsafe")

    @staticmethod
    def complete_end(data: bytes, offset: int) -> bool:
        """Block aligned, offset in range, and a zero-only tail of two+ blocks."""
        if (
            len(data) % tarfile.BLOCKSIZE
            or not 0 < offset <= len(data)
            or len(data) - offset < 2 * tarfile.BLOCKSIZE
        ):
            return False
        for start in range(offset, len(data), HASH_CHUNK_BYTES):
            chunk = data[start : start + HASH_CHUNK_BYTES]
            if chunk.count(0) != len(chunk):
                return False
        return True

    def accept(self, archive: tarfile.TarFile, member: tarfile.TarInfo) -> None:
        """Admit one directory or regular file by the builder protocol.

        `tarfile` consumes GNU long-name and PAX extended headers, then reports
        a plain member. A plain USTAR member's data starts exactly one header
        block after its own header, so any other `offset_data` reveals a
        consumed extended header and refuses.
        """
        name = member.name
        if (
            member.pax_headers
            or member.offset_data != member.offset + tarfile.BLOCKSIZE
            or not WheelArchive.safe(name)
        ):
            self.refuse("transfer_entry_unsafe")
        if member.isdir():
            if self.kind != "install" or not (
                name in TRANSFER_INSTALL_DIRECTORIES
                or name.startswith(TRANSFER_INSTALL_ROOT)
            ):
                self.refuse("transfer_entry_unsafe")
            self.directories.add(name)
            return
        if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
            self.refuse("transfer_entry_unsafe")
        if member.size > MAX_TRANSFER_MEMBER_BYTES:
            self.refuse("transfer_too_large")
        if self.kind == "wheels":
            if not re.fullmatch(TRANSFER_WHEEL_NAME, name):
                self.refuse("transfer_entry_unsafe")
            key = name
        elif name == TRANSFER_REPORT_NAME:
            key = None
        elif name.startswith(TRANSFER_INSTALL_ROOT):
            key = name[len(TRANSFER_INSTALL_ROOT) :]
        else:
            self.refuse("transfer_entry_unsafe")
        stream = archive.extractfile(member)
        content = stream.read(member.size + 1) if stream is not None else b""
        if len(content) != member.size:
            self.refuse("transfer_entry_unsafe")
        self.regular.add(name)
        if key is None:
            self.report = content
        else:
            self.files[key] = content


class BaseView:
    """Bounded in-memory parse of one plain USTAR root-filesystem archive.

    Emits a sorted, unique tuple of `RuntimeEntry`. Directories are recorded,
    not emitted. Regular files are hashed in bounded streamed chunks, with no
    bytes kept. Symlinks keep their target string as data, never followed.
    A hardlink must name a regular file of the same archive (chains refuse).
    Known engine-managed paths refuse unless on the reviewed allowlist, which
    is empty. The reader cannot infer other engine injections from tar bytes.
    Nothing is extracted or opened. File modes and owners are not recorded.
    """

    def __init__(self, data: bytes) -> None:
        """Parse fully, resolve hardlinks, or refuse with a fixed code."""
        if len(data) > MAX_BASE_BYTES:
            self.refuse("base_read_too_large")
        self.directories: set[str] = set()
        self.regular: dict[str, str] = {}
        self.symlinks: dict[str, str] = {}
        self.hardlinks: dict[str, str] = {}
        self.expanded = 0
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                if archive.pax_headers:
                    self.refuse("base_entry_unsafe")
                for count, member in enumerate(archive, start=1):
                    if count > MAX_BASE_ENTRIES:
                        self.refuse("base_read_too_large")
                    self.accept(archive, member)
                if not BuildTransfer.complete_end(data, archive.offset):
                    self.refuse("base_entry_unsafe")
        except (tarfile.TarError, EOFError, OSError):
            self.refuse("base_entry_unsafe")
        self.entries = self.resolve()

    @staticmethod
    def refuse(code: str):
        """Fixed binding failure; no path, content or exception context."""
        raise CatalogFailure(CatalogPhase.BINDING, code) from None

    def accept(self, archive: tarfile.TarFile, member: tarfile.TarInfo) -> None:
        """Record one directory, regular file or link; everything else refuses."""
        name = member.name
        if (
            member.pax_headers
            or member.offset_data != member.offset + tarfile.BLOCKSIZE
            or not WheelArchive.safe(name)
            or not FileDigest.canonical(name)
            or posixpath.basename(name).startswith(WHITEOUT_PREFIX)
            or name in self.directories
            or name in self.regular
            or name in self.symlinks
            or name in self.hardlinks
        ):
            self.refuse("base_entry_unsafe")
        if name in BASE_ENGINE_PATHS and name not in BASE_ENGINE_ALLOWLIST:
            self.refuse("base_injected_path_unexplained")
        if member.isdir():
            self.directories.add(name)
        elif member.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
            self.regular[name] = self.digest(archive, member)
        elif member.type == tarfile.SYMTYPE and member.size == 0:
            self.symlinks[name] = member.linkname
        elif member.type == tarfile.LNKTYPE and member.size == 0:
            self.hardlinks[name] = member.linkname
        else:
            self.refuse("base_entry_unsafe")

    def digest(self, archive: tarfile.TarFile, member: tarfile.TarInfo) -> str:
        """Stream-hash one regular member within the member and total bounds."""
        if member.size > MAX_BASE_MEMBER_BYTES:
            self.refuse("base_read_too_large")
        self.expanded += member.size
        if self.expanded > MAX_BASE_BYTES:
            self.refuse("base_read_too_large")
        stream = archive.extractfile(member)
        if stream is None:
            self.refuse("base_entry_unsafe")
        digest = hashlib.sha256()
        size = 0
        while chunk := stream.read(HASH_CHUNK_BYTES):
            size += len(chunk)
            if size > member.size:
                self.refuse("base_entry_unsafe")
            digest.update(chunk)
        if size != member.size:
            self.refuse("base_entry_unsafe")
        return digest.hexdigest()

    def resolve(self) -> tuple[RuntimeEntry, ...]:
        """Closure checks, hardlink resolution and canonical records."""
        leaves = set(self.regular) | set(self.symlinks) | set(self.hardlinks)
        if not leaves or WheelArchive.shadowed(leaves | self.directories, leaves):
            self.refuse("base_entry_unsafe")
        try:
            entries = [
                RuntimeEntry(path=path, kind="regular", sha256=sha, link_target=None)
                for path, sha in self.regular.items()
            ]
            entries += [
                RuntimeEntry(path=path, kind="symlink", sha256=None, link_target=target)
                for path, target in self.symlinks.items()
            ]
            for path, target in self.hardlinks.items():
                if target not in self.regular:
                    # Missing, directory, symlink or hardlink target (no chains).
                    self.refuse("base_entry_unsafe")
                entries.append(
                    RuntimeEntry(
                        path=path,
                        kind="hardlink",
                        sha256=self.regular[target],
                        link_target=target,
                    )
                )
        except ValidationError:
            self.refuse("base_entry_unsafe")
        return tuple(sorted(entries, key=lambda entry: entry.path))


class InventoryAttribution:
    """Attribute an injected builder inventory to verified wheels (W) or pinned pip (G).

    Scheme paths (per wheel), base sets and the harness set are mandatory
    injected data from qualified sources; absent or empty refuses. Base files
    come only from `base`, never from a runtime candidate. G covers only the
    closed dist-info list, console/GUI scripts named in the wheel's entry
    points, and `#!python` first-line rewrites of `.data/scripts`.
    """

    def __init__(
        self,
        schemes: Mapping[str, Mapping[str, str]],
        base: tuple[FileSet, ...],
        harness: FileSet,
    ) -> None:
        """Snapshot and validate the injected inputs; no file is read.

        The schemes are copied into read-only maps before validation, so later
        edits to the caller's dicts cannot change what was checked.
        """
        schemes = MappingProxyType(
            {name: MappingProxyType(dict(scheme)) for name, scheme in schemes.items()}
        )
        names = [item.name for item in base]
        if (
            not schemes
            or not base
            or names.count("unowned") != 1
            or "harness" in names
            or len(names) != len(set(names))
            or harness.name != "harness"
        ):
            self.refuse("injection_missing")
        for scheme in schemes.values():
            if set(scheme) != SCHEME_KEYS or not all(
                (key == "data" and value == "") or WheelArchive.safe(value)
                for key, value in scheme.items()
            ):
                self.refuse("wheel_scheme_unknown")
        base_files = [item.path for fileset in base for item in fileset.files]
        if len(base_files) != len(set(base_files)):
            self.refuse("set_collision")
        self.schemes = schemes
        self.base = base
        self.harness = harness

    @staticmethod
    def refuse(code: str):
        """Fixed binding failure; no diagnostics."""
        raise CatalogFailure(CatalogPhase.BINDING, code) from None

    def attribute(
        self, wheels: tuple[WheelArchive, ...], inventory: dict[str, bytes]
    ) -> tuple[tuple[FileSet, ...], tuple[FileAttribution, ...]]:
        """Deterministic expected sets plus per-file provenance; leftovers refuse."""
        expected = self.expected(wheels)
        base_paths = {item.path for fileset in self.base for item in fileset.files}
        installed = base_paths | set(expected)
        if base_paths & set(expected) or WheelArchive.shadowed(installed, installed):
            self.refuse("set_collision")
        attributions = []
        for path in sorted(inventory):
            parts = path.split("/")
            if parts[-1] == "direct_url.json":
                self.refuse("direct_url_unexpected")
            if path.endswith(".pyc") or "__pycache__" in parts:
                self.refuse("pyc_unexpected")
            if path not in expected:
                self.refuse("file_unattributed")
            wheel, kind, member = expected[path]
            data = inventory[path]
            source = self.classify(wheel, kind, member, data)
            attributions.append(self.attribution(wheel, path, data, source))
        required = {path for path, entry in expected.items() if entry[1] != "optional"}
        if required - set(inventory):
            self.refuse("file_missing")
        for fileset in self.base:
            attributions += [
                FileAttribution(
                    set_name=fileset.name, file=item, source="base", origin=fileset.name
                )
                for item in fileset.files
            ]
        attributions += [
            FileAttribution(
                set_name="harness", file=item, source="harness", origin="harness"
            )
            for item in self.harness.files
        ]
        set_names = {item.name for item in self.base} | {"harness"}
        wheel_sets = {wheel.set_name for wheel in wheels}
        if set_names & wheel_sets or len(wheel_sets) != len(wheels):
            self.refuse("set_collision")
        ordered = tuple(sorted(attributions, key=lambda a: (a.set_name, a.file.path)))
        try:
            sets = FileAttribution.file_sets(ordered, frozenset(set_names | wheel_sets))
        except (ValidationError, ValueError):
            self.refuse("set_collision")
        return sets, ordered

    def expected(self, wheels: tuple[WheelArchive, ...]) -> dict[str, tuple]:
        """Installed path -> (wheel, kind, member) for every W and G file."""
        expected: dict[str, tuple] = {}
        for wheel in wheels:
            scheme = self.schemes.get(wheel.wheel.filename)
            if scheme is None:
                self.refuse("injection_missing")
            for member in wheel.members:
                if member == wheel.record_path:
                    continue
                key, rest = wheel.destination(member)
                kind = "script" if key == "scripts" else "member"
                path = self.installed(scheme, key, rest)
                self.claim(expected, path, (wheel, kind, member))
            for name in GENERATED_REQUIRED + GENERATED_OPTIONAL:
                key, rest = wheel.destination(f"{wheel.dist_info}/{name}")
                kind = "optional" if name in GENERATED_OPTIONAL else "generated"
                path = self.installed(scheme, key, rest)
                self.claim(expected, path, (wheel, kind, None))
            for name in sorted(wheel.entry_points):
                path = self.installed(scheme, "scripts", name)
                self.claim(expected, path, (wheel, "generated", None))
        return expected

    def claim(self, expected: dict[str, tuple], path: str, entry: tuple) -> None:
        """Record one expected installed path; a second claimant is a collision."""
        if path in expected:
            self.refuse("set_collision")
        expected[path] = entry

    @staticmethod
    def installed(scheme: dict[str, str], key: str, rest: str) -> str:
        """Prefix-relative installed path under one injected scheme directory."""
        return posixpath.join(scheme[key], rest) if scheme[key] else rest

    def classify(self, wheel: WheelArchive, kind: str, member, data: bytes) -> str:
        """W when bytes equal the member; G for pinned-pip output and rewrites."""
        if kind in ("generated", "optional"):
            return "generated"
        digest = hashlib.sha256(data).hexdigest()
        if digest == wheel.members[member][0]:
            return "wheel"
        if kind == "script":
            original = wheel.scripts[member]
            first, _, rest = original.partition(b"\n")
            new_first, separator, new_rest = data.partition(b"\n")
            if (
                first.startswith(b"#!python")
                and separator
                and new_rest == rest
                and new_first.startswith(b"#!/")
                and len(new_first) <= MAX_SHEBANG_BYTES
            ):
                return "generated"
        self.refuse("wheel_member_mismatch")

    def attribution(self, wheel, path, data, source) -> FileAttribution:
        """One W/G provenance record; unsupported path characters refuse."""
        try:
            return FileAttribution(
                set_name=wheel.set_name,
                file=FileDigest(path=path, sha256=hashlib.sha256(data).hexdigest()),
                source=source,
                origin=wheel.wheel.filename,
            )
        except ValidationError:
            self.refuse("path_invalid")
