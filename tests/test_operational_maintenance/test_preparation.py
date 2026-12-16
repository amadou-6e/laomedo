"""Preparation interruption and refusal with owned disposable SQLite files."""

from contextlib import closing, redirect_stdout
from hashlib import sha256
from importlib.util import find_spec
import os
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import prepare_private_directory
from laomedo.integrations.langflow.local_profiles.models import ProfileRuntimeMarker
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.cli import main
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObjectType,
    InspectionRefusal,
    IdentityRewriteMethod,
    MaintenancePhase,
    PreparationOrigin,
    PreparedDatabases,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.preparation import (
    DatabasePreparation,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    ABANDONED_INTENT_NAME,
    BACKUP_NAME,
    DIRECTORY_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
    ORIGINAL_PROFILE_MARKER_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.text_build import (
    NativeTextBuild,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    checked_file,
    intent_lock,
)
from test_operational_maintenance.fixtures import (
    insert_native_history,
    insert_native_text_builds,
)


class DatabasePreparationTests(unittest.TestCase):
    """Keep the caller's fixture file open and run only against a fresh owned root."""

    def setUp(self):
        temporary = TemporaryDirectory(prefix="laomedo-preparation-test-")
        self.addCleanup(temporary.cleanup)
        if os.name == "nt" and find_spec("win32api") is None:
            self.skipTest("Install the runner extra for Windows ACL/journal operations")
        self.root = Path(temporary.name) / "state"
        policy = DirectoryPermissionPolicy.from_host(deadline=time.monotonic() + 120)
        prepare_private_directory(self.root, policy=policy)
        self.journal = MaintenanceJournal(self.root, policy)
        self.preparation = DatabasePreparation(self.journal)
        self.operation_id = uuid4()
        self.operation = self.root / DIRECTORY_NAME / str(self.operation_id)
        self.source = self.root / "fixture.db"

    def _create_source(self, *, extra_table=False):
        catalog = NativeInstallationInspection().catalog
        with closing(sqlite3.connect(self.source)) as connection, connection:
            for item in catalog.objects:
                if (
                    item.type is CatalogObjectType.TABLE
                    and item.name != "sqlite_sequence"
                ):
                    connection.execute(item.sql)
            for item in catalog.objects:
                if item.type is not CatalogObjectType.TABLE and item.sql is not None:
                    connection.execute(item.sql)
            connection.execute(
                "INSERT INTO alembic_version VALUES (?)", (catalog.native_revision,)
            )
            if extra_table:
                connection.execute(
                    "CREATE TABLE fixture_extra (id INTEGER PRIMARY KEY)"
                )

    def _install_legacy_fixture(self, *, extra_table=False):
        self._create_source(extra_table=extra_table)
        database = self.root / "langflow" / "flow.db"
        database.parent.mkdir()
        self.source.rename(database)
        marker = ProfileRuntimeMarker(
            purpose="laomedo-local-profiles", version=1, port=17867
        )
        (self.root / PROFILE_RUNTIME_MARKER_NAME).write_text(
            marker.model_dump_json(), encoding="utf-8"
        )
        database.with_name("secret_key").write_bytes(b"synthetic signing key")
        return database

    @unittest.skipUnless(os.name == "nt", "Windows maintenance inspection")
    def test_legacy_inspection_admits_without_creating_maintenance_artifacts(self):
        database = self._install_legacy_fixture()
        before = {
            path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()
        }
        report = MaintenanceInspection(self.root).inspect_legacy()
        self.assertEqual(report.status, "admitted")
        self.assertEqual({item.name: item.rows for item in report.tables}["flow"], 0)
        after = {
            path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()
        }
        self.assertEqual(after, before)
        self.assertEqual(database.read_bytes(), before[database])

    @unittest.skipUnless(os.name == "nt", "Windows maintenance inspection")
    def test_legacy_inspection_preserves_catalog_refusal(self):
        database = self._install_legacy_fixture(extra_table=True)
        before = database.read_bytes()
        report = MaintenanceInspection(self.root).inspect_legacy()
        self.assertEqual(report.refusal, InspectionRefusal.EXTRA_OBJECTS)
        self.assertEqual(report.tables, ())
        self.assertEqual(database.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance inspection")
    def test_legacy_inspection_refuses_held_database_and_recovery_sidecar(self):
        database = self._install_legacy_fixture()
        before = database.read_bytes()
        inspection = MaintenanceInspection(self.root)
        with database.open("rb"), self.assertRaises(MaintenanceError):
            inspection.inspect_legacy()
        sidecar = database.with_name("flow.db-journal")
        sidecar.write_bytes(b"fixture")
        with self.assertRaises(MaintenanceError):
            inspection.inspect_legacy()
        self.assertEqual(sidecar.read_bytes(), b"fixture")
        self.assertEqual(database.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance cutover")
    def test_operator_completes_new_cutover_without_releasing_startup(self):
        database = self._install_legacy_fixture()
        original_info = database.stat()
        key = database.with_name("secret_key")
        key_bytes = key.read_bytes()
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) VALUES (?,?,?,?,1,0,?,?)",
                (
                    "owner",
                    "fixture",
                    "profile hash",
                    "fixture key",
                    "2026-01-01",
                    "2026-01-01",
                ),
            )
            connection.execute(
                "INSERT INTO flow(id,name,data,user_id) VALUES (?,?,?,?)",
                ("flow", "Fixture flow", '{"nodes":[],"edges":[]}', "owner"),
            )
            connection.execute(
                "INSERT INTO message(id,timestamp,sender,sender_name,session_id,text,flow_id,user_id) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    "message",
                    "2026-01-01",
                    "Machine",
                    "Fixture",
                    "run",
                    "Fixture history",
                    "flow",
                    "owner",
                ),
            )
        original = database.read_bytes()
        operator = MaintenanceInspection(self.root)
        prepare = DatabasePreparation.prepare

        def verify_exclusion(preparation, *args, **kwargs):
            report = prepare(preparation, *args, **kwargs)
            with self.assertRaises(OSError):
                database.read_bytes()
            return report

        with patch.object(
            DatabasePreparation, "prepare", autospec=True, side_effect=verify_exclusion
        ):
            report = operator.run_cutover(self.operation_id)
            self.assertEqual(report.status, "admitted", report.refusal)
        self.assertTrue(os.path.samestat(original_info, database.stat()))
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        self.assertEqual(key.read_bytes(), key_bytes)
        self.assertIs(operator.status(self.operation_id), MaintenancePhase.COMPLETED)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)
        with self.assertRaises(MaintenanceError):
            operator.run_cutover(self.operation_id)
        with (
            closing(
                sqlite3.connect(database.as_uri() + "?immutable=1", uri=True)
            ) as identity,
            closing(
                sqlite3.connect(
                    (self.root / "operations" / "flow.db").as_uri() + "?immutable=1",
                    uri=True,
                )
            ) as operations,
        ):
            self.assertEqual(
                identity.execute(
                    "SELECT id,password,store_api_key FROM user"
                ).fetchall(),
                [("owner", "profile hash", "fixture key")],
            )
            self.assertEqual(identity.execute("SELECT id FROM flow").fetchall(), [])
            self.assertEqual(identity.execute("SELECT id FROM message").fetchall(), [])
            self.assertEqual(
                operations.execute("SELECT id,user_id FROM flow").fetchall(),
                [("flow", "owner")],
            )
            self.assertEqual(
                operations.execute("SELECT id,flow_id,text FROM message").fetchall(),
                [("message", "flow", "Fixture history")],
            )

    @unittest.skipUnless(os.name == "nt", "Windows maintenance preparation")
    def test_operator_stages_backup_without_replacing_installed_state(self):
        database = self._install_legacy_fixture()
        history = (
            '{ "status": "completed", "outputs": [{ "component_id": "text", '
            '"type": "text", "status": "completed", "content": "past output", '
            '"metadata": { "component_type": "TextOutput" } }] }'
        )
        text_output = '{ "text": "past output" }'
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) "
                "VALUES ('owner','fixture-user','fixture-pin-hash','fixture-key',"
                "1,0,'2026-01-01','2026-01-01')"
            )
            connection.execute(
                "INSERT INTO flow(id,name,user_id) VALUES ('flow','Flow','owner')"
            )
            connection.execute(
                "INSERT INTO job(job_id,flow_id,user_id,type,status,created_timestamp,result) "
                "VALUES ('job','flow','owner','workflow','completed','2026-01-01',?)",
                (history,),
            )
            connection.execute(
                "INSERT INTO trace(id,name,flow_id,status,start_time,total_latency_ms,total_tokens) "
                "VALUES ('trace','Trace','flow','ok','2026-01-01',5,0)"
            )
            connection.execute(
                "INSERT INTO span(id,name,trace_id,span_type,status,start_time,latency_ms,"
                "span_kind,outputs) "
                "VALUES ('span','Text','trace','chain','ok','2026-01-01',5,'INTERNAL',?)",
                (text_output,),
            )
            connection.execute(
                "INSERT INTO vertex_build(build_id,id,flow_id,job_id,timestamp,valid,data) "
                "VALUES ('build','text','flow','job','2026-01-01',1,?)",
                (text_output,),
            )
        protected = (
            database,
            database.with_name("secret_key"),
            self.root / PROFILE_RUNTIME_MARKER_NAME,
        )
        before = {path: path.read_bytes() for path in protected}
        operator = MaintenanceInspection(self.root)
        report = operator.prepare(self.operation_id)
        self.assertEqual(report.status, "admitted")
        self.assertIs(operator.status(self.operation_id), MaintenancePhase.STAGED)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), before[database])
        self.assertTrue((self.operation / IDENTITY_STAGE_NAME).is_file())
        self.assertTrue((self.operation / OPERATIONS_STAGE_NAME).is_file())
        with closing(sqlite3.connect(self.operation / OPERATIONS_STAGE_NAME)) as staged:
            self.assertEqual(
                staged.execute("SELECT job_id,user_id,result FROM job").fetchall(),
                [("job", "owner", history)],
            )
            self.assertEqual(
                staged.execute("SELECT id,trace_id,outputs FROM span").fetchall(),
                [("span", "trace", text_output)],
            )
            self.assertEqual(
                staged.execute(
                    "SELECT build_id,job_id,data FROM vertex_build"
                ).fetchall(),
                [("build", "job", text_output)],
            )
        with closing(sqlite3.connect(self.operation / IDENTITY_STAGE_NAME)) as staged:
            for table in ("job", "span", "vertex_build"):
                self.assertEqual(
                    staged.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,)
                )
        manifest = PreparedDatabases.model_validate_json(
            (self.operation / PREPARATION_MANIFEST_NAME).read_bytes()
        )
        origin = PreparationOrigin.model_validate_json(
            (self.operation / PREPARATION_ORIGIN_NAME).read_bytes()
        )
        self.assertTrue(origin.matches_preparation(manifest))
        self.assertEqual(
            origin.profile_marker, ColdDatabaseBackup.measure_named(protected[2])
        )
        self.assertEqual(
            origin.signing_key, ColdDatabaseBackup.measure_named(protected[1])
        )
        self.assertIs(
            manifest.identity_rewrite_method, IdentityRewriteMethod.TRUNCATE_AND_COPY
        )
        self.assertEqual({path: path.read_bytes() for path in protected}, before)
        self.assertFalse((self.root / "operations" / "flow.db").exists())
        self.assertFalse((self.root / "private-github").exists())
        with self.assertRaises(MaintenanceError):
            operator.prepare(self.operation_id)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance preparation")
    def test_operator_stages_native_text_builds_with_identical_display_bytes(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        database = self._install_legacy_fixture()
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) "
                "VALUES ('owner','fixture-user','fixture-pin-hash','fixture-key',"
                "1,0,'2026-01-01','2026-01-01')"
            )
            flow_id, _, builds = insert_native_text_builds(connection, "owner")
        original = database.read_bytes()
        operator = MaintenanceInspection(self.root)
        self.assertEqual(operator.prepare(self.operation_id).status, "admitted")
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        with closing(sqlite3.connect(self.operation / OPERATIONS_STAGE_NAME)) as staged:
            self.assertEqual(
                staged.execute(
                    "SELECT id,flow_id,data,artifacts,params FROM vertex_build "
                    "WHERE flow_id = ? ORDER BY build_id",
                    (flow_id,),
                ).fetchall(),
                builds,
            )
        with closing(sqlite3.connect(self.operation / IDENTITY_STAGE_NAME)) as staged:
            self.assertEqual(
                staged.execute("SELECT count(*) FROM vertex_build").fetchone(), (0,)
            )

    @unittest.skipUnless(os.name == "nt", "Windows maintenance preparation")
    def test_operator_stages_complete_native_text_and_chat_history(self):
        if NativeTextBuild().dump is None:
            self.skipTest("Requires the pinned Langflow YAML renderer")
        database = self._install_legacy_fixture()
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) "
                "VALUES ('owner','fixture-user','fixture-pin-hash','fixture-key',"
                "1,0,'2026-01-01','2026-01-01')"
            )
            history = {}
            for variant in (
                "text",
                "chat",
                "streamed-chat",
                "streamed-chat-session",
                "agui-chat",
                "agui-text",
                "agui-chat-session",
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
        result = MaintenanceInspection(self.root).prepare(self.operation_id)
        self.assertEqual(result.status, "admitted", result.refusal)
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        with (
            closing(
                sqlite3.connect(self.operation / OPERATIONS_STAGE_NAME)
            ) as operational,
            closing(sqlite3.connect(self.operation / IDENTITY_STAGE_NAME)) as identity,
        ):
            operational.row_factory = sqlite3.Row
            for table, records in history.items():
                key = {"job": "job_id", "vertex_build": "build_id"}.get(table, "id")
                rows = operational.execute(f'SELECT * FROM "{table}" ORDER BY "{key}"')
                self.assertEqual(
                    [dict(row) for row in rows],
                    sorted(records, key=lambda row: row[key]),
                )
                self.assertEqual(
                    identity.execute(f'SELECT count(*) FROM "{table}"').fetchone(), (0,)
                )

    @unittest.skipUnless(os.name == "nt", "Windows maintenance abandonment")
    def test_operator_abandons_after_the_legacy_marker_copy_only(self):
        database = self._install_legacy_fixture()
        operator = MaintenanceInspection(self.root)
        self.assertIsNone(operator.prepare(self.operation_id).refusal)
        legacy = self.root / PROFILE_RUNTIME_MARKER_NAME
        pending = self.root / PENDING_NAME
        archive = self.operation / ORIGINAL_PROFILE_MARKER_NAME
        with (
            patch(
                "laomedo.integrations.langflow.operational_storage.maintenance.profile_marker.publish_record",
                side_effect=OSError,
            ),
            self.assertRaises(MaintenanceError),
        ):
            ProfileMarkerTransition(self.journal).publish(self.operation_id)
        paths = (legacy, archive, database, database.with_name("secret_key"))
        before = {path: ColdDatabaseBackup.measure_named(path) for path in paths}
        intent = ColdDatabaseBackup.measure_named(pending)
        self.assertIs(
            operator.abandon_preparation(self.operation_id), MaintenancePhase.STAGED
        )
        self.assertFalse(pending.exists())
        self.assertEqual(
            ColdDatabaseBackup.measure_named(self.operation / ABANDONED_INTENT_NAME),
            intent,
        )
        self.assertEqual(
            {path: ColdDatabaseBackup.measure_named(path) for path in paths}, before
        )
        assert_startable(self.root)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance abandonment")
    def test_status_confirms_abandonment_after_archive_confirmation_failed(self):
        self._install_legacy_fixture()
        operator = MaintenanceInspection(self.root)
        self.assertIsNone(operator.prepare(self.operation_id).refusal)
        pending = self.root / PENDING_NAME
        archived = self.operation / ABANDONED_INTENT_NAME
        expected = ColdDatabaseBackup.measure_named(pending)

        def fail_archive_confirmation(path, handle):
            if path == archived:
                raise MaintenanceError()
            checked_file(path, handle)

        with (
            patch(
                "laomedo.integrations.langflow.operational_storage.maintenance.journal.checked_file",
                side_effect=fail_archive_confirmation,
            ),
            self.assertRaises(MaintenanceError),
        ):
            operator.abandon_preparation(self.operation_id)
        self.assertFalse(pending.exists())
        report = StringIO()
        with (
            redirect_stdout(report),
            patch(
                "sys.argv",
                [
                    "laomedo-maintenance",
                    "status",
                    "--state",
                    str(self.root),
                    "--operation",
                    str(self.operation_id),
                ],
            ),
        ):
            main()
        self.assertEqual(
            report.getvalue(), '{"phase": "staged", "status": "abandoned"}\n'
        )
        self.assertEqual(ColdDatabaseBackup.measure_named(archived), expected)
        with self.assertRaises(MaintenanceError):
            self.journal.read(self.operation_id)
        archived.write_bytes(b"not an intent")
        with self.assertRaises(MaintenanceError):
            operator.status_report(self.operation_id)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance preparation")
    def test_operator_honors_broker_lock_and_preserves_backup_on_schema_refusal(self):
        database = self._install_legacy_fixture(extra_table=True)
        before = database.read_bytes()
        operator = MaintenanceInspection(self.root)
        lock = self.root / "private-github" / "broker.lock"
        lock.parent.mkdir()
        lock.write_bytes(b"0")
        with intent_lock(lock), self.assertRaises(OSError):
            operator.prepare(self.operation_id)
        self.assertFalse((self.root / PENDING_NAME).exists())
        report = operator.prepare(self.operation_id)
        self.assertEqual(report.refusal, InspectionRefusal.EXTRA_OBJECTS)
        self.assertIs(operator.status(self.operation_id), MaintenancePhase.BACKED_UP)
        origin = PreparationOrigin.model_validate_json(
            (self.operation / PREPARATION_ORIGIN_NAME).read_bytes()
        )
        self.assertEqual(origin.source, ColdDatabaseBackup.measure_named(database))
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), before)
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse((self.operation / IDENTITY_STAGE_NAME).exists())

    @unittest.skipUnless(os.name == "nt", "Windows maintenance abandonment")
    def test_operator_abandons_a_refused_preparation_and_preserves_the_evidence(self):
        database = self._install_legacy_fixture(extra_table=True)
        before = ColdDatabaseBackup.measure_named(database)
        operator = MaintenanceInspection(self.root)
        self.assertEqual(
            operator.prepare(self.operation_id).refusal, InspectionRefusal.EXTRA_OBJECTS
        )
        pending = self.root / PENDING_NAME
        exact_intent = ColdDatabaseBackup.measure_named(pending)
        self.assertIs(
            operator.abandon_preparation(self.operation_id), MaintenancePhase.BACKED_UP
        )
        self.assertFalse(pending.exists())
        self.assertEqual(
            ColdDatabaseBackup.measure_named(self.operation / ABANDONED_INTENT_NAME),
            exact_intent,
        )
        self.assertEqual(ColdDatabaseBackup.measure_named(database), before)
        self.assertEqual(
            (self.operation / BACKUP_NAME).read_bytes(), database.read_bytes()
        )
        assert_startable(self.root)
        with self.assertRaises(MaintenanceError):
            operator.abandon_preparation(self.operation_id)
        with self.assertRaises(MaintenanceError):
            operator.prepare(self.operation_id)
        assert_startable(self.root)

    @unittest.skipUnless(os.name == "nt", "Windows maintenance abandonment")
    def test_operator_refuses_abandon_with_a_changed_origin_or_cutover_evidence(self):
        database = self._install_legacy_fixture()
        operator = MaintenanceInspection(self.root)
        operator.prepare(self.operation_id)
        pending = self.root / PENDING_NAME
        exact_intent = ColdDatabaseBackup.measure_named(pending)
        with self.assertRaises(MaintenanceError):
            operator.abandon_preparation(uuid4())
        key = database.with_name("secret_key")
        known_key = key.read_bytes()
        key.write_bytes(b"changed key")
        with self.assertRaises(MaintenanceError):
            operator.abandon_preparation(self.operation_id)
        key.write_bytes(known_key)
        (self.operation / ORIGINAL_PROFILE_MARKER_NAME).write_bytes(
            b"earlier fence attempt"
        )
        with self.assertRaises(MaintenanceError):
            operator.abandon_preparation(self.operation_id)
        self.assertEqual(ColdDatabaseBackup.measure_named(pending), exact_intent)
        self.assertFalse((self.operation / ABANDONED_INTENT_NAME).exists())
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_refused_schema_keeps_a_verified_backup_and_no_stages(self):
        self._create_source(extra_table=True)
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            report = self.preparation.prepare(self.operation_id, source)
            self.assertFalse(source.closed)
        self.assertEqual(report.refusal, InspectionRefusal.EXTRA_OBJECTS)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        self.assertEqual(
            self.journal.read(self.operation_id).phase, MaintenancePhase.BACKED_UP
        )
        self.assertFalse((self.operation / IDENTITY_STAGE_NAME).exists())
        self.assertFalse((self.operation / OPERATIONS_STAGE_NAME).exists())
        self.assertFalse((self.operation / PREPARATION_MANIFEST_NAME).exists())
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_interruption_during_stage_creation_retains_preparation_artifacts(self):
        self._create_source()
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            with patch.object(
                DatabasePreparation, "_create_operations", side_effect=OSError
            ):
                with self.assertRaises(MaintenanceError):
                    self.preparation.prepare(self.operation_id, source)
            with self.assertRaises(MaintenanceError):
                self.preparation.prepare(self.operation_id, source)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((self.operation / BACKUP_NAME).read_bytes(), original)
        self.assertEqual((self.operation / IDENTITY_STAGE_NAME).read_bytes(), original)
        self.assertTrue((self.operation / OPERATIONS_STAGE_NAME).is_file())
        self.assertFalse((self.operation / PREPARATION_MANIFEST_NAME).exists())
        self.assertEqual(
            self.journal.read(self.operation_id).phase, MaintenancePhase.BACKED_UP
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_nonrollback_header_refuses_before_creating_intent(self):
        self._create_source()
        with self.source.open("r+b") as fixture:
            fixture.seek(18)
            fixture.write(b"")
        original = self.source.read_bytes()
        with self.source.open("rb") as source:
            with self.assertRaises(MaintenanceError):
                self.preparation.prepare(self.operation_id, source)
        self.assertFalse((self.root / PENDING_NAME).exists())
        self.assertEqual(self.source.read_bytes(), original)

    def test_stage_measurement_reads_bytes_after_sqlite_rewrites_the_file(self):
        with closing(sqlite3.connect(self.source)) as connection, connection:
            connection.execute("PRAGMA page_size=512")
            connection.execute("CREATE TABLE fixture (value TEXT)")
            connection.execute("INSERT INTO fixture VALUES ('before')")
        staged = self.root / "stage.db"
        with (
            self.source.open("rb") as source,
            self.preparation._create(staged) as identity,
        ):
            ColdDatabaseBackup.copy(source, identity)
            identity.seek(0)
            self.assertEqual(identity.read(1), b"S")
            with closing(sqlite3.connect(staged)) as connection, connection:
                connection.execute("UPDATE fixture SET value = 'after!'")
            current = staged.read_bytes()
            original = self.source.read_bytes()
            self.assertEqual(len(current), len(original))
            self.assertNotEqual(current, original)
            self.assertEqual(
                ColdDatabaseBackup.measure(identity).sha256, sha256(current).hexdigest()
            )
