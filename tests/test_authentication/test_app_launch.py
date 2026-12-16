"""Private launcher state admission preserves identity and unrelated data."""

import json
from contextlib import closing
from importlib.util import find_spec
import os
from pathlib import Path
import sqlite3
import socket
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID, uuid4

from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)


@unittest.skipUnless(
    sys.platform == "win32" and sys.version_info >= (3, 11),
    "Private broker uses the supported Windows runtime",
)
class CatalogLaunchStateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        frontend = self.root / "frontend"
        frontend.mkdir()
        (frontend / "index.html").write_text("Synthetic frontend", encoding="utf-8")
        components = self.root / "components/laomedo"
        components.mkdir(parents=True)
        (components / "codex_agent.py").write_text(
            "Synthetic component", encoding="utf-8"
        )
        lease = self.root / "lease"
        lease.mkdir()
        self.settings = Settings(
            private_connections=True,
            frontend=frontend,
            components=components.parent,
            state=self.root / "profiles",
            worker_image="sha256:" + "a" * 64,
            worker_lease_state=lease,
        )

    def launcher(self, **changes):
        from laomedo.integrations.langflow.launch.broker import CatalogAppLauncher

        return CatalogAppLauncher(Settings(**{**self.settings.model_dump(), **changes}))

    def initialized_identity(self):
        self.launcher().admit_state()
        key = self.settings.state / "langflow/secret_key"
        key.parent.mkdir()
        key.write_bytes(b"synthetic existing signing key that must survive")
        # Path-admission fixture only; installed tests below use the real schema.
        operations = self.settings.state / "operations/flow.db"
        operations.parent.mkdir()
        with closing(sqlite3.connect(operations)) as db:
            with db:
                for name in OPERATIONAL_TABLES:
                    db.execute(f'CREATE TABLE "{name}" (id TEXT)')
        return key

    def test_empty_root_is_marked_once_and_recognized_key_is_preserved(self):
        key = self.initialized_identity()
        marker = self.settings.state / "local-profiles.json"
        marker.write_bytes(b"\xef\xbb\xbf" + marker.read_bytes())
        before = (marker.read_bytes(), key.read_bytes())
        self.launcher().admit_state()
        self.assertEqual((marker.read_bytes(), key.read_bytes()), before)
        self.assertEqual(
            json.loads(marker.read_text(encoding="utf-8-sig"))["port"],
            self.settings.port,
        )

    def test_unknown_populated_root_is_not_reinterpreted_as_fresh(self):
        self.settings.state.mkdir()
        original = self.settings.state / "existing-data"
        original.write_bytes(b"retained unrelated state")
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertEqual(original.read_bytes(), b"retained unrelated state")
        self.assertFalse((self.settings.state / "local-profiles.json").exists())

    def test_interrupted_marker_only_start_refuses_without_repair(self):
        self.launcher().admit_state()
        marker = self.settings.state / "local-profiles.json"
        before = marker.read_bytes()
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertEqual(list(self.settings.state.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), before)

    def test_empty_key_and_changed_origin_refuse_without_repair(self):
        key = self.initialized_identity()
        before = (self.settings.state / "local-profiles.json").read_bytes()
        with self.assertRaises(ValueError):
            self.launcher(port=7861).admit_state()
        key.write_bytes(b"")
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertEqual(key.read_bytes(), b"")
        self.assertEqual(
            (self.settings.state / "local-profiles.json").read_bytes(), before
        )

    def test_missing_or_empty_operations_store_is_not_recreated(self):
        key = self.initialized_identity()
        retained_key = key.read_bytes()
        operations = self.settings.state / "operations/flow.db"
        operations.unlink()
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertFalse(operations.exists())
        operations.touch()
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertEqual(operations.stat().st_size, 0)
        with closing(sqlite3.connect(operations)) as db:
            db.execute("PRAGMA user_version=1")
            db.commit()
        self.assertGreater(operations.stat().st_size, 0)
        before = operations.read_bytes()
        with self.assertRaises(ValueError):
            self.launcher().admit_state()
        self.assertEqual(operations.read_bytes(), before)
        self.assertTrue(key.read_bytes() == retained_key)

    def test_activity_target_cannot_replace_or_modify_identity_storage(self):
        selected = self.root / "unrelated.db"
        with closing(sqlite3.connect(selected)) as db:
            with db:
                db.execute('CREATE TABLE "user" (id TEXT)')
                db.execute('INSERT INTO "user" VALUES (?)', ("synthetic-profile",))
        before = selected.read_bytes()
        with self.assertRaises(ValueError):
            self.launcher(activity_db=selected).admit_state()
        self.assertEqual(selected.read_bytes(), before)
        self.assertFalse(self.settings.state.exists())
        for relative in (
            "langflow/flow.db",
            "private-github/connections.sqlite",
            "local-profiles.json",
            "operations/flow.db",
        ):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                self.launcher(activity_db=self.settings.state / relative).admit_state()
        self.assertFalse(self.settings.state.exists())


@unittest.skipUnless(
    sys.platform == "win32"
    and sys.version_info >= (3, 11)
    and find_spec("langflow") is not None
    and os.environ.get("LAOMEDO_TEST_APP_WHEEL")
    and os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "Installed private command requires the matching wheel, local worker image and optional Windows native runtime",
)
class InstalledCatalogLaunchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncio
        from support.app_launch import InstalledAppFixture

        self.fixture = InstalledAppFixture()
        self.addAsyncCleanup(self.close_fixture)
        await asyncio.to_thread(self.fixture.prepare)

    async def close_fixture(self):
        import asyncio

        await asyncio.to_thread(self.fixture.close)

    async def test_installed_command_refuses_unavailable_prerequisites_and_unknown_state(
        self,
    ):
        import asyncio

        original = self.fixture.settings
        empty_lease = self.fixture.root / "lease-unpublished"
        empty_lease.mkdir()
        for name, changes in (
            ("missing-image", {"worker_image": "sha256:" + "0" * 64}),
            ("unpublished-lease", {"worker_lease_state": empty_lease}),
            ("unknown-state", {}),
        ):
            with self.subTest(case=name):
                state = self.fixture.root / name
                self.fixture.settings = Settings(
                    **{**original.model_dump(), "state": state, **changes}
                )
                if name == "unknown-state":
                    state.mkdir()
                    retained = state / "existing-data"
                    retained.write_bytes(b"synthetic existing state")
                with self.assertRaisesRegex(
                    RuntimeError, "^test_installed_app_start_failed: "
                ):
                    await asyncio.to_thread(self.fixture.start)
                self.assertNotEqual(self.fixture.process.returncode, 0)
                await asyncio.to_thread(self.fixture.stop)
                self.fixture.retain_state = False
                if name == "unknown-state":
                    self.assertEqual(retained.read_bytes(), b"synthetic existing state")
                    self.assertEqual(list(state.iterdir()), [retained])
                else:
                    self.assertFalse(state.exists())
        self.fixture.settings = original
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", original.port))
            occupied.listen()
            with self.assertRaisesRegex(
                RuntimeError, "^test_installed_app_start_failed: "
            ):
                await asyncio.to_thread(self.fixture.start)
            self.assertNotEqual(self.fixture.process.returncode, 0)
            await asyncio.to_thread(self.fixture.stop)
            self.fixture.retain_state = False
        key = original.state / "langflow/secret_key"
        retained_key = key.read_bytes()
        self.assertTrue(bool(retained_key), "port refusal left no retained signing key")
        await asyncio.to_thread(self.fixture.start)
        self.assertTrue(
            key.read_bytes() == retained_key, "retry changed the retained signing key"
        )

    async def test_installed_command_preserves_profile_key_flows_and_activity_on_restart(
        self,
    ):
        import asyncio
        import httpx
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from sqlmodel.ext.asyncio.session import AsyncSession
        from types import SimpleNamespace
        from unittest.mock import patch
        from langflow.services.database.models.message.model import MessageTable
        from laomedo.agents.activity.models import CaptureIdentity
        from laomedo.agents.activity.store import ActivityStore
        from laomedo.integrations.langflow.execution.providers.history import (
            ProviderGitHubHistory,
        )
        from laomedo.integrations.langflow.operational_storage.routing import (
            RoutedSession,
        )
        from laomedo.integrations.langflow.operational_storage.schema import (
            OperationalSchema,
        )

        await asyncio.to_thread(self.fixture.start)
        async with httpx.AsyncClient(
            base_url=self.fixture.origin,
            trust_env=False,
            headers={"origin": self.fixture.origin, "sec-fetch-site": "same-origin"},
            timeout=30,
        ) as client:
            health = await client.get("/health_check")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"status": "ok"})
            created = await client.post(
                "/api/v1/laomedo/profiles",
                json={
                    "name": "Installed fixture",
                    "pin": "000123",
                    "confirmation": "000123",
                },
            )
            self.assertEqual(created.status_code, 201)
            profile_id = created.json()["id"]
            login = await client.post(
                "/api/v1/login",
                data={"username": "Installed fixture", "password": "000123"},
            )
            self.assertEqual(login.status_code, 200)
            lease = await client.get("/api/v1/laomedo/private-session")
            self.assertEqual(lease.status_code, 200)
            flow = await client.post(
                "/api/v1/flows/",
                json={"name": "Installed flow fixture", "data": None},
                headers={"X-Laomedo-CSRF": lease.json()["csrf_token"]},
            )
            self.assertEqual(flow.status_code, 201)
            flow_id = flow.json()["id"]
            self.assertEqual(
                (await client.post("/api/v1/validate/code", json={})).status_code, 404
            )
            self.assertEqual((await client.get("/api/v1/auto_login")).status_code, 403)
            self.assertEqual((await client.get("/api/v1/all")).status_code, 200)
            store = ActivityStore(self.fixture.settings.activity_db)
            store.start(
                CaptureIdentity(
                    owner=profile_id, flow=flow_id, node="synthetic-history-fixture"
                )
            )
            activity = await client.get("/api/v1/laomedo/agent-executions/" + flow_id)
            self.assertEqual(activity.status_code, 200)
            self.assertEqual(len(activity.json()["runs"]), 1)
        key = self.fixture.settings.state / "langflow/secret_key"
        retained_key = key.read_bytes()
        self.assertTrue(
            retained_key != b"synthetic-hostile-key",
            "ambient signing key override was loaded",
        )
        self.assertFalse((self.fixture.settings.state / "activity.db").exists())
        with (
            closing(
                sqlite3.connect(self.fixture.settings.state / "langflow/flow.db")
            ) as identity,
            closing(
                sqlite3.connect(self.fixture.settings.state / "operations/flow.db")
            ) as operations,
        ):
            self.assertEqual(
                identity.execute("SELECT COUNT(*) FROM flow").fetchone()[0], 0
            )
            self.assertEqual(
                identity.execute("SELECT COUNT(*) FROM folder").fetchone()[0], 0
            )
            self.assertEqual(
                operations.execute("SELECT name FROM flow").fetchone()[0],
                "Installed flow fixture",
            )
            self.assertNotIn(
                "user",
                {
                    row[0]
                    for row in operations.execute(
                        "SELECT name FROM sqlite_schema WHERE type='table'"
                    )
                },
            )
        await asyncio.to_thread(self.fixture.stop)
        trace_id = uuid4()
        job_id = uuid4()
        ownerless_job_id = uuid4()
        history_text = "Synthetic saved message and run output"
        history = self.fixture.settings.state / "operations/flow.db"
        marker = {"text": "synthetic saved trace output"}
        with closing(sqlite3.connect(history)) as operations:
            operations.execute(
                """INSERT INTO trace (id, name, status, start_time, total_latency_ms,
                                      total_tokens, flow_id)
                   VALUES (?, 'Installed trace fixture', 'ok', '2026-01-01 12:00:00',
                           7, 0, ?)""",
                (trace_id.hex, UUID(flow_id).hex),
            )
            operations.execute(
                """INSERT INTO span (id, name, span_type, status, start_time, latency_ms,
                                     outputs, span_kind, trace_id)
                   VALUES (?, 'Output', 'chain', 'ok', '2026-01-01 12:00:00', 7,
                           ?, 'INTERNAL', ?)""",
                (uuid4().hex, json.dumps(marker), trace_id.hex),
            )
            operations.execute(
                """INSERT INTO vertex_build (build_id, timestamp, id, valid, data, flow_id)
                   VALUES (?, '2026-01-01 12:00:00', 'output', 1, ?, ?)""",
                (uuid4().hex, json.dumps(marker), UUID(flow_id).hex),
            )
            result = {
                "outputs": [
                    {
                        "component_id": "output",
                        "type": "text",
                        "status": "completed",
                        "content": history_text,
                    }
                ]
            }
            operations.executemany(
                """INSERT INTO job (job_id, flow_id, user_id, status, created_timestamp,
                                   type, result)
                   VALUES (?, ?, ?, 'completed', '2026-01-01 12:00:00', 'workflow', ?)""",
                [
                    (
                        job_id.hex,
                        UUID(flow_id).hex,
                        UUID(profile_id).hex,
                        json.dumps(result),
                    ),
                    (ownerless_job_id.hex, UUID(flow_id).hex, None, json.dumps(result)),
                ],
            )
            operations.commit()
        plan = SimpleNamespace(profile_id=UUID(profile_id), flow_id=UUID(flow_id))
        captured = ProviderGitHubHistory(plan, job_id)
        snapshot = {
            "repository": "synthetic/private",
            "number": 12,
            "url": "https://github.com/synthetic/private/issues/12",
            "node_id": "test-history",
            "title": "Synthetic issue",
            "body": "Private text retained by the broker",
            "labels": ["test"],
            "state": "open",
            "updated_at": "2026-01-01T12:00:00Z",
        }
        captured.record(
            "issue-fixture",
            "private_github",
            {"schema_version": "laomedo.github-issue.v1", "issue": snapshot},
        )
        identity = create_async_engine(
            "sqlite+aiosqlite:///"
            + (self.fixture.settings.state / "langflow/flow.db").as_posix()
        )
        operations = create_async_engine("sqlite+aiosqlite:///" + history.as_posix())
        try:
            OperationalSchema.build()
            sessions = async_sessionmaker(
                class_=AsyncSession,
                sync_session_class=RoutedSession,
                identity_engine=identity.sync_engine,
                operational_engine=operations.sync_engine,
            )
            async with sessions.begin() as session:
                session.add_all(
                    [
                        MessageTable(
                            flow_id=UUID(flow_id),
                            user_id=message_owner,
                            text=message_text,
                            sender="Machine",
                            sender_name="Fixture",
                            session_id=message_session,
                            files=[],
                        )
                        for message_owner, message_text, message_session in (
                            (None, history_text, "fixture / old"),
                            (UUID(profile_id), "Internal response", "agentic_fixture"),
                            (uuid4(), "Other explicit principal", "foreign"),
                        )
                    ]
                )
            with patch("langflow.services.deps.session_scope", sessions.begin):
                await captured.persist(completed=True)
                await captured.persist(completed=True)
        finally:
            await operations.dispose()
            await identity.dispose()
        await asyncio.to_thread(self.fixture.start)
        self.assertTrue(
            key.read_bytes() == retained_key, "restart changed the existing signing key"
        )
        async with httpx.AsyncClient(
            base_url=self.fixture.origin,
            trust_env=False,
            headers={"origin": self.fixture.origin, "sec-fetch-site": "same-origin"},
            timeout=30,
        ) as client:
            traces = "/api/v1/monitor/traces"
            detail = f"{traces}/{trace_id}"
            self.assertIn((await client.get(traces)).status_code, {401, 403})
            builds = "/api/v1/monitor/builds"
            messages = "/api/v1/monitor/messages"
            message_sessions = messages + "/sessions"
            workflows = "/api/v2/workflows"
            job_filter = {"job_id": str(job_id)}
            flow_filter = {"flow_id": flow_id}
            anonymous_builds = await client.get(builds, params=flow_filter)
            self.assertIn(anonymous_builds.status_code, {401, 403})
            self.assertIn((await client.get(messages)).status_code, {401, 403})
            self.assertIn(
                (await client.get(workflows, params=job_filter)).status_code, {401, 403}
            )
            self.assertEqual(
                (
                    await client.post(
                        "/api/v1/login",
                        data={"username": "Installed fixture", "password": "000123"},
                    )
                ).status_code,
                200,
            )
            owner = await client.get("/api/v1/users/whoami")
            self.assertEqual(owner.status_code, 200)
            self.assertEqual(owner.json()["id"], profile_id)
            self.assertEqual(
                (await client.get("/api/v1/flows/" + flow_id)).status_code, 200
            )
            listed = await client.get(traces, params={"flow_id": flow_id})
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.headers["cache-control"], "no-store")
            self.assertEqual(
                [item["id"] for item in listed.json()["traces"]],
                [str(captured.trace_id), str(trace_id)],
            )
            self.assertIn((await client.delete(detail)).status_code, {404, 405})
            recorded = await client.get(detail)
            self.assertEqual(recorded.status_code, 200)
            self.assertEqual(recorded.headers["cache-control"], "no-store")
            self.assertEqual(recorded.json()["spans"][0]["outputs"], marker)
            saved_issue = await client.get(f"{traces}/{captured.trace_id}")
            self.assertEqual(saved_issue.status_code, 200)
            self.assertEqual(
                [span["outputs"] for span in saved_issue.json()["spans"]],
                [{"issue": snapshot}],
            )
            built = await client.get(builds, params=flow_filter)
            self.assertEqual(built.status_code, 200)
            self.assertEqual(built.headers["cache-control"], "no-store")
            self.assertEqual(built.json()["vertex_builds"]["output"][0]["data"], marker)
            deletion = await client.delete(builds, params=flow_filter)
            self.assertIn(deletion.status_code, {404, 405})
            sessions_result = await client.get(message_sessions, params=flow_filter)
            self.assertEqual(sessions_result.json(), ["fixture / old"])
            history_messages = await client.get(
                messages,
                params={**flow_filter, "session_id": "fixture%20%2F%20old", "limit": 1},
            )
            self.assertEqual(history_messages.status_code, 200)
            self.assertEqual(history_messages.headers["cache-control"], "no-store")
            self.assertEqual(
                [item["text"] for item in history_messages.json()], [history_text]
            )
            job = await client.get(workflows, params=job_filter)
            self.assertEqual(job.status_code, 200)
            self.assertEqual(job.headers["cache-control"], "no-store")
            self.assertEqual(job.json()["outputs"]["output"]["content"], history_text)
            self.assertEqual(
                (
                    await client.get(
                        workflows, params={"job_id": str(ownerless_job_id)}
                    )
                ).status_code,
                404,
            )
        async with httpx.AsyncClient(
            base_url=self.fixture.origin,
            trust_env=False,
            headers={"origin": self.fixture.origin, "sec-fetch-site": "same-origin"},
            timeout=30,
        ) as client:
            created = await client.post(
                "/api/v1/laomedo/profiles",
                json={
                    "name": "Other installed profile",
                    "pin": "000456",
                    "confirmation": "000456",
                },
            )
            self.assertEqual(created.status_code, 201)
            login = await client.post(
                "/api/v1/login",
                data={"username": "Other installed profile", "password": "000456"},
            )
            self.assertEqual(login.status_code, 200)
            listed = await client.get(traces, params={"flow_id": flow_id})
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.json()["total"], 0)
            self.assertEqual((await client.get(detail)).status_code, 404)
            self.assertEqual(
                (await client.get(f"{traces}/{captured.trace_id}")).status_code, 404
            )
            built = await client.get(builds, params=flow_filter)
            self.assertEqual(built.status_code, 200)
            self.assertEqual(built.json(), {"vertex_builds": {}})
            for path in (messages, message_sessions):
                for params in ({}, flow_filter):
                    denied = await client.get(path, params=params)
                    self.assertEqual(denied.status_code, 200)
                    self.assertEqual(denied.json(), [])
            self.assertEqual(
                (await client.get(workflows, params=job_filter)).status_code, 404
            )
        await asyncio.to_thread(self.fixture.stop)
        retained = history.with_name("retained-history.db")
        self.assertTrue(history.resolve().is_relative_to(self.fixture.root.resolve()))
        history.rename(retained)
        retained_bytes = retained.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "^test_installed_app_start_failed: "):
            await asyncio.to_thread(self.fixture.start)
        await asyncio.to_thread(self.fixture.stop)
        self.assertFalse(
            history.exists(), "missing history was replaced by an empty store"
        )
        with closing(sqlite3.connect(history)) as blank:
            blank.execute("PRAGMA user_version=1")
            blank.commit()
        blank_bytes = history.read_bytes()
        self.assertGreater(len(blank_bytes), 0)
        with self.assertRaisesRegex(RuntimeError, "^test_installed_app_start_failed: "):
            await asyncio.to_thread(self.fixture.start)
        self.assertTrue(history.read_bytes() == blank_bytes)
        self.assertTrue(retained.read_bytes() == retained_bytes)
        self.assertTrue(key.read_bytes() == retained_key)
        self.fixture.retain_state = False
