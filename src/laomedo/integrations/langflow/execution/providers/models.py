"""Credential-free worker routing and strict private-pipe envelopes."""

import asyncio
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from laomedo.agents.connections.models import GraphRunPlan
from laomedo.integrations.langflow.execution.base import BaseDockerRuntime
from laomedo.github.contract import labels_value, repository_from_url
from laomedo.github.models import HostGitHubOperation
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import (
    GitHubNodeSelection,
    GitHubWorkerFeedbackRequest,
    GitHubWorkerReadRequest,
)
from laomedo.integrations.langflow.execution.worker.models import NativeGraphJob
from laomedo.integrations.langflow.feedback.models import PRFeedbackBinding
from laomedo.integrations.langflow.graph_admission.models import ResourceBinding
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_EVENT_BYTES,
)


class ProviderNodeRoute(BaseModel):
    """A worker-local virtual address, carrying no host endpoint or account ID."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    vertex_id: str = Field(
        min_length=1,
        max_length=512,
        description="Exact admitted Agent vertex in this job.",
    )
    port: int = Field(
        ge=10000,
        le=65535,
        description="Worker-local virtual port; never a host network listener.",
    )


class ProviderWorkerJob(NativeGraphJob):
    """One graph bootstrap; the host retains its actual admission capability."""

    version: Literal[2] = Field(
        default=2, description="Fixed private provider-pipe protocol version."
    )
    providers: tuple[ProviderNodeRoute, ...] = Field(
        description="Exact virtual Agent routes authorized by the host."
    )
    public_issues: tuple[str, ...] = Field(
        default=(), description="Vertices admitted for anonymous public Issue reads."
    )
    private_github: tuple[str, ...] = Field(
        default=(),
        description="Private GitHub vertex routes; no account or capability.",
    )
    host_github: tuple[str, ...] = Field(
        default=(),
        description="Configured-host GitHub vertex routes; never host URLs or bearer tokens.",
    )

    @model_validator(mode="after")
    def distinct_backends(self):
        """Refuse ambiguous routing before any component or backend can execute."""
        vertices = (
            *self.public_issues,
            *self.private_github,
            *self.host_github,
            *(route.vertex_id for route in self.providers),
        )
        if len(set(vertices)) != len(vertices):
            raise ValueError("provider_routes_invalid")
        return self


class ProviderWorkerCall(BaseModel):
    """One serial request on an already job-bound private pipe."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: Literal[2] = Field(
        default=2, description="Fixed private provider-pipe protocol version."
    )
    request_id: int = Field(
        gt=0, description="Serial correlation ID within this one job pipe."
    )
    action: Literal[
        "http",
        "review",
        "issue",
        "private_github",
        "private_github_operation",
        "host_inspect",
        "host_operate",
        "host_reserve_feedback",
        "host_apply_feedback",
        "reserve_feedback",
        "apply_feedback",
        "event",
    ] = Field(
        description="Bounded host operation; never an arbitrary transport command."
    )
    vertex_id: str = Field(
        min_length=1,
        max_length=512,
        description="Admitted vertex requesting this operation.",
    )
    method: Literal["GET", "POST"] = Field(
        default="POST",
        description="Supported native runner method within the virtual route.",
    )
    path: str = Field(
        default="",
        max_length=256,
        description="Native route suffix validated by the host dispatcher.",
    )
    body: dict | None = Field(
        default=None,
        repr=False,
        description="Operation payload; the host independently derives all authority.",
    )


class ProviderWorkerReply(BaseModel):
    """Correlated application data, with no host credentials or grant transport."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: Literal[2] = Field(
        default=2, description="Fixed private provider-pipe protocol version."
    )
    request_id: int = Field(
        gt=0, description="Exact serial request receiving this reply."
    )
    status: int = Field(
        ge=200, le=599, description="HTTP-compatible outcome of the bounded operation."
    )
    payload: dict = Field(
        repr=False,
        description="Application result after host release checks; contains no credentials.",
    )


class ProviderOperationFailure(BaseModel):
    """Safe host-observed operation failure, without private output or authority."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    node_id: str = Field(
        min_length=1, max_length=512, description="Already admitted graph vertex ID."
    )
    operation: str = Field(
        min_length=1,
        max_length=64,
        description="Finite private-pipe operation observed by the host.",
    )
    code: str = Field(
        pattern=r"^[a-z][a-z0-9_]{1,127}$",
        description="Classified safe machine outcome, never provider exception text.",
    )

    @classmethod
    def from_call(cls, call, code):
        """Project only the existing three-field diagnostic contract from a host call."""
        return cls(node_id=call.vertex_id, operation=call.action, code=code)

    def to_metadata(self):
        """Preserve the existing native job metadata shape without private fields."""
        return self.model_dump()


class ProviderWorkerEvent(BaseModel):
    """Observational native progress only, never a provider dispatch request."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    event: Literal["build_start", "end_vertex"] = Field(
        description="Observed native vertex transition."
    )
    data: dict = Field(
        repr=False,
        description="Bounded worker-reported progress; not native dispatch authority.",
    )

    @model_validator(mode="after")
    def bounded(self):
        """Keep the host's progress queue bounded independently of worker honesty."""
        if len(self.model_dump_json().encode()) > PROVIDER_EVENT_BYTES:
            raise ValueError("worker_event_too_large")
        return self


class ProviderNativeCleanup(BaseModel):
    """Host-only native cleanup task; never transported or reconstructed as authority."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True, extra="forbid")
    capability: SecretStr = Field(
        exclude=True,
        repr=False,
        description="Original host admission used only to revoke and stop this graph.",
    )
    task: asyncio.Task = Field(
        exclude=True,
        repr=False,
        description="Actual native finish thread task retained until cleanup settles.",
    )


class ProviderFinalEvidence(BaseModel):
    """Existing final job evidence retained until persistence and cleanup succeed."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    nodes: list[dict[str, str]] = Field(
        description="Existing node IDs and terminal states, without private output.",
    )
    failures: list[dict[str, str]] = Field(
        description="Existing admitted operation diagnostics, without credentials or content.",
    )
    completed: bool = Field(
        description="Whether native execution completed; cleanup cannot invent success.",
    )

    def to_metadata(self, cleanup_confirmed: bool):
        """Project the unchanged job metadata keys with current cleanup evidence."""
        return {
            "isolated_provider_nodes": self.nodes,
            "isolated_provider_failures": self.failures,
            "native_cleanup_confirmed": cleanup_confirmed,
        }


class ProviderFeedbackReservation(BaseModel):
    """Host-only retained ticket; neither graph nor Agent receives its authority."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    request: GitHubWorkerFeedbackRequest = Field(
        exclude=True,
        repr=False,
        description="Original exact PR read and stable effect identity for this job.",
    )
    ticket: SecretStr = Field(
        exclude=True,
        repr=False,
        description="Opaque gateway ticket retained only by the admitted host run.",
    )


class ProviderJobResources(BaseModel):
    """One in-memory job lifecycle; no handle or receipt is a transport contract."""

    model_config = ConfigDict(
        strict=True,
        arbitrary_types_allowed=True,
        extra="forbid",
        validate_assignment=True,
    )
    active: bool = Field(
        default=True,
        exclude=True,
        repr=False,
        description="Execution/final storage still owns this job; reconciliation must wait.",
    )
    worker: BaseDockerRuntime | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Actual worker supervisor retained until its cleanup settles.",
    )
    worker_cleanup_pending: bool = Field(
        default=False,
        exclude=True,
        repr=False,
        description="Native worker stop receipts remain unconfirmed after execution.",
    )
    github: object | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Opaque host-owned GitHub run handle; never accepted from a request.",
    )
    host_github: object | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Configured-host run retained until all backend threads and possible effects settle.",
    )
    dispatcher: object | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Actual host observation journal retained through cleanup and final evidence retries, never worker authority.",
    )
    mcp: object | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Opaque host-owned registered-tool handle; never a serialized registration.",
    )
    native: ProviderNativeCleanup | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Retained native preparation cleanup task and original capability.",
    )
    evidence: ProviderFinalEvidence | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Original final evidence awaiting confirmed cleanup and persistence.",
    )

    @property
    def cleanup_confirmed(self):
        """Require all actual resource receipts, independently of execution success."""
        return not self.worker_cleanup_pending and all(
            resource is None
            for resource in (self.github, self.host_github, self.mcp, self.native)
        )

    @property
    def finished(self):
        """Retire only inactive jobs with settled cleanup and persisted evidence."""
        return not self.active and self.cleanup_confirmed and self.evidence is None


class ProviderCanvasJob(BaseModel):
    """Active HTTP execution receipt; never serialized or reconstructed after restart."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)
    owner_id: UUID = Field(
        description="Authenticated owner of this live canvas invocation."
    )
    task: asyncio.Task = Field(
        exclude=True,
        repr=False,
        description="Exact local execution task; never transported or replayed.",
    )


class PublicIssueSelection(BaseModel):
    """Host-derived anonymous read selection; never a connection or write grant."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    vertex_id: str = Field(
        min_length=1,
        max_length=512,
        description="Exact anonymous Issue vertex admitted by the host.",
    )
    repository_url: str = Field(
        description="Canonical GitHub repository URL selected for this read."
    )
    number: int = Field(
        gt=0, description="Exact Issue number; never a write target or grant."
    )
    labels: tuple[str, ...] = Field(
        default=(), description="Existing all-label read filter."
    )
    state: Literal["open", "closed", "all"] = Field(
        default="all", description="Existing Issue state filter for this read."
    )


class HostGitHubSelection(BaseModel):
    """Host-derived configured selection; existing gateways alone admit effects."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    vertex_id: str = Field(
        min_length=1,
        max_length=256,
        description="Exact configured-host vertex in this job.",
    )
    kind: Literal["issue", "pr"] = Field(
        description="Fixed existing host gateway capability."
    )
    repository_url: str = Field(
        description="Admitted GitHub repository URL, never a service endpoint."
    )
    number: int = Field(
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Exact selected Issue or PR; runtime inputs cannot retarget it.",
    )
    labels: tuple[str, ...] = Field(
        default=(), description="Original all-label read filter in the trusted node."
    )
    state: Literal["open", "closed", "merged", "all"] = Field(
        default="open", description="Original node state filter; merged is PR-only."
    )

    @model_validator(mode="after")
    def admitted_target(self):
        """Reuse canonical repository/label admission and reject Issue-only mismatch."""
        repository_from_url(self.repository_url)
        labels_value(list(self.labels))
        if self.kind == "issue" and self.state == "merged":
            raise ValueError("issue_state_invalid")
        return self

    def require_read(self, request: GitHubWorkerReadRequest):
        """Bind the pipe's read selectors to this exact admitted node."""
        if (
            request.vertex_id != self.vertex_id
            or request.number != self.number
            or tuple(request.labels) != self.labels
            or request.state != self.state
        ):
            raise GitHubNodeAuthorizationError()

    def to_payload(self, operation=None, *, expected=None):
        """Preserve existing host request filters and its single selected target."""
        payload = {
            "repository_url": self.repository_url,
            "labels": list(self.labels) if self.kind == "issue" else [],
            "state": self.state if self.kind == "issue" else "all",
            "issue_number" if self.kind == "issue" else "pr_number": self.number,
            "operation": operation,
        }
        if expected is not None:
            if self.kind != "pr":
                raise GitHubNodeAuthorizationError()
            payload["expected"] = expected
        return payload


class HostGitHubOperationRequest(GitHubWorkerReadRequest):
    """Existing host input operation on this pipe's exact admitted target."""

    number: int = Field(
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Selected target, required for a host effect.",
    )
    operation: HostGitHubOperation = Field(
        description="Existing operator-reference operation; the host gateway admits its grant."
    )
    expected: str | None = Field(
        default=None,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Optional previous PR digest, never authority or a target override.",
    )


class HostGitHubIntent(BaseModel):
    """Retain possible effects across refusals of one job/vertex intent."""

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="forbid")
    attempts: list[object] = Field(
        default_factory=list,
        exclude=True,
        repr=False,
        description="Actual local attempt guards retained until this job drains; never authority or worker data.",
    )

    def begin(self, deadline):
        from laomedo.github.node_runs.operations import GitHubWriteAttempt

        attempt = GitHubWriteAttempt(deadline=deadline)
        self.attempts.append(attempt)
        return attempt

    def mask_unknown(self):
        possible = False
        for attempt in tuple(self.attempts):
            possible = attempt.mask_unknown() or possible
        return possible

    def prior_possible(self, current):
        possible = False
        for attempt in tuple(self.attempts):
            if attempt is not current:
                possible = attempt.mask_unknown() or possible
        return possible

    def close(self):
        for attempt in self.attempts:
            attempt.deactivate()


class GraphMcpSelection(BaseModel):
    """Host-only registered resource pin and exact connected Agent targets."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    vertex_id: str = Field(min_length=1, max_length=512, description="Selection node.")
    name: str = Field(
        min_length=1, max_length=256, description="Registered server name."
    )
    binding: ResourceBinding = Field(
        description="Canonical owner-validated resource pin."
    )
    targets: tuple[str, ...] = Field(
        default=(),
        max_length=40,
        description="Exact Agent vertices; empty only for saved drafts.",
    )

    @model_validator(mode="after")
    def registered_server(self):
        """Refuse another resource kind or noncanonical registered identity/version."""
        if (
            self.binding.kind != "mcp"
            or str(UUID(self.binding.id)) != self.binding.id
            or str(int(self.binding.version)) != self.binding.version
            or int(self.binding.version) < 1
            or self.name.casefold() == "laomedo"
            or len(set(self.targets)) != len(self.targets)
        ):
            raise ValueError("mcp_registration_unavailable")
        return self


class PreparedProviderGraph(BaseModel):
    """Host-only approved selections beside a separately credential-free bootstrap."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    plan: GraphRunPlan = Field(
        exclude=True,
        repr=False,
        description="Host-only account, resource and job authority; never worker data.",
    )
    job: ProviderWorkerJob = Field(
        description="Credential-free graph and virtual routing bootstrap."
    )
    issues: tuple[PublicIssueSelection, ...] = Field(
        default=(), description="Host-selected anonymous Issue reads for this job."
    )
    github_nodes: tuple[GitHubNodeSelection, ...] = Field(
        default=(),
        exclude=True,
        repr=False,
        description="Host-derived private selections removed from the worker snapshot.",
    )
    host_nodes: tuple[HostGitHubSelection, ...] = Field(
        default=(),
        exclude=True,
        repr=False,
        description="Exact configured-host targets retained by the broker, never a saved-account fallback.",
    )
    feedbacks: tuple[PRFeedbackBinding, ...] = Field(
        default=(),
        exclude=True,
        repr=False,
        description="Host-validated original PR/Agent feedback bindings, never worker-supplied authority.",
    )
    mcps: tuple[GraphMcpSelection, ...] = Field(
        default=(),
        max_length=32,
        exclude=True,
        repr=False,
        description="Registered MCP selections retained only by the host.",
    )
