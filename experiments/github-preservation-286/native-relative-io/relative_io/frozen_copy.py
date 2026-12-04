"""frozen-copy-v1 fixture run (FROZEN-COPY-PROTOCOL.md); module entry only."""

from contextlib import ExitStack
import json
from nturl2path import url2pathname
from pathlib import Path, PureWindowsPath
import platform
import sys
import tempfile
import time
from urllib.parse import urlencode, urlsplit

from relative_io.errors import (
    FixtureBudgetExceeded,
    FixtureSqliteRefused,
    FixtureUriRefused,
    NativeStatusError,
    UnsupportedRuntime,
)
from relative_io.fixture_steps import attempt, locate, open_admitted_fixture
from relative_io.models import FileId, FrozenCopyCase, FrozenCopyReport
from relative_io.native import HeldDirectory, NativeApi
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import (
    ACCOUNT_DDL,
    ACCOUNT_INSERT,
    ACCOUNT_QUERY,
    ACCOUNT_ROWS,
    ARCHIVE_MAIN_NAME,
    BACKUP_MAX_CALLBACKS,
    BACKUP_MAX_SECONDS,
    BACKUP_NAME,
    BACKUP_PAGES_PER_STEP,
    CONTROL_QUERY,
    COPY_SIDECAR_NAMES,
    EXPECTED_SCHEMA,
    FLOW_DDL,
    FLOW_INSERT,
    FLOW_QUERY,
    FLOW_ROWS,
    FROZEN_CASES,
    FROZEN_PREFIX,
    FROZEN_PROTOCOL,
    MAINTENANCE_DIRECTORY,
    MAX_FIXTURE_BYTES,
    SCHEMA_QUERY,
    SNAPSHOT_NAME,
    SOURCE_SIDECAR_NAMES,
    SQLITE_PAGE_SIZE,
    STORE_DIRECTORY,
    TEMP_STORE_ALLOWED,
    TEMP_STORE_MEMORY,
)
from relative_io.utils import format_status


class BackupBudget:
    """Backup progress callback with the experiment-only budget.

    Checked only between page batches; it cannot interrupt a batch or SQLite's
    own open retries, so it is not a hard timeout. Its return value is never
    relied on: exceeding the budget RAISES FixtureBudgetExceeded.
    """

    def __init__(self, clock) -> None:
        """Start the clock; no callback has run."""
        self.clock = clock
        self.started = clock()
        self.calls = 0

    def __call__(self, _status: int, _remaining: int, _total: int) -> None:
        """Count one batch; raise beyond 64 callbacks or 10 seconds."""
        self.calls += 1
        if (
            self.calls > BACKUP_MAX_CALLBACKS
            or self.clock() - self.started > BACKUP_MAX_SECONDS
        ):
            raise FixtureBudgetExceeded()


class FrozenCopyProtocol:
    """Two cases, each in a fresh root; SQLite touches the original only to build it.

    M is held exclusively while its bytes are copied and while SQLite works on
    copies. Nothing is deleted, renamed, overwritten, retried or cleaned up by
    the runner; facts are recorded, never a safety verdict.
    """

    SOURCE_SIDECAR_KEYS = ("source_journal_name", "source_wal_name", "source_shm_name")
    SOURCE_AFTER_KEYS = ("source_journal_after", "source_wal_after", "source_shm_after")

    def __init__(self, api: NativeApi, sqlite=None, clock=time.monotonic) -> None:
        """Retain the bound API; SQLite is imported only inside an admitted case."""
        self.api = api
        self.sqlite = sqlite
        self.clock = clock

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse arguments or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": FROZEN_PROTOCOL, "status": "refused"}
        if arguments:
            print(json.dumps({**refused, "code": "no_arguments_allowed"}))
            return 2
        try:
            api = NativeApi()
        except UnsupportedRuntime as error:
            print(json.dumps({**refused, "code": error.code}))
            return 2
        report = cls(api).run()
        print(report.to_json())
        return 0 if report.status == "collected" else 1

    def run(self) -> FrozenCopyReport:
        """Run every case in a new root; one case's failure never skips others."""
        cases = tuple(self.run_case(case) for case in FROZEN_CASES)
        return FrozenCopyReport(
            protocol=FROZEN_PROTOCOL,
            source_sha256=RelativeIoProtocol.source_digests(),
            python=platform.python_version(),
            sqlite_version=None if self.sqlite is None else self.sqlite.sqlite_version,
            windows_build=sys.getwindowsversion().build,
            cases=cases,
        )

    def run_case(self, case: str) -> FrozenCopyCase:
        """Fresh admitted root and held directories; facts kept on any failure."""
        facts = dict.fromkeys(FrozenCopyCase.FACTS[case])
        fixture_name, error_type, winerror = None, None, None
        try:
            path = Path(tempfile.mkdtemp(prefix=FROZEN_PREFIX))
            fixture_name = path.name
            with ExitStack() as stack:
                store, maintenance = open_admitted_fixture(
                    stack, self.api, path, (STORE_DIRECTORY, MAINTENANCE_DIRECTORY)
                )
                getattr(self, case)(stack, path, store, maintenance, facts)
        except NativeStatusError as error:
            error_type = "NativeStatusError:" + format_status(error.status)
        except Exception as error:
            error_type = type(error).__name__
            winerror = getattr(error, "winerror", None)
        return FrozenCopyCase(case, fixture_name, facts, error_type, winerror)

    def database(self):
        """The sqlite3 module, imported on first use inside an admitted case."""
        if self.sqlite is None:
            import sqlite3

            self.sqlite = sqlite3
        return self.sqlite

    @staticmethod
    def uri(path, mode: str) -> str:
        """Exact local-drive file URI with an encoded fixed mode; refuse otherwise.

        The path is decoded once with the Windows url2pathname and must equal
        the admitted path exactly; authority/UNC, query, fragment, relative
        or mismatched paths are refused before SQLite is called.
        """
        if mode not in ("ro", "rw"):
            raise FixtureUriRefused()
        windows = PureWindowsPath(path)
        drive = windows.drive
        if not windows.is_absolute() or len(drive) != 2 or drive[1] != ":":
            raise FixtureUriRefused()
        base = windows.as_uri()
        parts = urlsplit(base)
        if parts.scheme != "file" or parts.netloc or parts.query or parts.fragment:
            raise FixtureUriRefused()
        try:
            decoded = url2pathname(parts.path)
        except OSError:
            raise FixtureUriRefused() from None
        if decoded != str(windows):
            raise FixtureUriRefused()
        return f"{base}?{urlencode({'mode': mode})}"

    def open(self, stack: ExitStack, path, mode: str):
        """Connect by exact URI with timeout 0; close is registered at once."""
        uri = self.uri(path, mode)
        connection = self.database().connect(uri, uri=True, timeout=0)
        stack.callback(connection.close)
        return connection

    @staticmethod
    def configure(connection) -> None:
        """First statement: memory temp store; refuse readback or build mismatch."""
        connection.execute("PRAGMA temp_store=MEMORY")
        if connection.execute("PRAGMA temp_store").fetchall() != [(TEMP_STORE_MEMORY,)]:
            raise FixtureSqliteRefused()
        values = [
            option[0].split("=", 1)[1]
            for option in connection.execute("PRAGMA compile_options").fetchall()
            if type(option[0]) is str and option[0].startswith("TEMP_STORE=")
        ]
        if len(values) != 1 or values[0] not in TEMP_STORE_ALLOWED:
            raise FixtureSqliteRefused()

    def connect(self, stack: ExitStack, path, mode: str):
        """Open and configure; the connection closes with `stack` on every path."""
        connection = self.open(stack, path, mode)
        self.configure(connection)
        return connection

    def initialize_source(self, path) -> None:
        """Build the literal fixture in the empty owned M, commit and close."""
        with ExitStack() as stack:
            connection = self.connect(stack, path, "rw")
            connection.execute(f"PRAGMA page_size={SQLITE_PAGE_SIZE}")
            if connection.execute("PRAGMA page_size").fetchall() != [
                (SQLITE_PAGE_SIZE,)
            ]:
                raise FixtureSqliteRefused()
            if connection.execute("PRAGMA journal_mode=DELETE").fetchall() != [
                ("delete",)
            ]:
                raise FixtureSqliteRefused()
            connection.execute("PRAGMA foreign_keys=ON")
            if connection.execute("PRAGMA foreign_keys").fetchall() != [(1,)]:
                raise FixtureSqliteRefused()
            connection.execute(ACCOUNT_DDL)
            connection.execute(FLOW_DDL)
            for row in ACCOUNT_ROWS:
                connection.execute(ACCOUNT_INSERT, row)
            for row in FLOW_ROWS:
                connection.execute(FLOW_INSERT, row)
            connection.commit()

    def backup_copy(self, snapshot_path, backup_path, budget: BackupBudget) -> None:
        """Back up the read-only snapshot into the owned empty backup; close both."""
        with ExitStack() as stack:
            source = self.connect(stack, snapshot_path, "ro")
            destination = self.connect(stack, backup_path, "rw")
            source.backup(
                destination, pages=BACKUP_PAGES_PER_STEP, progress=budget, sleep=0
            )

    def verify(self, path, prefix: str, facts: dict) -> None:
        """Read-only checks against the literal oracle; counts only are reported."""
        with ExitStack() as stack:
            connection = self.connect(stack, path, "ro")
            facts[f"{prefix}_integrity_ok"] = connection.execute(
                "PRAGMA integrity_check"
            ).fetchall() == [("ok",)]
            facts[f"{prefix}_foreign_keys_ok"] = (
                connection.execute("PRAGMA foreign_key_check").fetchall() == []
            )
            facts[f"{prefix}_schema_matches"] = connection.execute(
                SCHEMA_QUERY
            ).fetchall() == list(EXPECTED_SCHEMA)
            accounts = connection.execute(ACCOUNT_QUERY).fetchall()
            flows = connection.execute(FLOW_QUERY).fetchall()
            facts[f"{prefix}_account_rows_match"] = accounts == list(ACCOUNT_ROWS)
            facts[f"{prefix}_flow_rows_match"] = flows == list(FLOW_ROWS)
            facts[f"{prefix}_account_count"] = len(accounts)
            facts[f"{prefix}_flow_count"] = len(flows)

    @staticmethod
    def create_empty(directory: HeldDirectory, name: str) -> FileId:
        """FILE_CREATE an empty file, close it unwritten; return its identity."""
        with directory.create_file(name) as handle:
            return handle.file_id()

    @staticmethod
    def identity_at(directory: HeldDirectory, name: str) -> FileId:
        """Identity at a fixed name through a fresh attributes-only open."""
        with directory.open_attributes(name) as handle:
            return handle.file_id()

    @staticmethod
    def sidecars(directory, names, keys, known: dict, facts: dict) -> bool:
        """Record each fixed sidecar name's label; True only if all are absent."""
        for name, key in zip(names, keys, strict=True):
            facts[key] = locate(directory, name, known)
        return all(facts[key] == "absent" for key in keys)

    def hold_source(self, stack, path: Path, store, facts: dict, known: dict):
        """Steps 1-5: create and build M, require no sidecars, hold and read it.

        Returns (held M, bytes) or None at the first stop. M stays held by
        `stack` until the case ends; nothing is written through it.
        """
        created, m_identity = attempt(
            facts, "m_created", lambda: self.create_empty(store, ARCHIVE_MAIN_NAME)
        )
        if not created:
            return None
        known["M"] = m_identity
        source_path = path / STORE_DIRECTORY / ARCHIVE_MAIN_NAME
        if not attempt(
            facts, "source_initialized", lambda: self.initialize_source(source_path)
        )[0]:
            return None
        if not self.sidecars(
            store, SOURCE_SIDECAR_NAMES, self.SOURCE_SIDECAR_KEYS, known, facts
        ):
            return None
        opened, held = attempt(
            facts, "m_open", lambda: store.open_read_write_exclusive(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return None
        stack.enter_context(held)
        facts["m_identity_matches_created"] = held.file_id() == m_identity
        size = held.standard().end_of_file
        facts["m_held_end_of_file"] = size
        facts["m_size_within_limit"] = 0 < size <= MAX_FIXTURE_BYTES
        if not facts["m_identity_matches_created"] or not facts["m_size_within_limit"]:
            return None
        read, data = attempt(facts, "m_read", held.read_all)
        if not read:
            return None
        facts["m_read_length"] = len(data)
        return held, data

    @staticmethod
    def recheck_main(store, held, data: bytes, known: dict, facts: dict) -> None:
        """Step 9: M's bytes, identity, EOF and name through the still-held handle."""
        if not attempt(facts, "m_rewind", held.rewind)[0]:
            return
        facts["m_bytes_unchanged"] = held.read_all() == data
        facts["m_identity_unchanged"] = held.file_id() == known["M"]
        if "m_end_of_file_unchanged" in facts:
            facts["m_end_of_file_unchanged"] = (
                held.standard().end_of_file == facts["m_held_end_of_file"]
            )
        facts["main_name_label"] = locate(store, ARCHIVE_MAIN_NAME, known)

    def held_copy_backup(self, stack, path, store, maintenance, facts):
        """Case 1: raw snapshot through held M; SQLite backup/verify on copies only."""
        known = {}
        source = self.hold_source(stack, path, store, facts, known)
        if source is None:
            return
        held, data = source
        snapshot_path = path / MAINTENANCE_DIRECTORY / SNAPSHOT_NAME
        backup_path = path / MAINTENANCE_DIRECTORY / BACKUP_NAME
        opened, snapshot = attempt(
            facts, "snapshot_create", lambda: maintenance.create_file(SNAPSHOT_NAME)
        )
        if not opened:
            return
        stack.enter_context(snapshot)
        known["S"] = snapshot.file_id()
        if not attempt(facts, "snapshot_write", lambda: snapshot.write_all(data))[0]:
            return
        facts["snapshot_identity_distinct"] = known["S"] != known["M"]
        facts["snapshot_same_volume"] = known["S"].volume == known["M"].volume
        if not attempt(facts, "snapshot_close", snapshot.close)[0]:
            return
        with maintenance.open_reader(SNAPSHOT_NAME) as reader:
            facts["snapshot_bytes_equal"] = (
                reader.file_id() == known["S"] and reader.read_all() == data
            )
        if not (
            facts["snapshot_identity_distinct"]
            and facts["snapshot_same_volume"]
            and facts["snapshot_bytes_equal"]
        ):
            return
        created, backup_identity = attempt(
            facts, "backup_create", lambda: self.create_empty(maintenance, BACKUP_NAME)
        )
        if not created:
            return
        known["B"] = backup_identity
        facts["backup_identity_distinct"] = backup_identity not in (
            known["M"],
            known["S"],
        )
        facts["backup_same_volume"] = backup_identity.volume == known["M"].volume
        if not (facts["backup_identity_distinct"] and facts["backup_same_volume"]):
            return
        if not self.sidecars(
            maintenance,
            COPY_SIDECAR_NAMES,
            FrozenCopyCase.BEFORE_COPY_SIDECARS,
            known,
            facts,
        ):
            return
        budget = BackupBudget(self.clock)
        backed_up, _ = attempt(
            facts,
            "backup",
            lambda: self.backup_copy(snapshot_path, backup_path, budget),
        )
        facts["backup_callbacks"] = budget.calls
        if not backed_up:
            return
        if not self.sidecars(
            maintenance,
            COPY_SIDECAR_NAMES,
            FrozenCopyCase.AFTER_BACKUP_SIDECARS,
            known,
            facts,
        ):
            return
        facts["snapshot_identity_after_backup"] = (
            self.identity_at(maintenance, SNAPSHOT_NAME) == known["S"]
        )
        facts["backup_identity_after_backup"] = (
            self.identity_at(maintenance, BACKUP_NAME) == known["B"]
        )
        if not (
            facts["snapshot_identity_after_backup"]
            and facts["backup_identity_after_backup"]
        ):
            return
        for prefix, copy_path in (("snapshot", snapshot_path), ("backup", backup_path)):
            if not attempt(
                facts,
                f"{prefix}_verify",
                lambda: self.verify(copy_path, prefix, facts),
            )[0]:
                return
        if not self.sidecars(
            maintenance,
            COPY_SIDECAR_NAMES,
            FrozenCopyCase.AFTER_VERIFY_SIDECARS,
            known,
            facts,
        ):
            return
        facts["snapshot_name_label"] = locate(maintenance, SNAPSHOT_NAME, known)
        facts["backup_name_label"] = locate(maintenance, BACKUP_NAME, known)
        for prefix, name, label in (
            ("snapshot", SNAPSHOT_NAME, "S"),
            ("backup", BACKUP_NAME, "B"),
        ):
            with maintenance.open_attributes(name) as handle:
                facts[f"{prefix}_identity_final"] = handle.file_id() == known[label]
                facts[f"{prefix}_end_of_file_final"] = handle.standard().end_of_file
        # Every copy connection is closed here; M is still held.
        self.recheck_main(store, held, data, known, facts)

    def sqlite_control(self, source_path, facts: dict) -> None:
        """Read-only SQLite open of the held original; one SELECT only if it opens.

        A connect failure leaves sqlite_query None (not attempted). A setup
        failure propagates as a lifecycle error, leaving the query unreached.
        An unexpected connection is closed without any mutation.
        """
        with ExitStack() as stack:
            opened, connection = attempt(
                facts, "sqlite_connect", lambda: self.open(stack, source_path, "ro")
            )
            if not opened:
                return
            self.configure(connection)
            attempt(
                facts,
                "sqlite_query",
                lambda: connection.execute(CONTROL_QUERY).fetchall(),
            )

    def held_original_sqlite_refused(self, stack, path, store, maintenance, facts):
        """Case 2: native and SQLite opens of the original while M is held."""
        known = {}
        source = self.hold_source(stack, path, store, facts, known)
        if source is None:
            return
        held, data = source
        source_path = path / STORE_DIRECTORY / ARCHIVE_MAIN_NAME
        opened, reader = attempt(
            facts,
            "native_reader_open",
            lambda: self.api.open_ordinary_reader(source_path),
        )
        if opened:
            reader.close()
        self.sqlite_control(source_path, facts)
        self.recheck_main(store, held, data, known, facts)
        self.sidecars(store, SOURCE_SIDECAR_NAMES, self.SOURCE_AFTER_KEYS, known, facts)


if __name__ == "__main__":
    raise SystemExit(FrozenCopyProtocol.main())
