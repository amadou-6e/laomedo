"""Exercise guarded recovery and a verified backup on disposable native history."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import unittest
from unittest.mock import patch


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("production", type=Path)
    parser.add_argument("installed", type=Path)
    return parser.parse_args()


if __name__ != "__main__":
    raise SystemExit("Run this probe as a script")

args = parse_args()
sys.path[:0] = [str(args.installed), str(args.production / "tests")]

import laomedo
from test_operational_maintenance.fixtures import insert_native_history
from test_operational_maintenance.test_preparation import DatabasePreparationTests
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    IDENTITY_STAGE_NAME,
    PENDING_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)

assert Path(laomedo.__file__).is_relative_to(args.installed)


class NativeHistoryRecovery(DatabasePreparationTests):
    def verify_recovery(self):
        database = self._install_legacy_fixture()
        owner = (
            "owner",
            "fixture-user",
            "fixture-pin-hash",
            "fixture-api-key",
            1,
            0,
            "2026-01-01",
            "2026-01-01",
        )
        history = {}
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                owner,
            )
            for variant in (
                "agui-chat-pruned",
                "chat-pruned",
                "agui-text-pruned",
                "text-pruned",
            ):
                for table, rows in insert_native_history(
                    connection, "owner", variant=variant
                ).items():
                    history.setdefault(table, []).extend(rows)
            connection.row_factory = sqlite3.Row
            history["flow"] = [
                dict(row) for row in connection.execute("SELECT * FROM flow")
            ]

        original = database.read_bytes()
        original_file = database.stat()
        key = database.with_name("secret_key")
        signing_key = key.read_bytes()
        operator = MaintenanceInspection(self.root)
        complete_copy = ColdDatabaseBackup.copy

        def stop_after_prefix(source, destination):
            if not os.path.samestat(os.fstat(destination.fileno()), original_file):
                return complete_copy(source, destination)
            source.seek(0)
            destination.seek(0)
            prefix = source.read(2048)
            self.assertEqual(len(prefix), 2048)
            self.assertEqual(destination.write(prefix), len(prefix))
            destination.flush()
            os.fsync(destination.fileno())
            raise InterruptedError(
                "synthetic interruption after a flushed stage prefix"
            )

        with patch.object(ColdDatabaseBackup, "copy", side_effect=stop_after_prefix):
            with self.assertRaises((InterruptedError, MaintenanceError)):
                operator.run_cutover(self.operation_id)

        backup = self.operation / BACKUP_NAME
        stage = self.operation / IDENTITY_STAGE_NAME
        pending = self.root / PENDING_NAME
        pending_bytes = pending.read_bytes()
        prefix = database.read_bytes()
        self.assertEqual(len(prefix), 2048)
        self.assertEqual(prefix, stage.read_bytes()[:2048])
        self.assertTrue(os.path.samestat(database.stat(), original_file))
        self.assertEqual(backup.read_bytes(), original)
        self.assertIs(
            operator.status(self.operation_id),
            MaintenancePhase.IDENTITY_REWRITE_PENDING,
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

        damaged = bytearray(original)
        damaged[-1] ^= 1
        backup.write_bytes(damaged)
        with self.assertRaises(MaintenanceError):
            operator.recover_rewrite(self.operation_id)
        self.assertEqual(database.read_bytes(), prefix)
        self.assertEqual(pending.read_bytes(), pending_bytes)
        backup.write_bytes(original)

        self.assertIs(
            operator.recover_rewrite(self.operation_id), MaintenancePhase.COMPLETED
        )
        self.assertTrue(os.path.samestat(database.stat(), original_file))
        self.assertEqual(database.read_bytes(), stage.read_bytes())
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(key.read_bytes(), signing_key)
        self.assertEqual(pending.read_bytes(), pending_bytes)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

        restored = self.root.parent / "backup-rehearsal.sqlite"
        shutil.copyfile(backup, restored)
        self.assertEqual(restored.read_bytes(), original)
        operations = self.root / "operations" / "flow.db"
        with (
            closing(
                sqlite3.connect(restored.as_uri() + "?immutable=1", uri=True)
            ) as legacy,
            closing(
                sqlite3.connect(operations.as_uri() + "?immutable=1", uri=True)
            ) as operational,
            closing(
                sqlite3.connect(database.as_uri() + "?immutable=1", uri=True)
            ) as identity,
        ):
            self.assertEqual(
                legacy.execute("PRAGMA integrity_check").fetchall(), [("ok",)]
            )
            self.assertEqual(
                NativeInstallationInspection().inspect(legacy).status, "admitted"
            )
            for connection in (legacy, identity):
                self.assertEqual(
                    connection.execute(
                        "SELECT id,username,password,store_api_key FROM user"
                    ).fetchall(),
                    [owner[:4]],
                )
            for connection in (legacy, operational):
                connection.row_factory = sqlite3.Row
                for table, records in history.items():
                    key_column = {"job": "job_id", "vertex_build": "build_id"}.get(
                        table, "id"
                    )
                    self.assertEqual(
                        [
                            dict(row)
                            for row in connection.execute(
                                f'SELECT * FROM "{table}" ORDER BY "{key_column}"'
                            )
                        ],
                        sorted(records, key=lambda row: row[key_column]),
                    )
                    self.assertEqual(
                        identity.execute(f'SELECT count(*) FROM "{table}"').fetchone(),
                        (0,),
                    )
        print("Verified profile, exact history rows, backup restore, and startup guard")


if __name__ == "__main__":
    cases = unittest.TestSuite([NativeHistoryRecovery("verify_recovery")])
    result = unittest.TextTestRunner(verbosity=2).run(cases)
    raise SystemExit(not result.wasSuccessful() or bool(result.skipped))
