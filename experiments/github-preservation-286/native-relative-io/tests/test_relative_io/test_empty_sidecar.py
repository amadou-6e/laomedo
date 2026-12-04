"""Supporting: empty-sidecar-v1 runner ordering, stops and the derived answer.

Fakes only: no sqlite3 connection and no Windows call is made by these tests.
URI and temp-store refusals of the reused helper are covered by
test_frozen_copy.py and are not repeated here.
"""

import json
from pathlib import PureWindowsPath
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from tests.support import empty_report

from relative_io.empty_sidecar import EmptySidecarProtocol
from relative_io.errors import NativeStatusError
from relative_io.models import EmptySidecarCase, FileId

ROOT = PureWindowsPath(r"C:\laomedo-286-empty-sidecar-x")


class FakeSqliteError(Exception):
    """Stand-in for sqlite3.Error with an extended code."""

    def __init__(self, code):
        super().__init__("private message that must never be reported")
        self.sqlite_errorcode = code


class FakeHandle:
    """Native handle over one FakeStore entry; tracks open handles."""

    def __init__(self, store, entry):
        self.store, self.entry = store, entry
        store.open_handles += 1

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.entry is not None:
            self.store.open_handles -= 1
            self.entry = None

    def file_id(self):
        return self.entry["id"]

    def standard(self):
        return SimpleNamespace(end_of_file=self.entry["length"])

    def read_all(self):
        self.store.reads += 1
        return self.entry["data"][: self.entry["length"]]


class FakeStore:
    """Held store directory: name -> entry; refuses use while SQLite is open."""

    def __init__(self):
        self.entries, self.errors = {}, {}
        self.open_handles, self.reads, self.next_id = 0, 0, 1
        self.sqlite = None
        self.reader_id = None

    def guard(self):
        assert self.sqlite is None or self.sqlite.open == 0, "native while SQLite"

    def create_file(self, name):
        self.guard()
        if name in self.entries:
            raise NativeStatusError(0xC0000035)
        identity = FileId(7, bytes([self.next_id]) * 16)
        self.next_id += 1
        self.entries[name] = {"id": identity, "length": 0, "data": b""}
        return FakeHandle(self, self.entries[name])

    def open_attributes(self, name):
        self.guard()
        if name in self.errors:
            raise NativeStatusError(self.errors[name])
        if name not in self.entries:
            raise NativeStatusError(0xC0000034)
        return FakeHandle(self, self.entries[name])

    def open_reader(self, name):
        self.guard()
        handle = FakeHandle(self, dict(self.entries[name]))
        if self.reader_id is not None:
            handle.entry["id"] = self.reader_id
        return handle


class FakeConnection:
    """Fixed responses over the shared fake database state."""

    def __init__(self, sqlite, mode):
        self.sqlite, self.mode, self.closed = sqlite, mode, False
        self.statements = []

    def execute(self, sql, parameters=()):
        assert not self.closed
        self.statements.append(sql)
        state = self.sqlite
        if sql in state.failures:
            raise state.failures[sql]
        if sql.startswith("INSERT INTO account"):
            state.accounts.append(parameters)
        elif sql.startswith("INSERT INTO flow"):
            state.flows.append(parameters)
        rows = {
            "PRAGMA temp_store": [(2,)],
            "PRAGMA compile_options": [("TEMP_STORE=1",)],
            "PRAGMA page_size": [(512,)],
            "PRAGMA journal_mode=DELETE": [("delete",)],
            "PRAGMA journal_mode": [(self.mode,)],
            "PRAGMA foreign_keys": [(1,)],
            "PRAGMA integrity_check": [("ok",)],
            "SELECT * FROM account ORDER BY id": list(state.accounts),
            "SELECT * FROM flow ORDER BY id": list(state.flows),
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name": [
                (
                    "table",
                    "account",
                    "account",
                    "CREATE TABLE account(id INTEGER PRIMARY KEY, label TEXT NOT NULL)",
                ),
                (
                    "table",
                    "flow",
                    "flow",
                    "CREATE TABLE flow(id INTEGER PRIMARY KEY, account_id INTEGER"
                    " NOT NULL REFERENCES account(id), name TEXT NOT NULL)",
                ),
            ],
        }.get(sql, [])
        return SimpleNamespace(fetchall=lambda: list(rows))

    def commit(self):
        self.sqlite.commits += 1
        self.sqlite.on_commit(self.sqlite.commits)

    def close(self):
        if not self.closed:
            self.closed = True
            self.sqlite.open -= 1


class FakeSqlite:
    """Fake sqlite3 module; `modes[n]` overrides journal mode of connection n."""

    sqlite_version = "3.53.1"

    def __init__(self, store):
        self.store, store.sqlite = store, self
        self.modes, self.failures = {}, {}
        self.accounts, self.flows, self.connections = [], [], []
        self.open = self.commits = 0
        self.commit_effects = {}

    def connect(self, database, **kwargs):
        assert self.store.open_handles == 0, "SQLite while native handle open"
        mode = self.modes.get(len(self.connections), "delete")
        connection = FakeConnection(self, mode)
        self.connections.append(connection)
        self.open += 1
        return connection

    def on_commit(self, number):
        if number == 1:
            main = self.store.entries["flow.db"]
            main["length"] = 2048
            main["data"] = bytes(18) + b"\x01\x01" + bytes(2028)
        effect = self.commit_effects.get(number)
        if effect:
            effect(self.store)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.sqlite = FakeSqlite(self.store)
        self.protocol = EmptySidecarProtocol(MagicMock(), self.sqlite)

    def run_case(self, case):
        facts = EmptySidecarCase.new_facts(case)
        self.protocol.sequence(ROOT, self.store, facts, case == "fresh_empty_sidecars")
        return facts

    def test_complete_fake_positive_for_both_cases(self):
        facts = self.run_case("fresh_empty_sidecars")
        baseline = FakeStore()
        protocol = EmptySidecarProtocol(MagicMock(), FakeSqlite(baseline))
        base_facts = EmptySidecarCase.new_facts("no_sidecar_baseline")
        protocol.sequence(ROOT, baseline, base_facts, False)
        report = empty_report(
            {"fresh_empty_sidecars": facts, "no_sidecar_baseline": base_facts}
        )
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.rollback_ignores_empty_sidecars, "ignored")
        self.assertEqual(
            self.sqlite.accounts, [(1, "alpha"), (2, "beta"), (3, "gamma")]
        )
        self.assertTrue(all(c.closed for c in self.sqlite.connections))
        self.assertEqual(self.store.open_handles, 0)
        modes = [c.statements[0] for c in self.sqlite.connections]
        self.assertEqual(set(modes), {"PRAGMA temp_store=MEMORY"})

    def test_c1_wal_prevents_c2_and_c3(self):
        self.sqlite.modes[1] = "wal"
        facts = self.run_case("fresh_empty_sidecars")
        self.assertEqual(facts["c1_journal_mode"], "wal")
        self.assertIsNone(facts["c1_account_rows_match"])
        self.assertIsNone(facts["c2"])
        self.assertEqual(len(self.sqlite.connections), 2)
        report = empty_report({"fresh_empty_sidecars": facts})
        self.assertEqual(report.status, "incomplete")
        self.assertEqual(report.rollback_ignores_empty_sidecars, "unclassified")

    def test_c2_non_delete_mode_never_writes(self):
        self.sqlite.modes[2] = "wal"
        facts = self.run_case("fresh_empty_sidecars")
        self.assertEqual(facts["c2_mode_before"], "wal")
        self.assertIsNone(facts["c2_inserted"])
        self.assertEqual(len(self.sqlite.accounts), 2)
        self.assertIsNone(facts["c3"])

    def test_sidecar_change_after_c2_prevents_c3(self):
        def grow_wal(store):
            store.entries["flow.db-wal"]["length"] = 32

        self.sqlite.commit_effects[2] = grow_wal
        facts = self.run_case("fresh_empty_sidecars")
        self.assertEqual(facts["after_write_wal_length"], 32)
        self.assertIsNone(facts["after_write_shm_label"])
        self.assertIsNone(facts["c3"])
        self.assertEqual(len(self.sqlite.connections), 3)

    def test_journal_presence_stops_before_next_operation(self):
        for number, stopped in ((1, "w_create"), (2, "c3")):
            store = FakeStore()
            sqlite = FakeSqlite(store)
            sqlite.commit_effects[number] = lambda s: s.entries.setdefault(
                "flow.db-journal", {"id": FileId(9, b"\x09" * 16), "length": 0}
            )
            facts = EmptySidecarCase.new_facts("fresh_empty_sidecars")
            with self.subTest(number=number):
                EmptySidecarProtocol(MagicMock(), sqlite).sequence(
                    ROOT, store, facts, True
                )
                labels = [v for k, v in facts.items() if k.endswith("journal_label")]
                self.assertIn("other", labels)
                self.assertIsNone(facts[stopped])

    def test_unknown_code_is_not_absence_and_stops(self):
        self.store.errors["flow.db-shm"] = 0xC0000022
        facts = self.run_case("no_sidecar_baseline")
        self.assertEqual(facts["clean_shm_label"], "0xC0000022")
        self.assertIsNone(facts["c1"])
        self.assertEqual(len(self.sqlite.connections), 1)

    def test_substituted_or_missing_main_stops(self):
        def substitute(store):
            store.entries["flow.db"]["id"] = FileId(7, b"\x7f" * 16)

        def remove(store):
            del store.entries["flow.db"]

        for effect, label in ((substitute, "other"), (remove, "absent")):
            store = FakeStore()
            sqlite = FakeSqlite(store)
            sqlite.commit_effects[1] = effect
            facts = EmptySidecarCase.new_facts("no_sidecar_baseline")
            with self.subTest(label=label):
                EmptySidecarProtocol(MagicMock(), sqlite).sequence(
                    ROOT, store, facts, False
                )
                self.assertEqual(facts["clean_main_label"], label)
                self.assertIsNone(facts["clean_header_same_object"])
                self.assertEqual(store.reads, 0)

    def test_main_length_bound_checked_before_read(self):
        for length in (99, 4097):
            store = FakeStore()
            sqlite = FakeSqlite(store)
            sqlite.commit_effects[1] = lambda s, n=length: s.entries["flow.db"].update(
                length=n
            )
            facts = EmptySidecarCase.new_facts("no_sidecar_baseline")
            with self.subTest(length=length):
                EmptySidecarProtocol(MagicMock(), sqlite).sequence(
                    ROOT, store, facts, False
                )
                self.assertEqual(facts["clean_main_length"], length)
                self.assertEqual(store.reads, 0)
                self.assertIsNone(facts["c1"])

    def test_header_read_must_bind_main_identity(self):
        self.store.reader_id = FileId(7, b"\x55" * 16)
        facts = self.run_case("no_sidecar_baseline")
        self.assertIs(facts["clean_header_same_object"], False)
        self.assertIsNone(facts["clean_header_18"])
        self.assertIsNone(facts["c1"])

    def test_failed_insert_closes_connection_and_stops(self):
        insert = "INSERT INTO account(id, label) VALUES (?, ?)"
        facts = EmptySidecarCase.new_facts("no_sidecar_baseline")
        original = self.sqlite.connect

        def connect(database, **kwargs):
            connection = original(database, **kwargs)
            if len(self.sqlite.connections) == 3:
                self.sqlite.failures[insert] = FakeSqliteError(19)
            return connection

        with patch.object(self.sqlite, "connect", side_effect=connect):
            self.protocol.sequence(ROOT, self.store, facts, False)
        self.assertEqual(facts["c2"], "sqlite:19")
        self.assertIs(facts["after_write_reached"], False)
        self.assertTrue(all(c.closed for c in self.sqlite.connections))


class AnswerTest(unittest.TestCase):
    FRESH = "fresh_empty_sidecars"
    BASE = "no_sidecar_baseline"

    def test_hypothetical_complete_report_is_ignored(self):
        report = empty_report()
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.rollback_ignores_empty_sidecars, "ignored")
        self.assertIs(report.migration_ready, False)

    def test_every_required_fact_mutant_is_unclassified(self):
        for case in (self.FRESH, self.BASE):
            for key in EmptySidecarCase.FACTS[case]:
                if key.endswith(("_length", "_header_18", "_header_19")):
                    bad = (
                        (None, 2, 4097, 99)
                        if key.endswith("main_length")
                        else (
                            None,
                            2,
                            33,
                        )
                    )
                else:
                    bad = (None, False, "other", "wal", "sqlite:5")
                for value in bad:
                    with self.subTest(case=case, key=key, value=value):
                        report = empty_report({case: {key: value}})
                        self.assertEqual(
                            report.rollback_ignores_empty_sidecars, "unclassified"
                        )

    def test_journal_present_at_any_point_is_unclassified(self):
        points = ("clean", "created", "after_read", "after_write", "final")
        for point in points:
            with self.subTest(point=point):
                report = empty_report({self.FRESH: {f"{point}_journal_label": "M"}})
                self.assertEqual(report.rollback_ignores_empty_sidecars, "unclassified")

    def test_deviating_baseline_is_never_positive(self):
        for changes in (
            {"after_read_wal_label": "W"},
            {"final_shm_label": "other"},
            {"c3_journal_mode": "wal"},
        ):
            with self.subTest(changes=changes):
                report = empty_report({self.BASE: changes})
                self.assertEqual(report.rollback_ignores_empty_sidecars, "unclassified")

    def test_lifecycle_error_is_incomplete_and_unclassified(self):
        report = empty_report(lifecycle={self.BASE: "OSError"})
        self.assertEqual(report.status, "incomplete")
        self.assertEqual(report.rollback_ignores_empty_sidecars, "unclassified")

    def test_json_is_safe(self):
        payload = json.loads(empty_report().to_json())
        self.assertIs(payload["migration_ready"], False)
        self.assertEqual(payload["rollback_ignores_empty_sidecars"], "ignored")
        self.assertNotIn("FACTS", payload["cases"][0])


class FactShapeTest(unittest.TestCase):
    def facts(self):
        return EmptySidecarCase.new_facts("fresh_empty_sidecars")

    def test_integer_keys_and_ranges(self):
        for key, value in (
            ("clean_header_18", 256),
            ("clean_header_18", True),
            ("created_wal_length", -1),
            ("created_wal_length", False),
            ("clean_main_length", 1 << 63),
            ("c1", 0),
            ("clean_main_label", 1),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                EmptySidecarCase(
                    "fresh_empty_sidecars", None, {**self.facts(), key: value}
                )

    def test_refuses_messages_paths_and_unknown_keys(self):
        for value in ("database is locked", "C:/x/flow.db", "WAL", "a" * 64):
            with self.subTest(value=value), self.assertRaises(ValueError):
                EmptySidecarCase(
                    "fresh_empty_sidecars", None, {**self.facts(), "c1": value}
                )
        with self.assertRaises(ValueError):
            EmptySidecarCase(
                "no_sidecar_baseline",
                None,
                EmptySidecarCase.new_facts("fresh_empty_sidecars"),
            )


if __name__ == "__main__":
    unittest.main()
