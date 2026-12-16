"""Shared provider bindings and private allowlisted failure observations."""

from pydantic import BaseModel, ConfigDict, Field
from pydantic import JsonValue, SkipValidation, SecretStr
from pydantic import model_validator
from typing import ClassVar, Literal
import hashlib
import json
from laomedo.agents.artifacts.models import ArtifactReference
from laomedo.agents.interface.models import PrecheckEvidence
from laomedo.agents.orchestration.models import HandoffProvenance
from laomedo.agents.agents.base.settings import SDK_FAILURE_CODES
from laomedo.agents.agents.base.settings import SDK_FAILURE_OPERATIONS
from laomedo.agents.agents.base.settings import RUNNER_FAILURE_CODES


class NativeCommandAvailability(BaseModel):
    """Safe command discovery at the provider-to-application boundary."""

    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Literal["command", "skill"] = Field(
        default="command",
        description="Native operation category, not execution authority.",
    )
    name: str = Field(
        min_length=1,
        max_length=200,
        description="Exact provider-advertised command name.",
    )
    description: str = Field(
        max_length=4000, description="Untrusted native display description."
    )
    input_hint: str | None = Field(
        default=None, max_length=4000, description="Optional native argument hint."
    )
    executable: bool = Field(
        description="Whether host policy admits this native command."
    )
    accepts_arguments: bool = Field(
        description="Whether this admitted built-in accepts single-line arguments."
    )
    may_use_model: bool | None = Field(
        default=None,
        description="Model use classification; absent for unsupported commands.",
    )
    reason: str | None = Field(
        default=None,
        max_length=100,
        description="Stable reason for an unavailable command.",
    )


class NativeCommandDiscovery(BaseModel):
    """Bounded native command metadata, distinct from invocation authority."""

    model_config = ConfigDict(strict=True, extra="forbid")
    state: Literal["available", "unavailable"] = Field(
        description="Whether a usable native catalog was observed."
    )
    revision: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Digest of the actual observed native catalog.",
    )
    commands: list[NativeCommandAvailability] = Field(
        default_factory=list,
        max_length=256,
        description="Observed commands with provider-owned execution policy.",
    )
    reason: str | None = Field(
        default=None, max_length=100, description="Stable discovery-unavailable reason."
    )


class NativeCommandInvocation(BaseModel):
    """Exact native command arguments and observed catalog binding, never a grant."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    name: str = Field(
        min_length=1,
        max_length=200,
        description="Exact advertised native command name without slash.",
    )
    arguments: str = Field(
        default="",
        max_length=4000,
        description="Exact single-line arguments approved by the human.",
    )
    catalog_revision: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="Digest of the session command catalog observed before approval.",
    )

    @model_validator(mode="after")
    def single_line(self):
        """Refuse control characters and ambiguous command-token boundaries."""
        if any(c.isspace() or ord(c) < 32 for c in self.name) or self.name.startswith(
            "/"
        ):
            raise ValueError("invalid_native_command")
        if any(
            ord(c) < 32 or ord(c) == 127 or c in "\u2028\u2029" for c in self.arguments
        ):
            raise ValueError("invalid_native_command_arguments")
        return self

    def text(self) -> str:
        """Produce the exact native invocation with no assistant prompt wrapper."""
        prefix = "" if self.name.startswith("$") else "/"
        return prefix + self.name + (" " + self.arguments if self.arguments else "")


class ResumeDispatchRequest(BaseModel):
    """Bound one explicit resumed attempt without serializing its private grant."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    activity_attempt_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
        description="Caller-owned immutable resumed-attempt UUID used for idempotent admission.",
    )
    task: str = Field(
        min_length=1,
        max_length=16000,
        repr=False,
        description="Bounded user prompt, included only in the semantic digest and native dispatch.",
    )
    expected_post_run_hash: str = Field(
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Exact previously verified continuation workspace digest.",
    )
    expected_thread_id: str = Field(
        min_length=1,
        max_length=256,
        description="Existing native session identity that continuation must preserve.",
    )
    model: str = Field(
        min_length=1,
        max_length=256,
        description="Fixed model binding for this resumed native session.",
    )
    effort: str = Field(
        min_length=1,
        max_length=100,
        description="Fixed reasoning-effort binding for this resumed native session.",
    )
    run_timeout_seconds: int | None = Field(
        default=None,
        gt=0,
        description="Optional explicit execution timeout, separate from installation and admission.",
    )
    native_command: NativeCommandInvocation | None = Field(
        default=None,
        description="Explicit native command mode; absence preserves ordinary prompt behavior.",
    )
    mcp_manifest: dict[str, JsonValue] | None = Field(
        default=None,
        repr=False,
        description="Exact non-secret selected-tool manifest participating in request identity.",
    )
    mcp_registration: str | None = Field(
        default=None,
        repr=False,
        exclude=True,
        description="Transient host-private grant reference, excluded from durable request identity.",
    )

    @model_validator(mode="after")
    def paired_grant(self):
        """Reject partial MCP admission and blank prompts before reservation."""
        if not self.task.strip():
            raise ValueError("invalid_task")
        if (self.mcp_manifest is None) != (self.mcp_registration is None):
            raise ValueError("mcp_manifest_invalid")
        return self

    def digest(self):
        """Hash canonical semantic bindings, never the transient registration."""
        payload = self.model_dump(mode="json", exclude_none=True)
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()

    def to_request(self):
        """Produce host-private dispatch input; the registration stays in memory."""
        value = self.model_dump(mode="json", exclude_none=True)
        if self.mcp_registration is not None:
            value["mcp_registration"] = self.mcp_registration
        return value


class CredentialBinding(BaseModel):
    """Public authentication identity/outcome metadata, never login material."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    credential_mode: str = Field(
        description="Authentication mode selected by trusted host startup."
    )
    credential_ref: str | None = Field(
        description="Safe connection identity, never login material."
    )
    auth_outcome: str = Field(description="Observed authentication admission outcome.")


class RuntimeBinding(BaseModel):
    """Immutable runtime identity projected into the existing retained run schema."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    provider: str = Field(description="Trusted provider identifier for this run.")
    profile: str | None = Field(
        description="Safe local runtime profile identifier, if applicable."
    )
    image: str | None = Field(
        description="Configured human-readable runtime image name."
    )
    image_id: str | None = Field(
        description="Verified immutable runtime image identity."
    )
    execution_mode: str = Field(
        description="Existing persisted execution-mode identifier."
    )
    cli_version: str | None = Field(
        description="Observed or pinned native CLI version."
    )
    config_sha256: str | None = Field(
        description="Admitted configuration digest, if required."
    )
    credential: CredentialBinding | None = Field(
        default=None,
        repr=False,
        description="Public authentication identity/outcome only.",
    )

    def record_fields(self):
        """Preserve the external record key set; credential contains public identity metadata only."""
        return self.model_dump(exclude={"provider"})


class PreparedWorkspaceState(BaseModel):
    """Related working-state bindings observed before any native execution."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    source_hash: str = Field(description="Verified canonical source inventory hash.")
    effective_hash: str = Field(
        description="Working inventory after pinned skills and artifact imports."
    )
    git: bool = Field(
        description="Whether preparation preserved an isolated Git baseline."
    )
    baseline: str | None = Field(
        description="Observed Git commit, null for a file-only workspace."
    )

    def record_fields(self) -> dict:
        """Project the existing flat workspace keys without changing scope vocabulary."""
        return dict(
            source_hash=self.source_hash,
            effective_hash=self.effective_hash,
            workspace_mode="git" if self.git else "files",
            git_baseline=self.baseline,
            post_run_hash_scope="working_files_only" if self.git else "all_files",
        )


class AgentSkillBinding(BaseModel):
    """Installed skill identity and immutable byte evidence for a new run."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    skill_id: str = Field(description="Admitted materialized skill name.")
    revision_id: str = Field(description="Pinned registry byte revision.")
    tree_hash: str = Field(description="Verified immutable installed skill inventory.")
    file_hashes: dict[str, str] = Field(
        description="Path-indexed verified installed file hashes."
    )
    delivery_mode: Literal["project_discovery"] = Field(
        description="Existing run-local skill discovery mechanism."
    )
    use_evidence: Literal["offered"] = Field(
        description="Preparation offers a skill; it does not claim native use."
    )


class SkillGitExclusion(BaseModel):
    """Run-local exclusion evidence; absence of Git omits rule/digest keys."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    enabled: bool = Field(description="Whether owned Git exclusion metadata exists.")
    rules: list[str] | None = Field(
        default=None, description="Installed exclusion rules, omitted when disabled."
    )
    exclude_sha256: str | None = Field(
        default=None,
        description="Exact exclusion-file byte digest, omitted when disabled.",
    )


class AgentGitHubScope(BaseModel):
    """Host-authority response binding; this record itself does not grant access."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    invocation_id: str = Field(description="Host authorization invocation identity.")
    repository: str = Field(description="Host-authorized owner/repository.")
    branch: str = Field(description="Host-authorized working branch.")
    base_branch: str | None = Field(
        default=None,
        description="Host-authorized PR/fetch target, omitted when not needed.",
    )


class VerifiedReviewProvenance(BaseModel):
    """Host-admitted source identity and hashes, without workspace contents."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    source_run: str = Field(description="Completed source run identity.")
    source_connection: str = Field(description="Source connection identity.")
    source_generation: int = Field(description="Admitted source connection generation.")
    source_hash: str = Field(description="Verified source snapshot digest.")
    post_run_hash: str = Field(description="Verified post-run snapshot digest.")
    patch_hash: str = Field(description="Verified workspace patch digest.")

    def to_record(self) -> dict:
        """Project the provenance into the private run record."""
        return self.model_dump(mode="json")


class PreparedRunRecord(BaseModel):
    """New durable run construction, not a schema for later lifecycle reads."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    RECORD_KEYS: ClassVar[tuple[str, ...]] = (
        "schema_version",
        "run_id",
        "status",
        "error_category",
        "source_hash",
        "workspace_mode",
        "git_baseline",
        "post_run_hash_scope",
        "effective_hash",
        "post_run_hash",
        "input_hash",
        "skill",
        "skills",
        "skill_git_exclusion",
        "provider",
        "handoff",
        "imported_artifacts",
        "requested_model",
        "requested_effort",
        "effective_model",
        "effective_effort",
        "profile",
        "image",
        "image_id",
        "execution_mode",
        "cli_version",
        "config_sha256",
        "credential",
        "thread_id",
        "runner_instance_id",
        "turns",
        "answer",
        "output_ref",
        "raw_event_ref",
        "client_request_id",
        "activity_initial_attempt_id",
        "output_requirements",
        "requirements_revision",
        "output_retries",
        "precheck",
        "request_hash",
        "cancel_requested",
        "cancel_confirmed",
        "github_scope",
        "initial_native_command",
        "verified_review",
    )
    run_id: str = Field(description="New canonical runner run UUID.")
    initial_native_command: Literal["status"] | None = Field(
        default=None,
        description="Explicit admitted control-only first session operation.",
    )
    workspace: PreparedWorkspaceState = Field(
        description="Related observed working-state bindings."
    )
    runtime: RuntimeBinding = Field(
        description="Canonical admitted provider/runtime binding."
    )
    skills: list[AgentSkillBinding] = Field(
        description="Pinned installed skills in request order."
    )
    skill_git_exclusion: SkillGitExclusion = Field(
        description="Exact run-local skill exclusion evidence."
    )
    handoff: HandoffProvenance | None = Field(
        description="Admitted source provenance, explicitly null when absent."
    )
    imported_artifacts: list[ArtifactReference] = Field(
        description="Admitted verified input files."
    )
    requested_model: str = Field(description="Admitted native model choice.")
    requested_effort: str = Field(description="Admitted native reasoning effort.")
    runner_instance_id: str = Field(description="Owning host runner instance.")
    client_request_id: str | None = Field(
        description="Existing async request identity or explicit null."
    )
    activity_initial_attempt_id: str = Field(
        description="New initial capture correlation UUID."
    )
    output_requirements: dict[str, JsonValue] | None = Field(
        description="Existing validated, content-addressed downstream schema; canonical verifier retains ownership."
    )
    output_retries: int = Field(
        description="Existing admitted correction count; no new experiment limit."
    )
    request_hash: str | None = Field(
        description="Existing canonical request identity or explicit null."
    )
    github_scope: AgentGitHubScope | None = Field(
        description="Optional host authorization binding; absent on disk when null."
    )
    input_hash: str = Field(
        description="Canonical digest of the exact admitted task bytes."
    )
    verified_review: VerifiedReviewProvenance | None = Field(
        default=None, description="Host-admitted source of a verified review."
    )

    @classmethod
    def for_preparation(cls, *, task: str, **values) -> "PreparedRunRecord":
        """Bind admitted task bytes to the grouped preparation inputs without effects."""
        return cls(
            input_hash="sha256:" + hashlib.sha256(task.encode()).hexdigest(), **values
        )

    def to_record(self) -> dict:
        """Preserve the flat initial JSON schema, defaults, nulls and optional scope."""
        value = self.model_dump(
            exclude={
                "workspace",
                "runtime",
                "github_scope",
                "initial_native_command",
                "verified_review",
            }
        )
        value.update(self.workspace.record_fields())
        value.update(self.runtime.record_fields())
        value.update(
            schema_version=1,
            status="prepared",
            error_category=None,
            post_run_hash=None,
            skill=value["skills"][0] if len(self.skills) == 1 else None,
            provider=self.runtime.provider,
            effective_model=None,
            effective_effort=None,
            thread_id=None,
            turns=[],
            answer=None,
            output_ref=None,
            raw_event_ref=f"laomedo:run:{self.run_id}:events",
            requirements_revision=(self.output_requirements or {}).get(
                "requirements_revision"
            ),
            precheck=PrecheckEvidence(installed=False, call_count=0).model_dump(),
            cancel_requested=False,
            cancel_confirmed=False,
        )
        value["skill_git_exclusion"] = self.skill_git_exclusion.model_dump(
            exclude_unset=True
        )
        if self.github_scope is not None:
            value["github_scope"] = self.github_scope.model_dump(exclude_unset=True)
        if self.verified_review is not None:
            value["verified_review"] = self.verified_review.to_record()
        expected = set(self.RECORD_KEYS) - (
            {"github_scope"} if self.github_scope is None else set()
        )
        if self.initial_native_command is None:
            expected.discard("initial_native_command")
        else:
            value["initial_native_command"] = self.initial_native_command
        if self.verified_review is None:
            expected.discard("verified_review")
        assert (
            set(value) == expected
        ), "Prepared record keys must explicitly match the persistence contract."
        return {key: value[key] for key in self.RECORD_KEYS if key in value}


class FailureObservation(BaseModel):
    """Allowlisted diagnostic scalars, never an exception or private SDK receipt."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    stage: Literal[
        "startup", "execution", "terminal", "cleanup", "snapshot", "lease_finish"
    ] = Field(description="Trusted lifecycle stage at observation.")
    code: str | None = Field(
        default=None,
        description="Known fixed runner category; unknown/dynamic categories are omitted.",
    )
    sdk_class: str | None = Field(
        default=None, description="Exact trusted SDK exception class name."
    )
    sdk_code: str | None = Field(
        default=None, description="Validated class-level SDK machine code."
    )
    operation: str | None = Field(
        default=None, description="Known literal SDK operation, without external text."
    )
    primary_sdk_code: str | None = Field(
        default=None, description="One trusted SDK primary category masked by cleanup."
    )
    primary_operation: str | None = Field(
        default=None, description="Known literal operation of that one SDK primary."
    )

    @model_validator(mode="after")
    def validate_safe_values(self):
        """Reject direct construction that bypasses the explicit safe projection."""
        if self.code is not None and self.code not in RUNNER_FAILURE_CODES:
            raise ValueError("unsafe_failure_code")
        if (
            self.sdk_class is not None
            and SDK_FAILURE_CODES.get(self.sdk_class) != self.sdk_code
        ):
            raise ValueError("unsafe_sdk_failure_class")
        if (
            self.sdk_code is not None
            and self.sdk_code not in SDK_FAILURE_CODES.values()
        ):
            raise ValueError("unsafe_sdk_failure_code")
        if (
            self.primary_sdk_code is not None
            and self.primary_sdk_code not in SDK_FAILURE_CODES.values()
        ):
            raise ValueError("unsafe_sdk_primary_code")
        if any(
            value is not None and value not in SDK_FAILURE_OPERATIONS
            for value in (self.operation, self.primary_operation)
        ):
            raise ValueError("unsafe_sdk_operation")
        return self

    @classmethod
    def from_values(
        cls,
        *,
        stage,
        code=None,
        sdk_class=None,
        sdk_code=None,
        operation=None,
        primary_sdk_code=None,
        primary_operation=None,
    ):
        """Omit unknown candidates rather than sanitize arbitrary external text."""
        trusted = (
            type(sdk_class) is str and SDK_FAILURE_CODES.get(sdk_class) == sdk_code
        )
        return cls(
            stage=stage,
            code=code if type(code) is str and code in RUNNER_FAILURE_CODES else None,
            sdk_class=sdk_class if trusted else None,
            sdk_code=sdk_code if trusted else None,
            operation=(
                operation
                if trusted
                and type(operation) is str
                and operation in SDK_FAILURE_OPERATIONS
                else None
            ),
            primary_sdk_code=(
                primary_sdk_code
                if trusted
                and type(primary_sdk_code) is str
                and primary_sdk_code in SDK_FAILURE_CODES.values()
                else None
            ),
            primary_operation=(
                primary_operation
                if trusted
                and type(primary_operation) is str
                and primary_operation in SDK_FAILURE_OPERATIONS
                else None
            ),
        )


class AttemptFailureRecord(BaseModel):
    """Private final failure snapshot; cleanup truth never accepts the run."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    primary: FailureObservation = Field(
        description="First safe failure; terminal cancellation is attributed to supervision only when no earlier failure exists."
    )
    cleanup: FailureObservation | None = Field(
        default=None, description="Observed secondary finalization failure, if any."
    )
    final_category: str | None = Field(
        description="Allowlisted existing final category; public routing remains authoritative."
    )
    cleanup_source: Literal["lease_result", "opencode_owned_resources"] | None = Field(
        default=None,
        description="Domain of the observed cleanup fact, not global cleanup.",
    )
    cleanup_verified: bool | None = Field(
        default=None,
        description="Actual cleanup verdict in that domain; null means unavailable.",
    )

    @model_validator(mode="after")
    def validate_cleanup_fact(self):
        """Keep unavailable observations distinct from a negative verdict."""
        if (self.cleanup_source is None) != (self.cleanup_verified is None):
            raise ValueError("cleanup_source_required")
        if (
            self.final_category is not None
            and self.final_category not in RUNNER_FAILURE_CODES
        ):
            raise ValueError("unsafe_failure_code")
        return self

    def to_record(self):
        """Serialize only the declared safe private snapshot fields."""
        return self.model_dump()


class CancellationObservation(BaseModel):
    """Cancellation admission is distinct from native interruption confirmation."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    requested: bool = Field(
        description="Whether interruption was requested for owned active work."
    )
    confirmed: bool | None = Field(
        description="Observed interruption acknowledgement; unknown is not false or success."
    )


class CleanupObservation(BaseModel):
    """Exact resource cleanup result, never a global process-health assertion."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    confirmed: bool | None = Field(
        description="Whether all resources owned by the selected scope are confirmed closed."
    )
    scope: str = Field(
        min_length=1,
        description="Resource set to which this cleanup observation applies.",
    )


class CommandRequest(BaseModel):
    """One admitted workspace command; no credential or executable selection authority."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    command: str | None = Field(
        default=None,
        min_length=1,
        repr=False,
        description="Command text to admit under provider-local workspace policy.",
    )
    deadline: float | None = Field(
        default=None,
        allow_inf_nan=False,
        description="Absolute host monotonic deadline; None retains provider's bounded default.",
    )

    argv: list[str] | None = Field(
        default=None,
        min_length=1,
        repr=False,
        description="Exact admitted native argv for fixed probes; mutually exclusive with shell text.",
    )

    @model_validator(mode="after")
    def validate_command_form(self):
        """Admit one explicit command representation without shell coercion."""
        if (self.command is None) == (self.argv is None):
            raise ValueError("one_command_form_required")
        return self


class CommandResult(BaseModel):
    """Native command outcome plus independently observed resource cleanup."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    exit_code: int = Field(
        description="Native exit status, including provider's established timeout/cancellation mapping."
    )
    stdout: str = Field(
        default="",
        repr=False,
        description="Bounded decoded standard output; not diagnostic authorization evidence.",
    )
    stderr: str = Field(
        default="",
        repr=False,
        description="Bounded decoded standard error when the provider exposes separate streams.",
    )
    cleanup: CleanupObservation = Field(
        description="Cleanup evidence for resources allocated by this command."
    )


class CredentialRequest(BaseModel):
    """Provider-local credential admission constraints, with no secret material."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    minimum_validity_seconds: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Required remaining validity when native policy can establish it.",
    )
    deadline: float | None = Field(
        default=None,
        allow_inf_nan=False,
        description="Absolute monotonic deadline for credential preparation.",
    )

    timeout_seconds: float = Field(
        default=20.0,
        gt=0,
        allow_inf_nan=False,
        description="Native credential-check timeout ceiling, separately clamped to the request deadline.",
    )


class CredentialMaterial(BaseModel):
    """Private host transfer of one credential and its existing public identity."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    token: SecretStr | None = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Borrowed native credential; only explicit host projection may unwrap it.",
    )
    identity: dict[str, JsonValue] | None = Field(
        default=None,
        repr=False,
        description="Existing nonsecret connection metadata, never raw login state.",
    )
    binding: CredentialBinding = Field(
        description="Public preparation/identity outcome with no credential material."
    )

    def native_pair(self):
        """Unwrap only at the existing host launch boundary, preserving native identity."""
        return (
            self.token.get_secret_value() if self.token is not None else None
        ), self.identity


class ModelOption(BaseModel):
    """One selectable model and the configuration actually reported for it."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    id: str = Field(
        min_length=1,
        description="Native model identifier, not a display label or implicit selection.",
    )
    display_name: str | None = Field(
        default=None, min_length=1, description="Reported picker label, or unknown."
    )
    reasoning_efforts: list[str] = Field(
        default_factory=list,
        description="Supported effort settings; the default sentinel omits an override and is not a reported native default.",
    )
    default_reasoning_effort: str | None = Field(
        default=None,
        min_length=1,
        description="Explicitly reported default effort, or unknown.",
    )
    resolved_model: str | None = Field(
        default=None,
        min_length=1,
        description="Reported native model behind a selection alias, when available.",
    )

    @model_validator(mode="after")
    def valid_default_effort(self):
        """A reported default must be one of this model's supported settings."""
        if (
            self.default_reasoning_effort is not None
            and self.default_reasoning_effort not in self.reasoning_efforts
        ):
            raise ValueError("model_default_effort_not_supported")
        return self

    @classmethod
    def from_payload(cls, payload: dict) -> "ModelOption":
        """Normalize the provider-owned discovery record without retaining raw metadata."""
        return cls(
            id=payload["id"],
            display_name=payload.get("display_name", payload.get("name")),
            reasoning_efforts=payload.get("efforts", []),
            default_reasoning_effort=payload.get("default_reasoning_effort"),
            resolved_model=payload.get("resolved_model"),
        )

    def to_payload(self, *, include_model_names: bool = False) -> dict:
        """Project the existing HTTP model shape without adding Python-only fields."""
        payload = {"id": self.id, "efforts": list(self.reasoning_efforts)}
        if include_model_names:
            if self.display_name is not None:
                payload["name"] = self.display_name
            if self.resolved_model is not None:
                payload["resolved_model"] = self.resolved_model
        return payload


class ModelCatalog(BaseModel):
    """Typed discovery result; unknown defaults never select a model for the caller."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    models: list[ModelOption] = Field(
        description="Native discovery choices without submitting a model turn."
    )
    default_model_id: str | None = Field(
        default=None,
        min_length=1,
        description="Explicitly reported default selection ID, or unknown.",
    )
    provider: str | None = Field(
        default=None,
        description="Provider identity reported in the existing discovery response.",
    )
    source: str | None = Field(
        default=None, description="Reported discovery mechanism, when provided."
    )
    account_availability: str | None = Field(
        default=None,
        description="Scope of the provider's account-availability observation.",
    )
    submitted_turns: Literal[0] | None = Field(
        default=None,
        description="Zero-turn accounting when explicitly reported; discovery never submits inference.",
    )

    @model_validator(mode="after")
    def valid_model_ids(self):
        """Reject duplicate choices and defaults outside the reported catalog."""
        ids = [model.id for model in self.models]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate_catalog_model")
        if self.default_model_id is not None and self.default_model_id not in ids:
            raise ValueError("catalog_default_model_not_available")
        return self

    @classmethod
    def from_payload(cls, payload: dict) -> "ModelCatalog":
        """Build canonical values from the existing provider discovery records."""
        return cls(
            models=[ModelOption.from_payload(item) for item in payload["models"]],
            default_model_id=payload.get("default_model_id"),
            provider=payload.get("provider"),
            source=payload.get("source"),
            account_availability=payload.get("account_availability"),
            submitted_turns=payload.get("submitted_turns"),
        )

    def to_payload(self, *, include_model_names: bool = False) -> dict:
        """Preserve the current /v1/models fields at the explicit wire boundary."""
        payload = {
            "models": [
                model.to_payload(include_model_names=include_model_names)
                for model in self.models
            ]
        }
        for name in ("provider", "source", "account_availability", "submitted_turns"):
            value = getattr(self, name)
            if value is not None:
                payload[name] = value
        return payload


class ReadinessObservation(BaseModel):
    """A scoped readiness result, independent of process health and isolation."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    provider: str = Field(
        description="Registered provider whose preflight was observed."
    )
    ready: bool | None = Field(
        description="Native ready/blocked result; configuration-only evidence remains unknown."
    )
    scope: str = Field(
        description="Exact native/authentication/configuration check established by this result."
    )
    reason: str | None = Field(
        default=None,
        min_length=1,
        description="Stable blocker or unverified-readiness code; None only when ready.",
    )
    payload: SkipValidation[dict[str, JsonValue]] = Field(
        exclude=True,
        repr=False,
        description="Existing public preflight payload without schema or native-extension changes.",
    )

    @model_validator(mode="after")
    def valid_readiness_reason(self):
        """Unavailable or unknown execution needs an explanation, never an implied success."""
        if self.ready is not True and self.reason is None:
            raise ValueError("readiness_reason_required")
        if self.ready is True and self.reason is not None:
            raise ValueError("ready_result_has_blocker")
        return self


class ProcessHealthObservation(BaseModel):
    """Liveness of a named resource set, never permission or authentication proof."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    alive: bool | None = Field(
        description="Observed process/transport liveness; unknown is not healthy."
    )
    scope: str = Field(description="Exact checked process or resource set.")


class IsolationObservation(BaseModel):
    """Independent sandbox observation, not inferred from readiness or liveness."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    verified: bool | None = Field(
        description="Whether the stated isolation gate was actually established."
    )
    scope: str = Field(description="Exact sandbox policy/resource boundary checked.")


class SubscriptionWindow(BaseModel):
    """Safe observed quota window; absent scalar evidence remains unknown."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    kind: Literal["primary", "secondary", "monthly"] = Field(
        description="Native window position, not a fixed product duration."
    )
    used_percent: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description="Provider-reported used percentage; may exceed100 when over limit.",
    )
    window_minutes: int | None = Field(
        default=None,
        gt=0,
        description="Provider-reported window duration in minutes, unknown when absent or invalid.",
    )
    resets_at: int | None = Field(
        default=None,
        gt=0,
        le=253402300799,
        description="Provider-reported next reset as Unix seconds, never an inferred replenishment.",
    )


class SubscriptionCredits(BaseModel):
    """Optional native credit details, distinct from percentage allowance."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    has_credits: bool | None = Field(
        default=None,
        description="Provider-reported credit availability, unknown if absent.",
    )
    unlimited: bool | None = Field(
        default=None,
        description="Provider-reported unlimited-credit flag, never inferred from balance.",
    )
    balance: str | None = Field(
        default=None,
        max_length=64,
        description="Provider-reported numeric balance with no invented currency unit.",
    )


class SubscriptionBucket(BaseModel):
    """One metered bucket with independently observed windows and credit details."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    limit_id: str = Field(
        min_length=1,
        max_length=128,
        description="Native metered bucket identity, used for deterministic ordering.",
    )
    label: str | None = Field(
        default=None,
        max_length=128,
        description="Optional provider-reported display label; fall back to the native ID.",
    )
    plan: str | None = Field(
        default=None,
        max_length=64,
        description="Optional provider-reported plan label, independent from rate windows.",
    )
    windows: list[SubscriptionWindow] = Field(
        default_factory=list,
        max_length=3,
        description="Present primary/secondary/monthly windows; absent windows are not reconstructed.",
    )
    credits: SubscriptionCredits | None = Field(
        default=None,
        description="Optional credit observation, not a quota percentage or token cost.",
    )


class SubscriptionSnapshot(BaseModel):
    """Safe zero-turn account observation returned only after native teardown."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    buckets: list[SubscriptionBucket] = Field(
        default_factory=list,
        max_length=32,
        description="Native metered buckets sorted by ID, without a duplicate fallback view.",
    )
    submitted_turns: Literal[0] = Field(
        default=0,
        description="This read-only operation creates no native model session or prompt.",
    )
