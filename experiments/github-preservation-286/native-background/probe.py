"""Observe the pinned durable workflow writer in an isolated SQLite store."""

import asyncio
import json
import os
import re
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from langflow.api.v2 import workflow
from langflow.api.build import _output_meta_for_vertex
from langflow.api.v1.schemas import ResultDataResponse, VertexBuildResponse
from langflow.services.background_execution.service import BackgroundExecutionService
from langflow.services.database.models.jobs.model import (
    ExecutionSignal,
    Job,
    JobCheckpoint,
    JobEvent,
    JobStatus,
)
from langflow.services.jobs.service import JobService
from langflow.serialization.constants import MAX_ITEMS_LENGTH, MAX_TEXT_LENGTH
from lfx.components.input_output import TextInputComponent, TextOutputComponent
from lfx.graph import Graph
from lfx.graph.graph.schema import VertexBuildResult
from lfx.workflow.adapters.langflow import (
    WORKFLOW_OUTPUT_CAPTURE_EVENT,
    build_terminal_output_event,
)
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


def native_source_factory(*, request, flow_id, adapter, **_):
    async def frames(**_):
        value = request["input_value"]
        source = TextInputComponent().set(input_value=value)
        sink = TextOutputComponent().set(input_value=source.text_response)
        graph = Graph(start=source, end=sink, flow_id=str(flow_id))
        for event in adapter.translate("build_start", {}):
            yield event.data_json.encode(), event.type
        async for result in graph.async_start():
            if not isinstance(result, VertexBuildResult):
                continue
            data = ResultDataResponse.model_validate(
                result.result_dict, from_attributes=True
            )
            data.message = result.artifacts
            response = VertexBuildResponse(
                id=result.vertex.id,
                valid=result.valid,
                params=result.params,
                data=data,
                inactivated_vertices=[],
                next_vertices_ids=[],
                top_level_vertices=[],
            )
            payload = {
                "build_data": json.loads(response.model_dump_json()),
                "output_meta": _output_meta_for_vertex(graph, result.vertex.id),
            }
            capture = build_terminal_output_event(payload)
            if capture:
                yield frame(
                    WORKFLOW_OUTPUT_CAPTURE_EVENT, capture.model_dump(mode="json")
                )
            for event in adapter.translate("end_vertex", payload):
                yield event.data_json.encode(), event.type
        await asyncio.sleep(0.35)
        for event in adapter.translate("end", {"build_duration": 0.1}):
            yield event.data_json.encode(), event.type

    async def report(**kwargs):
        try:
            async for item in frames(**kwargs):
                yield item
        except Exception:
            traceback.print_exc()
            raise

    return report


async def observe(path: Path, *, native_builds=False):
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
        background_job_timeout=30,
        background_heartbeat_interval_s=0.1,
        background_input_deadline_s=5,
        background_watchdog_interval_s=60,
        max_text_length=MAX_TEXT_LENGTH,
        max_items_length=MAX_ITEMS_LENGTH,
    )
    jobs = JobService()
    service = BackgroundExecutionService(
        SimpleNamespace(settings=settings),
        frame_source_factory=native_source_factory if native_builds else source_factory,
    )
    owner, flow = SimpleNamespace(id=uuid4()), SimpleNamespace(id=uuid4())
    request = ParsedWorkflowRun(
        flow_id=str(flow.id), input_value="Synthetic transcript line", mode="background"
    )
    try:
        with (
            patch("langflow.services.jobs.service.session_scope", scope),
            patch(
                "langflow.serialization.serialization.get_settings_service",
                return_value=SimpleNamespace(settings=settings),
            ),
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
            for _ in range(320):
                job = await jobs.get_job_by_job_id(job_id)
                if job.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
                    break
                await asyncio.sleep(0.1)
            assert job.status is JobStatus.COMPLETED, (job.status, job.error)
            events = await jobs.read_events(job_id, after_seq=0)
            async with scope() as session:
                checkpoints = (await session.exec(select(JobCheckpoint))).all()
            metadata = job.job_metadata
            assert job.user_id == owner.id and job.flow_id == flow.id
            assert metadata["request"]["input_value"] == request.input_value
            assert {"globals", "tweaks"}.isdisjoint(metadata["request"])
            assert re.fullmatch(rf"api:{os.getpid()}:[0-9a-f]{{8}}", metadata["owner"])
            assert metadata["heartbeat_at"].endswith("+00:00")
            assert [item.seq for item in events] == list(range(1, len(events) + 1))
            kinds = [item.event_type for item in events]
            if native_builds:
                assert kinds == [
                    "build_start",
                    "end_vertex",
                    "end_vertex",
                    "output",
                    "end",
                ], kinds
                assert request.input_value in json.dumps(job.result["outputs"][0])
            else:
                assert kinds == ["build_start", "end_vertex", "end"]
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
                "build_shapes": [
                    {
                        "event_data_keys": sorted(body),
                        "build_keys": sorted(body["build_data"]),
                        "result_keys": sorted(body["build_data"]["data"]),
                        "message_equals_artifacts": body["build_data"]["data"][
                            "message"
                        ]
                        == body["build_data"]["data"]["artifacts"],
                        "output_meta_keys": sorted(body["output_meta"]),
                    }
                    for item in events
                    if item.event_type == "end_vertex"
                    for body in [item.payload["data"]]
                    if "build_data" in body
                ],
            }
    finally:
        await service.stop()
        await engine.dispose()


async def run(root):
    return {
        "scripted_frames": await observe(root / "background.sqlite3"),
        "native_build_serialization": await observe(
            root / "native.sqlite3", native_builds=True
        ),
    }


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        print(json.dumps(asyncio.run(run(Path(root))), indent=2))
