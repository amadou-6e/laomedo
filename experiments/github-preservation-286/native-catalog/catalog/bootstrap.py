"""Container parent: guarded output, native child, cold export and file binding.

Never imports native code. Runs only inside the fresh hardened container as
`python -E -s -c <BOOT_CODE> catalog.bootstrap` and writes one envelope.
Module-load imports (stdlib, Pydantic, the production core models and harness
models) run before the output guard; they make no native call and read no
credentials. Every native import and every native or SQLite write runs after
the guard. An import failure yields no envelope, which the host refuses.
"""

import hashlib
import importlib.metadata
import os
import platform
import posixpath
import re
import select
import sqlite3
import stat
import subprocess
import sys
import time

from pydantic import ValidationError

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogForeignKey,
    CatalogObject,
    CatalogObjectType,
    TableCount,
)

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import (
    CandidateEnvelope,
    CatalogCandidate,
    ColdState,
    FileDigest,
    FileSet,
    NativeReceipt,
    SidecarObservation,
)
from catalog.runtime import RuntimeMappings
from catalog.records import BaseCacheRecord
from catalog.settings import (
    BOOT_CODE,
    CAPTURE_DIRECTORY,
    CHILD_ENVIRONMENT,
    CHILD_KILL_WAIT_SECONDS,
    CHILD_TIMEOUT_SECONDS,
    CONTAINER_UID,
    DATABASE_PATH,
    DB_DIRECTORY,
    FRESH_DIRECTORIES,
    HARNESS_ROOT,
    MAX_ENVELOPE_BYTES,
    MAX_FILES,
    MAX_MOUNTINFO_BYTES,
    MAX_PROC_ENTRIES,
    MAX_RECEIPT_BYTES,
    NATIVE_MIGRATION_HEAD,
    PROC_MOUNT_FLAGS,
    PROC_MOUNTINFO,
    PROC_OPTIONAL_FIELD,
    PROC_ROOT,
    PROC_SELF,
    PROC_SUPER_OPTIONS,
    RECEIPT_FD,
    RECEIPT_READ_SECONDS,
    ROOT,
    SIDECAR_SUFFIXES,
    WORK_DIRECTORY,
)


class StdoutGuard:
    """Keep the real stdout private; everything else writes to a bounded capture.

    Saves fd 1 at a high close-on-exec descriptor, then points fds 1 and 2 at a
    capture file on the size-limited tmpfs. Only `emit` writes the saved fd.
    """

    CAPTURE_NAME = "parent.log"
    SAVED_MINIMUM_FD = 10

    def __init__(self) -> None:
        """No descriptor work until `install`."""
        self.saved_fd: int | None = None

    @staticmethod
    def require_container() -> None:
        """Linux and uid 65532, checked before any filesystem or descriptor effect."""
        if (
            sys.platform != "linux"
            or not hasattr(os, "getuid")
            or os.getuid() != CONTAINER_UID
        ):
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "not_container")

    def install(self) -> None:
        """Check platform/uid, require an empty tmpfs root, redirect fds 1/2."""
        self.require_container()
        import fcntl

        if os.listdir(ROOT):
            raise CatalogFailure(CatalogPhase.OUTPUT, "root_not_fresh")
        sys.stdout.flush()
        sys.stderr.flush()
        self.saved_fd = fcntl.fcntl(1, fcntl.F_DUPFD_CLOEXEC, self.SAVED_MINIMUM_FD)
        os.mkdir(CAPTURE_DIRECTORY, 0o700)
        capture = os.open(
            os.path.join(CAPTURE_DIRECTORY, self.CAPTURE_NAME),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        os.dup2(capture, 1)
        os.dup2(capture, 2)
        os.close(capture)

    def emit(self, document: str) -> None:
        """Write one bounded JSON document to the saved stdout, then close it."""
        data = document.encode("ascii")
        if len(data) > MAX_ENVELOPE_BYTES:
            raise CatalogFailure(CatalogPhase.OUTPUT, "envelope_too_large")
        target = self.saved_fd if self.saved_fd is not None else 1
        view = memoryview(data)
        while view:
            view = view[os.write(target, view) :]
        os.close(target)


class FileSetCollector:
    """Hash every installed distribution file, unowned site file and harness file.

    Distribution sets follow the full RECORD (`Distribution.files`), so native
    resources and alembic versions are included, not only imported modules.
    A RECORD path is normalized lexically (legitimate console entries such as
    `../../../bin/tool` land in the prefix), must lie under the interpreter
    prefix or the harness root, and no component from that root down may be a
    symlink; the resolved path must then equal the normalized one. Tmpfs,
    /proc and host paths cannot appear. Paths are POSIX strings.
    """

    SITE_DIRECTORY_NAMES = ("site-packages", "dist-packages")

    def __init__(self, prefix: str | None = None, harness: str = HARNESS_ROOT) -> None:
        """Bind the approved roots; the stdlib is bound by the base image digest."""
        self.prefix = prefix if prefix is not None else os.path.realpath(sys.prefix)
        self.harness = harness
        self.total = 0

    def collect(self) -> tuple[tuple[FileSet, ...], tuple[str, ...]]:
        """Return sorted file sets and sorted `lfx.services` entry-point names."""
        sets: list[FileSet] = []
        owned: set[str] = set()
        for distribution in importlib.metadata.distributions():
            name = f"{distribution.metadata['Name']}=={distribution.version}"
            if distribution.files is None:
                raise CatalogFailure(CatalogPhase.BINDING, "record_missing")
            digests = []
            for entry in distribution.files:
                try:
                    path = self.resolve(str(distribution.locate_file(entry)))
                except CatalogFailure as failure:
                    if (
                        failure.code == "record_file_missing"
                        and self.absent_base_cache(distribution, entry)
                    ):
                        continue
                    raise
                if path in owned:
                    raise CatalogFailure(CatalogPhase.BINDING, "file_owned_twice")
                owned.add(path)
                digests.append(self.digest(path, self.prefix))
            sets.append(self.file_set(name, digests))
        unowned = [
            self.digest(path, self.prefix)
            for root in self.site_roots()
            for path in self.walk(root)
            if path not in owned
        ]
        sets.append(self.file_set("unowned", unowned))
        harness = self.resolve(self.harness)
        sets.append(
            self.file_set(
                "harness", [self.digest(p, harness) for p in self.walk(harness)]
            )
        )
        names = [item.name for item in sets]
        if len(names) != len(set(names)):
            raise CatalogFailure(CatalogPhase.BINDING, "file_set_duplicate")
        entry_points = tuple(
            sorted(
                item.name
                for item in importlib.metadata.entry_points(group="lfx.services")
            )
        )
        return tuple(sorted(sets, key=lambda item: item.name)), entry_points

    def absent_base_cache(self, distribution, entry) -> bool:
        """Omit only hashless missing caches of the exact pinned base pip RECORD."""
        if (
            distribution.metadata["Name"] != "pip"
            or distribution.version != "25.0.1"
            or entry.hash is not None
            or entry.size is not None
        ):
            return False
        path = posixpath.normpath(str(distribution.locate_file(entry)))
        if not self.within(path, self.prefix):
            return False
        relative = "usr/local/" + posixpath.relpath(path, self.prefix)
        source = BaseCacheRecord.source(relative)
        if source is None:
            return False
        try:
            record = self.resolve(
                posixpath.join(self.prefix, BaseCacheRecord.RECORD[len("usr/local/") :])
            )
            original = self.resolve(
                posixpath.join(self.prefix, source[len("usr/local/") :])
            )
            return (
                stat.S_ISREG(os.lstat(original).st_mode)
                and self.sha256(record) == BaseCacheRecord.RECORD_SHA256
            )
        except (CatalogFailure, OSError):
            return False

    def site_roots(self) -> list[str]:
        """Site directories on sys.path under the prefix."""
        roots = []
        for entry in sys.path:
            if posixpath.basename(entry) in self.SITE_DIRECTORY_NAMES and os.path.isdir(
                entry
            ):
                resolved = self.resolve(entry)
                if resolved not in roots:
                    roots.append(resolved)
        return roots

    def walk(self, root: str) -> list[str]:
        """Every regular file under root; any symlink refuses."""
        found = []
        for directory, subdirectories, files in os.walk(root, followlinks=False):
            for name in subdirectories + files:
                if os.path.islink(posixpath.join(directory, name)):
                    raise CatalogFailure(CatalogPhase.BINDING, "symlink_unexpected")
            found.extend(posixpath.join(directory, name) for name in files)
        return found

    @staticmethod
    def within(path: str, root: str) -> bool:
        """Lexical containment of a normalized absolute path."""
        return path == root or path.startswith(root.rstrip("/") + "/")

    def resolve(self, path: str) -> str:
        """Normalize, require closure, refuse any symlink component, check identity."""
        normal = posixpath.normpath(path)
        root = next(
            (item for item in (self.prefix, self.harness) if self.within(normal, item)),
            None,
        )
        if not posixpath.isabs(normal) or root is None or self.within(normal, ROOT):
            raise CatalogFailure(CatalogPhase.BINDING, "path_outside_closure")
        current = root
        for part in posixpath.relpath(normal, root).split("/"):
            if part == ".":
                continue
            current = posixpath.join(current, part)
            try:
                mode = os.lstat(current).st_mode
            except FileNotFoundError:
                raise CatalogFailure(
                    CatalogPhase.BINDING, "record_file_missing"
                ) from None
            if stat.S_ISLNK(mode):
                raise CatalogFailure(CatalogPhase.BINDING, "symlink_unexpected")
        if os.path.realpath(normal) != normal:
            raise CatalogFailure(CatalogPhase.BINDING, "path_identity_mismatch")
        return normal

    def digest(self, path: str, root: str) -> FileDigest:
        """Hash one regular file; path relative to its set root."""
        self.total += 1
        if self.total > MAX_FILES:
            raise CatalogFailure(CatalogPhase.BINDING, "too_many_files")
        if not stat.S_ISREG(os.lstat(path).st_mode) or not self.within(path, root):
            raise CatalogFailure(CatalogPhase.BINDING, "file_not_regular")
        try:
            return FileDigest(
                path=posixpath.relpath(path, root), sha256=self.sha256(path)
            )
        except ValidationError:
            raise CatalogFailure(CatalogPhase.BINDING, "path_invalid") from None

    @staticmethod
    def sha256(path: str) -> str:
        """SHA-256 of one regular file, opened without following a final symlink."""
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    @staticmethod
    def file_set(name: str, digests: list[FileDigest]) -> FileSet:
        """Sorted set; duplicates or invalid names refuse."""
        try:
            return FileSet(
                name=name, files=tuple(sorted(digests, key=lambda d: d.path))
            )
        except ValidationError:
            raise CatalogFailure(CatalogPhase.BINDING, "file_set_invalid") from None


class SchemaExporter:
    """Read-only stdlib export of public DDL, FKs, version and aggregate counts.

    Reads no row values except the single alembic version; counts only.
    """

    AUTOINCREMENT = re.compile(r"\bAUTOINCREMENT\b", re.IGNORECASE)

    def export(self, path: str) -> dict:
        """Open `path` read-only and return candidate fields; any failure refuses."""
        try:
            connection = sqlite3.connect(
                f"file:{path}?mode=ro", uri=True, isolation_level=None
            )
        except sqlite3.Error:
            raise CatalogFailure(CatalogPhase.EXPORT, "open_failed") from None
        try:
            return self.read(connection)
        except (sqlite3.Error, ValidationError, ValueError, TypeError):
            raise CatalogFailure(CatalogPhase.EXPORT, "export_failed") from None
        finally:
            connection.close()

    def read(self, connection: sqlite3.Connection) -> dict:
        """Integrity, inventory, FKs, version and counts in fixed order."""
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise CatalogFailure(CatalogPhase.EXPORT, "integrity_failed")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise CatalogFailure(CatalogPhase.EXPORT, "foreign_key_violation")
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema"
        ).fetchall()
        objects = sorted(
            (
                CatalogObject(
                    type=CatalogObjectType(kind), name=name, table_name=table, sql=sql
                )
                for kind, name, table, sql in rows
            ),
            key=lambda item: (item.type.value, item.name),
        )
        tables = sorted(
            item.name for item in objects if item.type is CatalogObjectType.TABLE
        )
        if connection.execute("SELECT version_num FROM alembic_version").fetchall() != [
            (NATIVE_MIGRATION_HEAD,)
        ]:
            raise CatalogFailure(CatalogPhase.EXPORT, "version_mismatch")
        counts = []
        for name in tables:
            (rows_count,) = connection.execute(
                f"SELECT count(*) FROM {self.quote(name)}"
            ).fetchone()
            if type(rows_count) is not int:
                raise CatalogFailure(CatalogPhase.EXPORT, "count_invalid")
            counts.append(TableCount(name=name, rows=rows_count))
        return {
            "objects": tuple(objects),
            "foreign_keys": self.foreign_keys(connection, tables),
            "autoincrement_tables": tuple(
                item.name
                for item in objects
                if item.type is CatalogObjectType.TABLE
                and item.sql is not None
                and item.name != "sqlite_sequence"
                and self.AUTOINCREMENT.search(item.sql)
            ),
            "counts": tuple(counts),
            "seeded_tables": tuple(
                item.name
                for item in counts
                if item.rows and item.name != "alembic_version"
            ),
        }

    def foreign_keys(
        self, connection, tables: list[str]
    ) -> tuple[CatalogForeignKey, ...]:
        """Group `pragma_foreign_key_list` rows by constraint id in seq order."""
        keys = []
        for table in tables:
            grouped: dict[int, list] = {}
            for key_id, _, parent, child, target in connection.execute(
                'SELECT id, seq, "table", "from", "to" FROM pragma_foreign_key_list(?) '
                "ORDER BY id, seq",
                (table,),
            ):
                grouped.setdefault(key_id, []).append((parent, child, target))
            for key_id in sorted(grouped):
                parts = grouped[key_id]
                if len({part[0] for part in parts}) != 1:
                    raise CatalogFailure(CatalogPhase.EXPORT, "foreign_key_shape")
                keys.append(
                    CatalogForeignKey(
                        child_table=table,
                        child_columns=tuple(part[1] for part in parts),
                        parent_table=parts[0][0],
                        parent_columns=tuple(part[2] for part in parts),
                    )
                )
        return tuple(keys)

    @staticmethod
    def quote(identifier: str) -> str:
        """Double-quote an already validated identifier."""
        return '"' + identifier.replace('"', '""') + '"'


class ProcessQuiescence:
    """Prove no process but this parent exists in the container's PID namespace.

    Read-only and refusal-only: nothing is killed, reaped, signalled or
    mounted, and no process content or descriptor is read. Holds only inside
    the owned container: a private Docker PID namespace with no init (verified
    by the host before start), this parent as PID 1, and no external actor
    (such as `docker exec`) injecting a process. Zombie descendants refuse.
    """

    OPTIONAL_FIELD = re.compile(PROC_OPTIONAL_FIELD)

    def require(self) -> None:
        """Namespace proof, then unfiltered procfs proof, then the single listing."""
        self.require_namespace()
        self.require_visibility()
        self.require_alone()

    @staticmethod
    def require_namespace() -> None:
        """PID 1 here, and `/proc` resolves `self` in this namespace, before listing."""
        if os.getpid() != 1:
            raise CatalogFailure(CatalogPhase.COLD_STATE, "proc_namespace_mismatch")
        try:
            link = os.readlink(PROC_SELF)
        except OSError:
            raise CatalogFailure(
                CatalogPhase.COLD_STATE, "proc_namespace_mismatch"
            ) from None
        if link != "1":
            raise CatalogFailure(CatalogPhase.COLD_STATE, "proc_namespace_mismatch")

    def require_visibility(self) -> None:
        """Exactly one whole, unfiltered `proc` filesystem mounted at `/proc`."""
        matches = [
            fields
            for fields in self.mount_lines(self.read_mountinfo())
            if fields[0][4] == PROC_ROOT
        ]
        if len(matches) != 1 or not self.unfiltered(*matches[0]):
            raise CatalogFailure(CatalogPhase.COLD_STATE, "proc_visibility_unproven")

    @staticmethod
    def read_mountinfo() -> bytes:
        """Bounded read of this namespace's mountinfo; overflow or error refuses."""
        data = b""
        try:
            descriptor = os.open(PROC_MOUNTINFO, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                while len(data) <= MAX_MOUNTINFO_BYTES:
                    chunk = os.read(descriptor, MAX_MOUNTINFO_BYTES + 1 - len(data))
                    if not chunk:
                        break
                    data += chunk
            finally:
                os.close(descriptor)
        except OSError:
            raise CatalogFailure(
                CatalogPhase.COLD_STATE, "proc_visibility_unproven"
            ) from None
        if not data or len(data) > MAX_MOUNTINFO_BYTES or not data.endswith(b"\n"):
            raise CatalogFailure(CatalogPhase.COLD_STATE, "proc_visibility_unproven")
        return data

    @staticmethod
    def mount_lines(data: bytes) -> list[tuple[list[str], list[str]]]:
        """Split each complete line at the ` - ` separator; malformed lines refuse.

        Returns (mount fields, filesystem fields) pairs: mount fields are ID,
        parent, device, root, mount point, mount flags and optional fields;
        filesystem fields are type, source and superblock options.
        """
        refusal = CatalogFailure(CatalogPhase.COLD_STATE, "proc_visibility_unproven")
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError:
            raise refusal from None
        lines = []
        for line in text[:-1].split("\n"):
            fields = line.split(" ")
            if "-" not in fields[6:]:
                raise refusal
            separator = fields.index("-", 6)
            mount, filesystem = fields[:separator], fields[separator + 1 :]
            if len(mount) < 6 or len(filesystem) != 3:
                raise refusal
            lines.append((mount, filesystem))
        return lines

    def unfiltered(self, mount: list[str], filesystem: list[str]) -> bool:
        """Whole procfs, allowlisted flags/fields, and no filtering superblock option."""
        return (
            mount[3] == "/"
            and filesystem[0] == "proc"
            and set(mount[5].split(",")) <= PROC_MOUNT_FLAGS
            and all(self.OPTIONAL_FIELD.fullmatch(field) for field in mount[6:])
            and set(filesystem[2].split(",")) <= PROC_SUPER_OPTIONS
        )

    @staticmethod
    def require_alone() -> None:
        """One bounded listing; numeric names must be exactly this PID 1."""
        numeric = set()
        count = 0
        try:
            with os.scandir(PROC_ROOT) as entries:
                for entry in entries:
                    count += 1
                    if count > MAX_PROC_ENTRIES:
                        raise CatalogFailure(
                            CatalogPhase.COLD_STATE, "proc_listing_too_large"
                        )
                    if entry.name.isdigit():
                        numeric.add(entry.name)
        except OSError:
            raise CatalogFailure(
                CatalogPhase.COLD_STATE, "proc_visibility_unproven"
            ) from None
        if numeric != {"1"}:
            raise CatalogFailure(CatalogPhase.COLD_STATE, "descendant_present")


class NativeCatalogBootstrap:
    """One fresh native bootstrap, cold check, export and file binding.

    The native child must exit before any inspection; its exit, not native
    teardown, is the cold mechanism. Sidecars are observed, never deleted.
    """

    NATIVE_CAPTURE_NAME = "native.log"

    def __init__(self, guard: StdoutGuard) -> None:
        """Bind the installed output guard."""
        self.guard = guard

    @classmethod
    def main(cls) -> int:
        """Emit exactly one candidate or failure envelope on the saved stdout."""
        guard = StdoutGuard()
        try:
            guard.install()
            bootstrap = cls(guard)
            fields = bootstrap.native_fields()
            envelope = CandidateEnvelope(
                status="candidate",
                candidate=bootstrap.candidate(fields, FileSetCollector().collect()),
                phase=None,
                code=None,
            )
        except CatalogFailure as error:
            envelope = CandidateEnvelope.failure(error)
        except Exception:  # noqa: BLE001 - fixed code, no diagnostics exported
            envelope = CandidateEnvelope.failure(
                CatalogFailure(CatalogPhase.OUTPUT, "unexpected")
            )
        guard.emit(envelope.model_dump_json())
        return 0 if envelope.status == "candidate" else 1

    def native_fields(self) -> dict:
        """Container checks, fresh directories, native child, cold export."""
        self.check_container()
        self.prepare_directories()
        self.run_child()
        header = self.header()
        before = self.sidecars()
        if not ColdState.admits_before(before):
            # Journal or non-empty WAL: refuse before any SQLite open.
            raise CatalogFailure(CatalogPhase.COLD_STATE, "cold_state_refused")
        fields = SchemaExporter().export(DATABASE_PATH)
        after = self.sidecars()
        try:
            fields["cold_state"] = ColdState(
                header_write=header[0],
                header_read=header[1],
                before=before,
                after=after,
            )
        except ValidationError:
            raise CatalogFailure(
                CatalogPhase.COLD_STATE, "cold_state_refused"
            ) from None
        return fields

    def candidate(self, fields: dict, binding: tuple) -> CatalogCandidate:
        """Validate the full candidate; binding is collected after the last operation."""
        file_sets, entry_points = binding
        try:
            return CatalogCandidate(
                version=1,
                native_revision=NATIVE_MIGRATION_HEAD,
                file_sets=file_sets,
                entry_points=entry_points,
                python_version=platform.python_version(),
                sqlite_version=sqlite3.sqlite_version,
                runtime_files=RuntimeMappings.read(),
                **fields,
            )
        except ValidationError:
            raise CatalogFailure(CatalogPhase.EXPORT, "candidate_invalid") from None

    def check_container(self) -> None:
        """Linux, uid 65532 and no inherited LANGFLOW_* beyond do-not-track."""
        StdoutGuard.require_container()
        inherited = {key for key in os.environ if key.startswith("LANGFLOW_")}
        if (
            inherited - {"LANGFLOW_DO_NOT_TRACK"}
            or os.environ.get("LANGFLOW_DO_NOT_TRACK", "true") != "true"
        ):
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "langflow_environment")

    def prepare_directories(self) -> None:
        """Create every fresh directory exclusively; existing ones refuse."""
        try:
            for directory in FRESH_DIRECTORIES:
                if directory != CAPTURE_DIRECTORY:
                    os.mkdir(directory, 0o700)
        except FileExistsError:
            raise CatalogFailure(
                CatalogPhase.ENVIRONMENT, "directory_not_fresh"
            ) from None

    def run_child(self) -> None:
        """Spawn the native child, wait, prove quiescence, then read the receipt.

        The namespace check runs before spawning so no native work happens in
        a container where the later proof cannot hold. It applies to this
        parent only; the child is never PID 1 and keeps its own preconditions.
        """
        import fcntl

        ProcessQuiescence.require_namespace()

        # The saved stdout sits at >= 10 and fd 3 is free after the guard, so
        # placing the write end at RECEIPT_FD cannot clobber it.
        read_end, write_end = os.pipe()
        receipt = fcntl.fcntl(
            read_end, fcntl.F_DUPFD_CLOEXEC, StdoutGuard.SAVED_MINIMUM_FD
        )
        os.close(read_end)
        try:
            if write_end != RECEIPT_FD:
                os.dup2(write_end, RECEIPT_FD, inheritable=True)
                os.close(write_end)
            else:
                os.set_inheritable(RECEIPT_FD, True)
            capture = os.open(
                os.path.join(CAPTURE_DIRECTORY, self.NATIVE_CAPTURE_NAME),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
            )
            try:
                child = subprocess.Popen(
                    [sys.executable, "-E", "-s", "-c", BOOT_CODE, "catalog.native"],
                    env=CHILD_ENVIRONMENT,
                    cwd=WORK_DIRECTORY,
                    stdin=subprocess.DEVNULL,
                    stdout=capture,
                    stderr=capture,
                    pass_fds=(RECEIPT_FD,),
                    close_fds=True,
                )
            except OSError:
                raise CatalogFailure(
                    CatalogPhase.NATIVE, "child_spawn_failed"
                ) from None
            finally:
                os.close(capture)
                os.close(RECEIPT_FD)
            try:
                returncode = child.wait(timeout=CHILD_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                child.kill()
                try:
                    child.wait(timeout=CHILD_KILL_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
                raise CatalogFailure(CatalogPhase.NATIVE, "child_timeout") from None
            # No receipt byte is read unless no other process could hold fd 3.
            ProcessQuiescence().require()
            data = self.read_receipt(receipt)
        finally:
            os.close(receipt)
        try:
            result = NativeReceipt.model_validate_json(data)
        except ValidationError:
            raise CatalogFailure(CatalogPhase.NATIVE, "receipt_invalid") from None
        if result.status == "failed":
            raise CatalogFailure(CatalogPhase.NATIVE, result.code)
        if returncode != 0:
            raise CatalogFailure(CatalogPhase.NATIVE, "child_exit_invalid")

    @staticmethod
    def read_receipt(receipt: int) -> bytes:
        """Non-blocking read until EOF within a fixed deadline and byte bound."""
        try:
            os.set_blocking(receipt, False)
            poller = select.poll()
            poller.register(receipt, select.POLLIN)
        except OSError:
            raise CatalogFailure(CatalogPhase.NATIVE, "receipt_read_failed") from None
        deadline = time.monotonic() + RECEIPT_READ_SECONDS
        data = b""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CatalogFailure(CatalogPhase.NATIVE, "receipt_timeout")
            try:
                if not poller.poll(remaining * 1000):
                    raise CatalogFailure(CatalogPhase.NATIVE, "receipt_timeout")
                chunk = os.read(receipt, MAX_RECEIPT_BYTES + 1 - len(data))
            except BlockingIOError:
                continue
            except OSError:
                raise CatalogFailure(
                    CatalogPhase.NATIVE, "receipt_read_failed"
                ) from None
            if not chunk:
                return data
            data += chunk
            if len(data) > MAX_RECEIPT_BYTES:
                raise CatalogFailure(CatalogPhase.NATIVE, "receipt_too_large")

    def header(self) -> tuple[int, int]:
        """Header write/read version bytes of the main file; known names only."""
        names = set(os.listdir(DB_DIRECTORY))
        known = {"langflow.db"} | {
            "langflow.db" + suffix for suffix in SIDECAR_SUFFIXES
        }
        if "langflow.db" not in names or names - known:
            raise CatalogFailure(CatalogPhase.COLD_STATE, "database_files_unknown")
        descriptor = os.open(DATABASE_PATH, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise CatalogFailure(CatalogPhase.COLD_STATE, "database_not_regular")
            data = os.read(descriptor, 100)
        finally:
            os.close(descriptor)
        if len(data) != 100 or not data.startswith(b"SQLite format 3\x00"):
            raise CatalogFailure(CatalogPhase.COLD_STATE, "header_invalid")
        return data[18], data[19]

    @staticmethod
    def sidecars(path: str = DATABASE_PATH) -> tuple[SidecarObservation, ...]:
        """Observe each sidecar name; non-regular entries refuse; nothing deleted."""
        observed = []
        for suffix in SIDECAR_SUFFIXES:
            try:
                status = os.lstat(path + suffix)
            except FileNotFoundError:
                observed.append(
                    SidecarObservation(suffix=suffix, present=False, size=None)
                )
                continue
            if not stat.S_ISREG(status.st_mode):
                raise CatalogFailure(CatalogPhase.COLD_STATE, "sidecar_not_regular")
            observed.append(
                SidecarObservation(suffix=suffix, present=True, size=status.st_size)
            )
        return tuple(observed)


if __name__ == "__main__":
    raise SystemExit(NativeCatalogBootstrap.main())
