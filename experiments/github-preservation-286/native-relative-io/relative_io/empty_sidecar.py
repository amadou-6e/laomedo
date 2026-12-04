"""empty-sidecar-v1 fixture run (EMPTY-SIDECAR-PROTOCOL.md); module entry only."""

from contextlib import ExitStack
import json
from pathlib import Path
import platform
import sys
import tempfile

from relative_io.errors import NativeStatusError, UnsupportedRuntime
from relative_io.fixture_steps import attempt, open_admitted_fixture
from relative_io.frozen_copy import FrozenCopyProtocol
from relative_io.models import EmptySidecarCase, EmptySidecarReport, FileId
from relative_io.native import HeldDirectory, NativeApi
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import (
    ACCOUNT_INSERT,
    ACCOUNT_QUERY,
    ACCOUNT_ROWS,
    ARCHIVE_MAIN_NAME,
    EMPTY_CASES,
    EMPTY_INSERTED_ACCOUNT,
    EMPTY_MIN_MAIN_BYTES,
    EMPTY_PREFIX,
    EMPTY_PROTOCOL,
    EXPECTED_SCHEMA,
    FLOW_QUERY,
    FLOW_ROWS,
    HEADER_READ_VERSION_OFFSET,
    HEADER_WRITE_VERSION_OFFSET,
    MAINTENANCE_DIRECTORY,
    MAX_FIXTURE_BYTES,
    ROLLBACK_FORMAT_VERSION,
    SCHEMA_QUERY,
    SOURCE_SIDECAR_NAMES,
    STATUS_OBJECT_NAME_NOT_FOUND,
    STORE_DIRECTORY,
)
from relative_io.utils import format_status


class EmptySidecarProtocol:
    """Two cases, each in a fresh root: rollback main with and without empty sidecars.

    SQLite helpers are the reviewed FrozenCopyProtocol methods, by composition.
    No native FILE observation or create handle remains open while SQLite runs
    and no connection is open while natively observing; the root and directory
    custody holders deliberately stay held for the whole case. Nothing is deleted, renamed, overwritten, retried or
    cleaned up by the runner; facts are recorded, never a safety verdict.
    """

    JOURNAL_NAME, WAL_NAME, SHM_NAME = SOURCE_SIDECAR_NAMES

    def __init__(self, api: NativeApi, sqlite=None) -> None:
        """Retain the API and the composed SQLite helper; nothing is imported yet."""
        self.api = api
        self.sql = FrozenCopyProtocol(api, sqlite)

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse arguments or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": EMPTY_PROTOCOL, "status": "refused"}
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

    def run(self) -> EmptySidecarReport:
        """Run every case in a new root; one case's failure never skips others."""
        cases = tuple(self.run_case(case) for case in EMPTY_CASES)
        sqlite = self.sql.sqlite
        return EmptySidecarReport(
            protocol=EMPTY_PROTOCOL,
            source_sha256=RelativeIoProtocol.source_digests(),
            python=platform.python_version(),
            sqlite_version=None if sqlite is None else sqlite.sqlite_version,
            windows_build=sys.getwindowsversion().build,
            cases=cases,
        )

    def run_case(self, case: str) -> EmptySidecarCase:
        """Fresh admitted root and held directories; facts kept on any failure."""
        facts = EmptySidecarCase.new_facts(case)
        fixture_name, error_type, winerror = None, None, None
        try:
            path = Path(tempfile.mkdtemp(prefix=EMPTY_PREFIX))
            fixture_name = path.name
            with ExitStack() as stack:
                store, _maintenance = open_admitted_fixture(
                    stack, self.api, path, (STORE_DIRECTORY, MAINTENANCE_DIRECTORY)
                )
                self.sequence(path, store, facts, case == "fresh_empty_sidecars")
        except NativeStatusError as error:
            error_type = "NativeStatusError:" + format_status(error.status)
        except Exception as error:
            error_type = type(error).__name__
            winerror = getattr(error, "winerror", None)
        return EmptySidecarCase(case, fixture_name, facts, error_type, winerror)

    @staticmethod
    def attributes(directory: HeldDirectory, name: str, known: dict):
        """(label, length) through ONE attributes handle; only 0xC0000034 is absent."""
        try:
            with directory.open_attributes(name) as handle:
                identity = handle.file_id()
                length = handle.standard().end_of_file
        except NativeStatusError as error:
            if error.status == STATUS_OBJECT_NAME_NOT_FOUND:
                return "absent", None
            return format_status(error.status), None
        label = next((k for k, v in known.items() if v == identity), "other")
        return label, length

    @staticmethod
    def header(directory: HeldDirectory, identity: FileId, length: int):
        """(same_object, byte18, byte19) from one bounded read bound to M and length.

        The caller has already required 100 <= length <= 4096. Other bytes are
        discarded; nothing else is parsed.
        """
        with directory.open_reader(ARCHIVE_MAIN_NAME) as reader:
            if reader.file_id() != identity or reader.standard().end_of_file != length:
                return False, None, None
            data = reader.read_all()
        if len(data) != length:
            return False, None, None
        return (
            True,
            data[HEADER_WRITE_VERSION_OFFSET],
            data[HEADER_READ_VERSION_OFFSET],
        )

    def observe(
        self, store, point: str, known: dict, facts: dict, sidecars: bool
    ) -> bool:
        """Record one native observation point; True only if it is safe to go on.

        Stops at the first unsafe fact: M missing/substituted/out of bounds,
        header not bound or not rollback, journal present, or a sidecar not
        exactly as expected. Later facts of the point stay None.
        """
        facts[f"{point}_reached"] = True
        label, length = self.attributes(store, ARCHIVE_MAIN_NAME, known)
        facts[f"{point}_main_label"] = label
        facts[f"{point}_main_length"] = length
        if (
            label != "M"
            or type(length) is not int
            or not EMPTY_MIN_MAIN_BYTES <= length <= MAX_FIXTURE_BYTES
        ):
            return False
        same, byte18, byte19 = self.header(store, known["M"], length)
        facts[f"{point}_header_same_object"] = same
        if not same:
            return False
        facts[f"{point}_header_18"] = byte18
        facts[f"{point}_header_19"] = byte19
        if (byte18, byte19) != (ROLLBACK_FORMAT_VERSION, ROLLBACK_FORMAT_VERSION):
            return False
        journal, _ = self.attributes(store, self.JOURNAL_NAME, known)
        facts[f"{point}_journal_label"] = journal
        if journal != "absent":
            return False
        created = sidecars and point != "clean"
        for name, key, expected in (
            (self.WAL_NAME, "wal", "W"),
            (self.SHM_NAME, "shm", "H"),
        ):
            label, length = self.attributes(store, name, known)
            facts[f"{point}_{key}_label"] = label
            if not created:
                if label != "absent":
                    return False
                continue
            facts[f"{point}_{key}_length"] = length
            if label != expected or length != 0:
                return False
        return True

    @staticmethod
    def mode(connection) -> str:
        """Safe journal-mode label from a fully fetched PRAGMA journal_mode."""
        rows = connection.execute("PRAGMA journal_mode").fetchall()
        return {(("delete",),): "delete", (("wal",),): "wal"}.get(tuple(rows), "other")

    def read_phase(self, path, facts: dict) -> None:
        """C1 (rw): mode first; literal pre-insert rows only if still DELETE."""
        with ExitStack() as stack:
            connection = self.sql.connect(stack, path, "rw")
            facts["c1_journal_mode"] = self.mode(connection)
            if facts["c1_journal_mode"] != "delete":
                return
            facts["c1_account_rows_match"] = connection.execute(
                ACCOUNT_QUERY
            ).fetchall() == list(ACCOUNT_ROWS)
            facts["c1_flow_rows_match"] = connection.execute(
                FLOW_QUERY
            ).fetchall() == list(FLOW_ROWS)

    def write_phase(self, path, facts: dict) -> None:
        """C2 (rw): no write unless mode is exactly DELETE and foreign keys are on."""
        with ExitStack() as stack:
            connection = self.sql.connect(stack, path, "rw")
            facts["c2_mode_before"] = self.mode(connection)
            if facts["c2_mode_before"] != "delete":
                return
            connection.execute("PRAGMA foreign_keys=ON")
            facts["c2_foreign_keys_on"] = connection.execute(
                "PRAGMA foreign_keys"
            ).fetchall() == [(1,)]
            if not facts["c2_foreign_keys_on"]:
                return
            connection.execute(ACCOUNT_INSERT, EMPTY_INSERTED_ACCOUNT)
            connection.commit()
            facts["c2_inserted"] = True
            facts["c2_mode_after"] = self.mode(connection)

    def verify_phase(self, path, facts: dict) -> None:
        """C3 (ro): mode, literal post-insert rows, schema, integrity, foreign keys."""
        with ExitStack() as stack:
            connection = self.sql.connect(stack, path, "ro")
            facts["c3_journal_mode"] = self.mode(connection)
            if facts["c3_journal_mode"] != "delete":
                return
            facts["c3_account_rows_match"] = connection.execute(
                ACCOUNT_QUERY
            ).fetchall() == [*ACCOUNT_ROWS, EMPTY_INSERTED_ACCOUNT]
            facts["c3_flow_rows_match"] = connection.execute(
                FLOW_QUERY
            ).fetchall() == list(FLOW_ROWS)
            facts["c3_schema_matches"] = connection.execute(
                SCHEMA_QUERY
            ).fetchall() == list(EXPECTED_SCHEMA)
            facts["c3_integrity_ok"] = connection.execute(
                "PRAGMA integrity_check"
            ).fetchall() == [("ok",)]
            facts["c3_foreign_keys_ok"] = (
                connection.execute("PRAGMA foreign_key_check").fetchall() == []
            )

    def sequence(self, path: Path, store, facts: dict, sidecars: bool) -> None:
        """Build M, optionally add W/H, then C1-C3 each followed by an observation.

        Every SQLite phase closes its connection before the native observation;
        an unsafe observation or a non-DELETE mode stops before the next phase.
        """
        known = {}
        created, main_identity = attempt(
            facts,
            "m_created",
            lambda: self.sql.create_empty(store, ARCHIVE_MAIN_NAME),
        )
        if not created:
            return
        known["M"] = main_identity
        main_path = path / STORE_DIRECTORY / ARCHIVE_MAIN_NAME
        if not attempt(
            facts, "source_initialized", lambda: self.sql.initialize_source(main_path)
        )[0]:
            return
        if not self.observe(store, "clean", known, facts, sidecars):
            return
        if sidecars:
            for key, label, name in (
                ("w_create", "W", self.WAL_NAME),
                ("h_create", "H", self.SHM_NAME),
            ):
                made, identity = attempt(
                    facts, key, lambda: self.sql.create_empty(store, name)
                )
                if not made:
                    return
                known[label] = identity
            facts["sidecars_distinct_same_volume"] = (
                len({known["M"], known["W"], known["H"]}) == 3
                and known["W"].volume == known["H"].volume == known["M"].volume
            )
            if not facts["sidecars_distinct_same_volume"]:
                return
            if not self.observe(store, "created", known, facts, sidecars):
                return
        for key, phase, point, modes, required in (
            (
                "c1",
                self.read_phase,
                "after_read",
                ("c1_journal_mode",),
                ("c1_account_rows_match", "c1_flow_rows_match"),
            ),
            (
                "c2",
                self.write_phase,
                "after_write",
                ("c2_mode_before", "c2_mode_after"),
                ("c2_inserted",),
            ),
            ("c3", self.verify_phase, "final", ("c3_journal_mode",), ()),
        ):
            if not attempt(facts, key, lambda: phase(main_path, facts))[0]:
                return
            safe = self.observe(store, point, known, facts, sidecars)
            # ER1: DELETE mode and the phase's own checks before any next phase.
            if (
                not safe
                or any(facts[mode] != "delete" for mode in modes)
                or any(facts[fact] is not True for fact in required)
            ):
                return


if __name__ == "__main__":
    raise SystemExit(EmptySidecarProtocol.main())
