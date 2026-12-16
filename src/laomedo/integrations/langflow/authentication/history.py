"""Read native operational history without shared-flow authorization."""

from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from fastapi import Depends, HTTPException, Query
from lfx.memory.flow_context import derive_message_owner_uuid
from lfx.schema.workflow import WorkflowJobResponse
from lfx.workflow.converters import workflow_response_from_output_events
from sqlmodel import col, select

from langflow.api.v1.monitor import (
    _message_history_response,
    _sorted_for_display,
    _MESSAGES_DEFAULT_LIMIT,
    _MESSAGES_MAX_LIMIT,
)
from langflow.schema.message import MessageResponse
from langflow.services.auth.utils import get_current_active_user
from langflow.services.database.models.flow.model import Flow
from langflow.services.database.models.jobs.model import Job, JobStatus, JobType
from langflow.services.database.models.message.crud import _messages_for_user_stmt
from langflow.services.database.models.message.model import (
    ALLOWED_MESSAGE_ORDER_FIELDS,
    MessageTable,
)
from langflow.services.deps import session_scope


class ProviderHistoryReads:
    """Return stored data for current local profiles without admitting execution."""

    @staticmethod
    def message_query(owner_id, flow_id):
        """Bind both profile and optional flow for all message history reads."""
        message_owner = col(MessageTable.user_id)
        statement = _messages_for_user_stmt(owner_id).where(
            (message_owner == owner_id) | message_owner.is_(None)
        )
        if flow_id is not None:
            statement = statement.where(MessageTable.flow_id == flow_id)
        return statement

    async def message_sessions(
        self, flow_id: UUID | None = None, user=Depends(get_current_active_user)
    ) -> list[str]:
        """List the profile's visible sessions while hiding internal Agent sessions."""
        session_id = col(MessageTable.session_id)
        statement = (
            self.message_query(user.id, flow_id)
            .with_only_columns(session_id)
            .distinct()
            .where(session_id.is_not(None), ~session_id.startswith("agentic_"))
        )
        async with session_scope() as session:
            return list(await session.exec(statement))

    async def messages(
        self,
        flow_id: UUID | None = None,
        session_id: str | None = None,
        end_user_id: str | None = None,
        sender: str | None = None,
        sender_name: str | None = None,
        order_by: str | None = "timestamp",
        order: str = "ASC",
        limit: Annotated[int | None, Query(ge=0)] = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        user=Depends(get_current_active_user),
    ) -> list[MessageResponse]:
        """Read a bounded newest-first window before applying native display order."""
        direction = order.upper()
        if direction not in {"ASC", "DESC"} or (
            order_by and order_by not in ALLOWED_MESSAGE_ORDER_FIELDS
        ):
            raise HTTPException(400, detail={"code": "provider_request_refused"})
        statement = self.message_query(user.id, flow_id)
        if session_id:
            statement = statement.where(MessageTable.session_id == unquote(session_id))
        if end_user_id:
            statement = statement.where(
                MessageTable.user_id == derive_message_owner_uuid(end_user_id)
            )
        if sender:
            statement = statement.where(MessageTable.sender == sender)
        if sender_name:
            statement = statement.where(MessageTable.sender_name == sender_name)
        statement = (
            statement.order_by(
                col(MessageTable.timestamp).desc(), col(MessageTable.id).desc()
            )
            .offset(offset)
            .limit(min(limit or _MESSAGES_DEFAULT_LIMIT, _MESSAGES_MAX_LIMIT))
        )
        async with session_scope() as session:
            messages = list(await session.exec(statement))
        return [
            _message_history_response(message)
            for message in _sorted_for_display(
                messages, order_by=order_by, descending=direction == "DESC"
            )
        ]

    async def workflow_status(
        self, job_id: UUID | None = None, user=Depends(get_current_active_user)
    ):
        """Look up private job status and render stored outputs without loading graph code."""
        if job_id is None:
            raise HTTPException(400, detail={"code": "MISSING_PARAMETER"})
        async with session_scope() as session:
            job = (
                await session.exec(
                    select(Job)
                    .join(Flow, Job.flow_id == Flow.id)
                    .where(
                        Job.job_id == job_id,
                        Job.user_id == user.id,
                        Job.type == JobType.WORKFLOW,
                        Flow.user_id == user.id,
                    )
                )
            ).first()
        if job is None:
            raise HTTPException(404, detail={"code": "JOB_NOT_FOUND"})
        metadata = job.job_metadata if job.job_metadata is not None else {}
        if not isinstance(metadata, dict) or metadata.get("end_user_id") is not None:
            raise HTTPException(404, detail={"code": "JOB_NOT_FOUND"})
        if job.status == JobStatus.FAILED:
            raise HTTPException(500, detail={"code": "JOB_FAILED"})
        if job.status == JobStatus.TIMED_OUT:
            raise HTTPException(408, detail={"code": "EXECUTION_TIMEOUT"})
        flow_id = str(job.flow_id)
        if job.status == JobStatus.COMPLETED:
            result = job.result if isinstance(job.result, dict) else {}
            events = result.get("outputs")
            request = metadata.get("request")
            session_id = (
                request.get("session_id") if isinstance(request, dict) else None
            )
            return workflow_response_from_output_events(
                events if isinstance(events, list) else [],
                flow_id=flow_id,
                job_id=str(job_id),
                session_id=(
                    session_id
                    if isinstance(session_id, str) and session_id
                    else flow_id
                ),
            ).model_copy(
                update={"created_timestamp": job.created_timestamp.isoformat()}
            )
        return WorkflowJobResponse(
            job_id=str(job_id),
            flow_id=flow_id,
            created_timestamp=job.created_timestamp.isoformat(),
            status=job.status,
            links={"status": f"/api/v2/workflows?job_id={job_id}"},
        )
