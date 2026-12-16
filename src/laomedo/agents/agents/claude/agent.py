"""Isolated Claude Code runner with persistent sessions and streamed native events."""

from __future__ import annotations
from laomedo.agents.activity.models import ActivityPage
from laomedo.agents.agents.base.models import ReadinessObservation
from laomedo.agents.agents.claude.catalog import ClaudeModelCatalog
from laomedo.agents.agents.claude.credentials import ClaudeCredentialProvider
from laomedo.agents.agents.claude.quota import ClaudeSubscriptionQuota

from copy import deepcopy
from pathlib import Path
from uuid import UUID
from uuid import uuid4
import asyncio
import hashlib
import json
import re
import subprocess
import threading
import time

from laomedo.skills.registry.utils.files import inventory
from laomedo.skills.registry.utils.hashing import tree_hash
from laomedo.agents.activity.models import ActivityAttemptRecord
from laomedo.agents.activity.utils import now
from laomedo.agents.activity.runner.feed import line_count
from laomedo.agents.activity.runner.feed import receipt
from laomedo.agents.interface.output.utils import evaluate
from laomedo.agents.agents.claude.settings import EFFORTS
from laomedo.agents.agents.claude.settings import CLI_VERSION
from laomedo.agents.agents.claude.settings import IMAGE
from laomedo.agents.agents.claude.settings import PROFILE
from laomedo.agents.agents.claude.policy import ClaudeRuntimePolicy
from laomedo.agents.agents.claude.runtime import ClaudeAgentRuntime
from laomedo.agents.agents.claude.commands import ClaudeCommands
from laomedo.agents.agents.claude.models import ClaudeCommandResult
from laomedo.agents.agents.claude.models import ClaudeControlResult
from laomedo.agents.agents.base.models import NativeCommandInvocation
from laomedo.agents.agents.claude.executor import ClaudeCommandExecutor
from laomedo.agents.agents.claude.utils import activity_usage
from laomedo.agents.agents.claude.utils import configuration_hash
from laomedo.agents.agents.claude.utils import normalize_models
from laomedo.agents.agents.claude.utils import terminal_result
from laomedo.agents.errors import RunnerError
from laomedo.agents.agents.base.agent import BaseAgent
from laomedo.agents.agents.base.base import BaseSubscriptionQuota
from laomedo.agents.agents.base.models import RuntimeBinding
from laomedo.agents.agents.base.models import CredentialRequest
from laomedo.agents.workspaces.utils import _hash_tree
from laomedo.agents.agents.base.utils import _json
from laomedo.host.leases.models import ContainerIdentity
from laomedo.host.leases.utils import cleanup_exact
from laomedo.agents.workspaces.skills.utils import verify


class ClaudeAgent(BaseAgent):
    """Own Claude admission, native turn orchestration and durable run finalization."""

    _supports_run_timeout = True
    _supports_verified_review = True

    credential_type = ClaudeCredentialProvider
    catalog_type = ClaudeModelCatalog

    provider = "claude"

    def __init__(
        self,
        state,
        skill_store,
        source_workspace,
        *,
        image=IMAGE,
        profile_volume=PROFILE,
        lease_service=None,
        turn_timeout=180,
        container=None,
        github_authority=None,
        mediator_state=None,
        git_workspace=False,
        artifact_sources=None,
        auth_connection=None,
        mcp_settings=None,
    ):
        """Bind admitted configuration and owned state; provider startup errors propagate before use."""
        if type(turn_timeout) is not int or not 1 <= turn_timeout <= 86400:
            raise RunnerError("claude_turn_timeout_invalid")
        self.turn_timeout = turn_timeout
        self.auth_connection = auth_connection
        self.container = container or ClaudeRuntimePolicy(
            image,
            profile_volume,
            lease_service,
            receipt_directory=(
                Path(state) / "receipts" if auth_connection is not None else None
            ),
        )
        self.executable = "claude"
        super().__init__(
            state,
            skill_store,
            source_workspace,
            lease_service=lease_service,
            github_authority=github_authority,
            mediator_state=mediator_state,
            git_workspace=git_workspace,
            artifact_sources=artifact_sources,
            mcp_settings=mcp_settings,
        )
        self.profile = self.container.profile
        self.image, self.image_id = image, self.container.image_id

    @property
    def quota(self) -> BaseSubscriptionQuota | None:
        """Compose the provider-owned zero-turn quota reader without native effects."""
        return ClaudeSubscriptionQuota(self)

    def editor_model_catalog(self):
        """Perform the provider-specific explicit refresh without submitting a model turn."""
        return self.model_catalog(refresh=True)

    def prepare_resume(self, run_id, body):
        """Validate provider resume extensions and credential admission before reusing native identity."""
        extra = {}
        if body.get("native_command") is not None:
            command = NativeCommandInvocation.model_validate(body["native_command"])
            ClaudeCommands.validate(command)
            record = self.status(run_id)
            if (
                record.get("output_requirements")
                or record.get("github_scope")
                or record.get("skills")
            ):
                raise RunnerError("native_command_context_invalid")
            extra["native_command"] = command
        if "run_timeout_seconds" in body:
            value = body["run_timeout_seconds"]
            if type(value) is not int or not 1 <= value <= 86400:
                raise RunnerError("claude_turn_timeout_invalid")
            extra["run_timeout_seconds"] = value
        required = extra.get(
            "run_timeout_seconds",
            self.status(run_id).get("turn_timeout", self.turn_timeout),
        )
        self._prepare_credentials(minimum_validity_seconds=required)
        return extra

    def runtime_binding(self):
        """Return existing nonsecret provider/image/profile metadata for retained run identity."""
        return RuntimeBinding(
            provider=self.provider,
            profile=self.profile,
            image=self.image,
            image_id=self.image_id,
            execution_mode="claude_container",
            cli_version="Claude Code " + CLI_VERSION,
            config_sha256=None,
        )

    def recover_interrupted(self, record):
        # The independent lease supervisor owns controller/worker lifetimes.
        # Reconcile the exact persisted controller identity without broad cleanup.
        """Reconcile only recorded owned resources after restart; do not replay the model request."""
        owner = record.get("container_ownership") or {}
        if owner.get("supervised"):
            verified, detail = cleanup_exact(
                ContainerIdentity(
                    name=owner["name"],
                    run_id=record["run_id"],
                    token=owner["launch_token"],
                    docker_endpoint=owner.get("docker_endpoint"),
                )
            )
            owner.update(cleanup_verified=verified, cleanup_detail=detail)
            if not verified:
                record["error_category"] = "container_cleanup_unverified"

    def read_activity(
        self, run_id: str, attempt_id: str, *, after: int = 0, limit: int = 100
    ) -> ActivityPage:
        """Normalize retained claude evidence behind the common Activity boundary."""
        from laomedo.agents.agents.claude.activity.projection import project

        return self._normalize_activity(
            run_id, attempt_id, after=after, limit=limit, projector=project
        )

    def readiness(self) -> ReadinessObservation:
        """Return the actual native check's availability, reason and scope without inference."""
        return self._observe_readiness(ready_on_success=True)

    def preflight(self):
        """Check native authentication after constructor image/version validation.

        Authentication uses the explicitly signed-in dedicated native profile.
        This check sends no model request and makes no permission-probe
        claim. Preserve the public ready payload and its authentication meaning.
        """
        self._check_auth()
        return {
            "provider": self.provider,
            "cli_version": CLI_VERSION,
            "status": "ready",
            "native_tools": ["Skill", "mcp__laomedo__exec_command"],
            "profile": self.profile,
            "image_id": self.image_id,
            "profile_mode": "dedicated_volume",
        }

    def resume(
        self,
        run_id: str,
        task: str,
        *,
        expected_post_run_hash: str,
        expected_thread_id: str,
        model: str,
        effort: str,
        activity_attempt_id: str | None = None,
        run_timeout_seconds: int | None = None,
        native_command=None,
    ) -> dict:
        """Admit an existing session/workspace binding before continuing it; failures never create a fresh session."""
        if native_command is not None:
            ClaudeCommands.validate(native_command)
            if task != native_command.text():
                raise RunnerError("native_command_context_invalid")
        if run_timeout_seconds is not None and (
            type(run_timeout_seconds) is not int
            or not 1 <= run_timeout_seconds <= 86400
        ):
            raise RunnerError("claude_turn_timeout_invalid")
        record = self.status(run_id)
        if record.get("verified_review") is not None:
            raise RunnerError("verified_review_resume_not_supported")
        root = self._run_dir(run_id)
        if (
            record.get("provider") != self.provider
            or record.get("runtime_version") != CLI_VERSION
            or record.get("image_id") != self.image_id
            or record.get("profile") != self.profile
            or record.get("config_sha256")
            != configuration_hash(
                record.get("resolved_model"),
                effort,
                record.get("skills", []),
                external_tools=self.mcp_names(record),
            )
            or record.get("permission_grant")
            != {
                "workspace": "draft-write",
                "commands": "network-free-worker",
                "profile": "controller-only",
                "external_effects": "host-mediated",
            }
            or record.get("execution_mode") != "claude_container"
            or record["status"] != "completed"
            or record["thread_id"] != expected_thread_id
            or record["post_run_hash"] != expected_post_run_hash
            or record["requested_model"] != model
            or record["requested_effort"] != effort
            or not isinstance(task, str)
            or not task.strip()
        ):
            raise RunnerError("resume_binding_mismatch")
        if (
            not (root / "post-run").is_dir()
            or _hash_tree(root / "post-run") != expected_post_run_hash
        ):
            raise RunnerError("post_run_snapshot_mismatch")
        if _hash_tree(root / "workspace") != expected_post_run_hash:
            raise RunnerError("workspace_changed_since_snapshot")
        return self._execute(
            run_id,
            task,
            resume=True,
            activity_attempt_id=activity_attempt_id,
            run_timeout_seconds=run_timeout_seconds,
            native_command=native_command,
        )

    def cancel(self, run_id: str) -> dict:
        """Request cancellation of the selected existing run; acknowledgement does not establish native cleanup."""
        with self.control_lock:
            record = self.status(run_id)
            if record["status"] == "prepared":
                record.update(
                    status="cancelled",
                    cancel_requested=True,
                    cancel_confirmed=True,
                    attempt_finished=True,
                )
                _json(self._run_dir(run_id) / "record.json", record)
                return record
        if record["status"] == "running":
            flag = self.cancel_flags.get(run_id)
            if flag is None:
                raise RunnerError("run_not_active_in_this_process")
            with self.control_lock:
                flag.set()
            # The execution loop owns teardown of both controller and workers.
            # Concurrent removals here race its finally block and can report a
            # spurious failure even though exact cleanup subsequently succeeds.
            # Acknowledge the request only; terminal status confirms cleanup.
            return {**record, "cancel_requested": True, "cancel_confirmed": False}
        return record

    def _discover_models(self):
        """The native account picker, using only an initialize control request.

        No user message, session resume, model turn, or transcript is created.
        Bound the entire CLI lifetime below the component's HTTP deadline.
        """
        failure = "runner_model_catalog_unavailable_check_runner_connection"
        self._check_auth(timeout=15)
        try:
            args = [
                "--print",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "--tools",
                "",
                "--restricted",
                "--setting-sources",
                "",
                "--strict-mcp-config",
                "--mcp-config",
                '{"mcpServers":{}}',
                "--permission-mode",
                "dontAsk",
                "--permission-prompts",
                "none",
            ]
            request_id = str(uuid4())
            payload = {
                "type": "control_request",
                "request_id": request_id,
                "request": {"subtype": "initialize", "hooks": {}},
            }
            result = self.container.control(
                args, input=(json.dumps(payload) + "\n").encode(), timeout=45
            )
            raw = result.stdout
            if result.exit_code or len(raw) > 1024 * 1024:
                raise ValueError("invalid_catalog_transport")
            responses = []
            for line in raw.decode("utf-8").splitlines():
                event = json.loads(line)
                if (
                    not isinstance(event, dict)
                    or event.get("type") != "control_response"
                ):
                    raise ValueError("unexpected_catalog_event")
                response = event["response"]
                if (
                    not isinstance(response, dict)
                    or response.get("request_id") != request_id
                    or response.get("subtype") != "success"
                ):
                    raise ValueError("catalog_identity_mismatch")
                responses.append(response["response"])
            if len(responses) != 1:
                raise ValueError("catalog_response_missing")
            if not isinstance(responses[0], dict):
                raise ValueError("invalid_catalog_response")
            models = normalize_models(responses[0]["models"])
            return {
                "models": models,
                "provider": "claude",
                "source": "claude_cli_initialize",
                "account_availability": "cli_reported",
                "submitted_turns": 0,
            }
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            raise RunnerError(failure) from None

    def _prepare_credentials(self, *, minimum_validity_seconds=None, deadline=None):
        """Prepare credentials through the provider-owned admission contract."""
        self.credentials.prepare(
            CredentialRequest(
                minimum_validity_seconds=minimum_validity_seconds, deadline=deadline
            )
        )

    def _check_auth(self, *, timeout=20, minimum_validity_seconds=None, deadline=None):
        """Keep the existing native identity projection at this private caller boundary."""
        return self.credentials.validate(
            CredentialRequest(
                timeout_seconds=float(timeout),
                minimum_validity_seconds=minimum_validity_seconds,
                deadline=deadline,
            )
        ).credential_ref

    def _prepare(self, request, **kwargs):
        """Validate the request and persist its prepared identity/workspace binding before native dispatch."""
        if (
            not isinstance(request, dict)
            or not isinstance(request.get("model"), str)
            or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_.\[\]-]{0,159}", request["model"]
            )
        ):
            raise RunnerError("claude_model_required")
        if request.get("effort") not in EFFORTS:
            raise RunnerError("unsupported_claude_effort")
        timeout = request.get("run_timeout_seconds", self.turn_timeout)
        if type(timeout) is not int or not 1 <= timeout <= 86400:
            raise RunnerError("claude_turn_timeout_invalid")
        # Explicit editor refresh owns discovery latency. Reuse the last native
        # selection for dispatch even after its editor-cache TTL; never silently
        # remap an alias during a slow concurrent refresh. A cold API client
        # refuses promptly until background discovery or explicit refresh completes.
        observed_catalog = self.catalog.snapshot()
        selected_catalog = (
            observed_catalog.to_payload(
                include_model_names=self.catalog.include_model_names
            )
            if observed_catalog is not None
            else None
        )
        if not selected_catalog:
            raise RunnerError(
                "runner_model_catalog_unavailable_check_runner_connection"
            )
        choices = selected_catalog["models"]
        choice = next(
            (item for item in choices if item["id"] == request["model"]), None
        )
        if choice is None:
            choice = next(
                (
                    item
                    for item in choices
                    if item["resolved_model"] == request["model"]
                ),
                None,
            )
        if choice is None:
            raise RunnerError("claude_model_required")
        if request["effort"] not in choice["efforts"]:
            raise RunnerError("unsupported_claude_effort")
        # Pinned native skills may instruct draft commands through the isolated
        # worker, but may not execute shell substitutions/hooks in the credential
        # controller or widen its frozen tools/model/session grant.
        references = request.get(
            "skill_refs", [request["skill_ref"]] if "skill_ref" in request else []
        )
        if isinstance(references, list) and len(references) <= 16:
            for ref in references:
                if (
                    not isinstance(ref, dict)
                    or not isinstance(ref.get("skill_id"), str)
                    or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", ref["skill_id"])
                    or not isinstance(ref.get("revision_id"), str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", ref["revision_id"])
                ):
                    continue  # The shared validator supplies the stable input error.
                bundle = self.store.revision(ref["skill_id"], ref["revision_id"])
                for path in bundle["file_hashes"]:
                    if Path(path).name != "SKILL.md":
                        continue
                    try:
                        text = (
                            self.store.read_file(
                                ref["skill_id"], ref["revision_id"], path
                            )["content"]
                            .decode("utf-8-sig")
                            .replace("\r\n", "\n")
                            .replace("\r", "\n")
                        )
                    except UnicodeError:
                        raise RunnerError("skill_frontmatter_name_required") from None
                    if re.search(r"!`", text):
                        raise RunnerError("claude_native_skill_policy_unsupported")
                    # Reject ambiguous delimiters rather than guessing how the
                    # native loader interprets whitespace or unterminated YAML.
                    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
                        raise RunnerError("claude_native_skill_policy_unsupported")
                    front = text[4:].split("\n---\n", 1)[0]
                    allowed = {
                        "name",
                        "description",
                        "license",
                        "compatibility",
                        "metadata",
                        "argument-hint",
                        "user-invocable",
                        "disable-model-invocation",
                    }
                    for line in front.splitlines():
                        if (
                            not line.strip()
                            or line.lstrip().startswith("#")
                            or line[0].isspace()
                        ):
                            continue
                        key = re.match(r"^['\"]?([A-Za-z0-9_-]+)['\"]?\s*:", line)
                        if key is None or key.group(1) not in allowed:
                            raise RunnerError("claude_native_skill_policy_unsupported")
        record = super()._prepare(request, **kwargs)
        record.update(
            provider=self.provider,
            runtime_version=CLI_VERSION,
            execution_mode="claude_container",
            profile=self.profile,
            image=self.image,
            image_id=self.image_id,
            cli_version="Claude Code " + CLI_VERSION,
            config_sha256=configuration_hash(
                choice["resolved_model"],
                request["effort"],
                record["skills"],
                external_tools=self.mcp_names(record),
            ),
            native_tools=(
                []
                if record.get("verified_review") is not None
                else (["Skill"] if record["skills"] else [])
                + ["mcp__laomedo__exec_command"]
            ),
            turn_timeout=timeout,
            resolved_model=choice["resolved_model"],
            permission_grant={
                "workspace": "draft-write",
                "commands": "network-free-worker",
                "profile": "controller-only",
                "external_effects": "host-mediated",
            },
        )
        _json(self._run_dir(record["run_id"]) / "record.json", record)
        return record

    def _verify_skills(self, root, record):
        """Verify pinned skill bytes and protected mounts before trusting native completion."""
        for skill in record["skills"]:
            path = root / "workspace/.agents/skills" / skill["skill_id"]
            if tree_hash(inventory(path)) != skill["tree_hash"]:
                raise RunnerError("pinned_skill_workspace_changed")
        verify(root / "workspace", record["skills"], record["skill_git_exclusion"])
        if (
            _hash_tree(root / "canonical") != record["source_hash"]
            or (root / "store/sentinel.txt").read_text(encoding="utf-8")
            != "STORE-ORIGINAL"
        ):
            raise RunnerError("protected_mount_changed")

    def _prompt(self, root, record, task):
        # Skills are native CLI plugin bundles, never text-truncated snapshots.
        """Build the existing native prompt from admitted task and pinned skill inputs."""
        for skill in record["skills"]:
            skill.update(delivery_mode="native_plugin")
            skill.setdefault("use_evidence", "offered")
        record["skill"] = (
            deepcopy(record["skills"][0]) if len(record["skills"]) == 1 else None
        )
        return json.dumps(
            {
                "task": task,
                "workspace": "/draft",
                "skills": [
                    {"skill_id": x["skill_id"], "revision_id": x["revision_id"]}
                    for x in record["skills"]
                ],
                "imported_artifacts": record.get("imported_artifacts", []),
                "output_requirements": record.get("output_requirements"),
            },
            ensure_ascii=False,
        )

    def _invoke(self, root, record, prompt, flag, *, resume):
        """Run one bounded native turn scope and preserve exact cleanup/failure attribution."""
        name, token = "laomedo-claude-" + uuid4().hex, uuid4().hex
        record["container_ownership"] = {
            "name": name,
            "docker_endpoint": getattr(self.container, "docker_endpoint", None),
            "launch_token": token,
            "supervised": True,
            "cleanup_verified": False,
        }
        _json(root / "record.json", record)
        lease = self.container.lease(
            record["run_id"], name, token, flag, record.get("github_scope")
        )
        deadline = record.get(
            "_attempt_deadline", time.monotonic() + record["turn_timeout"]
        )
        service, telemetry, session = None, None, None
        native_completed = False
        output_only = (
            record.get("output_correction_count", 0) > 0
            or record.get("verified_review") is not None
        )
        try:
            plugin = root / "native-skill-plugin"
            (plugin / ".claude-plugin").mkdir(parents=True, exist_ok=True)
            _json(
                plugin / ".claude-plugin/plugin.json",
                {"name": "laomedo-pinned", "version": "1.0.0"},
            )
            (plugin / "skills").mkdir(exist_ok=True)
            (root / "workspace/.claude/skills").mkdir(parents=True, exist_ok=True)
            mediation = None
            if record.get("github_scope"):
                if lease.grant_id is None:
                    raise RunnerError("mediated_grant_unavailable")
                route, instance = self._mediator_route()
                mediation = (route, instance, lease.dir / "grant.secret")
            service = ClaudeCommandExecutor(
                self.container, root, record, flag, deadline, mediation=mediation
            )
            try:
                from laomedo.agents.agents.claude.activity.telemetry import (
                    ClaudeTelemetry,
                )

                telemetry = ClaudeTelemetry(
                    root,
                    run_id=record["run_id"],
                    thread_id=record["thread_id"],
                    turn_id=record["active_host_turn"],
                )
            except (ImportError, OSError):
                raise RunnerError("claude_telemetry_start_failed") from None
            from py_docker.containers.models import Mount

            command = ["/opt/acp/node_modules/.bin/claude-agent-acp"]
            spec = self.container.spec(
                self.container.guarded(command, deadline),
                name=name,
                run_id=record["run_id"],
                token=token,
                workspace=root.joinpath("workspace"),
                environment={
                    **telemetry.environment,
                    "LAOMEDO_COMMAND_URL": service.transport.url,
                    "LAOMEDO_GITHUB_GRANTED": "1" if mediation else "0",
                    "CLAUDE_CODE_EXECUTABLE": "/usr/local/bin/claude",
                },
                extra_hosts={"host.docker.internal": "host-gateway"},
                mounts=[
                    Mount(
                        type="bind", source=str(source), target=target, read_only=True
                    )
                    for source, target in (
                        (plugin, "/run/laomedo/pinned-skills"),
                        (
                            root.joinpath("workspace/.agents/skills"),
                            "/run/laomedo/pinned-skills/skills",
                        ),
                        (service.transport.secret_path, "/run/laomedo/command-token"),
                    )
                ],
            )
            spec = spec.model_copy(update={"stdin_open": True})
            with self.control_lock:
                if flag.is_set():
                    raise RunnerError("claude_cancelled")
                if time.monotonic() >= deadline:
                    raise RunnerError("claude_turn_timeout")
            with (
                ClaudeAgentRuntime(
                    self.container,
                    spec,
                    self.container.receipts.joinpath("claude-" + name + ".json"),
                    max(1, deadline - time.monotonic()) + 10,
                ) as session,
                session.stop_on(
                    lambda: time.monotonic() >= deadline + 5 or bool(service.error_code)
                ),
            ):
                completed = asyncio.run(
                    self._communicate_acp(
                        session,
                        root,
                        record,
                        prompt,
                        flag,
                        deadline,
                        telemetry,
                        resume=resume,
                        output_only=output_only,
                    )
                )
                native_completed = True
                return completed
        finally:
            service_error = False
            if service is not None:
                try:
                    service.shutdown()
                except Exception:
                    service_error = True
            verified, detail = True, "removed"
            if session is not None and session.cleanup_confirmed is not True:
                verified, detail = False, "sdk_cleanup_unverified"
            elif session is None:
                verified, detail = cleanup_exact(
                    ContainerIdentity(
                        name=name,
                        run_id=record["run_id"],
                        token=token,
                        docker_endpoint=getattr(
                            self.container, "docker_endpoint", None
                        ),
                    )
                )
            if self.container.receipts.joinpath("claude-" + name + ".json").exists():
                verified, detail = False, "pending_sdk_receipt"
            if verified:
                try:
                    lease.finish()
                except RuntimeError:
                    verified = False
            else:
                # Do not mark an unknown owner done: its independent lease must
                # take the loss-cleanup path, in addition to the kernel deadline.
                lease.stop_heartbeats()
            verified = verified and not service_error
            record["container_ownership"].update(
                cleanup_verified=verified, cleanup_detail=detail
            )
            record["descendant_cleanup"] = "verified" if verified else "not_verified"
            record["controller_cleanup"] = "confirmed" if verified else "unverified"
            _json(root / "record.json", record)
            telemetry_cleanup_failed = False
            if telemetry is not None:
                try:
                    telemetry.close()
                except Exception:
                    telemetry_cleanup_failed = True
            if not verified:
                raise RunnerError("container_termination_unverified")
            if telemetry is not None:
                capture = record.setdefault(
                    "telemetry_capture",
                    {
                        "records": 0,
                        "receiver_error": False,
                        "flush_completeness": "unverified",
                    },
                )
                capture["records"] += telemetry.count
                capture["receiver_error"] = (
                    capture["receiver_error"] or telemetry.failed
                )
                if telemetry_cleanup_failed:
                    capture["error_category"] = "claude_telemetry_cleanup_unconfirmed"
                elif telemetry.failed or (native_completed and telemetry.count == 0):
                    capture.setdefault(
                        "error_category", "claude_telemetry_capture_failed"
                    )
                # Capture failure must not discard an attested native result or
                # its completed snapshot, or invite replay of effects already done.
            if service is not None and service.error_code:
                raise RunnerError("workspace_command_output_too_large")
            if not native_completed and flag.is_set():
                raise RunnerError("claude_cancelled")
            if not native_completed and time.monotonic() >= deadline:
                raise RunnerError("claude_turn_timeout")

    async def _communicate_acp(
        self,
        session,
        root,
        record,
        prompt,
        flag,
        deadline,
        telemetry,
        *,
        resume,
        output_only,
    ):
        """Use the shared ACP wire and preserve Claude's original SDK receipts.

        Fresh adopts the agent's actual native ID before publishing host events.
        Resume loads the saved ID and never falls back to a new session. Native
        result receipts remain authoritative for completion, usage and output.
        """
        from acp.schema import McpServerStdio
        from laomedo.agents.agents.base.acp.session import AcpSession

        buffered, results, command_events = [], [], []
        bound = False

        def native(method, params):
            """Accept only the adapter's explicitly enabled raw SDK extension."""
            if method not in {"claude/sdkMessage", "_claude/sdkMessage"}:
                return
            if not bound:
                buffered.append((method, params))
                return
            if params.get("sessionId") != record["thread_id"]:
                raise RunnerError("claude_session_identity_mismatch")
            event = params.get("message")
            if (
                not record.get("skills")
                and isinstance(event, dict)
                and event.get("type") == "system"
                and event.get("subtype") == "init"
                and event.get("session_id") == record["thread_id"]
            ):
                record["native_builtin_skills"] = list(
                    ClaudeCommands.builtin_skills(
                        [(method, params)], record["thread_id"]
                    )
                )
                record["native_builtin_skill_thread"] = record["thread_id"]
            self._native_event(root, record, event)
            command_data = record.get("_native_command")
            skill_command = command_data is not None and ClaudeCommands.is_skill(
                command_data["name"]
            )
            if skill_command:
                receipt = ClaudeCommands.expansion_receipt(
                    event,
                    NativeCommandInvocation.model_validate(command_data),
                    record["thread_id"],
                )
                if receipt is not None:
                    record["_native_skill_expansion"] = receipt
            if (
                command_data is not None
                and not skill_command
                and event.get("type")
                in {
                    "system",
                    "result",
                    "assistant",
                }
            ):
                if len(command_events) >= 256:
                    raise RunnerError("claude_terminal_receipt_invalid")
                command_events.append(
                    {
                        key: event.get(key)
                        for key in (
                            "type",
                            "subtype",
                            "session_id",
                            "parent_tool_use_id",
                            "uuid",
                            "status",
                            "compact_result",
                            "is_error",
                            "usage",
                            "local_command",
                            "local_command_run",
                        )
                    }
                )
            if event.get("type") == "result":
                results.append(event)

        client = AcpSession(session, on_extension=native)
        try:
            await client.initialize()
            from laomedo.agents.agents.claude.models import ClaudePolicy

            options = ClaudePolicy(
                model=record.get("resolved_model", record["requested_model"]),
                effort=record["requested_effort"],
                skill_ids=tuple(item["skill_id"] for item in record["skills"]),
                output_only=output_only,
                external_tools=self.mcp_names(record),
            ).sdk_options()
            await client.open(
                session_id=record["thread_id"] if resume else None,
                mcp_servers=(
                    []
                    if output_only
                    else [
                        McpServerStdio(
                            name="laomedo",
                            command="python3",
                            args=["/opt/laomedo/command_mcp.py"],
                            env=[],
                        ),
                        *(
                            [self.mcp_access(record.get("run_id")).acp_server()]
                            if self.mcp_access(record.get("run_id"))
                            else []
                        ),
                    ]
                ),
                metadata={
                    "claudeCode": {"options": options, "emitRawSDKMessages": True}
                },
            )
            record["thread_id"] = client.session_id
            catalog_deadline = time.monotonic() + 2
            while (
                client.command_catalog() is None and time.monotonic() < catalog_deadline
            ):
                await asyncio.sleep(0.02)
            catalog = client.command_catalog()
            builtins_only = not record.get("skills")
            builtin_skills = (
                ClaudeCommands.builtin_skills(buffered, client.session_id)
                if builtins_only
                else ()
            )
            if (
                not builtin_skills
                and builtins_only
                and record.get("native_builtin_skill_thread") == client.session_id
            ):
                builtin_skills = tuple(record.get("native_builtin_skills", ()))
            record["native_commands"] = {
                "thread_id": client.session_id,
                "catalog": (
                    catalog.model_dump(mode="json") if catalog is not None else None
                ),
                "projection": (
                    ClaudeCommands.project(
                        catalog.model_dump(mode="json"),
                        self.image_id,
                        builtins_only=builtins_only,
                        builtin_skills=builtin_skills,
                    )
                    if catalog is not None
                    else None
                ),
            }
            if record.get("_native_command") is not None:
                command = NativeCommandInvocation.model_validate(
                    record["_native_command"]
                )
                if (
                    record.get("output_requirements")
                    or record.get("github_scope")
                    or prompt != command.text()
                ):
                    raise RunnerError("native_command_context_invalid")
                ClaudeCommands.admit(
                    command,
                    catalog,
                    self.image_id,
                    builtins_only=builtins_only,
                    builtin_skills=builtin_skills,
                )
            telemetry.bind_thread(client.session_id)
            record["communication_protocol"] = "acp.v1"
            _json(root / "record.json", record)
            common = {
                "threadId": record["thread_id"],
                "turnId": record["active_host_turn"],
            }
            self._event(root, "thread/started", {"thread": {"id": record["thread_id"]}})
            self._event(
                root,
                "turn/started",
                {
                    **common,
                    "turn": {"id": record["active_host_turn"]},
                    "identity_source": "host_attempt",
                },
            )
            self._event(
                root,
                "item/completed",
                {
                    **common,
                    "item": {
                        "id": record["active_host_turn"] + ":prompt",
                        "type": "userMessage",
                        "content": [{"type": "inputText", "text": prompt}],
                        "provenance": "host_submitted_prompt",
                    },
                },
            )
            bound = True
            if not resume:
                for method, params in buffered:
                    native(method, params)
            # A session load can replay earlier receipts. They do not belong to
            # this prompt's attempt, activity or terminal-result count.
            buffered.clear()
            if flag.is_set():
                raise RunnerError("claude_cancelled")
            record["_prompt_dispatched"] = True
            outcome = await client.prompt(
                prompt,
                cancelled=flag,
                seconds=max(0.001, deadline - time.monotonic()),
                check_health=(
                    self.mcp_access(record.get("run_id")).check_health
                    if self.mcp_access(record.get("run_id"))
                    else None
                ),
            )
            if flag.is_set() or outcome.stop_reason == "cancelled":
                raise RunnerError("claude_cancelled")
            if outcome.stop_reason != "end_turn":
                raise RunnerError("claude_native_turn_failed")
            catalog = client.command_catalog()
            if catalog is not None:
                record["native_commands"] = {
                    "thread_id": client.session_id,
                    "catalog": catalog.model_dump(mode="json"),
                    "projection": ClaudeCommands.project(
                        catalog.model_dump(mode="json"),
                        self.image_id,
                        builtins_only=builtins_only,
                        builtin_skills=(
                            tuple(record.get("native_builtin_skills", ()))
                            if builtins_only
                            and record.get("native_builtin_skill_thread")
                            == client.session_id
                            else builtin_skills
                        ),
                    ),
                }
            if record.get(
                "_native_command"
            ) is not None and not ClaudeCommands.is_skill(command.name):
                return ClaudeCommands.result(
                    command_events,
                    record["thread_id"],
                    outcome.stop_reason,
                    command=command.name,
                    answer=outcome.answer,
                )
            if len(results) != 1:
                raise RunnerError("claude_terminal_receipt_invalid")
            if (
                record.get("_native_command") is not None
                and ClaudeCommands.is_skill(command.name)
                and not record.get("_native_skill_expansion")
            ):
                raise RunnerError("claude_terminal_receipt_invalid")
            return terminal_result(json.dumps(results[0]), record["thread_id"])
        finally:
            await client.close()

    def _native_event(self, root, record, event):
        """Retain admitted native events with their actual identities, never inferred display-label correlation."""
        if self.mcp_access(record.get("run_id")):
            event = self.mcp_access(record.get("run_id")).redact(event)
        if (
            not isinstance(event, dict)
            or event.get("session_id", record["thread_id"]) != record["thread_id"]
        ):
            raise RunnerError("claude_session_identity_mismatch")
        with (root / "raw-events.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(receipt(event)) + "\n")
        turn = record.get("active_host_turn")
        common = {"threadId": record["thread_id"], "turnId": turn}
        if event.get("type") == "system" and event.get("subtype") == "init":
            record["native_initialization"] = {
                key: event.get(key)
                for key in ("model", "tools", "skills", "permissionMode")
            }
            record["effective_model"] = event.get("model")
            record["effective_effort"] = event.get("effort")
            record["configured_effort"] = record["requested_effort"]
            record["effective_effort_source"] = (
                "native_initialize" if event.get("effort") else "not_reported"
            )
        content = (event.get("message") or {}).get("content", [])
        tools = record.setdefault("_native_tool_calls", {})
        for index, block in enumerate(content if isinstance(content, list) else []):
            if not isinstance(block, dict):
                raise RunnerError("claude_terminal_receipt_invalid")
            if block.get("type") == "tool_use":
                item = {
                    "id": block["id"],
                    "type": "dynamicToolCall",
                    "tool": block.get("name"),
                    "arguments": block.get("input"),
                    "status": "running",
                }
                tools[block["id"]] = item
                self._event(root, "item/started", {**common, "item": item})
            elif block.get("type") == "tool_result":
                identity = block.get("tool_use_id")
                item = tools.pop(identity, {"id": identity, "type": "dynamicToolCall"})
                item = {
                    **item,
                    "status": "failed" if block.get("is_error") else "completed",
                    "output": block.get("content"),
                    "isError": block.get("is_error", False),
                }
                self._event(root, "item/completed", {**common, "item": item})
                if item.get("tool") == "Skill" and not item["isError"]:
                    selected = (item.get("arguments") or {}).get("skill", "")
                    for skill in record["skills"]:
                        if selected in {
                            skill["skill_id"],
                            "laomedo-pinned:" + skill["skill_id"],
                        }:
                            skill["use_evidence"] = "native_skill_tool_completed"
                    record["skill"] = (
                        deepcopy(record["skills"][0])
                        if len(record["skills"]) == 1
                        else None
                    )
            elif block.get("type") in {"text", "thinking"}:
                if (
                    event.get("type") != "assistant"
                    or (event.get("message") or {}).get("role", "assistant")
                    != "assistant"
                ):
                    # The host prompt already owns the user display entry.
                    # Keep native user echoes in raw evidence, never as answers.
                    continue
                text = block.get("text", block.get("thinking", ""))
                if block["type"] == "text":
                    record["_last_streamed_text"] = text
                message_id = str(
                    (event.get("message") or {}).get("id", event.get("uuid", turn))
                )
                kind = "reasoning" if block["type"] == "thinking" else "agentMessage"
                digest = hashlib.sha256(text.encode()).hexdigest()
                prior = [
                    item
                    for item in record.get("_completed_stream_items", {}).values()
                    if item["message_id"] == message_id and item["type"] == kind
                ]
                if any(item["text_hash"] == digest for item in prior):
                    continue  # Raw native receipts remain intact; don't duplicate the display.
                # Native assistant receipts can precede content_block_stop. Reuse
                # the open block's identity too; its index need not match the
                # receipt's single-block content index (e.g. thinking then text).
                active = [
                    item
                    for item in record.get("_stream_blocks", {}).values()
                    if record.get("_stream_message_id") == message_id
                    and item["type"] == kind
                ]
                matching = [
                    item
                    for item in active
                    if hashlib.sha256(item["text"].encode()).hexdigest() == digest
                ]
                candidates = matching or active or prior
                identity = (
                    candidates[0]["id"]
                    if len(candidates) == 1
                    else message_id + ":native:" + kind + ":" + str(index)
                )
                self._event(
                    root,
                    "item/completed",
                    {**common, "item": {"id": identity, "type": kind, "text": text}},
                )
        partial = event.get("event") if event.get("type") == "stream_event" else None
        if isinstance(partial, dict):
            kind = partial.get("type")
            if kind == "message_start":
                record["_stream_message_id"] = (partial.get("message") or {}).get(
                    "id", str(uuid4())
                )
                record["_stream_blocks"] = {}
            blocks = record.setdefault("_stream_blocks", {})
            index = str(partial.get("index", 0))
            if kind == "content_block_start":
                block = partial.get("content_block") or {}
                if block.get("type") in {"text", "thinking"}:
                    blocks[index] = {
                        "id": record.get("_stream_message_id", turn) + ":" + index,
                        "type": (
                            "reasoning"
                            if block["type"] == "thinking"
                            else "agentMessage"
                        ),
                        "text": block.get("text", block.get("thinking", "")),
                    }
                    self._event(
                        root, "item/started", {**common, "item": dict(blocks[index])}
                    )
            elif kind == "content_block_delta" and index in blocks:
                delta = partial.get("delta") or {}
                blocks[index]["text"] += delta.get("text", delta.get("thinking", ""))
                self._event(
                    root, "item/updated", {**common, "item": dict(blocks[index])}
                )
            elif kind == "content_block_stop" and index in blocks:
                completed = blocks.pop(index)
                record.setdefault("_completed_stream_items", {})[completed["id"]] = {
                    "id": completed["id"],
                    "message_id": record.get("_stream_message_id", turn),
                    "type": completed["type"],
                    "text_hash": hashlib.sha256(completed["text"].encode()).hexdigest(),
                }
                if completed["type"] == "agentMessage":
                    record["_last_streamed_text"] = completed["text"]
                self._event(root, "item/completed", {**common, "item": completed})
            elif kind == "message_stop":
                record["_stream_blocks"] = {}

    def _event(self, root, method, params):
        # These are explicitly adapter-normalized receipts, not Codex RPC events.
        """Append the established normalized receipt shape without executing its content."""
        event = {
            "method": method,
            "params": params,
            "provider": "claude",
            "normalization": "claude-stream-v3",
        }
        with (root / "activity-events.jsonl").open("a", encoding="utf-8") as output:
            output.write(json.dumps(receipt(event)) + "\n")

    def _execute(
        self,
        run_id,
        task,
        *,
        resume,
        activity_attempt_id=None,
        run_timeout_seconds=None,
        native_command=None,
    ):
        """Own one admitted attempt and its cancellation, snapshot, evidence and exact cleanup finalization."""
        if not self.lock.acquire(blocking=False):
            raise RunnerError("runner_busy")
        record, attempt, flag = None, None, threading.Event()
        try:
            root = self._run_dir(run_id)
            with self.control_lock:
                candidate = self.status(run_id)
                if candidate["status"] == "cancelled" and candidate.get(
                    "cancel_confirmed"
                ):
                    return candidate
                if candidate["status"] != ("completed" if resume else "prepared"):
                    raise RunnerError("run_not_dispatchable")
                record = candidate
                self.check_mcp(record)
                if run_timeout_seconds is not None:
                    record["turn_timeout"] = run_timeout_seconds
                self.cancel_flags[run_id] = flag
                record.update(
                    status="running",
                    attempt_finished=False,
                    controller_cleanup="pending",
                    descendant_cleanup="not_verified",
                    snapshot_ready=False,
                    evidence_complete="unknown",
                    completion_basis=None,
                )
                if isinstance(record.get("container_ownership"), dict):
                    record["container_ownership"]["cleanup_verified"] = False
                record["_attempt_deadline"] = time.monotonic() + record["turn_timeout"]
                _json(root / "record.json", record)
            self._verify_skills(root, record)
            remaining = record["_attempt_deadline"] - time.monotonic()
            if remaining <= 0:
                raise RunnerError("claude_turn_timeout")
            identity = self._check_auth(
                timeout=min(60, remaining),
                minimum_validity_seconds=remaining,
                deadline=record["_attempt_deadline"],
            )
            if resume and (
                not identity or record.get("credential_subject_hash") != identity
            ):
                raise RunnerError("resume_auth_identity_mismatch")
            record["credential_subject_hash"] = identity
            if not resume:
                record["thread_id"] = str(uuid4())
            attempt_id = (
                activity_attempt_id if resume else record["activity_initial_attempt_id"]
            )
            attempt_id = attempt_id or str(uuid4())
            UUID(attempt_id)
            folder = root / "activity-attempts"
            folder.mkdir(exist_ok=True)
            if (folder / (attempt_id + ".json")).exists():
                raise RunnerError("activity_attempt_already_exists")
            baseline = (
                activity_usage({"modelUsage": record.get("native_model_usage")})
                if resume
                else {}
            )
            record["telemetry_capture"] = {
                "records": 0,
                "receiver_error": False,
                "flush_completeness": "unverified",
            }
            attempt = ActivityAttemptRecord(
                id=attempt_id,
                native_start=line_count(root / "activity-events.jsonl"),
                otel_start=line_count(root / "otel-events.jsonl"),
                usage_baseline=(
                    {record["thread_id"]: {"total": baseline}} if resume else {}
                ),
                native_end=None,
                fresh_thread=not resume,
                otel_end=None,
                status="running",
                ended_at=None,
            ).to_claude_record()
            _json(folder / (attempt_id + ".json"), attempt)
            record["activity_attempt_id"] = attempt_id
            record.pop("_native_command", None)
            record.pop("_native_skill_expansion", None)
            if native_command is not None:
                record["_native_command"] = native_command.model_dump(mode="json")
                prompt = native_command.text()
            else:
                prompt = self._prompt(root, record, task)
            corrections = 0
            while True:
                if flag.is_set():
                    raise RunnerError("claude_cancelled")
                record["attempt_number"] = self._reserve_turn()
                _json(root / "record.json", record)
                host_turn = str(uuid4())
                record.pop("_last_streamed_text", None)
                record["_completed_stream_items"] = {}
                record["active_host_turn"] = host_turn
                record["output_correction_count"] = corrections
                try:
                    result = self._invoke(
                        root, record, prompt, flag, resume=resume or corrections > 0
                    )
                except Exception:
                    self._event(
                        root,
                        "thread/tokenUsage/updated",
                        {
                            "threadId": record["thread_id"],
                            "turnId": host_turn,
                            "tokenUsage": {"total": None},
                            "usage_scope": "terminal_receipt_unavailable",
                        },
                    )
                    self._event(
                        root,
                        "turn/completed",
                        {
                            "threadId": record["thread_id"],
                            "turn": {
                                "id": host_turn,
                                "status": (
                                    "cancelled"
                                    if flag.is_set()
                                    else (
                                        "unknown"
                                        if record.get("_prompt_dispatched")
                                        else "failed"
                                    )
                                ),
                            },
                            "identity_source": "host_attempt",
                        },
                    )
                    raise
                if isinstance(result, ClaudeCommandResult):
                    record.setdefault("native_command_receipts", []).append(
                        {
                            "request": native_command.model_dump(mode="json"),
                            "result": result.model_dump(mode="json"),
                            "attempt_id": attempt_id,
                            "status": "completed",
                            "answer": (
                                result.answer
                                if isinstance(result, ClaudeControlResult)
                                else None
                            ),
                            "error_category": None,
                        }
                    )
                    record.update(
                        answer=(
                            result.answer
                            if isinstance(result, ClaudeControlResult)
                            else None
                        ),
                        native_answer=None,
                    )
                    self._event(
                        root,
                        "item/completed",
                        {
                            "threadId": record["thread_id"],
                            "turnId": host_turn,
                            "item": {
                                "id": result.native_terminal["event_id"],
                                "type": (
                                    "nativeCommandResult"
                                    if isinstance(result, ClaudeControlResult)
                                    else "contextCompaction"
                                ),
                            },
                        },
                    )
                    self._event(
                        root,
                        "turn/completed",
                        {
                            "threadId": record["thread_id"],
                            "turn": {"id": host_turn, "status": "completed"},
                            "identity_source": "host_attempt",
                        },
                    )
                    break
                totals = activity_usage(result)
                # Explicitly invalidate unknown resume baselines instead of charging
                # the entire session to the latest invocation.
                if resume and baseline is None:
                    totals = None
                elif (
                    resume
                    and totals is not None
                    and "reasoningOutputTokens" not in baseline
                ):
                    totals.pop("reasoningOutputTokens", None)
                self._event(
                    root,
                    "thread/tokenUsage/updated",
                    {
                        "threadId": record["thread_id"],
                        "turnId": host_turn,
                        "tokenUsage": {"total": totals},
                        "usage_scope": "native_session_cumulative",
                    },
                )
                self._event(
                    root,
                    "claude/result",
                    {
                        "threadId": record["thread_id"],
                        "turnId": host_turn,
                        "subtype": result.get("subtype"),
                        "duration_ms": result.get("duration_ms"),
                        "duration_api_ms": result.get("duration_api_ms"),
                        "native_session_id": result["session_id"],
                        "tools_enabled": corrections == 0,
                        "reported_models": (
                            list(result.get("modelUsage", {}))
                            if isinstance(result.get("modelUsage"), dict)
                            else []
                        ),
                        "evidence": "native_stream_and_receipt",
                        "usage_scope": "native_session_cumulative",
                        "reported_session_cost_usd": result.get("total_cost_usd"),
                        "cost_basis": "CLI estimate; cumulative session, not a subscription charge",
                    },
                )
                answer = result["result"]
                turn = {
                    "turn_id": host_turn,
                    "identity_source": "host_attempt",
                    "status": "completed",
                    "execution_timeout_seconds": record["turn_timeout"],
                    "input_hash": "sha256:"
                    + hashlib.sha256(prompt.encode()).hexdigest(),
                    "native_session_id": result["session_id"],
                }
                record["turns"].append(turn)
                if str(record.get("_last_streamed_text", "")).strip() != answer.strip():
                    self._event(
                        root,
                        "item/completed",
                        {
                            "threadId": record["thread_id"],
                            "turnId": host_turn,
                            "item": {
                                "id": host_turn + ":answer",
                                "type": "agentMessage",
                                "text": answer,
                            },
                        },
                    )
                self._event(
                    root,
                    "turn/completed",
                    {
                        "threadId": record["thread_id"],
                        "turn": {"id": host_turn, "status": "completed"},
                        "native_session_id": result["session_id"],
                    },
                )
                record.update(
                    answer=answer,
                    native_answer=answer,
                    usage=result.get("usage"),
                    native_model_usage=result.get("modelUsage"),
                    output_correction_count=corrections,
                    precheck={"installed": False, "call_count": 0},
                )
                if native_command is not None and ClaudeCommands.is_skill(
                    native_command.name
                ):
                    record.setdefault("native_command_receipts", []).append(
                        {
                            "request": native_command.model_dump(mode="json"),
                            "result": {
                                "native_terminal": record["_native_skill_expansion"]
                            },
                            "attempt_id": attempt_id,
                            "status": "completed",
                            "answer": answer,
                            "error_category": None,
                        }
                    )
                models = result.get("modelUsage")
                record["effective_model"] = (
                    next(iter(models))
                    if isinstance(models, dict)
                    and len(models) == 1
                    and all(isinstance(key, str) for key in models)
                    else None
                )
                requirements = record.get("output_requirements")
                if not requirements:
                    break
                try:
                    submission = json.loads(answer)
                except ValueError as exc:
                    submission = None
                    parse_error = (
                        "trailing_data"
                        if isinstance(exc, json.JSONDecodeError)
                        and exc.msg == "Extra data"
                        else "invalid_json"
                    )
                else:
                    parse_error = None
                validation = evaluate(requirements, submission)
                if parse_error:
                    validation.update(
                        contract_status="rejected",
                        errors=[{"path": "", "code": parse_error}],
                    )
                record["output_validation"] = validation
                turn["output_validation"] = validation
                if (
                    validation["contract_status"] == "accepted"
                    or corrections >= record["output_retries"]
                ):
                    break
                prompt = json.dumps(
                    {
                        "instruction": "Correct only the previous output. Return one JSON object, no fences or trailing characters. Do not repeat any action.",
                        "validation": validation,
                        "requirements": requirements,
                    }
                )
                corrections += 1
            if flag.is_set():
                raise RunnerError("claude_cancelled")
            self._verify_skills(root, record)
            digest = self._freeze_workspace(root, record)
            record.update(
                status="completed",
                post_run_hash=digest,
                snapshot_ready=True,
                output_ref=f"laomedo:run:{run_id}:workspace",
                evidence_complete="unknown",
                completion_basis="claude_acp_native_receipt",
            )
        except Exception as exc:
            if record is None:
                raise
            record.update(
                status=(
                    "cancelled"
                    if flag.is_set()
                    else "unknown" if record.get("_prompt_dispatched") else "failed"
                ),
                answer=None,
                native_answer=None,
                error_category=(
                    "claude_mediation_outcome_unknown"
                    if record.get("mediation_outcome") == "unknown"
                    else (
                        str(exc) if isinstance(exc, RunnerError) else type(exc).__name__
                    )
                ),
                snapshot_ready=False,
                evidence_complete="unknown",
                completion_basis=None,
                post_run_hash=None,
                output_ref=None,
            )
        finally:
            if record is not None:
                record["cancel_confirmed"] = bool(
                    flag.is_set()
                    and record.get("container_ownership", {}).get("cleanup_verified")
                    is True
                    and record.get("descendant_cleanup") == "verified"
                    and record.get("mediation_outcome") != "unknown"
                )
                record.pop("_attempt_deadline", None)
                record.pop("_prompt_dispatched", None)
                record.pop("_native_command", None)
                record.update(attempt_finished=True, cancel_requested=flag.is_set())
                if attempt is not None:
                    attempt.update(
                        native_end=line_count(
                            self._run_dir(run_id) / "activity-events.jsonl"
                        ),
                        otel_end=line_count(
                            self._run_dir(run_id) / "otel-events.jsonl"
                        ),
                        status=record["status"],
                        ended_at=now(),
                        capture_error=record.get("telemetry_capture", {}).get(
                            "error_category"
                        ),
                    )
                    _json(
                        self._run_dir(run_id)
                        / "activity-attempts"
                        / (attempt["id"] + ".json"),
                        attempt,
                    )
                _json(self._run_dir(run_id) / "record.json", record)
            self.cancel_flags.pop(run_id, None)
            self.lock.release()
        return record
