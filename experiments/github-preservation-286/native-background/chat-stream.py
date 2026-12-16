"""Run the native Playground AG-UI stream and observe its SQLite history."""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

# Use only the companion experiment's pinned native graph constructor.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chat import graph_data


async def run(database, session_id):
    from fastapi import BackgroundTasks
    from langflow.api.v2.workflow import (
        build_stream_response,
        resolve_flow_for_execution,
    )
    from langflow.services.database.models.flow.model import Flow
    from langflow.services.database.models.jobs.model import JobStatus
    from langflow.services.database.models.user.model import User, UserRead
    from langflow.services.deps import get_job_service, session_scope
    from langflow.services.utils import initialize_services
    from lfx.services.manager import get_service_manager
    from lfx.workflow.converters import ParsedWorkflowRun

    marker = "Synthetic streamed chat transcript"
    flow_id, owner_id = uuid4(), uuid4()
    owner = User(
        id=owner_id,
        username="native_stream_fixture",
        password="fixture-only-invalid-hash",
        is_active=True,
    )
    await initialize_services(skip_superuser_setup=True)
    flow = Flow(
        id=flow_id,
        name="Synthetic streamed chat",
        user_id=owner_id,
        data=graph_data("Saved chat template text"),
    )
    try:
        async with session_scope() as session:
            session.add(owner)
            session.add(flow)
        actor = UserRead.model_validate(owner, from_attributes=True)
        saved = await resolve_flow_for_execution(str(flow_id), actor)
        background_tasks = BackgroundTasks()
        result = build_stream_response(
            ParsedWorkflowRun(
                flow_id=str(flow_id),
                input_value=marker,
                mode="stream",
                session_id=session_id,
            ),
            saved,
            actor,
            stream_protocol="agui",
            background_tasks=background_tasks,
        )
        events = []
        async for frame in result.body_iterator:
            for line in frame.splitlines():
                if line.startswith(b"data: "):
                    events.append(json.loads(line.removeprefix(b"data: ")))
        await background_tasks()
        assert events and events[-1]["type"] != "RUN_ERROR"
        assert marker in json.dumps(events) and "RUN_FINISHED" in {
            event["type"] for event in events
        }
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            job_rows = db.execute(
                "SELECT job_id FROM job WHERE flow_id=?", (flow_id.hex,)
            ).fetchall()
        assert len(job_rows) == 1, len(job_rows)
        job_id = UUID(job_rows[0][0])
        job = await get_job_service().get_job_by_job_id(job_id, user_id=owner_id)
        assert job.status is JobStatus.COMPLETED, (job.status, job.error)
        assert job.user_id == owner_id and job.flow_id == flow_id
        report = observation(database, job_id, flow_id)
        report["stream_types"] = sorted({event["type"] for event in events})
        report["stored_job_has_response"] = job.result is not None
        return report
    finally:
        await get_service_manager().teardown()


def observation(database, job_id, flow_id):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        events = db.execute(
            "SELECT seq,event_type,payload FROM job_events WHERE job_id=? ORDER BY seq",
            (job_id.hex,),
        ).fetchall()
        builds = db.execute(
            "SELECT id,valid,data,artifacts,params FROM vertex_build WHERE job_id=? AND flow_id=? ORDER BY id",
            (job_id.hex, flow_id.hex),
        ).fetchall()
        assert all(row[1] for row in builds)
        counts = {
            table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            for table in (
                "flow",
                "job",
                "job_events",
                "message",
                "span",
                "trace",
                "transaction",
                "vertex_build",
                "execution_signals",
                "job_checkpoints",
            )
        }
        assert not counts["job_checkpoints"]
        messages = db.execute(
            "SELECT sender, typeof(text), length(files) FROM message WHERE flow_id=? ORDER BY timestamp",
            (flow_id.hex,),
        ).fetchall()
        assert [row[0] for row in messages] == ["User", "Machine"], messages
        return {
            "sqlite_integrity_ok": db.execute("PRAGMA quick_check").fetchone()[0]
            == "ok",
            "revision": db.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()[0],
            "counts": counts,
            "terminal_status": "completed",
            "message_senders": [row[0] for row in messages],
            "events": [
                {
                    "seq": seq,
                    "kind": kind,
                    "data_keys": sorted((json.loads(payload) or {}).get("data", {})),
                }
                for seq, kind, payload in events
            ],
            "builds": [
                {
                    "component": id_.split("-", 1)[0],
                    "data_keys": sorted(json.loads(data)),
                    "artifact_keys": sorted(json.loads(artifacts)),
                    "has_display": bool(params),
                }
                for id_, _, data, artifacts, params in builds
            ],
        }


if __name__ == "__main__":
    session_id = sys.argv[3] if len(sys.argv) == 4 else None
    launch_dir = Path.cwd()
    with TemporaryDirectory(prefix="laomedo-native-chat-stream-") as temp:
        root = Path(temp).resolve()
        os.chdir(root)
        database = root / "native.sqlite3"
        os.environ.update(
            LANGFLOW_CONFIG_DIR=str(root),
            LANGFLOW_DATABASE_URL=f"sqlite+aiosqlite:///{database.as_posix()}",
            LANGFLOW_DO_NOT_TRACK="true",
            DO_NOT_TRACK="1",
            LANGFLOW_VERTEX_BUILDS_STORAGE_ENABLED="true",
            LANGFLOW_AUTO_LOGIN="false",
            HF_HUB_OFFLINE="1",
        )
        try:
            evidence = asyncio.run(run(database, session_id))
            if len(sys.argv) in (3, 4):
                sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))
                from laomedo.integrations.langflow.operational_storage.maintenance.native import (
                    NativeInstallationInspection,
                )

                inspector = NativeInstallationInspection()
                with closing(
                    sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    db.execute("PRAGMA query_only=ON")
                    report = inspector.inspect(db)
                    evidence["admission"] = {
                        "status": report.status,
                        "refusal": report.refusal.value if report.refusal else None,
                    }
                    evidence["populated_unclassified_tables"] = sorted(
                        name
                        for name, count in evidence["counts"].items()
                        if count and not inspector._configuration_classified(db, {name})
                    )
                    db.row_factory = sqlite3.Row
                    archived = {}
                    for table in (
                        "trace",
                        "span",
                        "transaction",
                        "vertex_build",
                        "job",
                        "job_events",
                        "message",
                        "flow",
                    ):
                        archived[table] = [
                            dict(row) for row in db.execute(f'SELECT * FROM "{table}"')
                        ]
                    fixture_path = Path(sys.argv[2]).resolve()
                    fixture_path.write_text(
                        json.dumps(archived, indent=2), encoding="utf-8"
                    )
        finally:
            os.chdir(launch_dir)
        print("NATIVE_OBSERVATION", json.dumps(evidence))
