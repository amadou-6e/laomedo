"""Supporting: frozen-copy-v1 URI, SQLite lifecycle, runner steps and labels.

Fakes only: no sqlite3 connection and no Windows call is made by these tests.
"""

from contextlib import ExitStack
import json
from nturl2path import url2pathname
from pathlib import PureWindowsPath
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from tests.support import frozen_report

from relative_io.errors import (
    FixtureBudgetExceeded,
    FixtureSqliteRefused,
    FixtureUriRefused,
)
from relative_io.frozen_copy import BackupBudget, FrozenCopyProtocol
from relative_io.models import FileId, FrozenCopyCase, StandardFacts

ACCOUNT_DDL = "CREATE TABLE account(id INTEGER PRIMARY KEY, label TEXT NOT NULL)"
FLOW_DDL = (
    "CREATE TABLE flow(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL"
    " REFERENCES account(id), name TEXT NOT NULL)"
)


class FakeSqliteError(Exception):
    """Stand-in for sqlite3.Error carrying an optional extended code."""

    def __init__(self, code=None):
        super().__init__("private message that must never be reported")
        if code is not None:
            self.sqlite_errorcode = code


class FakeConnection:
    """Records statements; answers with hand-written literal rows."""

    def __init__(self, owner, uri, overrides):
        self.owner, self.uri = owner, uri
        self.executed, self.closed, self.committed = [], False, False
        self.responses = {
            "PRAGMA temp_store": [(2,)],
            "PRAGMA compile_options": [("THREADSAFE=1",), ("TEMP_STORE=1",)],
            "PRAGMA page_size": [(512,)],
            "PRAGMA journal_mode=DELETE": [("delete",)],
            "PRAGMA foreign_keys": [(1,)],
            "PRAGMA integrity_check": [("ok",)],
            "PRAGMA foreign_key_check": [],
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name": [
                ("table", "account", "account", ACCOUNT_DDL),
                ("table", "flow", "flow", FLOW_DDL),
            ],
            "SELECT * FROM account ORDER BY id": [(1, "alpha"), (2, "beta")],
            "SELECT * FROM flow ORDER BY id": [
                (10, 1, "one"),
                (11, 2, "two"),
                (12, 1, "three"),
            ],
            "SELECT count(*) FROM sqlite_schema": [(2,)],
        }
        self.responses.update(overrides)

    def execute(self, sql, parameters=()):
        assert not self.closed, "statement after close"
        self.executed.append((sql, parameters))
        response = self.responses.get(sql, [])
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(fetchall=lambda: list(response))

    def commit(self):
        self.committed = True

    def backup(self, target, pages, progress, sleep):
        self.owner.backups.append((self, target, pages, progress, sleep))
        for _ in range(self.owner.backup_batches):
            progress(0, 0, 0)

    def close(self):
        self.closed = True


class FakeSqlite:
    """Fake sqlite3 module: connect records URIs; optional connect error."""

    sqlite_version = "3.45.3"

    def __init__(self, overrides=None, connect_error=None, backup_batches=4):
        self.overrides = overrides or {}
        self.connect_error = connect_error
        self.backup_batches = backup_batches
        self.connections, self.uris, self.backups = [], [], []

    def connect(self, database, **kwargs):
        self.uris.append((database, kwargs.get("uri"), kwargs.get("timeout")))
        if self.connect_error is not None:
            raise self.connect_error
        connection = FakeConnection(self, database, self.overrides)
        self.connections.append(connection)
        return connection


class FakeClock:
    """Manually advanced monotonic clock."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class UriTest(unittest.TestCase):
    def test_encodes_space_percent_and_hash_without_double_decode(self):
        path = PureWindowsPath(r"C:\a b\%41\#x\flow.db")
        uri = FrozenCopyProtocol.uri(path, "ro")
        self.assertEqual(uri, "file:///C:/a%20b/%2541/%23x/flow.db?mode=ro")
        parts = urlsplit(uri)
        self.assertEqual((parts.fragment, parts.netloc), ("", ""))
        self.assertEqual(url2pathname(parts.path), r"C:\a b\%41\#x\flow.db")

    def test_refuses_non_exact_paths_and_modes(self):
        for path, mode in (
            ("flow.db", "ro"),
            (r"C:flow.db", "ro"),
            (r"\\server\share\flow.db", "ro"),
            (r"c:\fixture\flow.db", "ro"),
            (r"C:\fixture\flow.db", "rwc"),
            (r"C:\fixture\flow.db", "ro&immutable=1"),
            (r"C:\fixture\flow.db", "memory"),
        ):
            with self.subTest(path=path, mode=mode):
                with self.assertRaises(FixtureUriRefused):
                    FrozenCopyProtocol.uri(PureWindowsPath(path), mode)

    def test_refusal_happens_before_connect(self):
        sqlite = FakeSqlite()
        protocol = FrozenCopyProtocol(MagicMock(), sqlite)
        with ExitStack() as stack, self.assertRaises(FixtureUriRefused):
            protocol.open(stack, PureWindowsPath("relative.db"), "ro")
        self.assertEqual(sqlite.uris, [])

    def test_connect_uses_uri_flag_and_zero_timeout(self):
        sqlite = FakeSqlite()
        protocol = FrozenCopyProtocol(MagicMock(), sqlite)
        with ExitStack() as stack:
            protocol.open(stack, PureWindowsPath(r"C:\f\flow.db"), "rw")
        self.assertEqual(sqlite.uris, [("file:///C:/f/flow.db?mode=rw", True, 0)])
        self.assertTrue(sqlite.connections[0].closed)


class ConfigurationTest(unittest.TestCase):
    PATH = PureWindowsPath(r"C:\f\flow.db")

    def connect(self, overrides):
        sqlite = FakeSqlite(overrides)
        protocol = FrozenCopyProtocol(MagicMock(), sqlite)
        with ExitStack() as stack:
            protocol.connect(stack, self.PATH, "ro")
        return sqlite.connections[0]

    def test_memory_temp_store_is_first_statement(self):
        connection = self.connect({})
        self.assertEqual(connection.executed[0][0], "PRAGMA temp_store=MEMORY")
        self.assertTrue(connection.closed)

    def test_unsupported_configuration_refuses_and_still_closes(self):
        for overrides in (
            {"PRAGMA temp_store": [(0,)]},
            {"PRAGMA temp_store": [(1,)]},
            {"PRAGMA temp_store": []},
            {"PRAGMA compile_options": [("THREADSAFE=1",)]},
            {"PRAGMA compile_options": [("TEMP_STORE=0",)]},
            {"PRAGMA compile_options": [("TEMP_STORE=9",)]},
            {"PRAGMA compile_options": [("TEMP_STORE=1",), ("TEMP_STORE=2",)]},
        ):
            sqlite = FakeSqlite(overrides)
            protocol = FrozenCopyProtocol(MagicMock(), sqlite)
            with self.subTest(overrides=overrides):
                with self.assertRaises(FixtureSqliteRefused):
                    with ExitStack() as stack:
                        protocol.connect(stack, self.PATH, "ro")
                self.assertTrue(sqlite.connections[0].closed)

    def test_initialization_uses_literal_ddl_rows_and_order(self):
        sqlite = FakeSqlite()
        FrozenCopyProtocol(MagicMock(), sqlite).initialize_source(self.PATH)
        connection = sqlite.connections[0]
        statements = [sql for sql, _ in connection.executed]
        self.assertLess(
            statements.index("PRAGMA page_size=512"), statements.index(ACCOUNT_DDL)
        )
        self.assertEqual(
            [entry for entry in connection.executed if entry[0].startswith("INSERT")],
            [
                ("INSERT INTO account(id, label) VALUES (?, ?)", (1, "alpha")),
                ("INSERT INTO account(id, label) VALUES (?, ?)", (2, "beta")),
                (
                    "INSERT INTO flow(id, account_id, name) VALUES (?, ?, ?)",
                    (10, 1, "one"),
                ),
                (
                    "INSERT INTO flow(id, account_id, name) VALUES (?, ?, ?)",
                    (11, 2, "two"),
                ),
                (
                    "INSERT INTO flow(id, account_id, name) VALUES (?, ?, ?)",
                    (12, 1, "three"),
                ),
            ],
        )
        self.assertIn(FLOW_DDL, statements)
        self.assertFalse(any(sql.rstrip().endswith(";") for sql in statements))
        self.assertTrue(connection.committed and connection.closed)

    def test_initialization_refusal_creates_nothing_and_closes(self):
        for overrides in (
            {"PRAGMA page_size": [(4096,)]},
            {"PRAGMA journal_mode=DELETE": [("wal",)]},
            {"PRAGMA foreign_keys": [(0,)]},
        ):
            sqlite = FakeSqlite(overrides)
            protocol = FrozenCopyProtocol(MagicMock(), sqlite)
            with self.subTest(overrides=overrides):
                with self.assertRaises(FixtureSqliteRefused):
                    protocol.initialize_source(self.PATH)
                connection = sqlite.connections[0]
                self.assertNotIn(ACCOUNT_DDL, [s for s, _ in connection.executed])
                self.assertFalse(connection.committed)
                self.assertTrue(connection.closed)

    def test_verify_compares_literal_oracle(self):
        facts = {}
        FrozenCopyProtocol(MagicMock(), FakeSqlite()).verify(self.PATH, "backup", facts)
        self.assertEqual(
            facts,
            {
                "backup_integrity_ok": True,
                "backup_foreign_keys_ok": True,
                "backup_schema_matches": True,
                "backup_account_rows_match": True,
                "backup_flow_rows_match": True,
                "backup_account_count": 2,
                "backup_flow_count": 3,
            },
        )

    def test_verify_detects_extra_schema_and_changed_rows(self):
        extra = [
            ("table", "account", "account", ACCOUNT_DDL),
            ("table", "flow", "flow", FLOW_DDL),
            ("index", "x", "flow", "CREATE INDEX x ON flow(name)"),
        ]
        sqlite = FakeSqlite(
            {
                "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name": extra,
                "SELECT * FROM account ORDER BY id": [(1, "alpha"), (2, "BETA")],
            }
        )
        facts = {}
        FrozenCopyProtocol(MagicMock(), sqlite).verify(self.PATH, "snapshot", facts)
        self.assertIs(facts["snapshot_schema_matches"], False)
        self.assertIs(facts["snapshot_account_rows_match"], False)
        self.assertEqual(facts["snapshot_account_count"], 2)
        self.assertTrue(sqlite.connections[0].closed)


class BackupBudgetTest(unittest.TestCase):
    def test_raises_after_64_callbacks(self):
        budget = BackupBudget(FakeClock())
        for _ in range(64):
            self.assertIsNone(budget(0, 0, 0))
        with self.assertRaises(FixtureBudgetExceeded):
            budget(0, 0, 0)

    def test_raises_after_ten_seconds_at_next_batch(self):
        clock = FakeClock()
        budget = BackupBudget(clock)
        clock.now = 10.0
        self.assertIsNone(budget(0, 0, 0))
        clock.now = 10.5
        with self.assertRaises(FixtureBudgetExceeded) as caught:
            budget(0, 0, 0)
        self.assertEqual(caught.exception.code, "fixture_budget_exceeded")

    def test_backup_passes_budget_and_closes_on_refusal(self):
        sqlite = FakeSqlite(backup_batches=65)
        protocol = FrozenCopyProtocol(MagicMock(), sqlite)
        budget = BackupBudget(FakeClock())
        with self.assertRaises(FixtureBudgetExceeded):
            protocol.backup_copy(
                PureWindowsPath(r"C:\f\flow.db.snapshot"),
                PureWindowsPath(r"C:\f\flow.db.backup"),
                budget,
            )
        source, target = sqlite.connections
        self.assertEqual(sqlite.backups[0][1:], (target, 1, budget, 0))
        self.assertTrue(source.closed and target.closed)
        self.assertEqual([uri[0][-7:] for uri in sqlite.uris], ["mode=ro", "mode=rw"])
        self.assertEqual(budget.calls, 65)


class RunnerTest(unittest.TestCase):
    DATA = b"S" * 2048
    IDS = {
        "flow.db": FileId(7, b"\x01" * 16),
        "flow.db.snapshot": FileId(7, b"\x02" * 16),
        "flow.db.backup": FileId(7, b"\x03" * 16),
    }

    def setUp(self):
        self.sqlite = FakeSqlite()
        self.api = MagicMock()
        self.protocol = FrozenCopyProtocol(self.api, self.sqlite, FakeClock())
        self.labels = {"flow.db": "M", "flow.db.snapshot": "S", "flow.db.backup": "B"}
        self.store, self.maintenance = MagicMock(), MagicMock()
        self.held = self.store.open_read_write_exclusive.return_value
        self.held.file_id.return_value = self.IDS["flow.db"]
        self.held.standard.return_value = StandardFacts(1, False, len(self.DATA))
        self.held.read_all.return_value = self.DATA
        snapshot = self.maintenance.create_file.return_value
        snapshot.file_id.return_value = self.IDS["flow.db.snapshot"]
        reader = self.maintenance.open_reader.return_value.__enter__.return_value
        reader.file_id.return_value = self.IDS["flow.db.snapshot"]
        reader.read_all.return_value = self.DATA

        def attributes(name):
            handle = MagicMock()
            handle.__enter__.return_value = handle
            handle.file_id.return_value = self.IDS[name]
            handle.standard.return_value = StandardFacts(1, False, len(self.DATA))
            return handle

        self.maintenance.open_attributes.side_effect = attributes
        for target in ("create_empty", "identity_at"):
            patcher = patch.object(
                FrozenCopyProtocol,
                target,
                side_effect=lambda _directory, fixed: self.IDS[fixed],
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch(
            "relative_io.frozen_copy.locate",
            side_effect=lambda _d, name, _k: self.labels.get(name, "absent"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_step(self, case):
        facts = dict.fromkeys(FrozenCopyCase.FACTS[case])
        with ExitStack() as stack:
            getattr(self.protocol, case)(
                stack,
                PureWindowsPath(r"C:\laomedo-286-frozen-copy-x"),
                self.store,
                self.maintenance,
                facts,
            )
        return facts

    def test_full_fake_run_is_feasible_and_m_is_never_written(self):
        def rewind():
            self.assertTrue(all(c.closed for c in self.sqlite.connections))

        self.held.rewind.side_effect = rewind
        facts = self.run_step("held_copy_backup")
        report = frozen_report({"held_copy_backup": facts})
        self.assertEqual(report.backup_access_feasible, "yes")
        self.held.rewind.assert_called_once_with()
        for method in ("write_all", "set_length", "flush", "move_without_replace"):
            getattr(self.held, method).assert_not_called()
        modes = [uri[0].rsplit("=", 1)[1] for uri in self.sqlite.uris]
        self.assertEqual(modes, ["rw", "ro", "rw", "ro", "ro"])
        self.assertTrue(all(c.closed for c in self.sqlite.connections))
        self.assertFalse(
            any("immutable" in uri[0] or "nolock" in uri[0] for uri in self.sqlite.uris)
        )

    def test_source_sidecar_presence_stops_before_holding_m(self):
        self.labels["flow.db-journal"] = "other"
        facts = self.run_step("held_copy_backup")
        self.assertEqual(facts["source_journal_name"], "other")
        self.store.open_read_write_exclusive.assert_not_called()
        self.assertEqual(len(self.sqlite.connections), 1)

    def test_empty_or_oversized_main_stops_before_read(self):
        for size in (0, 4097):
            with self.subTest(size=size):
                self.held.standard.return_value = StandardFacts(1, False, size)
                facts = self.run_step("held_copy_backup")
                self.assertIs(facts["m_size_within_limit"], False)
                self.held.read_all.assert_not_called()
                self.maintenance.create_file.assert_not_called()

    def test_copy_sidecar_before_backup_stops_without_copy_connection(self):
        self.labels["flow.db.backup-wal"] = "0xC0000022"
        facts = self.run_step("held_copy_backup")
        self.assertEqual(facts["backup_wal_before"], "0xC0000022")
        self.assertIsNone(facts["backup"])
        self.assertEqual(len(self.sqlite.connections), 1)

    def test_sidecar_after_backup_stops_before_any_verifier(self):
        original = self.protocol.sidecars
        calls = []

        def sidecars(directory, names, keys, known, facts):
            calls.append(keys)
            if keys == FrozenCopyCase.AFTER_BACKUP_SIDECARS:
                self.labels["flow.db.backup-journal"] = "other"
            return original(directory, names, keys, known, facts)

        with patch.object(self.protocol, "sidecars", side_effect=sidecars):
            facts = self.run_step("held_copy_backup")
        self.assertEqual(facts["backup_journal_after_backup"], "other")
        self.assertIsNone(facts["snapshot_verify"])
        self.assertEqual(len(self.sqlite.connections), 3)
        self.held.rewind.assert_not_called()

    def test_budget_refusal_retains_count_and_skips_verification(self):
        self.sqlite.backup_batches = 65
        facts = self.run_step("held_copy_backup")
        self.assertEqual(facts["backup"], "error:FixtureBudgetExceeded")
        self.assertEqual(facts["backup_callbacks"], 65)
        self.assertIsNone(facts["snapshot_verify"])
        self.assertTrue(all(c.closed for c in self.sqlite.connections))

    def test_negative_connect_cantopen_leaves_query_unattempted(self):
        sharing = OSError()
        sharing.winerror = 32
        self.api.open_ordinary_reader.side_effect = sharing
        original_connect = self.sqlite.connect

        def connect(database, **kwargs):
            if self.sqlite.connections:
                raise FakeSqliteError(14)
            return original_connect(database, **kwargs)

        with patch.object(self.sqlite, "connect", side_effect=connect):
            facts = self.run_step("held_original_sqlite_refused")
        self.assertEqual(facts["sqlite_connect"], "sqlite:14")
        self.assertIsNone(facts["sqlite_query"])
        report = frozen_report({"held_original_sqlite_refused": facts})
        self.assertEqual(report.sqlite_open_refused, "refused_unattributed")
        self.assertEqual(report.status, "collected")

    def test_negative_unexpected_open_runs_one_select_and_closes(self):
        facts = self.run_step("held_original_sqlite_refused")
        control = self.sqlite.connections[1]
        self.assertEqual(facts["sqlite_query"], "succeeded")
        selects = [s for s, _ in control.executed if s.startswith("SELECT")]
        self.assertEqual(selects, ["SELECT count(*) FROM sqlite_schema"])
        self.assertFalse(control.committed)
        self.assertTrue(control.closed)

    def test_negative_setup_failure_closes_and_leaves_query_unreached(self):
        self.sqlite.overrides = {"PRAGMA temp_store": [(0,)]}
        facts = dict.fromkeys(FrozenCopyCase.FACTS["held_original_sqlite_refused"])
        with self.assertRaises(FixtureSqliteRefused):
            self.protocol.sqlite_control(PureWindowsPath(r"C:\f\flow.db"), facts)
        self.assertEqual(facts["sqlite_connect"], "succeeded")
        self.assertIsNone(facts["sqlite_query"])
        self.assertTrue(self.sqlite.connections[0].closed)

    def test_sqlite_codes_never_carry_messages(self):
        facts = dict.fromkeys(FrozenCopyCase.FACTS["held_original_sqlite_refused"])
        for error, expected in (
            (FakeSqliteError(270), "sqlite:270"),
            (FakeSqliteError(), "error:FakeSqliteError"),
        ):
            self.sqlite.connect_error = error
            with self.subTest(expected=expected):
                self.protocol.sqlite_control(PureWindowsPath(r"C:\f\flow.db"), facts)
                self.assertEqual(facts["sqlite_connect"], expected)

    def test_reparse_root_refuses_both_cases_before_children(self):
        for case in ("held_copy_backup", "held_original_sqlite_refused"):
            root = MagicMock()
            root.attribute_tag.return_value = SimpleNamespace(
                is_directory=True, is_reparse=True
            )
            context = MagicMock()
            context.__enter__.return_value = root
            sqlite = FakeSqlite()
            with (
                self.subTest(case=case),
                patch(
                    "relative_io.frozen_copy.tempfile.mkdtemp",
                    return_value="laomedo-286-frozen-copy-x",
                ),
                patch(
                    "relative_io.fixture_steps.HeldDirectory.open_root",
                    return_value=context,
                ),
            ):
                result = FrozenCopyProtocol(MagicMock(), sqlite).run_case(case)
                root.create_directory.assert_not_called()
                self.assertEqual(result.lifecycle_error_type, "ValueError")
                self.assertEqual(sqlite.uris, [])
                self.assertTrue(all(v is None for v in result.facts.values()))


class LabelTest(unittest.TestCase):
    COPY = "held_copy_backup"
    CONTROL = "held_original_sqlite_refused"

    def test_hypothetical_full_observation(self):
        report = frozen_report()
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.backup_access_feasible, "yes")
        self.assertEqual(report.sqlite_open_refused, "refused_unattributed")
        self.assertIs(report.migration_ready, False)

    def test_every_copy_fact_mutant_is_not_feasible(self):
        for key in FrozenCopyCase.FACTS[self.COPY]:
            if key in FrozenCopyCase.INTEGER_FACTS:
                bad = (None, 0, 4097, 65)
            else:
                bad = (None, False, "other", "error:OSError", "sqlite:14")
            for value in bad:
                with self.subTest(key=key, value=value):
                    report = frozen_report({self.COPY: {key: value}})
                    self.assertEqual(report.backup_access_feasible, "unclassified")

    def test_unequal_lengths_are_not_feasible(self):
        report = frozen_report({self.COPY: {"m_read_length": 2047}})
        self.assertEqual(report.backup_access_feasible, "unclassified")

    def test_every_control_fact_mutant_is_unclassified(self):
        for key in FrozenCopyCase.FACTS[self.CONTROL]:
            if key in ("sqlite_connect", "sqlite_query"):
                continue
            if key in FrozenCopyCase.INTEGER_FACTS:
                bad = (None, 0, 4097)
            else:
                bad = (None, False, "other", "winerror:5")
            for value in bad:
                with self.subTest(key=key, value=value):
                    report = frozen_report({self.CONTROL: {key: value}})
                    self.assertEqual(report.sqlite_open_refused, "unclassified")

    def test_only_primary_cantopen_is_refused(self):
        cases = (
            ({"sqlite_connect": "sqlite:14"}, "refused_unattributed"),
            ({"sqlite_connect": "sqlite:270"}, "refused_unattributed"),
            ({"sqlite_connect": "sqlite:5"}, "unclassified"),
            ({"sqlite_connect": "sqlite:1"}, "unclassified"),
            ({"sqlite_connect": "error:OperationalError"}, "unclassified"),
            (
                {"sqlite_connect": "succeeded", "sqlite_query": "sqlite:14"},
                "refused_unattributed",
            ),
            (
                {"sqlite_connect": "succeeded", "sqlite_query": "succeeded"},
                "unclassified",
            ),
            ({"sqlite_connect": "succeeded", "sqlite_query": None}, "unclassified"),
            (
                {"sqlite_connect": "sqlite:14", "sqlite_query": "sqlite:14"},
                "unclassified",
            ),
        )
        for changes, expected in cases:
            with self.subTest(changes=changes):
                report = frozen_report({self.CONTROL: changes})
                self.assertEqual(report.sqlite_open_refused, expected)

    def test_query_none_is_complete_only_after_primary_cantopen(self):
        for connect, status in (
            ("sqlite:14", "collected"),
            ("sqlite:270", "collected"),
            ("sqlite:5", "incomplete"),
            ("error:OperationalError", "incomplete"),
            ("succeeded", "incomplete"),
        ):
            with self.subTest(connect=connect):
                report = frozen_report({self.CONTROL: {"sqlite_connect": connect}})
                self.assertEqual(report.status, status)

    def test_lifecycle_error_is_incomplete_and_not_feasible(self):
        report = frozen_report(lifecycle={self.COPY: "OSError"})
        self.assertEqual(report.status, "incomplete")
        self.assertEqual(report.backup_access_feasible, "unclassified")

    def test_json_is_safe_and_never_a_pass(self):
        payload = json.loads(frozen_report().to_json())
        self.assertIs(payload["migration_ready"], False)
        self.assertEqual(payload["sqlite_version"], "3.45.3")
        self.assertNotIn(payload["status"], ("passed", "approved"))
        self.assertNotIn("FACTS", payload["cases"][0])


class FactShapeTest(unittest.TestCase):
    def facts(self, case="held_copy_backup"):
        return dict.fromkeys(FrozenCopyCase.FACTS[case])

    def test_integers_only_at_named_keys(self):
        for key, value in (
            ("m_read_length", True),
            ("m_read_length", -1),
            ("m_read_length", 1 << 63),
            ("backup_callbacks", 4.0),
            ("backup_account_count", "2"),
            ("backup", 0),
            ("m_open", 32),
            ("backup_integrity_ok", 1),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                FrozenCopyCase("held_copy_backup", None, {**self.facts(), key: value})

    def test_refuses_messages_paths_and_unknown_keys(self):
        for value in (
            "unable to open database file",
            "C:/fixture/flow.db",
            "sqlite:-1",
            "sqlite:14 ",
            "a" * 64,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                FrozenCopyCase(
                    "held_copy_backup", None, {**self.facts(), "backup": value}
                )
        with self.assertRaises(ValueError):
            FrozenCopyCase("invented", None, {})
        with self.assertRaises(ValueError):
            FrozenCopyCase("held_copy_backup", None, {**self.facts(), "raw_path": None})

    def test_refuses_unsafe_sqlite_version(self):
        for version in ("3.45.3 private", "", "3", 3):
            with self.subTest(version=version), self.assertRaises(ValueError):
                frozen_report(sqlite_version=version)


if __name__ == "__main__":
    unittest.main()
