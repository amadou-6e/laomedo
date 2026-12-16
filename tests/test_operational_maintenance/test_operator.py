"""Verify the maintenance command against a stopped, disposable profile."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import unittest
from unittest.mock import patch

from laomedo.integrations.langflow.authentication.errors import PrivateSessionError
from laomedo.integrations.langflow.authentication.settings import PrivateBrowserSettings
from laomedo.integrations.langflow.operational_storage.maintenance.cli import main
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    intent_lock,
)
from test_operational_maintenance import test_guard_release


@unittest.skipUnless(os.name == "nt", "Windows maintenance inspection")
class MaintenanceInspectionCommandTests(unittest.TestCase):
    def setUp(self):
        test = test_guard_release.GuardReleaseTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        self.release_fixture = test
        self.fixture = test.fixture
        self.operation = test.operation
        self.lock = self.fixture.root / "private-github" / "broker.lock"
        self.lock.parent.mkdir()
        self.lock.write_bytes(b"0")

    def _leave_partial_release(self):
        test = self.release_fixture
        with test._held_pair() as pair:
            test.release.record(self.operation, *pair)
        slot = SidecarSlot.OPERATIONS_WAL
        slot.installed(self.fixture.root).rename(slot.released(test.directory))

    def _invoke(self, check, operation=None):
        arguments = [
            "laomedo-maintenance",
            check,
            "--state",
            str(self.fixture.root),
            "--operation",
            str(operation or self.operation),
        ]
        stdout, stderr = StringIO(), StringIO()
        with (
            patch("sys.argv", arguments),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            try:
                main()
            except SystemExit as error:
                return error.code, stdout.getvalue(), stderr.getvalue()
        return 0, stdout.getvalue(), stderr.getvalue()

    def test_status_and_release_check_report_only_safe_facts(self):
        self._leave_partial_release()
        code, stdout, stderr = self._invoke("status")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout), {"status": "observed", "phase": "identity_rewritten"}
        )
        code, stdout, stderr = self._invoke("check-release")
        self.assertEqual((code, stderr), (0, ""))
        self.assertNotIn(str(self.fixture.root), stdout)
        self.assertNotIn(str(self.operation), stdout)
        self.assertEqual(
            json.loads(stdout)["guards"]["operations-wal"], "guard_released"
        )
        self.assertEqual(self.lock.read_bytes(), b"0")
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_wrong_operation_and_held_broker_return_the_same_safe_refusal(self):
        from laomedo.integrations.langflow.authentication.runtime import (
            PrivateBrowserRuntime,
        )

        self._leave_partial_release()
        runtime = PrivateBrowserRuntime(
            PrivateBrowserSettings(
                origin="http://127.0.0.1:17867", runtime_root=self.lock.parent
            )
        )
        refusals = [self._invoke("status", "83e3060e-3c11-4316-9705-76dfaf887f6f")]
        runtime._claim_process()
        try:
            refusals.extend(
                self._invoke(check) for check in ("status", "check-release")
            )
        finally:
            runtime._release_process()
        for code, stdout, stderr in refusals:
            self.assertEqual((code, stdout), (2, ""))
            self.assertEqual(
                json.loads(stderr),
                {"status": "refused", "code": "operational_maintenance_refused"},
            )
        with intent_lock(self.lock), self.assertRaises(PrivateSessionError):
            runtime._claim_process()
        code, stdout, stderr = self._invoke("status")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["phase"], "identity_rewritten")
        self.assertEqual(self.lock.read_bytes(), b"0")

    def test_open_database_refuses_without_modifying_it(self):
        self._leave_partial_release()
        original = self.fixture.identity.read_bytes()
        with self.fixture.identity.open("rb"):
            code, stdout, stderr = self._invoke("check-release")
        self.assertEqual((code, stdout), (2, ""))
        self.assertEqual(json.loads(stderr)["status"], "refused")
        self.assertEqual(self.fixture.identity.read_bytes(), original)

    def test_check_rewrite_reports_only_bound_state_and_preserves_pending(self):
        files = {
            path: path.read_bytes()
            for path in self.fixture.root.rglob("*")
            if path.is_file()
        }
        code, stdout, stderr = self._invoke("check-rewrite")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout),
            {
                "status": "observed",
                "phase": "identity_rewritten",
                "identity": "complete",
                "operations": "published",
            },
        )
        self.assertEqual(
            {path: path.read_bytes() for path in files},
            files,
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_check_rewrite_refuses_changed_and_released_guards(self):
        guard = SidecarSlot.IDENTITY_WAL.installed(self.fixture.root)
        with guard.open("r+b"):
            self.assertEqual(self._invoke("check-rewrite")[0], 2)
        guard.write_bytes(b"unexpected WAL")
        self.assertEqual(self._invoke("check-rewrite")[0], 2)
        self.assertEqual(guard.read_bytes(), b"unexpected WAL")
        guard.write_bytes(b"")
        self._leave_partial_release()
        self.assertEqual(self._invoke("check-rewrite")[0], 2)
