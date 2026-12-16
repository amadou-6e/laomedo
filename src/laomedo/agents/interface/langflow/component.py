"""Provider-neutral graph lifecycle, request identity and runner HTTP boundary."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib import error
from urllib import request
from urllib.parse import urlsplit
from uuid import UUID
from uuid import uuid4

from lfx.custom.custom_component.component import Component
from lfx.io import DataInput
from lfx.io import HandleInput
from lfx.io import DropdownInput
from lfx.io import IntInput
from lfx.io import Output
from lfx.io import StrInput
from lfx.schema import Data
from lfx.schema import Message

from laomedo.agents.interface.models import AgentRunReference
from laomedo.agents.interface.models import AgentSubmission
from laomedo.agents.interface.langflow.errors import RunnerResultError
from laomedo.agents.interface.langflow.errors import RunnerRequestError
from laomedo.agents.interface.models import RunnerDiagnostics
from laomedo.agents.mcp.client import McpAccess
from laomedo.agents.mcp.settings import MCP_ERROR_CODES
from laomedo.agents.interface.utils import terminal_record as _terminal_record

# TODO! this file is massive and should probably be broken up into a several modules

_STOP_TASKS = set()
_TERMINAL = {"completed", "cancelled", "failed", "timeout", "interrupted"}
_ROUTABLE_ERRORS = {
    "provider_connection_required",
    "provider_connection_unavailable",
    "provider_connection_changed",
    "provider_connection_disconnecting",
    "provider_runner_unavailable",
    "provider_method_unavailable",
    "unauthorized",
    "activity_normalization_failed",
    "activity_journal_unavailable",
    "activity_projection_limit",
    "activity_run_not_found",
    "run_timeout_not_supported",
    "authentication_not_verified",
    "execution_blocked",
    "readiness_not_verified",
    "opencode_transport_not_verified",
    "invalid_join_body",
    "external_git_directory_unsupported",
    "invalid_skill_id",
    "materialized_skill_mismatch",
    "skill_git_exclusion_changed",
    "source_changed_during_snapshot",
    "unexpected_materialized_skill",
    "unsafe_git_metadata",
    "unsafe_materialized_skill_path",
    "git_timeout",
    "git_timeout_cleanup_unverified",
    "git_workspace_path_invalid",
    "git_repository_root_required",
    "source_commit_invalid",
    "source_index_invalid",
    "source_not_clean",
    "submodule_source_unsupported",
    "symlink_source_unsupported",
    "tracked_skill_path_unsupported",
    "sparse_source_unsupported",
    "git_clone_failed",
    "git_checkout_failed",
    "git_remote_removal_failed",
    "git_clone_verification_failed",
    "git_workspace_cleanup_unverified",
    "git_workspace_snapshot_limit",
    "invalid_workspace",
    "unsafe_workspace_entry",
    "workspace_copy_mismatch",
    "workspace_git_initialization_failed",
    "workspace_git_metadata_conflict",
    "cleanup_path_outside_run_state",
    "mediated_remote_changed",
    "mediated_remote_install_failed",
    "mediated_remote_invalid",
    "git_exclude_invalid",
    "command_directory_invalid",
    "command_wrapper_changed",
    "repository_invalid",
    "branch_invalid",
    "opencode_organization_context_mismatch",
    "pr_context_invalid",
    "pr_context_upstream_failed",
    "agent_component_migration_required",
    "auth_revoked_during_turn",
    "cancel_native_unconfirmed",
    "claude_cancelled",
    "claude_container_configuration_invalid",
    "claude_container_image_missing",
    "claude_container_profile_unavailable",
    "claude_container_unavailable",
    "claude_mediation_outcome_unknown",
    "claude_model_required",
    "claude_native_skill_policy_unsupported",
    "claude_native_turn_failed",
    "claude_native_turn_limit_mismatch",
    "claude_parent_stop_unverified",
    "claude_process_failed",
    "claude_prompt_too_large",
    "claude_proposal_scope_only",
    "claude_receipt_too_large",
    "claude_session_identity_mismatch",
    "claude_subscription_override_refused",
    "claude_subscription_unavailable",
    "claude_telemetry_capture_failed",
    "claude_telemetry_cleanup_unconfirmed",
    "claude_telemetry_start_failed",
    "claude_terminal_receipt_invalid",
    "claude_turn_timeout",
    "claude_turn_timeout_invalid",
    "claude_workspace_command_invalid",
    "container_termination_unverified",
    "executor_lost",
    "experiment_request_binding_denied",
    "langflow_local_login_unavailable",
    "langflow_loopback_required",
    "lease_service_required",
    "lease_service_unavailable",
    "opencode_abort_not_acknowledged",
    "opencode_adapter_telemetry_incomplete",
    "opencode_auth_validity_invalid",
    "opencode_auth_validity_mismatch",
    "opencode_auth_validity_required",
    "opencode_go_usage_authentication_failed",
    "opencode_go_usage_not_entitled",
    "opencode_go_usage_rate_limited",
    "opencode_cancelled_before_dispatch",
    "opencode_child_snapshot_incomplete",
    "opencode_command_service_closed",
    "opencode_console_provider_routing_not_allowed",
    "opencode_console_token_refresh_required",
    "opencode_container_cleanup_unverified",
    "opencode_container_configuration_invalid",
    "opencode_controller_image_unavailable",
    "opencode_controller_not_ready",
    "opencode_controller_output_failed",
    "opencode_controller_startup_failed",
    "opencode_credential_binding_key_invalid",
    "opencode_history_credentials_present",
    "opencode_history_credentials_unverified",
    "opencode_history_database_limit",
    "opencode_history_invalid",
    "opencode_image_pin_mismatch",
    "opencode_isolated_transport_required",
    "opencode_model_discovery_in_progress",
    "opencode_model_not_connected",
    "opencode_native_capture_size_limit",
    "opencode_native_reader_cleanup_unverified",
    "opencode_native_snapshot_size_limit",
    "opencode_native_snapshot_unavailable",
    "opencode_native_stream_ended_early",
    "opencode_native_stream_interrupted",
    "opencode_native_subscription_not_ready",
    "opencode_native_subscription_unavailable",
    "opencode_native_terminal_not_observed",
    "opencode_organization_context_invalid",
    "opencode_output_requirements_not_supported",
    "opencode_outstanding_tool",
    "opencode_private_auth_required",
    "opencode_provider_error",
    "opencode_provider_model_required",
    "opencode_response_identity_mismatch",
    "opencode_response_not_terminal",
    "opencode_native_command_failed",
    "opencode_runtime_pin_mismatch",
    "opencode_session_identity_invalid",
    "opencode_sse_frame_size_limit",
    "opencode_telemetry_export_incomplete",
    "opencode_telemetry_flush_unverified",
    "opencode_telemetry_projection_limit",
    "opencode_transport_cleanup_failed",
    "opencode_workspace_command_failed",
    "outstanding_command_completion_unknown",
    "permission_preflight_failed",
    "pinned_skill_ref_required",
    "post_run_snapshot_mismatch",
    "request_timeout:command/exec",
    "request_timeout:environment/add",
    "request_timeout:environment/status",
    "request_timeout:initialize",
    "request_timeout:model/list",
    "request_timeout:session/cancel",
    "request_timeout:session/load",
    "request_timeout:session/new",
    "request_timeout:session/set_config_option",
    "request_timeout:thread/resume",
    "request_timeout:thread/start",
    "request_timeout:turn/interrupt",
    "request_timeout:turn/start",
    "resume_auth_identity_mismatch",
    "resume_binding_mismatch",
    "verified_review_resume_not_supported",
    "verified_review_unavailable",
    "workspace_changes_empty",
    "workspace_changes_run_incomplete",
    "provider_run_not_settled",
    "workspace_changes_too_large",
    "workspace_changes_binary",
    "workspace_changes_protected",
    "workspace_changes_directories_unsupported",
    "workspace_changes_mode_unsupported",
    "workspace_changes_imports_unsupported",
    "workspace_snapshot_mismatch",
    "workspace_access_failed",
    "run_and_grant_store_must_differ",
    "runner_api_token_file_empty",
    "runner_api_token_file_unavailable",
    "runner_busy",
    "runner_dispatch_refused",
    "runner_invalid_error_response",
    "runner_invalid_response",
    "runner_model_catalog_unavailable_check_runner_connection",
    "runner_request_identity_mismatch",
    "runner_response_identity_mismatch",
    "runner_response_thread_mismatch",
    "runner_status_identity_mismatch",
    "runner_status_unknown",
    "runner_transport_failed",
    "runner_wait_deadline",
    "saved_flow_fetch_failed",
    "saved_flow_identity_unavailable",
    "skill_frontmatter_name_required",
    "standing_issue_context_mismatch",
    "standing_issue_context_required",
    "standing_pinned_inputs_required",
    "standing_policy_inactive",
    "standing_policy_invalid",
    "standing_request_denied",
    "turn_timeout",
    "unsupported_claude_effort",
    "workspace_command_output_too_large",
}
_ROUTABLE_ERRORS.update(MCP_ERROR_CODES)
_ROUTABLE_ERRORS.update(RunnerDiagnostics.known_codes)


class _NoRedirect(request.HTTPRedirectHandler):

    def redirect_request(self, *_):
        return None


_HTTP = request.build_opener(request.ProxyHandler({}), _NoRedirect())


class _ModelCatalog(dict):
    """Model/effort mapping with optional provider presentation metadata."""

    def __init__(self):
        super().__init__()
        self.metadata = {}
        self.effort_aliases = {}


class AgentComponent(Component):
    display_name = "Agent"
    description = "Dispatch work through a provider adapter with optional pinned skills and selected MCP tools."
    icon = "Bot"
    name = "AgentComponent"

    provider_id = ""
    discover_models_on_upgrade = False
    supports_output_requirements = False
    supports_join_bridge = False
    present_native_models = False
    catalog_timeout_seconds = 30
    catalog_provider = None
    bridge_url_env = ""
    bridge_token_env = ""
    runner_token_env = ""
    runner_token_default = ""

    inputs = [
        DropdownInput(
            name="provider_connection",
            display_name="Connection",
            advanced=True,
            options=[],
            value="",
            show=False,
            real_time_refresh=True,
            refresh_button=True,
            info="Choose a saved account from Settings > Providers. This local binding is omitted from exports.",
        ),
        StrInput(name="task", display_name="Task", input_types=["Message", "Data"]),
        DropdownInput(
            name="operation",
            display_name="Operation",
            options=["fresh", "start", "resume", "status", "cancel"],
            value="fresh",
            info="Resume/status/cancel require a reference in an existing serialized flow or API request; node-local run selection is not yet available.",
        ),
        StrInput(
            name="request_id",
            display_name="Request ID",
            advanced=True,
            show=False,
            info="Optional stable UUID for nonblocking Start retries.",
        ),
        DataInput(
            name="output_requirements",
            display_name="Output Requirements",
            show=False,
            info="Internal expected-answer contract; dedicated Output Contract connections support automatic discovery.",
        ),
        StrInput(
            name="output_requirements_json",
            display_name="Output Requirements JSON",
            value="",
            advanced=True,
            show=False,
            info="Internal static pinned requirements when no contract connection is supplied.",
        ),
        IntInput(
            name="output_retries",
            display_name="Output Continuation Retries",
            value=1,
            advanced=True,
            info="Additional same-session output corrections, separate from infrastructure retries. Safe continuations count in the runner turn ledger.",
        ),
        DataInput(
            name="handoff_reference", display_name="Handoff Provenance", advanced=True
        ),
        StrInput(name="skill_id", display_name="Skill ID", advanced=True, show=False),
        StrInput(
            name="revision_id", display_name="Skill Revision", advanced=True, show=False
        ),
        DropdownInput(
            name="model",
            display_name="Model",
            value="",
            options=[],
            combobox=False,
            real_time_refresh=True,
            refresh_button=True,
            info="Refresh to load models from the configured runner. Runner availability is checked before execution.",
        ),
        DropdownInput(
            name="effort",
            display_name="Reasoning Effort",
            value="",
            options=[],
            combobox=False,
        ),
        DataInput(
            name="skill_reference",
            display_name="Skill References",
            is_list=True,
            info="Optional pinned skills. Leave disconnected to run the task without skills.",
        ),
        HandleInput(
            name="mcp_tools",
            display_name="MCP Tools",
            input_types=["Tool"],
            is_list=True,
            info="Connect selected tools from existing MCP server nodes.",
        ),
        DataInput(
            name="run_reference",
            display_name="Prior Run",
            # Langflow drops edges to hidden fields during template refresh.
            # The canvas renders this compatibility port only when connected.
            info="Run Reference from an earlier execution. Used by resume/status/cancel; fresh/start creates a new execution.",
        ),
        StrInput(
            name="run_reference_json",
            display_name="Prior Run JSON",
            advanced=True,
            show=False,
            override_skip=True,
            info="For API/manual resume when no Data port is connected.",
        ),
        StrInput(
            name="runner_url",
            display_name="Runner URL",
            advanced=True,
            value="",
            real_time_refresh=True,
        ),
        StrInput(
            name="bridge_url",
            display_name="Join Bridge URL",
            advanced=True,
            show=False,
            value="",
            info="Optional local host bridge for a durable first-call join.",
        ),
        IntInput(
            name="timeout_seconds",
            display_name="HTTP Timeout",
            value=210,
            advanced=True,
        ),
    ]
    outputs = [
        Output(
            name="answer",
            display_name="Answer",
            method="answer_output",
            group_outputs=True,
        ),
        Output(
            name="run",
            display_name="Run Reference",
            method="run_output",
            group_outputs=True,
        ),
        Output(
            name="submission",
            display_name="Submission / Outcome",
            method="submission_output",
            group_outputs=True,
        ),
    ]

    @classmethod
    def install_worker_transport(cls, opener):
        """Install the private-pipe adapter only in an isolated native job process."""
        from laomedo.integrations.langflow.execution.providers.channel import (
            ProviderWorkerHttp,
        )

        if (
            os.name != "posix"
            or os.getuid() != 65532
            or type(opener) is not ProviderWorkerHttp
        ):
            raise ValueError("isolated_graph_worker_required")
        global _HTTP
        _HTTP = opener

    async def update_build_config(self, build_config, field_value, field_name=None):
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        if ProviderGraphBindings.service is not None:
            if self.provider_id not in {"codex", "claude", "opencode"}:
                return build_config
            field = build_config.get("provider_connection", {})
            rows = await asyncio.to_thread(ProviderGraphBindings.choices, self)
            field.update(
                show=True,
                advanced=True,
                options=[str(row.connection_id) for row in rows],
                options_metadata=[
                    {
                        "id": str(row.connection_id),
                        "display_name": row.label,
                        "laomedo_connection": True,
                    }
                    for row in rows
                ],
            )
            if field_name == "provider_connection":
                field["value"] = field_value
                build_config.get("model", {})["value"] = ""
                build_config.get("effort", {})["value"] = ""
            for name in ("runner_url", "bridge_url"):
                if name in build_config:
                    build_config[name]["show"] = False
        # OpenCode has a separate provider/model and variant contract.
        if not self.discover_models_on_upgrade:
            return build_config
        return await self._update_model_config(build_config, field_value, field_name)

    async def update_frontend_node(self, new_frontend_node, current_frontend_node):
        updated = await super().update_frontend_node(
            new_frontend_node, current_frontend_node
        )
        if self.discover_models_on_upgrade:
            try:
                await self.update_build_config(updated["template"], None)
            except ValueError as exc:
                if (
                    str(exc)
                    != "runner_model_catalog_unavailable_check_runner_connection"
                ):
                    raise
                # Offline component upgrades must not block unrelated fields.
                # Retain saved choices only; explicit refresh still reports failure.
                for name in ("model", "effort"):
                    field = updated["template"].get(name, {})
                    value = field.get("value")
                    field["options"] = (
                        [value] if isinstance(value, str) and value else []
                    )
                    if self.present_native_models and name == "model":
                        field["options_metadata"] = [{} for _ in field["options"]]
        return updated

    async def run_output(self) -> Data:
        return Data(data=await self._result())

    async def answer_output(self) -> Message:
        result = await self._result()
        return Message(text=result.get("answer") or "")

    async def submission_output(self) -> Data:
        """Route known runtime failures; legacy outputs retain their exceptions."""
        try:
            reference = await self._result()
        except RunnerResultError as exc:
            reference = dict(exc.run_reference)
            if (
                self.operation in {"fresh", "start"}
                and reference.get("request_id") != self._stop_request_id
            ):
                # Legacy exceptions can contain an unbound HTTP error record.
                # A graph output must not adopt its unsolicited run/trace identity.
                reference = dict(self._last_reference or {})
                reference.update(
                    status="unknown",
                    evidence_complete=False,
                    artifact_ref=None,
                    error_category="runner_request_identity_mismatch",
                )
                reference.setdefault("run_id", self._active_run_id)
                reference.setdefault("request_id", self._stop_request_id)
        except RuntimeError as exc:
            # Input ValueErrors and framework cancellation still refuse/abort.
            # Never put raw exception text, HTTP bodies or exception paths in Data.
            code = str(exc).split(";", 1)[0]
            if RunnerDiagnostics.safe_code(code, _ROUTABLE_ERRORS) is None:
                code = "runner_runtime_unknown"
            reference = dict(self._last_reference or {})
            reference.update(
                status="unknown",
                evidence_complete=False,
                artifact_ref=None,
                error_category=code,
            )
            reference.setdefault("run_id", self._reference_run_id)
            reference.setdefault("trace_ref", self._prior_trace_ref)
            reference.setdefault("request_id", self._stop_request_id)
            if isinstance(exc, RunnerRequestError):
                reference["runner_diagnostics"] = exc.diagnostics
        category = reference.get("error_category")
        if category is not None and (
            RunnerDiagnostics.safe_code(category, _ROUTABLE_ERRORS) is None
        ):
            reference = {**reference, "error_category": "runner_runtime_unknown"}
        answer = reference.get("answer")
        submission = None
        if isinstance(answer, str):
            try:
                parsed = json.loads(answer)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                submission = parsed
        reported = (submission or {}).get("task_outcome")
        outcome = (
            reported
            if isinstance(reported, str) and reported in {"success", "failure"}
            else "unknown"
        )
        # Even an explicit claim of success cannot promote an incomplete executor.
        if outcome == "success" and reference.get("status") != "completed":
            outcome = "unknown"
        value = AgentSubmission(
            submission=submission,
            answer=answer,
            requirements_revision=reference.get("requirements_revision"),
            precheck=reference.get(
                "precheck", {"installed": "unknown", "call_count": "unknown"}
            ),
            task_outcome=outcome,
            executor_status=reference.get("status") or "unknown",
            evidence_complete=reference.get("evidence_complete", "unknown"),
            run_reference=reference,
            error_category=reference.get("error_category"),
        ).to_payload()
        from copy import deepcopy

        self._contract_submission = deepcopy(value)
        self.status = "Laomedo outcome: " + value["executor_status"]
        return Data(data=value)

    def _isolated_channel(self):
        from laomedo.integrations.langflow.execution.providers.channel import (
            ProviderWorkerChannel,
        )

        return ProviderWorkerChannel.for_graph(getattr(self, "graph", None))

    def _update_template(self, frontend_node):
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        frontend_node = super()._update_template(frontend_node)
        field = frontend_node.get("template", {}).get("provider_connection")
        if field is not None:
            field.update(
                show=self.provider_id in {"codex", "claude", "opencode"}
                and ProviderGraphBindings.service is not None,
                advanced=True,
            )
        return frontend_node

    def _validate_adapter(self):
        """Concrete adapters may reject stale inheritance before routing or discovery."""

    async def _update_model_config(self, build_config, field_value, field_name=None):
        if field_name == "runner_url":
            if not isinstance(field_value, str):
                raise ValueError("local_runner_url_required")
            build_config["runner_url"]["value"] = field_value
        model_field = build_config.get("model", {})
        effort_field = build_config.get("effort", {})
        if field_name == "model":
            if not isinstance(field_value, str):
                raise ValueError("invalid_model_selection")
            model_field["value"] = field_value
        model = model_field.get("value", "")
        if not isinstance(model, str):
            raise ValueError("invalid_model_selection")
        catalog = await asyncio.to_thread(self._model_catalog, build_config)
        choices = list(catalog)
        if model and model not in choices:
            choices.append(model)  # Preserve imported selections, never substitute.
        model_field.update(options=choices, combobox=False, real_time_refresh=True)
        if self.present_native_models:
            model_field["options_metadata"] = [
                getattr(catalog, "metadata", {}).get(choice, {}) for choice in choices
            ]
        selected = effort_field.get("value", "")
        if not isinstance(selected, str):
            raise ValueError("invalid_effort_selection")
        efforts = list(
            catalog.get(model, getattr(catalog, "effort_aliases", {}).get(model, []))
        )
        if self.present_native_models and efforts == ["default"]:
            effort_field["value"] = "default"
        elif field_name == "model" and selected not in efforts:
            effort_field["value"] = ""
        elif selected and selected not in efforts:
            # Preserve saved values on load; the runner remains authoritative.
            efforts.append(selected)
        effort_field.update(options=efforts, combobox=False)
        return build_config

    def _model_catalog_token_file_path(self):
        return self._runner_token_file_path()

    def _model_catalog(self, build_config, *, saved_endpoint=None):
        """Discover through the exact saved connection or the explicit operator runner."""
        self._validate_adapter()
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        saved = ProviderGraphBindings.service is not None
        if saved:
            selected = build_config.get("provider_connection", {}).get(
                "value", getattr(self, "provider_connection", "")
            )
            try:
                self._saved_endpoint = saved_endpoint or ProviderGraphBindings.endpoint(
                    self, selected
                )
            except ValueError as refusal:
                if str(refusal) == "provider_connection_required":
                    return _ModelCatalog()
                raise
        base = str(
            self._saved_endpoint[0]
            if saved
            else build_config.get("runner_url", {}).get("value") or self.runner_url
        ).rstrip("/")
        parsed = urlsplit(base)
        if (
            parsed.scheme != "http"
            or parsed.hostname
            not in {"127.0.0.1", "localhost", "::1", "host.docker.internal"}
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("local_runner_url_required")
        # Discovery talks directly to the runner, never with the bridge token.
        try:
            token = (
                Path(self._model_catalog_token_file_path())
                .read_text(encoding="utf-8")
                .strip()
            )
            if not token:
                raise ValueError("empty_token")
            req = request.Request(
                base + "/v1/models", headers={"Authorization": "Bearer " + token}
            )
            with _HTTP.open(req, timeout=self.catalog_timeout_seconds) as response:
                raw = response.read(1024 * 1024 + 1)
                if len(raw) > 1024 * 1024:
                    raise ValueError("catalog_too_large")
                payload = json.loads(raw)
            if (
                self.catalog_provider is not None
                and payload.get("provider") != self.catalog_provider
            ):
                raise ValueError("catalog_provider_mismatch")
            catalog = _ModelCatalog()
            for item in payload["models"]:
                model, efforts = item["id"], item["efforts"]
                if (
                    not isinstance(model, str)
                    or not model
                    or model in catalog
                    or not isinstance(efforts, list)
                    or not all(isinstance(x, str) and x for x in efforts)
                ):
                    raise ValueError("invalid_catalog")
                catalog[model] = efforts
                if self.present_native_models:
                    catalog.metadata[model] = {
                        "id": model,
                        "laomedo_native_model": True,
                        **(
                            {"display_name": item["name"]}
                            if isinstance(item.get("name"), str)
                            else {}
                        ),
                        **(
                            {"resolved_model": item["resolved_model"]}
                            if isinstance(item.get("resolved_model"), str)
                            else {}
                        ),
                    }
                    resolved = item.get("resolved_model")
                    if isinstance(resolved, str) and resolved:
                        catalog.effort_aliases.setdefault(resolved, efforts)
                        if model != "default":
                            catalog.metadata[resolved] = {
                                **catalog.metadata[model],
                                "id": resolved,
                            }
            if not catalog:
                raise ValueError("empty_catalog")
            return catalog
        except error.HTTPError as exc:
            try:
                failure = json.loads(exc.read(65537))
            except (ValueError, TypeError):
                failure = {}
            details = (
                failure.get("runner_diagnostics", {})
                if isinstance(failure, dict)
                else {}
            )
            diagnostics = RunnerDiagnostics.from_payload(
                {
                    **(details if isinstance(details, dict) else {}),
                    "stage": "runner_http",
                },
                http_status=exc.code,
            ).to_payload()
            raise RunnerRequestError(
                "runner_model_catalog_unavailable_check_runner_connection", diagnostics
            ) from None
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError(
                "runner_model_catalog_unavailable_check_runner_connection"
            ) from None

    def _pre_run_setup(self):
        self._validate_adapter()
        # Langflow invokes this once per build. Both output methods share dispatch.
        self._dispatch_task = None
        self._generated_request_id = None
        self._active_run_id = None
        self._stop_request_id = None
        self._stop_request_hash = None
        self._stop_requested = False
        self._cancel_task = None
        self._reference_run_id = None
        self._reference_thread_id = None
        self._prior_trace_ref = None
        self._last_reference = None
        self._contract_submission = None
        self._downstream_contract_binding = None
        self._mcp_registration_id = None

    def _prepare(self):
        self._validate_adapter()
        endpoint, payload, method = self._prepare_request()
        connected = getattr(self, "output_requirements", None)
        static = str(getattr(self, "output_requirements_json", "") or "").strip()
        if not static and getattr(self, "_vertex", None) is not None:
            # Langflow omits hidden inputs from component parameters. This
            # internal pin still belongs to the saved graph, including an
            # isolated feedback subgraph; it must not silently lose validation.
            field = (
                self._vertex.full_data.get("data", {})
                .get("node", {})
                .get("template", {})
                .get("output_requirements_json", {})
            )
            static = str(field.get("value") or "").strip()
        if static:
            from laomedo.agents.interface.output.utils import verify_requirements

            try:
                pinned = verify_requirements(json.loads(static))
            except (TypeError, ValueError):
                raise ValueError("invalid_static_output_requirements") from None
            if (
                connected not in (None, "", [])
                and verify_requirements(getattr(connected, "data", connected)) != pinned
            ):
                raise ValueError("conflicting_output_requirements")
            connected = pinned
        if self.supports_output_requirements:
            from laomedo.integrations.langflow.output.utils import (
                downstream_requirements,
            )
            from laomedo.agents.interface.output.utils import verify_requirements

            explicit = (
                verify_requirements(getattr(connected, "data", connected))
                if connected not in (None, "", [])
                else None
            )
            connected = downstream_requirements(self, explicit)
        if connected not in (None, "", []):
            from laomedo.agents.interface.output.utils import verify_requirements

            if self.operation not in {"fresh", "start"}:
                raise ValueError("output_requirements_require_fresh_start")
            selected = verify_requirements(getattr(connected, "data", connected))
            retries = getattr(self, "output_retries", 1)
            if type(retries) is not int or not 0 <= retries <= 8:
                raise ValueError("invalid_output_retry_count")
            target = payload.get("runner_body", payload)
            target["output_requirements"] = selected
            target["output_retries"] = retries
        provenance = getattr(self, "handoff_reference", None)
        if provenance not in (None, "", []):
            if self.operation not in {"fresh", "start"}:
                raise ValueError("handoff_requires_fresh_operation")
            selected = getattr(provenance, "data", provenance)
            if not isinstance(selected, dict) or set(selected) != {
                "execution_id",
                "step",
                "source",
                "workspace_policy",
                "artifact_refs",
            }:
                raise ValueError("invalid_handoff_reference")
            target = payload.get("runner_body", payload)
            target["handoff"] = {
                key: selected[key]
                for key in ("execution_id", "step", "source", "workspace_policy")
            }
            target["artifact_refs"] = selected["artifact_refs"]
        return endpoint, payload, method

    def _prepare_request(self):
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        channel = self._isolated_channel()
        if channel is not None:
            self.runner_url = channel.endpoint(self._vertex.id)
        elif ProviderGraphBindings.service is not None:
            prior = getattr(self.run_reference, "data", self.run_reference)
            if prior in (None, "", []) and getattr(self, "run_reference_json", None):
                try:
                    prior = json.loads(self.run_reference_json)
                except (ValueError, TypeError):
                    raise ValueError("invalid_prior_run_json") from None
            run_id = (
                prior.get("run_id")
                if isinstance(prior, dict)
                and str(self.operation) in {"resume", "status", "cancel"}
                else None
            )
            self._saved_endpoint = ProviderGraphBindings.endpoint(
                self, getattr(self, "provider_connection", ""), run_id=run_id
            )
            self.runner_url = self._saved_endpoint[0]
        base = str(self.runner_url).rstrip("/")
        parsed = urlsplit(base)
        if (
            parsed.scheme != "http"
            or parsed.hostname
            not in {"127.0.0.1", "localhost", "::1", "host.docker.internal"}
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("local_runner_url_required")
        if not 1 <= int(self.timeout_seconds) <= 240:
            raise ValueError("timeout_must_be_1_to_240_seconds")
        operation = str(self.operation)
        if operation not in {"fresh", "start", "resume", "status", "cancel"}:
            raise ValueError("invalid_operation")
        if self._bridge_base() and operation not in {"fresh", "start"}:
            raise ValueError("join_bridge_requires_fresh_start")
        structured_task = (
            self.task.data
            if isinstance(self.task, Data) and not isinstance(self.task, Message)
            else self.task
        )
        if isinstance(structured_task, dict) and (
            isinstance(self.task, Data)
            or any(
                key in structured_task for key in ("pr", "operation", "schema_version")
            )
        ):
            from laomedo.github.pull_requests.context import task_text

            task = task_text(structured_task)
        elif isinstance(structured_task, dict):
            task = str(Message(**structured_task).text or "")
        else:
            if self.task is not None and not isinstance(self.task, (str, Message)):
                raise ValueError("pr_context_invalid")
            task = str(getattr(self.task, "text", self.task) or "")
        if operation in {"fresh", "start", "resume"} and not task.strip():
            raise ValueError("task_required")
        model, effort = str(self.model), str(self.effort)
        if operation in {"fresh", "start", "resume"} and (
            not model.strip() or not effort.strip()
        ):
            raise ValueError("model_and_effort_required")
        if operation in {"fresh", "start"}:
            # Imported manual values are not authoritative node settings.
            selected_request_id = getattr(self, "_generated_request_id", None) or str(
                uuid4()
            )
            self._generated_request_id = selected_request_id
            try:
                if str(UUID(selected_request_id)) != selected_request_id:
                    raise ValueError()
            except ValueError:
                raise ValueError("invalid_request_id") from None
            # Blocking fresh is async start followed by read-only polling. A
            # synchronous POST has no identity to reconcile if Stop races its reply.
            endpoint = base + "/v1/runs/async"
            connected = getattr(self, "skill_reference", None)
            refs = (
                []
                if connected in (None, "", [])
                else connected if isinstance(connected, list) else [connected]
            )
            refs = [getattr(ref, "data", ref) for ref in refs]
            if len(refs) > 16:
                raise ValueError("one_to_sixteen_skills_required")
            seen = set()
            for ref in refs:
                if (
                    not isinstance(ref, dict)
                    or not isinstance(ref.get("skill_id"), str)
                    or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", ref["skill_id"])
                    or not isinstance(ref.get("revision_id"), str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", ref["revision_id"])
                    or ref.get("tree_hash") != ref["revision_id"]
                ):
                    raise ValueError("invalid_skill_reference")
                if ref["skill_id"] in seen:
                    raise ValueError("duplicate_skill_id")
                seen.add(ref["skill_id"])
            payload = {
                "task": task,
                "model": model,
                "effort": effort,
                "request_id": selected_request_id,
            }
            if len(refs) == 1:
                payload["skill_ref"] = {
                    key: refs[0][key]
                    for key in ("skill_id", "revision_id", "tree_hash")
                }
            else:
                payload["skill_refs"] = refs
            return self._fresh_route(endpoint, payload, selected_request_id)
        prior = getattr(self.run_reference, "data", self.run_reference)
        if prior in (None, "", []) and getattr(self, "run_reference_json", None):
            try:
                prior = json.loads(self.run_reference_json)
            except (ValueError, TypeError):
                raise ValueError("invalid_prior_run_json") from None
        if not isinstance(prior, dict):
            raise ValueError("prior_run_required")
        run_id = str(prior.get("run_id", ""))
        try:
            if str(UUID(run_id)) != run_id:
                raise ValueError()
        except ValueError:
            raise ValueError("invalid_run_id") from None
        endpoint = base + "/v1/runs/" + run_id
        self._reference_run_id = run_id
        self._prior_trace_ref = prior.get("trace_ref")
        if operation == "status":
            return endpoint, None, "GET"
        if operation == "cancel":
            return endpoint + "/cancel", {}, "POST"
        snapshot, thread = prior.get("post_run_hash"), prior.get("thread_id")
        if (
            prior.get("status") != "completed"
            or not isinstance(snapshot, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", snapshot)
            or not isinstance(thread, str)
            or not thread.strip()
        ):
            raise ValueError("completed_snapshot_and_thread_required")
        if prior.get("model") != model or prior.get("effort") != effort:
            raise ValueError("resume_model_effort_mismatch")
        self._reference_thread_id = thread
        return (
            endpoint + "/resume",
            {
                "task": task,
                "model": model,
                "effort": effort,
                "expected_post_run_hash": snapshot,
                "expected_thread_id": thread,
            },
            "POST",
        )

    def _bridge_base(self):
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        if (
            self._isolated_channel() is not None
            or ProviderGraphBindings.service is not None
        ):
            return ""
        self._validate_adapter()
        # Provider configuration must not redirect unrelated lifecycle
        # operations. Stop handling during a fresh/start invocation still uses
        # the bridge so its in-flight request can be reconciled correctly.
        if not self.supports_join_bridge or str(self.operation) not in {
            "fresh",
            "start",
        }:
            return ""
        base = str(
            os.environ.get(self.bridge_url_env, getattr(self, "bridge_url", "")) or ""
        ).rstrip("/")
        if not base:
            return ""
        parsed = urlsplit(base)
        if (
            parsed.scheme != "http"
            or parsed.hostname
            not in {"127.0.0.1", "localhost", "::1", "host.docker.internal"}
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("local_bridge_url_required")
        return base

    def _fresh_route(self, endpoint, payload, client_request_id):
        bridge = self._bridge_base()
        if not bridge:
            return endpoint, payload, "POST"
        graph = getattr(self, "graph", None)
        vertex = getattr(self, "_vertex", None)
        flow_id = getattr(graph, "flow_id", None)
        graph_run_id = getattr(graph, "run_id", None)
        stage_id = getattr(vertex, "id", None)
        if (
            not isinstance(flow_id, str)
            or not flow_id
            or not isinstance(graph_run_id, str)
            or not graph_run_id
            or not isinstance(stage_id, str)
            or not stage_id
        ):
            raise ValueError("join_bridge_execution_identity_unavailable")
        return (
            bridge + "/v1/invocations",
            {
                "client_request_id": client_request_id,
                "flow_id": flow_id,
                "graph_run_id": graph_run_id,
                "stage_id": stage_id,
                "runner_body": {
                    key: value for key, value in payload.items() if key != "request_id"
                },
            },
            "POST",
        )

    def _token_file_path(self):
        if self._bridge_base():
            return os.environ.get(
                self.bridge_token_env, "/run/secrets/laomedo-bridge-token"
            )
        return self._runner_token_file_path()

    def _runner_token_file_path(self):
        """Activity always polls the runner, even when dispatch uses a bridge."""
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        if ProviderGraphBindings.service is not None:
            endpoint = getattr(self, "_saved_endpoint", None)
            if endpoint is None:
                raise ValueError("provider_connection_required")
            return endpoint[1]
        return os.environ.get(self.runner_token_env, self.runner_token_default)

    def _token(self):
        if self._isolated_channel() is not None:
            return "isolated-graph-pipe"
        try:
            token = Path(self._token_file_path()).read_text(encoding="utf-8").strip()
        except OSError:
            raise RuntimeError("runner_api_token_file_unavailable") from None
        if not token:
            raise RuntimeError("runner_api_token_file_empty")
        return token

    def _stop_http(self, endpoint, payload, method, token):
        req = request.Request(
            endpoint,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + token,
            },
            method=method,
        )
        try:
            opener = _HTTP.open
            with opener(req, timeout=10) as response:
                value = json.load(response)
        except error.HTTPError as exc:
            if method == "GET" and exc.code == 404:
                return None
            raise RuntimeError("stop_runner_http_error") from None
        except (error.URLError, TimeoutError, OSError, ValueError, TypeError):
            raise RuntimeError("stop_runner_transport_unknown") from None
        if not isinstance(value, dict):
            raise RuntimeError("stop_runner_invalid_response")
        return value

    def _cancel_after_ui_stop(self, base, request_id, expected_hash):
        """Resolve a stopped invocation without a second POST or guessed run ID."""
        try:
            token = self._token()
            deadline = time.monotonic() + min(240, max(10, int(self.timeout_seconds)))
            run_id = None
            status = None
            while time.monotonic() < deadline:
                candidate = self._stop_http(
                    base + "/v1/requests/" + request_id, None, "GET", token
                )
                if candidate is None:
                    time.sleep(0.2)
                    continue
                if (
                    candidate.get("client_request_id") != request_id
                    or candidate.get("request_hash") != expected_hash
                ):
                    raise RuntimeError("stop_request_binding_conflict")
                run_id, status = candidate.get("run_id"), candidate.get("status")
                if not isinstance(run_id, str) or str(UUID(run_id)) != run_id:
                    raise RuntimeError("stop_runner_identity_unknown")
                if self._active_run_id and self._active_run_id != run_id:
                    raise RuntimeError("stop_runner_identity_conflict")
                break
            if run_id is None:
                raise RuntimeError("stop_runner_identity_unknown")
            self._active_run_id = run_id
            if _terminal_record(candidate):
                self.status = f"Laomedo run {run_id}: already {status}; no cancel sent"
                return
            if status not in {"prepared", "running"}:
                raise RuntimeError("stop_runner_status_unknown")
            self._stop_http(base + "/v1/runs/" + run_id + "/cancel", {}, "POST", token)
            self.status = f"Laomedo run {run_id}: cancel requested; outcome unknown"
            while time.monotonic() < deadline:
                current = self._stop_http(
                    base + "/v1/runs/" + run_id, None, "GET", token
                )
                if current is None or current.get("run_id") != run_id:
                    raise RuntimeError("stop_runner_status_unknown")
                if _terminal_record(current):
                    confirmed = (
                        current.get("status") == "cancelled"
                        and current.get("cancel_confirmed") is True
                    )
                    self.status = (
                        f"Laomedo run {run_id}: cancellation confirmed"
                        if confirmed
                        else f"Laomedo run {run_id}: {current.get('status')}; "
                        "cancellation unconfirmed"
                    )
                    return
                time.sleep(0.2)
            raise RuntimeError("stop_runner_result_pending")
        except (RuntimeError, ValueError) as exc:
            self.status = f"Laomedo Stop: {exc}; remote outcome unknown"

    def _cancel_after_ui_stop_bridge(self, base, client_request_id):
        """Persist Stop by client UUID even before the first bridge reply."""
        try:
            token = self._token()
            self._stop_http(
                base + "/v1/requests/" + client_request_id + "/cancel",
                {},
                "POST",
                token,
            )
            deadline = time.monotonic() + min(240, max(10, int(self.timeout_seconds)))
            while time.monotonic() < deadline:
                current = self._stop_http(
                    base + "/v1/requests/" + client_request_id, None, "GET", token
                )
                if current is None:
                    time.sleep(0.2)
                    continue
                if current.get("client_request_id") != client_request_id:
                    raise RuntimeError("stop_request_binding_conflict")
                status = current.get("status")
                if status == "cancelled" and current.get("cancel_confirmed") is True:
                    self.status = "Laomedo Stop: native cancellation confirmed"
                    return
                if status == "cancelled" and current.get("run_id") is None:
                    self.status = "Laomedo Stop: cancelled before runner dispatch"
                    return
                if _terminal_record(current):
                    self.status = (
                        f"Laomedo Stop: runner {status}; cancellation unconfirmed"
                    )
                    return
                time.sleep(0.2)
            raise RuntimeError("stop_runner_result_pending")
        except (RuntimeError, ValueError) as exc:
            self.status = f"Laomedo Stop: {exc}; remote outcome unknown"

    def _request_headers(self, endpoint, method):
        """Return trusted adapter-specific headers for the runner request."""
        return {}

    def _http(self, endpoint, payload, method):
        self._validate_adapter()
        token = self._token()
        req = request.Request(
            endpoint,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + token,
                **self._request_headers(endpoint, method),
            },
            method=method,
        )
        try:
            opener = _HTTP.open
            with opener(req, timeout=int(self.timeout_seconds)) as response:
                result = json.load(response)
        except error.HTTPError as exc:
            diagnostics = RunnerDiagnostics.from_payload(
                {"stage": "runner_http"}, http_status=exc.code
            ).to_payload()
            try:
                result = json.load(exc)
            except (ValueError, TypeError):
                raise RunnerRequestError(
                    "runner_invalid_error_response", diagnostics
                ) from None
            if not isinstance(result, dict):
                raise RunnerRequestError(
                    "runner_invalid_error_response", diagnostics
                ) from None
            diagnostics = RunnerDiagnostics.from_payload(
                {
                    **diagnostics,
                    **(
                        result.get("runner_diagnostics")
                        if isinstance(result.get("runner_diagnostics"), dict)
                        else {}
                    ),
                },
                http_status=exc.code,
            ).to_payload()
            result["runner_diagnostics"] = diagnostics
            if self._reference_run_id and result.get("run_id") not in (
                None,
                self._reference_run_id,
            ):
                raise RuntimeError("runner_response_identity_mismatch") from None
            if not (
                self.operation == "cancel"
                and result.get("run_id")
                and result.get("status")
                in {"completed", "cancelled", "failed", "timeout"}
            ):
                if result.get("run_id") or self._reference_run_id:
                    if not result.get("run_id"):
                        # This is a request refusal, not a failed new turn on
                        # the previously completed run.
                        result["run_id"] = self._reference_run_id
                        result["status"] = "unknown"
                        if exc.code >= 500:
                            reported_code = RunnerDiagnostics.safe_code(
                                result.get("error_category"), _ROUTABLE_ERRORS
                            )
                            if reported_code:
                                diagnostics["runner_code"] = reported_code
                            result["error_category"] = "runner_runtime_unknown"
                    result.setdefault("status", "unknown")
                    result.setdefault("raw_event_ref", self._prior_trace_ref)
                    raise RunnerResultError(self._run_reference(result)) from None
                # A complete pre-dispatch refusal has no run identity. Expose
                # only a fixed public code, never arbitrary server error text.
                category = result.get("error_category")
                code = (
                    RunnerDiagnostics.safe_code(category, _ROUTABLE_ERRORS)
                    if exc.code < 500
                    else None
                )
                if RunnerDiagnostics.safe_code(category, _ROUTABLE_ERRORS):
                    diagnostics["runner_code"] = RunnerDiagnostics.safe_code(
                        category, _ROUTABLE_ERRORS
                    )
                code = code or (
                    "runner_dispatch_refused"
                    if 400 <= exc.code < 500
                    else "runner_runtime_unknown"
                )
                raise RunnerRequestError(code, diagnostics) from None
        except (error.URLError, TimeoutError, OSError):
            if self._reference_run_id:
                reference = self._run_reference(
                    {
                        "run_id": self._reference_run_id,
                        "status": "unknown",
                        "raw_event_ref": self._prior_trace_ref,
                        "error_category": "runner_transport_failed",
                    }
                )
                raise RunnerResultError(
                    reference,
                    f"runner_transport_failed; Laomedo run {self._reference_run_id}; "
                    "remote execution may still be active",
                ) from None
            if self.operation == "start":
                raise RuntimeError(
                    "runner_transport_failed; start outcome unknown; "
                    "check status for request_id before starting again: "
                    + str(payload.get("request_id"))
                ) from None
            raise RuntimeError(
                "runner_transport_failed; remote execution may still be active"
            ) from None
        except (ValueError, TypeError):
            raise RuntimeError("runner_invalid_response") from None
        if not isinstance(result, dict) or not result.get("run_id"):
            raise RuntimeError("runner_invalid_response")
        if self._reference_run_id and result["run_id"] != self._reference_run_id:
            raise RuntimeError("runner_response_identity_mismatch")
        if (
            self.operation == "resume"
            and result.get("status") == "completed"
            and result.get("thread_id") != self._reference_thread_id
        ):
            raise RuntimeError("runner_response_thread_mismatch")
        if self.operation in {"fresh", "start"}:
            if result.get("client_request_id") != self._stop_request_id:
                raise RuntimeError("runner_request_identity_mismatch")
            self._active_run_id = result["run_id"]
            capture = getattr(self, "_activity_capture", None)
            if capture is not None:
                capture.bind(
                    result["run_id"], result.get("activity_initial_attempt_id")
                )
        self._last_reference = self._run_reference(result)
        if self.operation == "fresh":
            deadline = time.monotonic() + int(self.timeout_seconds)
            read_failures = 0
            while not _terminal_record(result) and not self._stop_requested:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "runner_wait_deadline; remote execution may still be active"
                    )
                time.sleep(0.2)
                try:
                    opener = _HTTP.open
                    with opener(
                        request.Request(
                            (self._bridge_base() or str(self.runner_url).rstrip("/"))
                            + "/v1/runs/"
                            + result["run_id"],
                            headers={"Authorization": "Bearer " + token},
                            method="GET",
                        ),
                        timeout=min(10, max(0.1, deadline - time.monotonic())),
                    ) as response:
                        result = json.load(response)
                except error.HTTPError:
                    raise RuntimeError(
                        "runner_status_unknown; remote execution may still be active"
                    ) from None
                except (error.URLError, TimeoutError, OSError):
                    # Retry only reads of the already-bound run. Never repeat
                    # dispatch or another effect after a transport interruption.
                    read_failures += 1
                    if read_failures >= 3 or time.monotonic() >= deadline:
                        raise RuntimeError(
                            "runner_status_unknown; remote execution may still be active"
                        ) from None
                    continue
                except (ValueError, TypeError):
                    raise RuntimeError(
                        "runner_status_unknown; remote execution may still be active"
                    ) from None
                if (
                    not isinstance(result, dict)
                    or result.get("run_id") != self._active_run_id
                ):
                    raise RuntimeError("runner_status_identity_mismatch")
                read_failures = 0
                self._last_reference = self._run_reference(result)
        if (
            self.operation in {"fresh", "resume"}
            and not self._stop_requested
            and result.get("status") != "completed"
        ):
            raise RunnerResultError(self._run_reference(result))
        return self._run_reference(result)

    def _run_reference(self, result):
        """Project retained runner evidence through the canonical graph contract."""
        reference = AgentRunReference.from_runner_status(
            result, provider=self.provider_id
        ).to_payload()
        diagnostics = RunnerDiagnostics.from_payload(
            result.get("runner_diagnostics")
        ).to_payload()
        if diagnostics:
            reference["runner_diagnostics"] = diagnostics
        return reference

    async def _result(self):
        if getattr(self, "_dispatch_task", None) is None:
            from laomedo.integrations.langflow.provider_connections.bindings import (
                ProviderGraphBindings,
            )

            prepared = (
                await asyncio.to_thread(self._prepare)
                if ProviderGraphBindings.service is not None
                else self._prepare()
            )
            if self.operation in {"fresh", "start", "resume"}:
                connected = getattr(self, "mcp_tools", None)
                if connected:
                    from laomedo.agents.mcp.registry import McpRegistry
                    from laomedo.integrations.langflow.mcp import LangflowMcpTool

                    selected = connected if isinstance(connected, list) else [connected]
                    flattened = []
                    for item in selected:
                        flattened.extend(item if isinstance(item, list) else [item])
                    registry = McpRegistry.current()
                    registration = await registry.register(
                        [LangflowMcpTool(tool) for tool in flattened]
                    )
                    self._mcp_registration_id = registration.registration_id
                    self._mcp_registry = registry
                    target = prepared[1].get("runner_body", prepared[1])
                    target["mcp_manifest"] = registration.manifest.model_dump(
                        mode="json"
                    )
                    target["mcp_registration"] = str(registration.registration_id)
            if self.operation in {"fresh", "start"}:
                payload = prepared[1]
                if self._bridge_base():
                    self._stop_request_id = payload["client_request_id"]
                    canonical = payload["runner_body"]
                else:
                    self._stop_request_id = payload["request_id"]
                    canonical = {
                        key: value
                        for key, value in payload.items()
                        if key != "request_id"
                    }
                self._stop_request_hash = getattr(
                    self, "_verified_expected_request_hash", None
                ) or (
                    "sha256:"
                    + hashlib.sha256(
                        json.dumps(
                            McpAccess.semantic_request(canonical),
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=False,
                        ).encode("utf-8")
                    ).hexdigest()
                )
            from laomedo.agents.activity.utils import dispatch_with_capture

            self._dispatch_task = asyncio.create_task(
                asyncio.to_thread(dispatch_with_capture, self, prepared)
            )
        try:
            # Shield the HTTP call so the same request identity can be reconciled.
            result = await asyncio.shield(self._dispatch_task)
        except asyncio.CancelledError:
            if getattr(self, "_mcp_registration_id", None):
                self._mcp_registry.release(self._mcp_registration_id)
            self._stop_requested = True
            if self._stop_request_id and self._cancel_task is None:
                bridge = self._bridge_base()
                if bridge:
                    self._cancel_task = asyncio.create_task(
                        asyncio.to_thread(
                            self._cancel_after_ui_stop_bridge,
                            bridge,
                            self._stop_request_id,
                        )
                    )
                else:
                    base = str(self.runner_url).rstrip("/")
                    self._cancel_task = asyncio.create_task(
                        asyncio.to_thread(
                            self._cancel_after_ui_stop,
                            base,
                            self._stop_request_id,
                            self._stop_request_hash,
                        )
                    )
                _STOP_TASKS.add(self._cancel_task)
                self._cancel_task.add_done_callback(_STOP_TASKS.discard)
            self.status = "Laomedo Stop requested; remote outcome unknown"
            raise
        finally:
            if getattr(self, "_mcp_registration_id", None):
                self._mcp_registry.release_unclaimed(self._mcp_registration_id)
        self.status = f"Laomedo run {result['run_id']}: {result['status']}"
        return result
