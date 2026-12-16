"""Run pinned native background graph and observe a disposable migrated SQLite store."""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4


def graph_data(marker):
    from lfx.components.input_output.chat import ChatInput
    from lfx.components.input_output.chat_output import ChatOutput
    from lfx.custom.utils import create_component_template

    catalog = {
        kind.name: create_component_template(
            component_extractor=kind(), module_name=f"{kind.__module__}.{kind.__name__}"
        )[0]
        for kind in (ChatInput, ChatOutput)
    }
    source, sink = "ChatInput-native-proof", "ChatOutput-native-proof"
    nodes = [
        {
            "id": vertex,
            "type": "genericNode",
            "position": {"x": x, "y": 0},
            "data": {"id": vertex, "type": kind, "node": catalog[kind]},
        }
        for vertex, kind, x in [(source, "ChatInput", 0), (sink, "ChatOutput", 350)]
    ]
    nodes[0]["data"]["node"]["template"]["input_value"]["value"] = marker
    output = {
        "id": source,
        "dataType": "ChatInput",
        "name": "message",
        "output_types": ["Message"],
    }
    input_ = {
        "id": sink,
        "fieldName": "input_value",
        "inputTypes": ["Data", "JSON", "DataFrame", "Table", "Message"],
        "type": "other",
    }
    return {
        "nodes": nodes,
        "edges": [
            {
                "id": "native-text-connection",
                "source": source,
                "target": sink,
                "sourceHandle": json.dumps(output),
                "targetHandle": json.dumps(input_),
                "data": {"sourceHandle": output, "targetHandle": input_},
            }
        ],
    }


async def run(database, protocol, session_id, turns):
    from langflow.api.v2.workflow import (
        execute_workflow_background,
        resolve_flow_for_execution,
    )
    from langflow.services.database.models.flow.model import Flow
    from langflow.services.database.models.jobs.model import JobStatus
    from langflow.services.database.models.user.model import User, UserRead
    from langflow.services.deps import (
        get_background_execution_service,
        get_job_service,
        session_scope,
    )
    from langflow.services.utils import initialize_services
    from lfx.services.manager import get_service_manager
    from lfx.workflow.converters import ParsedWorkflowRun

    marker = "Synthetic background chat transcript"
    flow_id, owner_id = uuid4(), uuid4()
    owner = User(
        id=owner_id,
        username="native_background_fixture",
        password="fixture-only-invalid-hash",
        is_active=True,
    )
    await initialize_services(skip_superuser_setup=True)
    flow = Flow(
        id=flow_id,
        name="Synthetic background chat",
        user_id=owner_id,
        data=graph_data("Saved chat template text"),
    )
    try:
        async with session_scope() as session:
            session.add(owner)
            session.add(flow)
        actor = UserRead.model_validate(owner, from_attributes=True)
        saved = await resolve_flow_for_execution(str(flow_id), actor)
        jobs = get_job_service()
        for turn in range(1, turns + 1):
            value = f"{marker} {turn}"
            result = await execute_workflow_background(
                ParsedWorkflowRun(
                    flow_id=str(flow_id),
                    input_value=value,
                    mode="background",
                    session_id=session_id,
                ),
                saved,
                None,
                actor,
                None,
                protocol,
            )
            job_id = UUID(str(result.job_id))
            for _ in range(300):
                job = await jobs.get_job_by_job_id(job_id, user_id=owner_id)
                if job.status in {
                    JobStatus.COMPLETED,
                    JobStatus.FAILED,
                    JobStatus.TIMED_OUT,
                }:
                    break
                await asyncio.sleep(0.1)
            assert job.status is JobStatus.COMPLETED, (job.status, job.error)
            assert job.user_id == owner_id and job.flow_id == flow_id
            assert value in json.dumps(job.result), job.result
        await get_background_execution_service().stop()
        evidence = observation(database, job_id, flow_id, turns)
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            evidence["builds_per_job"] = [
                row[0]
                for row in db.execute(
                    "SELECT count(vertex_build.build_id) FROM job LEFT JOIN vertex_build ON vertex_build.job_id = job.job_id GROUP BY job.job_id ORDER BY job.created_timestamp"
                )
            ]
        return evidence
    finally:
        await get_service_manager().teardown()


def observation(database, job_id, flow_id, turns):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        events = db.execute(
            "SELECT seq,event_type,payload FROM job_events WHERE job_id=? ORDER BY seq",
            (job_id.hex,),
        ).fetchall()
        builds = db.execute(
            "SELECT id,valid,data,artifacts,params FROM vertex_build WHERE job_id=? AND flow_id=? ORDER BY id",
            (job_id.hex, flow_id.hex),
        ).fetchall()
        assert len(builds) == 2 and all(row[1] for row in builds), len(builds)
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
        assert [row[0] for row in messages] == ["User", "Machine"] * turns, messages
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
                    "wire_keys": sorted(frame),
                    "custom_event_name": frame.get("name"),
                    "value_type": type(frame.get("value")).__name__,
                }
                for seq, kind, raw in events
                for frame in [json.loads(raw)]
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
    protocol = sys.argv[3] if len(sys.argv) >= 4 else "langflow"
    session_id = sys.argv[4] if len(sys.argv) >= 5 else None
    turns = int(sys.argv[5]) if len(sys.argv) >= 6 else 1
    builds = int(sys.argv[6]) if len(sys.argv) == 7 else 50
    if len(sys.argv) > 7 or not 1 <= turns <= 51 or not 1 <= builds <= 50:
        raise SystemExit(
            "Expected at most 51 turns and at most 50 retained builds per vertex"
        )
    if protocol not in {"langflow", "agui"}:
        raise SystemExit("Expected native langflow or agui protocol")
    launch_dir = Path.cwd()
    with TemporaryDirectory(prefix="laomedo-native-background-") as temp:
        root = Path(temp).resolve()
        os.chdir(root)
        database = root / "native.sqlite3"
        os.environ.update(
            LANGFLOW_CONFIG_DIR=str(root),
            LANGFLOW_DATABASE_URL=f"sqlite+aiosqlite:///{database.as_posix()}",
            LANGFLOW_DO_NOT_TRACK="true",
            DO_NOT_TRACK="1",
            LANGFLOW_VERTEX_BUILDS_STORAGE_ENABLED="true",
            LANGFLOW_MAX_VERTEX_BUILDS_PER_VERTEX=str(builds),
            LANGFLOW_AUTO_LOGIN="false",
            HF_HUB_OFFLINE="1",
        )
        try:
            evidence = asyncio.run(run(database, protocol, session_id, turns))
            if len(sys.argv) >= 3:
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
