"""Saved-account wire contracts and explicitly excluded host-only authority."""

from typing import Callable, Literal
from hashlib import sha256
from hmac import compare_digest
import json
import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, model_validator

from laomedo.github.connections.models import (
    GitHubConnectionScope,
    GitHubPrincipal,
    GitHubReadAuthorization,
    GitHubRepositoryIdentity,
)
from laomedo.github.models import GitHubNodeOperation, GitHubGrantBinding
from laomedo.github.node_runs.errors import (
    GitHubNodeAuthorizationError,
    GitHubNodeOperationNotApproved,
)


class GitHubNodeReadRequest(BaseModel):
    """Private browser input; owner and credential authority are never accepted."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    connection_id: UUID = Field(
        description="Explicit saved connection selected in this profile."
    )
    kind: Literal["issue", "pr"] = Field(description="Existing node read capability.")
    repository_url: str = Field(
        strict=True,
        max_length=1024,
        description="Exact selected GitHub repository URL; consent is revalidated on the host.",
    )
    labels: list[str] = Field(
        max_length=100,
        description="Current all-label filter, validated by the canonical gateway.",
    )
    state: Literal["open", "closed", "merged", "all"] = Field(
        description="Current node state filter; merged is PR-only."
    )
    number: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Exact selected target for inspection; absent for discovery.",
    )


class GitHubWorkerReadRequest(BaseModel):
    """Worker read selectors; broker authority supplies all credential bounds."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    job_id: UUID = Field(description="Exact admitted isolated job, not authentication.")
    vertex_id: str = Field(
        strict=True,
        min_length=1,
        max_length=256,
        description="Exact admitted GitHub node within this job.",
    )
    labels: list[str] = Field(
        max_length=100,
        description="Existing all-label read filter; never an authorization bound.",
    )
    state: Literal["open", "closed", "merged", "all"] = Field(
        description="Existing node read filter; merged is valid only for PRs."
    )
    number: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Runtime read reference; must match any broker-held picker target.",
    )


class GitHubWorkerOperationRequest(GitHubWorkerReadRequest):
    """Bounded effect intent; the pipe, not its JSON, supplies job/vertex authority."""

    number: int = Field(
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Exact target that must match the run's approved picker selection.",
    )
    operation: GitHubNodeOperation = Field(
        description="Credential-free requested change; it cannot supply a grant or target.",
    )
    expected: str | None = Field(
        default=None,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Optional prior PR snapshot digest; never a substitute for current verification.",
    )

    @model_validator(mode="after")
    def bounded_intent(self):
        """Keep one finite opaque intent identity within the existing gateway bounds."""
        if (
            type(self.operation) is not GitHubNodeOperation
            or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.operation.request_id) is None
        ):
            raise ValueError("github_node_operation_invalid")
        return self

    def effect_id(self):
        """Keep payload conflicts within one intent, isolated across jobs and vertices."""
        identity = json.dumps(
            [str(self.job_id), self.vertex_id, self.operation.request_id],
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return sha256(identity.encode("utf-8")).hexdigest()


class GitHubWorkerFeedbackRequest(GitHubWorkerReadRequest):
    """Reserve before proposal without manufacturing a concrete write intent."""

    number: int = Field(
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Exact PR picker target admitted for this feedback roundtrip.",
    )
    expected: str = Field(
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Digest of the private PR context the Agent will receive.",
    )

    def reservation_id(self):
        """Bind the existing single roundtrip to its actual job and PR vertex."""
        identity = json.dumps(
            [str(self.job_id), self.vertex_id, "pr-feedback"],
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return sha256(identity.encode("utf-8")).hexdigest()

    def operation_request(self, proposal):
        """Bind an identity-free proposal to this reservation's exact effect."""
        if isinstance(proposal, str):
            if len(proposal.encode("utf-8")) > 1024 * 1024:
                raise ValueError("pr_operation_invalid")
            try:
                proposal = json.loads(proposal)
            except ValueError:
                raise ValueError("pr_operation_invalid") from None
        if (
            not isinstance(proposal, dict)
            or proposal.get("action") not in {"modify", "close"}
            or set(proposal)
            != ({"action", "changes"} if proposal["action"] == "modify" else {"action"})
        ):
            raise ValueError("pr_operation_invalid")
        return GitHubWorkerOperationRequest(
            **self.model_dump(),
            operation=GitHubNodeOperation(**proposal, request_id="pr-feedback"),
        )


class GitHubNodeReadResult(BaseModel):
    """Buffered browser read and its exact host-only response release fence."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    authorization: GitHubReadAuthorization = Field(
        exclude=True,
        repr=False,
        description="Current account/repository authority for response release only.",
    )
    payload: dict = Field(
        repr=False,
        description="Existing Issue/PR gateway read payload, containing no credential.",
    )


class GitHubNodeSelection(BaseModel):
    """One graph vertex's exact account/repository and potential write targets."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    vertex_id: str = Field(
        strict=True,
        min_length=1,
        max_length=256,
        description="Exact native graph vertex ID.",
    )
    kind: Literal["issue", "pr"] = Field(description="Existing GitHub node capability.")
    connection_id: UUID = Field(
        description="Explicit saved account selection, never an ambient default."
    )
    repository: GitHubRepositoryIdentity = Field(
        description="Consented numeric identity and confirmed repository location."
    )
    number: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        le=2**53 - 1,
        description="Exact Issue/PR target; absent only for discovery or untargeted reads.",
    )
    operations: tuple[Literal["modify", "close"], ...] = Field(
        default=(),
        description="Operation kinds shown in the one-per-run approval, not a grant.",
    )
    modify_fields: tuple[Literal["title", "body", "labels"], ...] | None = Field(
        default=None,
        description="Fields of a fixed modification shown in the approval.",
    )
    fixed_operation: GitHubNodeOperation | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Exact host-derived intent for a fixed operation input.",
    )

    @model_validator(mode="after")
    def exact_write_target(self):
        """Refuse broad or duplicate operation approval without an exact target."""
        if len(set(self.operations)) != len(self.operations) or (
            self.operations and self.number is None
        ):
            raise ValueError("github_node_target_invalid")
        if self.fixed_operation is not None:
            fixed = self.fixed_operation
            fields = (
                tuple(sorted(fixed.changes or {})) if fixed.action == "modify" else None
            )
            if self.operations != (fixed.action,) or self.modify_fields != fields:
                raise ValueError("github_node_target_invalid")
        return self


class GitHubWorkerAuthorization(BaseModel):
    """Host-only read proof and bound selection, never a serialized write permission."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    authorization: GitHubReadAuthorization = Field(
        exclude=True,
        repr=False,
        description="Current online provider read proof and finite credential deadline.",
    )
    selection: GitHubNodeSelection = Field(
        exclude=True,
        repr=False,
        description="Host-derived vertex/account/repository/target; not a write grant.",
    )
    scope: GitHubConnectionScope = Field(
        exclude=True,
        repr=False,
        description="Initiating lease projection that also rechecks this worker capability.",
    )


class GitHubNodeAdmission(BaseModel):
    """Selection plus online-verified generation; it contains no credential."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    selection: GitHubNodeSelection = Field(
        description="Exact graph selection verified during preparation."
    )
    generation: int = Field(
        strict=True,
        gt=0,
        description="Verified connection generation; reconnect requires a new run.",
    )
    principal: GitHubPrincipal = Field(
        description="Online-verified account identity shown in this run's approval.",
    )


class GitHubNodeGrant(BaseModel):
    """An exact host-issued grant; no field is a worker or browser projection."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    binding: GitHubGrantBinding = Field(
        exclude=True,
        repr=False,
        description="Actual mediation grant and native job identities authenticated on host.",
    )
    admission: GitHubNodeAdmission = Field(
        exclude=True,
        repr=False,
        description="Original exact target, operation bounds, generation and principal.",
    )
    reference: SecretStr = Field(
        exclude=True,
        repr=False,
        description="Host-only gateway reference, never a worker-supplied permission.",
    )
    token: SecretStr = Field(
        exclude=True,
        repr=False,
        description="Actual mediation token kept in the credential-owning process.",
    )
    lease_token: SecretStr = Field(
        exclude=True,
        repr=False,
        description="Unique per-vertex renewal binding; never shared across grant rows.",
    )

    @model_validator(mode="after")
    def exact_write(self):
        """Refuse a read-only or untargeted admission as a host write grant."""
        if (
            self.admission.selection.number is None
            or not self.admission.selection.operations
            or not self.binding.grant_id
            or not self.binding.run_id
            or not all(
                value.get_secret_value()
                for value in (self.reference, self.token, self.lease_token)
            )
        ):
            raise ValueError("github_node_grant_invalid")
        return self

    def resolve(self, reference):
        """Project authority only to the canonical host gateway's exact reference."""
        if not isinstance(reference, str) or not compare_digest(
            reference.encode("utf-8"), self.reference.get_secret_value().encode("utf-8")
        ):
            raise GitHubNodeOperationNotApproved()
        return {
            "token": self.token.get_secret_value(),
            "run_id": self.binding.run_id,
            "repository": self.admission.selection.repository.full_name,
        }


class GitHubNodeOperationReceipt(BaseModel):
    """Host-only result; masked delivery cannot disclose private target data."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    kind: Literal["issue", "pr"] = Field(
        exclude=True,
        repr=False,
        description="Host-derived gateway envelope kind, never a route selector.",
    )
    value: dict[str, JsonValue] | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Buffered canonical gateway result, released only after private authority checks.",
    )
    mask_unknown: Callable[[], bool] = Field(
        exclude=True,
        repr=False,
        description="Host guard callback that inactivates dispatch and reports unresolved/possible effect.",
    )
    release_private: Callable[[], bool] | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Actual host credential-proof release fence, never a worker-supplied verdict.",
    )
    failure_code: str = Field(
        default="github_node_authorization_unavailable",
        exclude=True,
        repr=False,
        pattern=r"^[a-z][a-z0-9_]{1,127}$",
        description="Safe host-classified refusal code; never provider text, URLs or exception arguments.",
    )

    @model_validator(mode="after")
    def matches_kind(self):
        """Refuse a wrong gateway envelope without duplicating its domain models."""
        if self.value is not None and (
            self.value.get("schema_version") != "laomedo.github-" + self.kind + ".v1"
            or self.kind not in self.value
        ):
            raise ValueError("github_node_authorization_unavailable")
        return self

    def with_result(self, value):
        """Keep a canonical gateway result behind the same host-only release guard."""
        return type(self)(
            kind=self.kind,
            value=value,
            mask_unknown=self.mask_unknown,
            release_private=self.release_private,
            failure_code=self.failure_code,
        )

    def with_failure(self, code):
        """Retain only an already classified safe refusal, never a raw exception."""
        return type(self)(
            kind=self.kind,
            mask_unknown=self.mask_unknown,
            release_private=self.release_private,
            failure_code=code,
        )

    def response(self, *, private_allowed):
        """Project a proven allowed payload or an inactivated, private-free receipt."""
        if type(private_allowed) is not bool:
            raise GitHubNodeAuthorizationError()
        if (
            private_allowed
            and self.value is not None
            and self.release_private is not None
        ):
            try:
                if self.release_private() is True:
                    return self.value
            except Exception:
                # Release failure can only reduce the response, never expose it.
                pass
        unknown = self.mask_unknown()
        envelope = "issue" if self.kind == "issue" else "pr"
        return {
            "schema_version": "laomedo.github-" + envelope + ".v1",
            envelope: None,
            "operation": {
                "status": "unknown" if unknown else "failed",
                "error_category": (
                    envelope + "_write_unknown" if unknown else self.failure_code
                ),
            },
        }


class GitHubRunApproval(BaseModel):
    """Safe combined approval display; no credential or independently usable grant."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    reference: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]{43}$",
        repr=False,
        description="One-use plan reference, requiring the same owner, lease and graph.",
    )
    nodes: tuple[GitHubNodeAdmission, ...] = Field(
        default=(),
        description="Selected targets and operations with online-verified account/repository admissions.",
    )

    @model_validator(mode="after")
    def write_plan(self):
        """Readonly bypass has no reference; a write plan has an actual write bound."""
        if bool(self.reference) != any(
            node.selection.operations for node in self.nodes
        ):
            raise ValueError("github_node_approval_invalid")
        if self.reference is None and self.nodes:
            raise ValueError("github_node_approval_invalid")
        return self


class GitHubWorkerLease(BaseModel):
    """Broker-only hashed capability and the admitted job's real timeout backstop."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    digest: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        exclude=True,
        repr=False,
        description="SHA-256 of a job capability; the clear capability is not retained.",
    )
    expires_at: float = Field(
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="Absolute broker monotonic deadline from the native job timeout.",
    )


class GitHubNodeRun(BaseModel):
    """In-memory native job binding, never parsed from browser or graph JSON."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    reference: SecretStr = Field(
        exclude=True, repr=False, description="Broker-only opaque run reference."
    )

    scope: GitHubConnectionScope = Field(
        exclude=True,
        repr=False,
        description="Trusted initiating owner/lease revalidation callback.",
    )
    flow_id: UUID = Field(description="Native flow admitted by its authenticated host.")
    job_id: UUID = Field(description="Native job bound after explicit run admission.")
    graph_digest: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="Exact executable graph approved for this job.",
    )
    nodes: tuple[GitHubNodeAdmission, ...] = Field(
        min_length=1, description="Verified exact node admissions for this graph."
    )
    worker_deadline: float | None = Field(
        default=None,
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="First issued worker's native job deadline; key rotation cannot extend it.",
    )

    def node_for_vertex(self, vertex_id):
        """Return the admitted node bound to one native vertex, or None."""
        return next(
            (node for node in self.nodes if node.selection.vertex_id == vertex_id),
            None,
        )
