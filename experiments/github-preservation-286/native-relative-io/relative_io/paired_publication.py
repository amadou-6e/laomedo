"""Windows experiment: read-only recovery observations after fixture process exit."""

from contextlib import ExitStack, closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

from relative_io.fixture_steps import open_admitted_fixture, locate
from relative_io.models import FileId
from relative_io.native import HeldDirectory, NativeApi
from relative_io.settings import (
    ARCHIVE_MAIN_NAME,
    ARCHIVE_STAGE_NAME,
    BACKUP_NAME,
    MAINTENANCE_DIRECTORY,
    MAX_FIXTURE_BYTES,
    PUBLICATION_INTENT,
    PUBLICATION_OPERATIONS_DIRECTORY,
    PUBLICATION_OPERATIONS_STAGE,
    PUBLICATION_REWRITE_PENDING,
    PUBLICATION_VERIFIED,
    SOURCE_SIDECAR_NAMES,
    STORE_DIRECTORY,
    WAL_GUARD_NAME,
)


class PairedPublication:
    """Run isolated synthetic process exits and then observe without modifying state."""

    PREFIX = "laomedo-286-paired-publication-"
    EXIT = 79
    CASES = {
        "before_publish": ("original", False, False, False, False),
        "before_rewrite": ("original", True, True, False, False),
        "partial_rewrite": ("unknown", True, True, False, False),
        "effect_ahead": ("new", True, True, False, False),
        "paired": ("new", True, True, True, False),
        "orphan_guard": ("new", True, True, False, True),
    }

    @classmethod
    def main(cls, arguments: list[str]) -> int:
        if (
            len(arguments) == 2
            and arguments[0] == "--child"
            and arguments[1] in cls.CASES
        ):
            cls.publish(arguments[1])
        elif not arguments:
            cases = [cls.exercise(case) for case in cls.CASES]
            passed = all(row["passed"] for row in cases)
            print(
                json.dumps(
                    {"outcome": "passed" if passed else "failed", "cases": cases}
                )
            )
            return int(not passed)
        return 2

    @staticmethod
    def database(role: str) -> bytes:
        """Create a closed miniature SQLite image containing only literal fixture values."""
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.execute("PRAGMA page_size=512")
            connection.execute("PRAGMA foreign_keys=ON")
            if role != "operations":
                connection.execute(
                    "CREATE TABLE user(id INTEGER PRIMARY KEY, credential BLOB)"
                )
                connection.execute("INSERT INTO user VALUES (1, ?)", (b"fixture-only",))
            if role == "operations":
                connection.execute(
                    "CREATE TABLE flow(id INTEGER PRIMARY KEY, owner INTEGER, data TEXT)"
                )
            else:
                connection.execute(
                    "CREATE TABLE flow(id INTEGER PRIMARY KEY, owner INTEGER REFERENCES user, data TEXT)"
                )
            connection.execute(
                "CREATE TABLE history(id INTEGER PRIMARY KEY, flow INTEGER REFERENCES flow)"
            )
            if role != "identity":
                connection.execute("INSERT INTO flow VALUES (2,1,'fixture-flow')")
                connection.execute("INSERT INTO history VALUES (3,2)")
            payload = connection.serialize()
        if not 0 < len(payload) <= MAX_FIXTURE_BYTES:
            raise ValueError("fixture_size_refused")
        return payload

    @staticmethod
    def fingerprint(payload: bytes) -> list:
        return [len(payload), hashlib.sha256(payload).hexdigest()]

    @staticmethod
    def checkpoint(directory, name: str) -> None:
        PairedPublication.save(directory, name, b"fixture checkpoint\n")

    @staticmethod
    def save(directory, name: str, data: bytes) -> FileId:
        with directory.create_file(name) as handle:
            handle.write_all(data)
            handle.flush()
            return handle.file_id()

    @classmethod
    def publish(cls, case: str) -> None:
        """Only the child creates files; it has no path or data input."""
        api = NativeApi()
        root = Path(tempfile.mkdtemp(prefix=cls.PREFIX))
        original, final, operations = (
            cls.database(role) for role in ("original", "identity", "operations")
        )
        with ExitStack() as stack:
            store, maintenance, destination = open_admitted_fixture(
                stack,
                api,
                root,
                (
                    STORE_DIRECTORY,
                    MAINTENANCE_DIRECTORY,
                    PUBLICATION_OPERATIONS_DIRECTORY,
                ),
            )
            main_id = cls.save(store, ARCHIVE_MAIN_NAME, original)
            backup_id = cls.save(maintenance, BACKUP_NAME, original)
            stage_id = cls.save(maintenance, ARCHIVE_STAGE_NAME, final)
            ops_id = cls.save(maintenance, PUBLICATION_OPERATIONS_STAGE, operations)
            cls.checkpoint(maintenance, PUBLICATION_INTENT)
            expected = {
                "fixture": root.name,
                "ids": [
                    [item.volume, item.identifier.hex()]
                    for item in (main_id, backup_id, stage_id, ops_id)
                ],
                "fingerprints": [
                    cls.fingerprint(data) for data in (original, final, operations)
                ],
            }
            print(json.dumps(expected), flush=True)
            if case == "before_publish":
                os._exit(cls.EXIT)
            source = stack.enter_context(
                store.open_read_write_exclusive(ARCHIVE_MAIN_NAME)
            )
            stage = stack.enter_context(maintenance.open_exclusive(ARCHIVE_STAGE_NAME))
            ops = stack.enter_context(
                maintenance.open_exclusive(PUBLICATION_OPERATIONS_STAGE)
            )
            if (
                source.file_id() != main_id
                or stage.file_id() != stage_id
                or ops.file_id() != ops_id
                or source.read_all() != original
                or stage.read_all() != final
                or ops.read_all() != operations
            ):
                raise ValueError("fixture_identity_changed")
            ops.move_without_replace(destination, ARCHIVE_MAIN_NAME)
            cls.checkpoint(maintenance, PUBLICATION_REWRITE_PENDING)
            if case == "before_rewrite":
                os._exit(cls.EXIT)
            source.rewind()
            if case == "partial_rewrite":
                differing = [
                    index
                    for index, pair in enumerate(zip(original, final))
                    if pair[0] != pair[1]
                ]
                if len(differing) < 2:
                    raise ValueError("fixture_has_no_torn_state")
                source.write_all(final[: differing[0] + 1])
                source.flush()
                os._exit(cls.EXIT)
            source.write_all(final)
            source.set_length(len(final))
            source.flush()
            source.rewind()
            if source.file_id() != main_id or source.read_all() != final:
                raise ValueError("rewrite_unverified")
            if case == "orphan_guard":
                stack.enter_context(store.create_file(WAL_GUARD_NAME)).flush()
            if case == "paired":
                cls.checkpoint(maintenance, PUBLICATION_VERIFIED)
            os._exit(cls.EXIT)

    @classmethod
    def exercise(cls, case: str) -> dict:
        """Observe only a fresh child-owned fixture after the expected exit."""
        try:
            base = str(Path(__file__).resolve().parents[1])
            boot = (
                f"import sys;sys.path.insert(0,{base!r});"
                "from relative_io.paired_publication import PairedPublication;"
                "raise SystemExit(PairedPublication.main(sys.argv[1:]))"
            )
            environment = {
                key: os.environ[key]
                for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
                if key in os.environ
            }
            child = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", boot, "--child", case],
                env=environment,
                capture_output=True,
                timeout=20,
            )
            if child.returncode != cls.EXIT or len(child.stdout) > 1024:
                raise ValueError("child_exit_unconfirmed")
            data = json.loads(child.stdout)
            return cls.observe(case, data)
        except Exception as error:
            return {"case": case, "passed": False, "reason": type(error).__name__}

    @classmethod
    def observe(cls, case: str, data: dict) -> dict:
        fixture = data["fixture"]
        if not re.fullmatch(re.escape(cls.PREFIX) + r"[A-Za-z0-9_]{8}", fixture):
            raise ValueError("child_scope_invalid")
        path = Path(tempfile.gettempdir(), fixture)
        api = NativeApi()
        ids = tuple(
            FileId(volume, bytes.fromhex(value)) for volume, value in data["ids"]
        )
        original, final, operations = data["fingerprints"]
        with ExitStack() as stack:
            root = stack.enter_context(HeldDirectory.open_root(api, path))
            dirs = (
                STORE_DIRECTORY,
                MAINTENANCE_DIRECTORY,
                PUBLICATION_OPERATIONS_DIRECTORY,
            )
            store, maintenance, target = (
                stack.enter_context(HeldDirectory.open_root(api, path / name))
                for name in dirs
            )
            if any(
                handle.attribute_tag().is_reparse
                for handle in (root, store, maintenance, target)
            ):
                raise ValueError("fixture_scope_changed")
            main, same_id = cls.read(store, ARCHIVE_MAIN_NAME, ids[0])
            backup, same_backup = cls.read(maintenance, BACKUP_NAME, ids[1])
            stage, same_stage = cls.read(maintenance, ARCHIVE_STAGE_NAME, ids[2])
            source_name = locate(
                maintenance, PUBLICATION_OPERATIONS_STAGE, {"ops": ids[3]}
            )
            dest_name = locate(target, ARCHIVE_MAIN_NAME, {"ops": ids[3]})
            if (source_name, dest_name) not in (("ops", "absent"), ("absent", "ops")):
                raise ValueError("operations_name_diverged")
            published = dest_name == "ops"
            payload, same_ops = (
                cls.read(target, ARCHIVE_MAIN_NAME, ids[3])
                if published
                else cls.read(maintenance, PUBLICATION_OPERATIONS_STAGE, ids[3])
            )
            markers = []
            for name in (
                PUBLICATION_INTENT,
                PUBLICATION_REWRITE_PENDING,
                PUBLICATION_VERIFIED,
            ):
                located = locate(maintenance, name, {})
                if located not in {"other", "absent"}:
                    raise ValueError("checkpoint_unreadable")
                markers.append(located == "other")
            sidecars = [locate(store, name, {}) for name in SOURCE_SIDECAR_NAMES]
            if any(status not in {"absent", "other"} for status in sidecars):
                raise ValueError("sidecar_unreadable")
            orphan = (
                sidecars.count("other") == 1
                and locate(store, WAL_GUARD_NAME, {}) == "other"
            )
            if "other" in sidecars and not orphan:
                raise ValueError("unexpected_sidecar")
        actual = cls.fingerprint(main)
        content = (
            "original"
            if actual == original
            else "new" if actual == final else "unknown"
        )
        facts = (content, published, markers[1], markers[2], orphan)
        retained = (
            same_backup
            and cls.fingerprint(backup) == original
            and same_stage
            and cls.fingerprint(stage) == final
        )
        operation_bytes_ok = same_ops and cls.fingerprint(payload) == operations
        reopened = case != "paired" or cls.verify_pair(path)
        return {
            "case": case,
            "fixture": fixture,
            "passed": facts == cls.CASES[case]
            and same_id
            and retained
            and operation_bytes_ok
            and markers[0]
            and reopened,
            "content": content,
            "same_identity_file": same_id,
            "operations_published": published,
            "intent_retained": markers[0],
            "rewrite_pending": markers[1],
            "verified_checkpoint": markers[2],
            "orphan_guard": orphan,
            "backup_and_stage_retained": retained,
            "operations_bytes_verified": operation_bytes_ok,
        }

    @staticmethod
    def read(directory, name: str, expected: FileId) -> tuple[bytes, bool]:
        with directory.open_exclusive(name) as handle:
            return handle.read_all(), handle.file_id() == expected

    @staticmethod
    def verify_pair(path: Path) -> bool:
        with (
            closing(
                sqlite3.connect(
                    (path / STORE_DIRECTORY / ARCHIVE_MAIN_NAME).as_uri() + "?mode=ro",
                    uri=True,
                )
            ) as identity,
            closing(
                sqlite3.connect(
                    (
                        path / PUBLICATION_OPERATIONS_DIRECTORY / ARCHIVE_MAIN_NAME
                    ).as_uri()
                    + "?mode=ro",
                    uri=True,
                )
            ) as operations,
        ):
            return (
                identity.execute("SELECT id FROM user").fetchall() == [(1,)]
                and identity.execute("SELECT count(*) FROM flow").fetchone() == (0,)
                and operations.execute("SELECT id,owner FROM flow").fetchall()
                == [(2, 1)]
                and operations.execute("SELECT id,flow FROM history").fetchall()
                == [(3, 2)]
                and all(
                    connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                    and not connection.execute("PRAGMA foreign_key_check").fetchall()
                    for connection in (identity, operations)
                )
            )


if __name__ == "__main__":
    raise SystemExit(PairedPublication.main(sys.argv[1:]))
