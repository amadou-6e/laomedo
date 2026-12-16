"""Persist broker-released GitHub content in the owner's operational history."""

from datetime import datetime, timezone
from threading import Lock
from uuid import uuid5

from pydantic import ValidationError

from laomedo.github.issues.models import GitHubIssue
from laomedo.github.pull_requests.models import GitHubPullRequest


class ProviderGitHubHistory:
    """Keep strictly normalized Issue and PR responses apart from job metadata."""

    def __init__(self, plan, job_id):
        self.plan = plan
        self.job_id = job_id
        self.started = datetime.now(timezone.utc)
        self.trace_id = uuid5(job_id, "laomedo.saved-github-history")
        self.entries = {}
        self.lock = Lock()

    def record(self, vertex_id, action, payload):
        """Snapshot a broker-released record without retaining any envelope fields."""
        match payload.get("schema_version"):
            case "laomedo.github-issue.v1":
                kind, model = "issue", GitHubIssue
            case "laomedo.github-pr.v1":
                kind, model = "pr", GitHubPullRequest
            case _:
                return
        try:
            target = model.model_validate(payload.get(kind))
        except ValidationError:
            return
        now = datetime.now(timezone.utc)
        with self.lock:
            self.entries[vertex_id, action] = (now, {kind: target.to_payload()})

    async def persist(self, completed):
        """Upsert one trace and its spans using the existing owner-bound job."""
        from langflow.services.database.models.flow.model import Flow
        from langflow.services.database.models.jobs.model import Job
        from langflow.services.database.models.traces.model import (
            SpanStatus,
            SpanTable,
            SpanType,
            TraceTable,
        )
        from langflow.services.deps import session_scope
        from sqlmodel import select

        with self.lock:
            entries = tuple(self.entries.items())
        if not entries:
            return
        async with session_scope() as session:
            owner = await session.exec(
                select(Flow.id)
                .join(Job, Job.flow_id == Flow.id)
                .where(
                    Job.job_id == self.job_id,
                    Job.user_id == self.plan.profile_id,
                    Flow.id == self.plan.flow_id,
                    Flow.user_id == self.plan.profile_id,
                )
            )
            if owner.first() is None:
                return
            finished = max(timestamp for _, (timestamp, _) in entries)
            await session.merge(
                TraceTable(
                    id=self.trace_id,
                    name="Saved GitHub activity",
                    flow_id=self.plan.flow_id,
                    session_id=str(self.job_id),
                    status=SpanStatus.OK if completed else SpanStatus.ERROR,
                    start_time=self.started,
                    end_time=finished,
                    total_latency_ms=int(
                        (finished - self.started).total_seconds() * 1000
                    ),
                )
            )
            await session.flush()
            for (vertex_id, action), (timestamp, output) in entries:
                await session.merge(
                    SpanTable(
                        id=uuid5(self.trace_id, f"{action}:{vertex_id}"),
                        trace_id=self.trace_id,
                        name=vertex_id,
                        span_type=SpanType.TOOL,
                        status=SpanStatus.OK,
                        start_time=timestamp,
                        end_time=timestamp,
                        outputs=output,
                    )
                )
