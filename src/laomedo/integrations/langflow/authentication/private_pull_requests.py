"""Authenticated account-scoped pull request reads."""

import logging
from typing import Literal
from fastapi import APIRouter, Request
from langflow.api.utils import CurrentActiveUser
from starlette.responses import JSONResponse
from laomedo.github.connections.models import GitHubResponseBinding
from laomedo.github.connections.pull_requests.models import (
    PrivatePullRequestRead,
    PrivatePullRequestSelection,
)
from laomedo.integrations.langflow.authentication.private_requests import (
    admit_private_request,
    read_private_json,
    private_failure_response,
    parse_private_payload,
)

private_pull_request_router = APIRouter(
    prefix="/api/v1/laomedo/private-pull-requests", tags=["Private pull requests"]
)


@private_pull_request_router.post("/{action}")
async def private_pull_request_action(
    action: Literal["discover", "read"], request: Request, user: CurrentActiveUser
):
    """Revalidate the selected account and repository before releasing private PRs."""
    try:
        scope = await admit_private_request(request, user, mutating=True)
        payload = await read_private_json(request)
        service = request.app.state.private_pull_request_access
        if action == "discover":
            selected = parse_private_payload(PrivatePullRequestSelection, payload)
            result = await service.discover(
                scope, selected.connection_id, selected.repository_id
            )
        else:
            selected = parse_private_payload(PrivatePullRequestRead, payload)
            result = await service.read(
                scope,
                selected.connection_id,
                selected.repository_id,
                selected.pr_number,
            )
        request.state.github_response_binding = GitHubResponseBinding(
            owner_id=scope.owner_id, authorization=result.authorization
        )
        return JSONResponse(result.payload, headers={"Cache-Control": "no-store"})
    except Exception as error:
        logging.getLogger(__name__).warning(
            "private_pr_read_failed category=%s", type(error).__name__
        )
        return private_failure_response(error)
