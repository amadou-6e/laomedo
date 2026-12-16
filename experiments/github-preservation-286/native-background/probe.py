"""Observe the pinned durable workflow writer in an isolated SQLite store."""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from langflow.api.v2 import workflow
from langflow.services.background_execution.service import BackgroundExecutionService
from langflow.services.database.models.jobs.model import (
    ExecutionSignal,
    Job,
    JobCheckpoint,
    JobEvent,
    JobStatus,
)
from langflow.services.jobs.service import JobService
from lfx.workflow.adapters.langflow import WORKFLOW_OUTPUT_CAPTURE_EVENT
from lfx.workflow.converters import ParsedWorkflowRun
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession


def frame(kind, data):
    return json.dumps({"event": kind, "data": data}).encode(), kind


def source_factory(*, request, **_):
    async def frames(**_):
        value = request["input_value"]
        yield frame("build_start", {})
        yield frame("token", {"chunk": value})
        await asyncio.sleep(0.35)
        yield frame("end_vertex", {"id": "TextOutput-observation"})
        yield frame(
            WORKFLOW_OUTPUT_CAPTURE_EVENT,
            {
                "type": "text",
                "component_id": "TextOutput-observation",
                "text": value,
                "metadata": {"component_type": "TextOutput"},
            },
        )
        yield frame("end", {})

    return frames


async def observe(path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    tables = [
        record.__table__ for record in (Job, JobEvent, JobCheckpoint, ExecutionSignal)
    ]
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync: SQLModel.metadata.create_all(sync, tables=tables)
        )

    @asynccontextmanager
    async def scope():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
            await session.commit()

    settings = SimpleNamespace(
        background_backend_is_scaled=False,
        background_max_concurrency=1,
        background_job_timeout=10,
        background_heartbeat_interval_s=0.1,
        background_input_deadline_s=5,
        background_watchdog_interval_s=60,
    )
    jobs = JobService()
    service = BackgroundExecutionService(
        SimpleNamespace(settings=settings), frame_source_factory=source_factory
    )
    owner, flow = SimpleNamespace(id=uuid4()), SimpleNamespace(id=uuid4())
    request = ParsedWorkflowRun(
        flow_id=str(flow.id), input_value="Synthetic transcript line", mode="background"
    )
    try:
        with (
            patch("langflow.services.jobs.service.session_scope", scope),
            patch(
                "langflow.services.background_execution.service.get_job_service",
                return_value=jobs,
            ),
            patch.object(
                workflow, "get_background_execution_service", return_value=service
            ),
        ):
            receipt = await workflow.execute_workflow_background(
                request, flow, None, owner, None, "langflow"
            )
            job_id = receipt.job_id
            for _ in range(150):
                job = await jobs.get_job_by_job_id(job_id)
                if job.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
                    break
                await asyncio.sleep(0.02)
            assert job.status is JobStatus.COMPLETED, job.error
            events = await jobs.read_events(job_id, after_seq=0)
            async with scope() as session:
                checkpoints = (await session.exec(select(JobCheckpoint))).all()
            metadata = job.job_metadata
            assert job.user_id == owner.id and job.flow_id == flow.id
            assert metadata["request"]["input_value"] == request.input_value
            assert {"globals", "tweaks"}.isdisjoint(metadata["request"])
            assert re.fullmatch(rf"api:{os.getpid()}:[0-9a-f]{{8}}", metadata["owner"])
            assert metadata["heartbeat_at"].endswith("+00:00")
            assert [item.seq for item in events] == [1, 2, 3]
            assert [item.event_type for item in events] == [
                "build_start",
                "end_vertex",
                "end",
            ]
            assert job.result["outputs"][0]["text"] == request.input_value
            assert not checkpoints
            return {
                "owner_and_flow_match": True,
                "status": job.status.value,
                "metadata_keys": sorted(metadata),
                "request_field_types": {
                    key: type(value).__name__
                    for key, value in sorted(metadata["request"].items())
                },
                "result_output_keys": sorted(job.result["outputs"][0]),
                "events": [
                    {
                        "type": item.event_type,
                        "seq": item.seq,
                        "payload_keys": sorted(item.payload),
                    }
                    for item in events
                ],
                "checkpoint_count": len(checkpoints),
            }
    finally:
        await service.stop()
        await engine.dispose()


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        evidence = asyncio.run(observe(Path(root) / "background.sqlite3"))
        print(json.dumps(evidence, indent=2))
