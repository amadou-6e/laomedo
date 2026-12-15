"""Core offline journal/startup safety, without personal state or native ORM."""

import json
from contextlib import redirect_stderr
from io import BytesIO, StringIO, TextIOWrapper
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import prepare_private_directory
from laomedo.integrations.langflow.launch.service import AppLauncher
from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenancePhase,
    MaintenanceRecord,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    DIRECTORY_NAME,
    JOURNAL_NAME,
    MAX_RECORD_BYTES,
    PENDING_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    intent_lock,
)


class MaintenanceTests(unittest.TestCase):
    """Each test owns one fresh root and exact files; no service or model is started."""

    def setUp(self):
        temporary = TemporaryDirectory(prefix="laomedo-maintenance-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "state"
        if os.name == "nt" and find_spec("win32api") is None:
            self.skipTest("Install the runner extra for Windows ACL/journal operations")
        self.policy = DirectoryPermissionPolicy.from_host(
            deadline=time.monotonic() + 120
        )
        prepare_private_directory(self.root, policy=self.policy)
        self.journal = MaintenanceJournal(self.root, self.policy)
        self.operation_id = uuid4()

    def test_idle_gate_has_no_effect_including_missing_root_and_retained_backups(self):
        missing = self.root / "not-created"
        assert_startable(missing)
        self.assertFalse(missing.exists())
        (self.root / DIRECTORY_NAME).mkdir()
        assert_startable(self.root)
        self.assertEqual(list(self.root.iterdir()), [self.root / DIRECTORY_NAME])

    def test_any_pending_entry_blocks_without_reading_or_clearing_it(self):
        marker = self.root / PENDING_NAME
        for contents in (
            b"",
            b"not json",
            b'{"phase":"completed"}',
            b"x" * (MAX_RECORD_BYTES + 1),
        ):
            with self.subTest(contents_length=len(contents)):
                marker.write_bytes(contents)
                with patch.object(
                    Path, "read_bytes", side_effect=AssertionError("must not parse")
                ):
                    with self.assertRaises(MaintenanceError):
                        assert_startable(self.root)
                self.assertEqual(marker.read_bytes(), contents)
        marker.unlink()
        marker.mkdir()
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)
        self.assertTrue(marker.is_dir())

    def test_unreadable_or_redirected_state_refuses_without_side_effects(self):
        original = Path.lstat
        marker = self.root / PENDING_NAME
        with patch.object(Path, "lstat", side_effect=PermissionError("private path")):
            with self.assertRaisesRegex(
                MaintenanceError, "^operational_maintenance_refused$"
            ):
                assert_startable(self.root)
        self.assertIs(Path.lstat, original)
        self.assertFalse(marker.exists())
        # A dangling marker is still pending; Windows developer mode permits it.
        target = self.root / "missing-target"
        try:
            marker.symlink_to(target)
        except OSError as error:
            self.skipTest(f"Symlink creation unavailable: {error.errno}")
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)
        self.assertTrue(marker.is_symlink())
        self.assertFalse(target.exists())

    def test_intent_is_exclusive_and_preparation_transitions_keep_startup_blocked(self):
        record = self.journal.begin(self.operation_id)
        self.assertEqual(self.journal.read(self.operation_id), record)
        marker = (self.root / PENDING_NAME).read_bytes()
        with self.assertRaises(MaintenanceError):
            self.journal.begin(uuid4())
        phases = tuple(MaintenancePhase)
        for phase in phases[1 : phases.index(MaintenancePhase.OPERATIONS_WAL_ARCHIVED)]:
            previous = record
            record = self.journal.advance(record, phase)
            self.assertEqual(record.phase, phase)
            self.assertEqual(self.journal.read(self.operation_id), record)
            with self.assertRaises(MaintenanceError):
                self.journal.advance(previous, phase)
            with self.assertRaises(MaintenanceError):
                assert_startable(self.root)
        with self.assertRaises(MaintenanceError):
            self.journal.advance(record, MaintenancePhase.INTENT)
        self.assertEqual((self.root / PENDING_NAME).read_bytes(), marker)
        self.assertEqual(
            set(json.loads(record.model_dump_json())),
            {"version", "operation_id", "phase"},
        )

    def test_skipped_phase_wrong_operation_and_unknown_protocol_refuse(self):
        record = self.journal.begin(self.operation_id)
        with self.assertRaises(MaintenanceError):
            self.journal.advance(record, MaintenancePhase.STAGED)
        with self.assertRaises(MaintenanceError):
            self.journal.read(uuid4())
        path = self.root / DIRECTORY_NAME / str(self.operation_id) / JOURNAL_NAME
        original = path.read_bytes()
        fields = json.loads(original)
        future_record = json.dumps({**fields, "version": 999}).encode()
        float_version = json.dumps({**fields, "version": 2.0}).encode()
        del fields["version"]
        missing_version = json.dumps(fields).encode()
        for contents in (
            missing_version,
            future_record,
            float_version,
            b"x" * (MAX_RECORD_BYTES + 1),
        ):
            path.write_bytes(contents)
            with self.assertRaises(MaintenanceError):
                self.journal.read(self.operation_id)
            self.assertEqual(path.read_bytes(), contents)
        path.write_bytes(original)
        with self.assertRaises(ValidationError):
            MaintenanceRecord.model_validate_json(
                original[:-1] + b',"token":"forbidden"}'
            )

    @patch(
        "laomedo.integrations.langflow.operational_storage.maintenance.profile_marker.ProfileMarkerTransition.require_published"
    )
    def test_publication_requires_rollback_custody_and_a_pending_checkpoint(
        self, fence
    ):
        record = self.journal.begin(self.operation_id)
        for phase in (
            MaintenancePhase.BACKED_UP,
            MaintenancePhase.STAGED,
            MaintenancePhase.OPERATIONS_WAL_ARCHIVED,
            MaintenancePhase.OPERATIONS_SHM_ARCHIVED,
        ):
            record = self.journal.advance(record, phase)
        for archived, pending, applied in (
            (
                MaintenancePhase.OPERATIONS_ROLLBACK_JOURNAL_ARCHIVED,
                MaintenancePhase.OPERATIONS_PUBLICATION_PENDING,
                MaintenancePhase.OPERATIONS_PUBLISHED,
            ),
            (
                MaintenancePhase.IDENTITY_ROLLBACK_JOURNAL_ARCHIVED,
                MaintenancePhase.IDENTITY_REWRITE_PENDING,
                MaintenancePhase.IDENTITY_REWRITTEN,
            ),
        ):
            with self.assertRaises(MaintenanceError):
                self.journal.advance(record, pending)
            record = self.journal.advance(record, archived)
            with self.assertRaises(MaintenanceError):
                self.journal.advance(record, applied)
            record = self.journal.advance(record, pending)
            self.assertEqual(self.journal.read(self.operation_id), record)
            with self.assertRaises(MaintenanceError):
                assert_startable(self.root)
            record = self.journal.advance(record, applied)
            if applied is MaintenancePhase.OPERATIONS_PUBLISHED:
                record = self.journal.advance(
                    record, MaintenancePhase.IDENTITY_WAL_ARCHIVED
                )
                record = self.journal.advance(
                    record, MaintenancePhase.IDENTITY_SHM_ARCHIVED
                )
        with self.assertRaises(MaintenanceError):
            self.journal.advance(record, MaintenancePhase.VERIFIED)
        self.assertEqual(self.journal.read(self.operation_id), record)
        fence.assert_called_with(self.operation_id)

    def test_missing_journal_directory_is_not_recreated_by_read(self):
        self.journal.begin(self.operation_id)
        operation = self.root / DIRECTORY_NAME / str(self.operation_id)
        (operation / JOURNAL_NAME).unlink()
        operation.rmdir()
        with self.assertRaises(MaintenanceError):
            self.journal.read(self.operation_id)
        self.assertFalse(operation.exists())

    def test_interrupted_preparation_retains_intent_before_directory_creation(
        self,
    ):
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.journal.prepare_private_directory",
            side_effect=OSError("secret native details"),
        ):
            with self.assertRaisesRegex(
                MaintenanceError, "^operational_maintenance_refused$"
            ):
                self.journal.begin(self.operation_id)
        self.assertTrue((self.root / PENDING_NAME).is_file())
        self.assertFalse((self.root / DIRECTORY_NAME).exists())
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_existing_operation_directory_is_never_adopted(self):
        directory = self.root / DIRECTORY_NAME
        prepare_private_directory(directory, policy=self.policy)
        operation = directory / str(self.operation_id)
        operation.mkdir()
        note = operation / "retain.txt"
        note.write_text("existing artifact", encoding="ascii")
        with self.assertRaises(MaintenanceError):
            self.journal.begin(self.operation_id)
        self.assertEqual(note.read_text(), "existing artifact")
        self.assertFalse((operation / JOURNAL_NAME).exists())
        self.assertTrue((self.root / PENDING_NAME).is_file())

    def test_rename_failure_retains_flushed_temporary_and_prior_journal(self):
        record = self.journal.begin(self.operation_id)
        operation = self.root / DIRECTORY_NAME / str(self.operation_id)
        if os.name == "nt":
            from pywintypes import error as WindowsError

            target = "win32file.MoveFileEx"
            failure = WindowsError(5, "MoveFileEx", "private native text")
        else:
            target = "os.replace"
            failure = OSError("private native text")
        with patch(target, side_effect=failure):
            with self.assertRaisesRegex(
                MaintenanceError, "^operational_maintenance_refused$"
            ):
                self.journal.advance(record, MaintenancePhase.BACKED_UP)
        self.assertEqual(self.journal.read(self.operation_id), record)
        temporary = list(operation.glob("*.tmp"))
        self.assertEqual(len(temporary), 1)
        self.assertEqual(
            MaintenanceRecord.model_validate_json(temporary[0].read_bytes()),
            record.advance(MaintenancePhase.BACKED_UP),
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_failed_publication_retains_prior_record_and_pending_marker(self):
        record = self.journal.begin(self.operation_id)
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.journal.publish_record",
            side_effect=OSError("unconfirmed rename"),
        ):
            with self.assertRaises(MaintenanceError):
                self.journal.advance(record, MaintenancePhase.BACKED_UP)
        self.assertEqual(self.journal.read(self.operation_id), record)
        self.assertTrue((self.root / PENDING_NAME).is_file())

    def test_real_os_lock_refuses_competing_transition(self):
        record = self.journal.begin(self.operation_id)
        with intent_lock(self.root / PENDING_NAME):
            with self.assertRaises(MaintenanceError):
                self.journal.advance(record, MaintenancePhase.BACKED_UP)
        self.assertEqual(self.journal.read(self.operation_id), record)

    def test_hardlinked_journal_is_refused_and_both_aliases_unchanged(self):
        self.journal.begin(self.operation_id)
        path = self.root / DIRECTORY_NAME / str(self.operation_id) / JOURNAL_NAME
        alias = path.with_name("alias.json")
        os.link(path, alias)
        before = path.read_bytes()
        with self.assertRaises(MaintenanceError):
            self.journal.read(self.operation_id)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(alias.read_bytes(), before)

    def test_launch_paths_refuse_before_configuration_readiness_or_spawn(self):
        from laomedo.integrations.langflow.launch.broker import CatalogAppLauncher

        (self.root / PENDING_NAME).write_text("pending", encoding="ascii")
        # Missing assets intentionally make ordering observable.
        public = Settings(
            runner_config=self.root / "missing.json",
            frontend=self.root / "missing",
            components=self.root / "components",
            state=self.root,
        )
        private = Settings(
            private_connections=True,
            frontend=public.frontend,
            components=public.components,
            state=self.root,
            worker_image="sha256:" + "a" * 64,
            worker_lease_state=self.root / "lease",
        )
        with (
            patch.object(
                Settings, "validate_paths", side_effect=AssertionError("too late")
            ),
            patch("subprocess.Popen", side_effect=AssertionError("must not spawn")),
        ):
            launches = [
                AppLauncher(public).run,
                AppLauncher(private).run,
                AppLauncher(private).run_private,
            ]
            if sys.platform == "win32" and sys.version_info >= (3, 11):
                launches.extend(
                    (
                        CatalogAppLauncher(private).run,
                        CatalogAppLauncher(private).admit_state,
                    )
                )
            for launch in launches:
                with self.subTest(launch=launch.__qualname__):
                    with self.assertRaises(MaintenanceError):
                        launch()
        self.assertEqual((self.root / PENDING_NAME).read_text(), "pending")
        self.assertEqual([p.name for p in self.root.iterdir()], [PENDING_NAME])

    def test_broker_entry_refuses_before_changing_environment_or_importing_app(self):
        from laomedo.integrations.langflow.launch.broker_cli import main

        (self.root / PENDING_NAME).write_text("pending", encoding="ascii")
        settings = Settings(
            private_connections=True,
            frontend=self.root / "missing",
            components=self.root / "components",
            state=self.root,
            worker_image="sha256:" + "a" * 64,
            worker_lease_state=self.root / "lease",
        )
        environment = os.environ.copy()
        with (
            TextIOWrapper(BytesIO(settings.model_dump_json().encode())) as incoming,
            patch("sys.stdin", incoming),
            patch.object(
                AppLauncher,
                "private_environment",
                side_effect=AssertionError("must refuse first"),
            ),
            redirect_stderr(StringIO()) as output,
        ):
            with self.assertRaises(SystemExit) as failure:
                main()
        self.assertEqual(failure.exception.code, 2)
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertEqual(os.environ, environment)
        self.assertEqual([p.name for p in self.root.iterdir()], [PENDING_NAME])

    def test_fresh_process_imports_early_gate_without_native_orm(self):
        source = "from laomedo.integrations.langflow.operational_storage.maintenance.utils import assert_startable; import sys; assert not any(n == 'langflow' or n.startswith(('langflow.', 'lfx.', 'sqlalchemy.')) or n == 'laomedo.integrations.langflow.operational_storage.models' for n in sys.modules)"
        result = subprocess.run(
            [sys.executable, "-c", source], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)
