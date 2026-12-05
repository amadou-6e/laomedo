"""Run inside the pinned Langflow image; all runner traffic is synthetic."""

from laomedo.agents.activity.models import CaptureIdentity
from laomedo.agents.activity.models import ActivityInvocation

import asyncio
from copy import deepcopy
import importlib.util
import io
import json
import os
import sys
import threading
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import PropertyMock
from urllib import error

MODULE_PATH = Path(__file__).resolve().parents[2] / "components/laomedo/codex_agent.py"
spec = importlib.util.spec_from_file_location("codex_agent", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
from laomedo.agents.interface.langflow import component as shared_module

skill_spec = importlib.util.spec_from_file_location(
    "skill_component", MODULE_PATH.with_name("skill.py")
)
skill_module = importlib.util.module_from_spec(skill_spec)
sys.modules[skill_spec.name] = skill_module
skill_spec.loader.exec_module(skill_module)


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


RUN = "aeb54b12-3ca7-43a7-97b3-762dadc94721"
HASH = "sha256:" + "a" * 64


def component(**values):
    node = module.LaomedoCodexAgent()
    for key, value in {
        "task": "Read fixture",
        "operation": "fresh",
        "skill_id": "fixture",
        "revision_id": HASH,
        "model": "gpt-6-luna",
        "effort": "low",
        "runner_url": "http://host.docker.internal:8765",
        "timeout_seconds": 210,
        "run_reference": None,
        **values,
    }.items():
        setattr(node, key, value)
    node._pre_run_setup()
    # Deterministic internal allocation for synthetic runner receipts, not an
    # editable request-ID override. Production always allocates this itself.
    if values.get("request_id") == RUN:
        node._generated_request_id = RUN
    if "skill_reference" not in values:
        node.skill_reference = shared_module.Data(
            data={
                "skill_id": node.skill_id,
                "revision_id": node.revision_id,
                "tree_hash": node.revision_id,
            }
        )
    return node


def result(**changes):
    return {
        "run_id": RUN,
        "status": "completed",
        "answer": "amber 3",
        "thread_id": "native-thread",
        "post_run_hash": HASH,
        "requested_model": "gpt-6-luna",
        "requested_effort": "low",
        "skill": {"revision_id": HASH, "use_evidence": "offered"},
        "raw_event_ref": f"laomedo:run:{RUN}:events",
        **changes,
    }


class CodexComponentTests(unittest.IsolatedAsyncioTestCase):
    def test_initial_connection_visibility_matches_provider_service(self):
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        for service, visible in ((None, False), (object(), True)):
            with (
                self.subTest(configured=visible),
                patch.object(ProviderGraphBindings, "service", service),
            ):
                node = module.LaomedoCodexAgent().to_frontend_node()
                field = node["data"]["node"]["template"]["provider_connection"]
                self.assertEqual(field["show"], visible)
                self.assertTrue(field["advanced"])

    def test_bridge_activity_capture_uses_runner_token(self):
        from laomedo.agents.activity.capture import ActivityCapture as RunnerCapture

        with tempfile.TemporaryDirectory() as folder:
            runner_path = Path(folder) / "runner-token"
            bridge_path = Path(folder) / "bridge-token"
            runner_path.write_text("internal-runner-control")
            bridge_path.write_text("internal-bridge-control")
            node = component(bridge_url="http://localhost:8766")
            with (
                patch.dict(
                    os.environ,
                    {
                        "LAOMEDO_RUNNER_TOKEN_FILE": str(runner_path),
                        "LAOMEDO_BRIDGE_TOKEN_FILE": str(bridge_path),
                    },
                ),
                patch(
                    "laomedo.agents.activity.capture.capture_for",
                    return_value=ActivityInvocation.model_construct(
                        store=object(), invocation_id="internal"
                    ),
                ),
            ):
                capture = RunnerCapture(node)
                self.assertEqual(node._token_file_path(), str(bridge_path))
                self.assertEqual(node._runner_token_file_path(), str(runner_path))
                self.assertEqual(capture.token, runner_path.read_text())
                self.assertEqual(capture.base, node.runner_url)

    def test_static_output_requirements_reach_request_and_reject_conflicts(self):
        from laomedo.agents.interface.output.utils import requirements
        from lfx.schema import Data

        pin = requirements(
            {
                "schema_version": 1,
                "fields": [
                    {
                        "name": "action",
                        "type": "string",
                        "required": True,
                        "checks": {"enum": ["modify"]},
                    }
                ],
            }
        )
        node = component(output_requirements_json=json.dumps(pin), output_retries=1)
        body = node._prepare()[1]
        self.assertEqual(body["output_requirements"], pin)
        self.assertEqual(body["output_retries"], 1)
        node.output_requirements = Data(data=pin)
        self.assertEqual(node._prepare()[1]["output_requirements"], pin)
        other = requirements({"schema_version": 1, "fields": []})
        node.output_requirements = Data(data=other)
        with self.assertRaisesRegex(ValueError, "conflicting_output_requirements"):
            node._prepare()
        node.output_requirements = None
        for bad in [
            "{",
            json.dumps({**pin, "requirements_revision": "sha256:" + "0" * 64}),
        ]:
            node.output_requirements_json = bad
            with self.assertRaisesRegex(
                ValueError, "invalid_static_output_requirements"
            ):
                node._prepare()

    async def test_predispatch_refusal_retains_safe_reason_without_inventing_run(self):
        for status, category, expected in (
            (
                400,
                "experiment_request_binding_denied",
                "experiment_request_binding_denied",
            ),
            (401, "SECRET token https://private", "runner_dispatch_refused"),
            (401, "unauthorized", "unauthorized"),
            (400, "future_runner_failure_v2", "future_runner_failure_v2"),
            (400, "ghp_private_value", "runner_dispatch_refused"),
            (400, "my_secret_password", "runner_dispatch_refused"),
            (500, "future_runner_failure_v2", "runner_runtime_unknown"),
            (500, "experiment_request_binding_denied", "runner_runtime_unknown"),
            (500, "SECRET token https://private", "runner_runtime_unknown"),
        ):
            node = component(request_id=RUN)
            body = {
                "status": "failed",
                "error_category": category,
                "runner_diagnostics": {
                    "diagnostic_id": RUN,
                    "http_status": 499,
                    "stage": "runner_request",
                    "failure_kind": "os_error",
                    "errno": 13,
                    "private": "SECRET",
                },
            }
            with (
                self.subTest(status=status),
                patch.object(node, "_token", return_value="synthetic"),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    side_effect=error.HTTPError(
                        "http://localhost",
                        status,
                        "failure",
                        {},
                        Response(json.dumps(body).encode()),
                    ),
                ) as http,
            ):
                output = (await node.submission_output()).data
            self.assertEqual(output["error_category"], expected)
            details = output["run_reference"]["runner_diagnostics"]
            self.assertEqual(details["http_status"], status)
            self.assertEqual(details["diagnostic_id"], RUN)
            self.assertEqual(details["errno"], 13)
            self.assertNotIn("private", details)
            if status == 500 and category == "future_runner_failure_v2":
                self.assertEqual(details["runner_code"], category)
            self.assertIsNone(output["run_reference"]["run_id"])
            self.assertEqual(output["run_reference"]["request_id"], RUN)
            self.assertIs(output["evidence_complete"], False)
            self.assertNotIn("SECRET", json.dumps(output))
            self.assertEqual(http.call_count, 1)

    def test_reference_5xx_preserves_admitted_host_code_and_uncertain_outcome(self):
        node = component()
        node._reference_run_id = RUN
        node._prior_trace_ref = None
        body = {
            "status": "failed",
            "error_category": "private raw exception",
            "runner_diagnostics": {
                "diagnostic_id": RUN,
                "runner_code": "invalid_runner_api_token",
            },
        }
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                side_effect=error.HTTPError(
                    "http://localhost",
                    502,
                    "failure",
                    {},
                    Response(json.dumps(body).encode()),
                ),
            ) as http,
        ):
            with self.assertRaises(shared_module.RunnerResultError) as failure:
                node._http("http://localhost/v1/runs/" + RUN, None, "GET")
        reference = failure.exception.run_reference
        self.assertEqual(reference["error_category"], "runner_runtime_unknown")
        self.assertEqual(reference["status"], "unknown")
        self.assertEqual(
            reference["runner_diagnostics"]["runner_code"], "invalid_runner_api_token"
        )
        self.assertEqual(reference["runner_diagnostics"]["http_status"], 502)
        self.assertNotIn("private", json.dumps(reference))
        self.assertEqual(http.call_count, 1)

    async def test_submission_separates_reported_outcome_from_executor_and_evidence(
        self,
    ):
        for report, expected in [
            ("success", "success"),
            ("failure", "failure"),
            (None, "unknown"),
            ({"invalid": True}, "unknown"),
        ]:
            node = component(request_id=RUN)
            answer = json.dumps({"task_outcome": report, "summary": "fixture"})
            native = result(
                answer=answer,
                client_request_id=RUN,
                invocation_id="invocation-fixture",
                trace_id="trace-fixture",
                requirements_revision=HASH,
                precheck={"installed": True, "call_count": 0},
                evidence_complete=False,
                completion_basis="process_exit",
            )
            with (
                self.subTest(report=report),
                patch.object(node, "_token", return_value="synthetic"),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    return_value=Response(json.dumps(native).encode()),
                ),
            ):
                output = (await node.submission_output()).data
            self.assertEqual(output["task_outcome"], expected)
            self.assertEqual(output["executor_status"], "completed")
            self.assertIs(output["evidence_complete"], False)
            self.assertEqual(output["submission"]["summary"], "fixture")
            self.assertEqual(
                output["run_reference"]["invocation_id"], "invocation-fixture"
            )
            self.assertEqual(output["run_reference"]["trace_id"], "trace-fixture")
            self.assertEqual(output["requirements_revision"], HASH)
            self.assertEqual(output["precheck"], {"installed": True, "call_count": 0})

    async def test_submission_does_not_infer_success_from_exit_or_prose(self):
        for answer in ("All done", "[]", "not JSON", None):
            node = component(request_id=RUN)
            with (
                self.subTest(answer=answer),
                patch.object(node, "_token", return_value="synthetic"),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    return_value=Response(
                        json.dumps(
                            result(answer=answer, client_request_id=RUN)
                        ).encode()
                    ),
                ),
            ):
                output = (await node.submission_output()).data
            self.assertEqual(output["task_outcome"], "unknown")
            self.assertEqual(output["evidence_complete"], "unknown")
            self.assertIsNone(output["submission"])
            self.assertIsNone(output["requirements_revision"])
            self.assertEqual(
                output["precheck"], {"installed": "unknown", "call_count": "unknown"}
            )

    async def test_submission_routes_terminal_interruptions_with_partial_trace(self):
        for status in ("failed", "timeout", "cancelled", "interrupted", "unknown"):
            node = component(request_id=RUN)
            native = result(
                status=status,
                client_request_id=RUN,
                attempt_finished=True,
                evidence_complete=False,
                post_run_hash=None,
                output_ref=None,
                answer=json.dumps({"task_outcome": "success", "summary": "partial"}),
            )
            with (
                self.subTest(status=status),
                patch.object(node, "_token", return_value="synthetic"),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    return_value=Response(json.dumps(native).encode()),
                ) as http,
            ):
                output = (await node.submission_output()).data
            self.assertEqual(output["executor_status"], status)
            self.assertEqual(output["task_outcome"], "unknown")
            self.assertEqual(output["submission"]["summary"], "partial")
            self.assertEqual(
                output["run_reference"]["trace_ref"], f"laomedo:run:{RUN}:events"
            )
            self.assertIsNone(output["run_reference"]["artifact_ref"])
            self.assertEqual(http.call_count, 1)

    async def test_submission_poll_disconnect_retains_last_bound_partial_evidence(self):
        node = component(request_id=RUN)
        native = result(
            status="running",
            client_request_id=RUN,
            answer="partial text",
            output_ref="unready",
            invocation_id="invocation-fixture",
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                side_effect=[
                    Response(json.dumps(native).encode()),
                    *[TimeoutError("SECRET private-path") for _ in range(3)],
                ],
            ) as http,
        ):
            output = (await node.submission_output()).data
        self.assertEqual(output["executor_status"], "unknown")
        self.assertEqual(output["answer"], "partial text")
        self.assertEqual(output["run_reference"]["run_id"], RUN)
        self.assertEqual(output["run_reference"]["invocation_id"], "invocation-fixture")
        self.assertEqual(
            output["run_reference"]["trace_ref"], f"laomedo:run:{RUN}:events"
        )
        self.assertIsNone(output["run_reference"]["artifact_ref"])
        self.assertNotIn("SECRET", json.dumps(output))
        self.assertEqual(http.call_count, 4)

    async def test_status_read_recovers_without_redispatch_or_losing_binding(self):
        node = component(request_id=RUN)
        running = result(status="running", client_request_id=RUN, answer=None)
        completed = result(
            client_request_id=RUN,
            answer='{"task_outcome":"success"}',
            requirements_revision=HASH,
            evidence_complete=True,
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(shared_module.time, "sleep"),
            patch.object(
                shared_module._HTTP,
                "open",
                side_effect=[
                    Response(json.dumps(running).encode()),
                    TimeoutError("SECRET"),
                    Response(json.dumps(completed).encode()),
                ],
            ) as http,
        ):
            output = (await node.submission_output()).data
        self.assertEqual(output["executor_status"], "completed")
        self.assertEqual(output["requirements_revision"], HASH)
        self.assertIs(output["evidence_complete"], True)
        self.assertEqual(
            [call.args[0].method for call in http.call_args_list],
            ["POST", "GET", "GET"],
        )
        self.assertEqual(
            {call.args[0].full_url for call in http.call_args_list[1:]},
            {"http://host.docker.internal:8765/v1/runs/" + RUN},
        )
        self.assertNotIn("SECRET", json.dumps(output))

    async def test_submission_lost_start_ack_keeps_request_without_inventing_run(self):
        node = component(request_id=RUN)
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP, "open", side_effect=TimeoutError("SECRET")
            ) as http,
        ):
            output = (await node.submission_output()).data
        self.assertEqual(output["task_outcome"], "unknown")
        self.assertEqual(output["executor_status"], "unknown")
        self.assertEqual(output["run_reference"]["request_id"], RUN)
        self.assertIsNone(output["run_reference"]["run_id"])
        self.assertNotIn("SECRET", json.dumps(output))
        self.assertEqual(http.call_count, 1)

    async def test_submission_known_http_failure_routes_but_legacy_port_still_raises(
        self,
    ):
        node = component(request_id=RUN)
        native = result(
            status="timeout",
            client_request_id=RUN,
            answer=None,
            output_ref=None,
            error_category="turn_timeout",
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                side_effect=error.HTTPError(
                    "http://localhost",
                    502,
                    "failure",
                    {},
                    Response(json.dumps(native).encode()),
                ),
            ) as http,
        ):
            output = (await node.submission_output()).data
            with self.assertRaises(shared_module.RunnerResultError):
                await node.run_output()
        self.assertEqual(output["executor_status"], "timeout")
        self.assertEqual(output["error_category"], "turn_timeout")
        self.assertEqual(output["run_reference"]["run_id"], RUN)
        self.assertEqual(http.call_count, 1)

    async def test_submission_invalid_inputs_refuse_before_dispatch(self):
        with patch.object(shared_module._HTTP, "open") as http:
            with self.assertRaisesRegex(ValueError, "task_required"):
                await component(task=" ").submission_output()
            http.assert_not_called()

    async def test_submission_refuses_unbound_http_error_identity(self):
        node = component(request_id=RUN)
        native = result(
            status="failed",
            run_id="foreign-run",
            client_request_id="foreign-request",
            raw_event_ref="foreign-trace",
            answer='{"task_outcome":"success"}',
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                side_effect=error.HTTPError(
                    "http://localhost",
                    502,
                    "failure",
                    {},
                    Response(json.dumps(native).encode()),
                ),
            ),
        ):
            output = (await node.submission_output()).data
        self.assertEqual(output["executor_status"], "unknown")
        self.assertIsNone(output["run_reference"]["run_id"])
        self.assertEqual(output["run_reference"]["request_id"], RUN)
        self.assertEqual(output["error_category"], "runner_request_identity_mismatch")
        self.assertNotIn("foreign", json.dumps(output))

    async def test_submission_does_not_echo_unstructured_error_category(self):
        for category in ({"secret": "NOT_A_PUBLIC_CODE"}, [], False, 99):
            node = component(request_id=RUN)
            native = result(
                status="failed",
                client_request_id=RUN,
                answer=None,
                error_category=category,
            )
            with (
                self.subTest(category=category),
                patch.object(node, "_token", return_value="synthetic"),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    return_value=Response(json.dumps(native).encode()),
                ),
            ):
                output = (await node.submission_output()).data
            self.assertEqual(output["error_category"], "runner_runtime_unknown")
            self.assertNotIn("NOT_A_PUBLIC_CODE", json.dumps(output))

    async def test_all_three_outputs_share_dispatch(self):
        node = component(request_id=RUN)
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                return_value=Response(
                    json.dumps(result(client_request_id=RUN)).encode()
                ),
            ) as http,
        ):
            answer, run, submission = await asyncio.gather(
                node.answer_output(), node.run_output(), node.submission_output()
            )
        self.assertEqual(answer.text, "amber 3")
        self.assertEqual(run.data["run_id"], submission.data["run_reference"]["run_id"])
        self.assertEqual(http.call_count, 1)

    def test_concrete_codex_adapter_refuses_subclass_before_provider_contact(self):
        adapter = type("UnsupportedAdapter", (module.LaomedoCodexAgent,), {})
        node = adapter()
        with patch.object(shared_module._HTTP, "open") as http:
            for action in (
                node._pre_run_setup,
                node._bridge_base,
                node._prepare,
                lambda: node._model_catalog({}),
                lambda: node._http("http://localhost", {}, "POST"),
            ):
                with self.assertRaisesRegex(
                    ValueError, "agent_component_migration_required"
                ):
                    action()
            http.assert_not_called()

    async def test_finished_unknown_stops_fresh_polling_without_success(self):
        node = component(request_id=RUN)
        replies = [
            result(status="prepared", client_request_id=RUN),
            result(
                status="unknown",
                attempt_finished=True,
                snapshot_ready=False,
                answer=None,
                post_run_hash=None,
                client_request_id=RUN,
                error_category="outstanding_command_completion_unknown",
            ),
        ]
        calls = []

        def opened(req, **_kwargs):
            calls.append(req.get_method())
            self.assertLessEqual(len(calls), 2)
            return Response(json.dumps(replies.pop(0)).encode())

        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(shared_module._HTTP, "open", side_effect=opened),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "outstanding_command_completion_unknown"
            ):
                await node.run_output()
        self.assertEqual(calls, ["POST", "GET"])

    async def test_unknown_without_finished_marker_keeps_polling(self):
        node = component(request_id=RUN)
        replies = [
            result(status="prepared", client_request_id=RUN),
            result(status="unknown", attempt_finished=False, client_request_id=RUN),
            result(client_request_id=RUN),
        ]
        calls = []

        def opened(req, **_kwargs):
            calls.append(req.get_method())
            self.assertLessEqual(len(calls), 3)
            return Response(json.dumps(replies.pop(0)).encode())

        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(shared_module._HTTP, "open", side_effect=opened),
        ):
            output = (await node.run_output()).data
        self.assertEqual(output["status"], "completed")
        self.assertEqual(calls, ["POST", "GET", "GET"])

    async def test_stop_does_not_cancel_a_finished_unknown_attempt(self):
        node = component(operation="start", request_id=RUN)
        expected_hash = "sha256:" + "c" * 64
        native = result(
            status="unknown",
            attempt_finished=True,
            client_request_id=RUN,
            request_hash=expected_hash,
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(node, "_stop_http", return_value=native) as http,
        ):
            node._cancel_after_ui_stop(
                "http://host.docker.internal:8765", RUN, expected_hash
            )
        self.assertEqual(http.call_count, 1)
        self.assertIn("no cancel sent", node.status)

    async def test_status_retains_finished_unknown_identity_and_trace(self):
        node = component(operation="status", run_reference={"run_id": RUN})
        value = result(
            status="unknown",
            attempt_finished=True,
            snapshot_ready=False,
            answer=None,
            post_run_hash=None,
            output_ref=None,
            error_category="outstanding_command_completion_unknown",
        )
        with (
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(
                shared_module._HTTP,
                "open",
                return_value=Response(json.dumps(value).encode()),
            ),
        ):
            output = (await node.run_output()).data
        self.assertEqual(output["run_id"], RUN)
        self.assertIs(output["attempt_finished"], True)
        self.assertIs(output["snapshot_ready"], False)
        self.assertEqual(output["trace_ref"], f"laomedo:run:{RUN}:events")
        self.assertIsNone(output["artifact_ref"])

    async def test_opt_in_join_uses_saved_flow_identity_and_polls_bridge(self):
        node = component(bridge_url="http://host.docker.internal:8766")
        node._vertex = SimpleNamespace(id="agent-stage", full_data={})
        native_run = str(__import__("uuid").uuid4())
        calls = []

        def bridge_open(req, timeout):
            calls.append((req.full_url, req.get_method(), req.data))
            if req.full_url.endswith("/v1/invocations"):
                submitted = json.loads(req.data)
                self.assertEqual(submitted["flow_id"], "saved-flow")
                self.assertEqual(submitted["graph_run_id"], "graph-run")
                self.assertEqual(submitted["stage_id"], "agent-stage")
                self.assertEqual(submitted["runner_body"]["task"], "Read fixture")
                value = {
                    "run_id": native_run,
                    "status": "prepared",
                    "client_request_id": submitted["client_request_id"],
                }
            else:
                value = {
                    **result(run_id=native_run),
                    "client_request_id": json.loads(calls[0][2])["client_request_id"],
                }
            return Response(json.dumps(value).encode())

        with (
            patch.object(
                type(node),
                "graph",
                new_callable=PropertyMock,
                return_value=SimpleNamespace(
                    flow_id="saved-flow", run_id="graph-run", edges=[]
                ),
            ),
            patch.object(node, "_token", return_value="synthetic"),
            patch.object(shared_module._HTTP, "open", side_effect=bridge_open),
        ):
            output = (await node.run_output()).data
        self.assertEqual(output["status"], "completed")
        self.assertEqual(output["run_id"], native_run)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1][0].endswith("/v1/runs/" + native_run))

    async def test_cancelled_component_resolves_same_request_without_redispatch(self):
        node = component(operation="start", request_id=RUN)
        entered, release = threading.Event(), threading.Event()

        def blocked_http(*_args):
            entered.set()
            release.wait(timeout=3)
            return {"run_id": RUN, "status": "prepared"}

        with (
            patch.object(node, "_http", side_effect=blocked_http) as post,
            patch.object(node, "_cancel_after_ui_stop") as stop,
        ):
            task = asyncio.create_task(node.run_output())
            for _ in range(100):
                if entered.is_set():
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(entered.is_set())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await node._cancel_task
            release.set()
            await node._dispatch_task
            self.assertEqual(post.call_count, 1)
            self.assertEqual(stop.call_count, 1)
            self.assertEqual(stop.call_args.args[1], RUN)
            self.assertTrue(stop.call_args.args[2].startswith("sha256:"))

    async def test_stop_lookup_cancels_only_matching_nonterminal_run(self):
        node = component(operation="start", request_id=RUN)
        expected_hash = "sha256:" + "c" * 64
        lookup = {
            "client_request_id": RUN,
            "request_hash": expected_hash,
            "run_id": RUN,
            "status": "prepared",
        }
        with patch.object(
            node,
            "_stop_http",
            side_effect=[
                None,
                lookup,
                {"run_id": RUN, "status": "cancelled", "cancel_requested": True},
                {"run_id": RUN, "status": "cancelled", "cancel_confirmed": True},
            ],
        ) as http:
            node._cancel_after_ui_stop(
                "http://host.docker.internal:8765", RUN, expected_hash
            )
        self.assertEqual(http.call_count, 4)
        self.assertEqual(
            http.call_args_list[2].args[0],
            "http://host.docker.internal:8765/v1/runs/" + RUN + "/cancel",
        )
        self.assertIn("cancellation confirmed", node.status)

    async def test_stop_binding_conflict_and_completed_control_send_no_cancel(self):
        node = component(operation="start", request_id=RUN)
        good = "sha256:" + "c" * 64
        bad = {
            "client_request_id": RUN,
            "request_hash": "sha256:" + "d" * 64,
            "run_id": RUN,
            "status": "running",
        }
        with patch.object(node, "_stop_http", return_value=bad) as http:
            node._cancel_after_ui_stop("http://host.docker.internal:8765", RUN, good)
        self.assertEqual(http.call_count, 1)
        self.assertIn("binding_conflict", node.status)
        completed = {
            "client_request_id": RUN,
            "request_hash": good,
            "run_id": RUN,
            "status": "completed",
        }
        with patch.object(node, "_stop_http", return_value=completed) as http:
            node._cancel_after_ui_stop("http://host.docker.internal:8765", RUN, good)
        self.assertEqual(http.call_count, 1)
        self.assertIn("no cancel sent", node.status)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        token = Path(temporary.name) / "api-token"
        token.write_text("test-runner-token", encoding="utf-8")
        environment = patch.dict(os.environ, {"LAOMEDO_RUNNER_TOKEN_FILE": str(token)})
        environment.start()
        self.addCleanup(environment.stop)

    async def test_multiple_skill_inputs_and_repeated_ids(self):
        refs = [
            shared_module.Data(
                data={"skill_id": name, "revision_id": HASH, "tree_hash": HASH}
            )
            for name in ("first", "second")
        ]
        node = component(skill_reference=refs, skill_id="", revision_id="")
        payload = node._prepare()[1]
        self.assertEqual(payload["skill_refs"], [ref.data for ref in refs])
        with self.assertRaisesRegex(ValueError, "duplicate_skill_id"):
            component(
                skill_reference=[refs[0], refs[0]], skill_id="", revision_id=""
            )._prepare()
        self.assertEqual(
            component(skill_reference=refs)._prepare()[1]["skill_refs"],
            [ref.data for ref in refs],
        )

    async def test_skill_node_validates_and_agent_consumes_reference(self):
        skill = skill_module.LaomedoLocalSkill()
        skill.skill_id, skill.revision_id = "fixture", HASH
        ref = skill.skill_output()
        node = component(skill_id="", revision_id="", skill_reference=ref)
        _url, payload, _method = node._prepare()
        self.assertEqual(payload["skill_ref"], ref.data)
        self.assertEqual(
            component(skill_reference=ref, revision_id="sha256:" + "b" * 64)._prepare()[
                1
            ]["skill_ref"],
            ref.data,
        )
        for skill_id, revision in [("../escape", HASH), ("fixture", "latest")]:
            skill.skill_id, skill.revision_id = skill_id, revision
            with self.assertRaises(ValueError):
                skill.skill_output()

    async def test_saved_graph_both_branches_dispatch_once(self):
        from lfx.graph.graph.base import Graph

        root = Path(__file__).resolve().parents[2]
        flow = json.loads(
            (root / "tests/test_agents/test_examples/data/codex.json").read_text()
        )
        graph = Graph.from_payload(flow)
        with patch.object(
            shared_module._HTTP,
            "open",
            side_effect=lambda req, **_kwargs: Response(
                json.dumps(
                    result(client_request_id=json.loads(req.data)["request_id"])
                ).encode()
            ),
        ) as http:
            output = await graph.arun(
                inputs=[{"input_value": "Read fixture"}],
                types=["chat"],
                outputs=["ChatOutput-laomedo", "ChatOutput-run-reference"],
            )
            self.assertEqual(http.call_count, 1)
            self.assertIn("amber 3", str(output))

    async def test_pinned_graph_exposes_run_and_stage_ids_without_flow_id(self):
        from lfx.graph.graph.base import Graph

        root = Path(__file__).resolve().parents[2]
        flow = json.loads(
            (root / "tests/test_agents/test_examples/data/codex.json").read_text()
        )
        observed = []
        fresh_route = shared_module.AgentComponent._fresh_route

        def capture_graph_identity(node, endpoint, payload, request_id):
            endpoint, payload, method = fresh_route(node, endpoint, payload, request_id)
            payload["langflow_probe"] = {
                "run_id": node.graph.run_id,
                "flow_id": node.graph.flow_id,
                "stage_id": node._vertex.id,
            }
            return endpoint, payload, method

        def respond(req, **_kwargs):
            payload = json.loads(req.data)
            probe = payload["langflow_probe"]
            observed.append((probe["run_id"], probe["flow_id"], probe["stage_id"]))
            return Response(
                json.dumps(result(client_request_id=payload["request_id"])).encode()
            )

        with (
            patch.object(
                shared_module.AgentComponent, "_fresh_route", capture_graph_identity
            ),
            patch.object(shared_module._HTTP, "open", side_effect=respond),
        ):
            for _ in range(2):
                await Graph.from_payload(flow).arun(
                    inputs=[{"input_value": "Read fixture"}], types=["chat"]
                )
        self.assertEqual(len(observed), 2)
        self.assertNotEqual(observed[0][0], observed[1][0])
        self.assertEqual(observed[0][1:], observed[1][1:])
        self.assertTrue(observed[0][0])
        self.assertEqual(observed[0][2], "LaomedoCodexAgent-native")
        # Direct Graph.from_payload runs need not have a saved server flow ID.
        self.assertIsNone(observed[0][1])

    async def test_saved_graph_resume_passes_structured_reference(self):
        from lfx.graph.graph.base import Graph

        root = Path(__file__).resolve().parents[2]
        flow = json.loads(
            (root / "tests/test_agents/test_examples/data/codex.json").read_text()
        )
        node = next(
            n for n in flow["data"]["nodes"] if n["data"]["type"] == "LaomedoCodexAgent"
        )
        fields = node["data"]["node"]["template"]
        fields["operation"]["value"] = "resume"
        self.assertFalse(fields["run_reference_json"]["show"])
        self.assertTrue(fields["run_reference_json"]["override_skip"])
        fields["run_reference_json"]["value"] = json.dumps(
            {
                "run_id": RUN,
                "thread_id": "native-thread",
                "status": "completed",
                "post_run_hash": HASH,
                "model": "gpt-6-luna",
                "effort": "low",
            }
        )

        def respond(req, timeout):
            self.assertTrue(req.full_url.endswith(f"/{RUN}/resume"))
            self.assertEqual(json.loads(req.data)["expected_post_run_hash"], HASH)
            return Response(json.dumps(result()).encode())

        with patch.object(shared_module._HTTP, "open", side_effect=respond) as http:
            await Graph.from_payload(flow).arun(
                inputs=[{"input_value": "Read marker"}], types=["chat"]
            )
            self.assertEqual(http.call_count, 1)

    async def test_saved_graph_wires_fresh_run_reference_into_resume(self):
        from lfx.graph.graph.base import Graph

        root = Path(__file__).resolve().parents[2]
        builder_spec = importlib.util.spec_from_file_location(
            "resume_flow_builder", root / "examples/graph.py"
        )
        builder = importlib.util.module_from_spec(builder_spec)
        builder_spec.loader.exec_module(builder)
        flow = json.loads(
            (root / "tests/test_agents/test_examples/data/codex.json").read_text()
        )
        first = next(
            n for n in flow["data"]["nodes"] if n["data"]["type"] == "LaomedoCodexAgent"
        )
        second = deepcopy(first)
        second["id"] = second["data"]["id"] = "LaomedoCodexAgent-resume"
        fields = second["data"]["node"]["template"]
        fields["operation"]["value"] = "resume"
        fields["task"]["value"] = "Continue fixture"
        flow["data"]["nodes"].append(second)
        outputs = [e for e in flow["data"]["edges"] if e["source"] == first["id"]]
        flow["data"]["edges"] = [e for e in flow["data"]["edges"] if e not in outputs]
        by_id = {n["id"]: n for n in flow["data"]["nodes"]}
        for old in outputs:
            flow["data"]["edges"].append(
                builder.edge(
                    second,
                    old["data"]["sourceHandle"]["name"],
                    by_id[old["target"]],
                    "input_value",
                )
            )
        flow["data"]["edges"].append(
            builder.edge(first, "run", second, "run_reference")
        )
        calls = []

        def respond(req, **_kwargs):
            calls.append(req.full_url)
            payload = json.loads(req.data)
            if req.full_url.endswith("/resume"):
                self.assertEqual(payload["expected_thread_id"], "native-thread")
                self.assertEqual(payload["expected_post_run_hash"], HASH)
                self.assertEqual(payload["task"], "Continue fixture")
                return Response(json.dumps(result(answer="continued fixture")).encode())
            self.assertTrue(req.full_url.endswith("/v1/runs/async"))
            return Response(
                json.dumps(result(client_request_id=payload["request_id"])).encode()
            )

        with patch.object(shared_module._HTTP, "open", side_effect=respond):
            output = await Graph.from_payload(flow).arun(
                inputs=[{"input_value": "Read fixture"}], types=["chat"]
            )
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1].endswith(f"/{RUN}/resume"))
        self.assertIn("continued fixture", str(output))

    async def test_two_connected_skill_nodes_dispatch_one_skill_list(self):
        from lfx.graph.graph.base import Graph

        root = Path(__file__).resolve().parents[2]
        flow = json.loads(
            (root / "tests/test_agents/test_examples/data/codex.json").read_text()
        )
        skill = next(
            n for n in flow["data"]["nodes"] if n["data"]["type"] == "LaomedoLocalSkill"
        )
        second = deepcopy(skill)
        second["id"] = second["data"]["id"] = "LaomedoSkill-second"
        second["data"]["node"]["template"]["skill_id"]["value"] = "second"
        flow["data"]["nodes"].append(second)
        edge = deepcopy(
            next(e for e in flow["data"]["edges"] if e["source"] == skill["id"])
        )
        edge["id"] += "-second"
        edge["source"] = second["id"]
        edge["data"]["sourceHandle"]["id"] = second["id"]
        edge["sourceHandle"] = json.dumps(edge["data"]["sourceHandle"])
        flow["data"]["edges"].append(edge)

        def respond(req, timeout):
            refs = json.loads(req.data)["skill_refs"]
            self.assertEqual(
                {r["skill_id"] for r in refs},
                {"second", skill["data"]["node"]["template"]["skill_id"]["value"]},
            )
            return Response(
                json.dumps(
                    result(client_request_id=json.loads(req.data)["request_id"])
                ).encode()
            )

        with patch.object(shared_module._HTTP, "open", side_effect=respond) as http:
            await Graph.from_payload(flow).arun(
                inputs=[{"input_value": "Use both skills"}], types=["chat"]
            )
            self.assertEqual(http.call_count, 1)

    async def test_both_outputs_submit_once_and_new_build_submits_again(self):
        node = component()

        def respond(req, timeout):
            payload = json.loads(req.data)
            self.assertEqual(payload["skill_ref"]["tree_hash"], HASH)
            self.assertEqual(
                req.get_header("Authorization"), "Bearer test-runner-token"
            )
            return Response(
                json.dumps(result(client_request_id=payload["request_id"])).encode()
            )

        with patch.object(shared_module._HTTP, "open", side_effect=respond) as http:
            message, data = await asyncio.gather(
                node.answer_output(), node.run_output()
            )
            self.assertEqual(message.text, "amber 3")
            self.assertEqual(data.data["run_id"], RUN)
            self.assertEqual(data.data["usage"], "unknown")
            self.assertEqual(http.call_count, 1)
            node._pre_run_setup()
            await node.run_output()
            self.assertEqual(http.call_count, 2)

    async def test_nonblocking_start_exposes_early_id_and_stable_retry_key(self):
        node = component(operation="start")
        seen = []

        def respond(req, timeout):
            self.assertTrue(req.full_url.endswith("/v1/runs/async"))
            payload = json.loads(req.data)
            seen.append(payload["request_id"])
            return Response(
                json.dumps(
                    result(
                        status="prepared",
                        answer=None,
                        client_request_id=payload["request_id"],
                    )
                ).encode()
            )

        with patch.object(shared_module._HTTP, "open", side_effect=respond) as http:
            early = (await node.run_output()).data
            self.assertEqual(early["status"], "prepared")
            self.assertEqual(early["run_id"], RUN)
            self.assertEqual(early["request_id"], seen[0])
            await node.answer_output()
            self.assertEqual(http.call_count, 1)
            node.request_id = seen[0]
            node._pre_run_setup()
            await node.run_output()
            self.assertNotEqual(seen[0], seen[1])
        ignored = component(
            operation="start", request_id="not-a-uuid"
        )._prepare_request()[1]
        self.assertEqual(
            str(shared_module.UUID(ignored["request_id"])), ignored["request_id"]
        )

    async def test_uncertain_start_error_retains_retry_identity(self):
        node = component(operation="start")
        with patch.object(shared_module._HTTP, "open", side_effect=TimeoutError()):
            with self.assertRaisesRegex(
                RuntimeError, "check status for request_id"
            ) as caught:
                await node.run_output()
        self.assertIn(node._generated_request_id, str(caught.exception))

    async def test_invalid_inputs_never_dispatch(self):
        cases = [
            {"revision_id": "latest"},
            {"task": " "},
            {"runner_url": "https://example.com"},
            {"timeout_seconds": 0},
            {"operation": "resume"},
            {"operation": "status", "run_reference": {"run_id": "../x"}},
        ]
        with patch.object(shared_module._HTTP, "open") as http:
            for values in cases:
                with self.subTest(values=values), self.assertRaises(ValueError):
                    await component(**values).run_output()
            http.assert_not_called()

    async def test_resume_exact_binding_and_mismatch(self):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
        }

        def respond(req, timeout):
            self.assertTrue(req.full_url.endswith(f"/{RUN}/resume"))
            payload = json.loads(req.data)
            self.assertEqual(payload["expected_thread_id"], prior["thread_id"])
            self.assertEqual(payload["expected_post_run_hash"], HASH)
            return Response(json.dumps(result()).encode())

        with patch.object(shared_module._HTTP, "open", side_effect=respond) as http:
            await component(
                operation="resume", run_reference=shared_module.Data(data=prior)
            ).run_output()
            with self.assertRaisesRegex(ValueError, "resume_model_effort_mismatch"):
                await component(
                    operation="resume", run_reference=prior, effort="high"
                ).run_output()
            self.assertEqual(http.call_count, 1)

    async def test_resume_rejects_incomplete_or_noncompleted_reference_before_http(
        self,
    ):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
        }
        changes = [
            {"post_run_hash": None},
            {"post_run_hash": "latest"},
            {"thread_id": None},
            {"thread_id": {"private": "path"}},
            {"status": "cancelled"},
            {"status": "unknown"},
            {"model": "different"},
            {"effort": "high"},
        ]
        with patch.object(shared_module._HTTP, "open") as http:
            for change in changes:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    await component(
                        operation="resume", run_reference={**prior, **change}
                    ).run_output()
            http.assert_not_called()

    async def test_resume_status_and_cancel_refuse_another_run_response(self):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
        }
        other = "00000000-0000-4000-8000-000000000001"
        for operation in ("resume", "status", "cancel"):
            for http_error in (False, True):
                response = Response(json.dumps(result(run_id=other)).encode())
                failure = error.HTTPError(
                    "http://localhost", 502, "failure", {}, response
                )
                with (
                    self.subTest(operation=operation, http_error=http_error),
                    patch.object(
                        shared_module._HTTP,
                        "open",
                        side_effect=failure if http_error else None,
                        return_value=response,
                    ),
                ):
                    with self.assertRaisesRegex(
                        RuntimeError, "runner_response_identity_mismatch"
                    ):
                        await component(
                            operation=operation, run_reference=prior
                        ).run_output()

    async def test_resume_refuses_changed_native_thread_without_fresh_fallback(self):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
        }
        with patch.object(
            shared_module._HTTP,
            "open",
            return_value=Response(
                json.dumps(result(thread_id="another-thread")).encode()
            ),
        ) as http:
            with self.assertRaisesRegex(
                RuntimeError, "runner_response_thread_mismatch"
            ):
                await component(operation="resume", run_reference=prior).run_output()
            self.assertEqual(http.call_count, 1)
            self.assertTrue(http.call_args.args[0].full_url.endswith("/resume"))

    async def test_failed_resume_retains_public_identity_and_partial_trace(self):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
            "trace_ref": f"laomedo:run:{RUN}:events",
        }
        for status in ("failed", "timeout", "cancelled"):
            payload = json.dumps(
                result(
                    status=status,
                    answer=None,
                    post_run_hash=None,
                    output_ref=None,
                    error_category="synthetic_" + status,
                    profile="PRIVATE_PROFILE_PATH",
                    workspace="PRIVATE_WORKSPACE_PATH",
                )
            ).encode()
            with (
                self.subTest(status=status),
                patch.object(
                    shared_module._HTTP,
                    "open",
                    side_effect=error.HTTPError(
                        "http://localhost", 502, "failure", {}, Response(payload)
                    ),
                ) as http,
            ):
                with self.assertRaises(shared_module.RunnerResultError) as caught:
                    await component(
                        operation="resume", run_reference=prior
                    ).run_output()
                reference = caught.exception.run_reference
                self.assertEqual(reference["run_id"], RUN)
                self.assertEqual(reference["trace_ref"], prior["trace_ref"])
                self.assertEqual(reference["status"], status)
                self.assertIsNone(reference["artifact_ref"])
                self.assertNotIn("PRIVATE_", json.dumps(reference))
                self.assertEqual(http.call_count, 1)

        # Pre-dispatch refusal has no new result: retain the known run/trace,
        # without relabelling the previous completed turn as this turn's success.
        payload = json.dumps(
            {"status": "failed", "error_category": "post_run_snapshot_mismatch"}
        ).encode()
        with patch.object(
            shared_module._HTTP,
            "open",
            side_effect=error.HTTPError(
                "http://localhost", 400, "refused", {}, Response(payload)
            ),
        ) as http:
            with self.assertRaises(shared_module.RunnerResultError) as caught:
                await component(operation="resume", run_reference=prior).run_output()
            self.assertEqual(caught.exception.run_reference["run_id"], RUN)
            self.assertEqual(
                caught.exception.run_reference["trace_ref"], prior["trace_ref"]
            )
            self.assertEqual(caught.exception.run_reference["status"], "unknown")
            self.assertEqual(http.call_count, 1)

    async def test_resume_transport_timeout_keeps_known_identity_without_retry(self):
        prior = {
            "run_id": RUN,
            "status": "completed",
            "thread_id": "native-thread",
            "post_run_hash": HASH,
            "model": "gpt-6-luna",
            "effort": "low",
            "trace_ref": f"laomedo:run:{RUN}:events",
        }
        with patch.object(
            shared_module._HTTP, "open", side_effect=TimeoutError()
        ) as http:
            with self.assertRaises(shared_module.RunnerResultError) as caught:
                await component(operation="resume", run_reference=prior).run_output()
            self.assertIn("remote execution may still be active", str(caught.exception))
            self.assertEqual(caught.exception.run_reference["run_id"], RUN)
            self.assertEqual(
                caught.exception.run_reference["trace_ref"], prior["trace_ref"]
            )
            self.assertEqual(caught.exception.run_reference["status"], "unknown")
            self.assertIsNone(caught.exception.run_reference["artifact_ref"])
            self.assertEqual(http.call_count, 1)

    async def test_failed_run_preserves_identity_and_category(self):
        payload = json.dumps(
            result(status="timeout", error_category="turn_timeout")
        ).encode()
        with patch.object(
            shared_module._HTTP,
            "open",
            side_effect=error.HTTPError(
                "http://localhost", 502, "failure", {}, Response(payload)
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, RUN + " failed: turn_timeout"):
                await component().answer_output()

    async def test_malformed_response_and_transport_failure(self):
        for response, expected in [
            (Response(b"[]"), "runner_invalid_response"),
            (Response(b"not json"), "runner_invalid_response"),
            (TimeoutError(), "remote execution may still be active"),
        ]:
            with patch.object(
                shared_module._HTTP,
                "open",
                side_effect=(response if isinstance(response, Exception) else None),
                return_value=response,
            ):
                with self.assertRaisesRegex(RuntimeError, expected):
                    await component().run_output()

    async def test_status_and_cancel_use_existing_identity_without_start(self):
        for operation in ["status", "cancel"]:
            node = component(
                operation=operation, run_reference={"run_id": RUN}, task=""
            )

            def respond(req, timeout):
                self.assertIn("/" + RUN, req.full_url)
                self.assertEqual(
                    req.get_method(), "GET" if operation == "status" else "POST"
                )
                return Response(
                    json.dumps(
                        result(
                            status="running",
                            cancel_requested=operation == "cancel",
                            answer=None,
                        )
                    ).encode()
                )

            with patch.object(shared_module._HTTP, "open", side_effect=respond):
                data = (await node.run_output()).data
                self.assertEqual(data["status"], "running")

    async def test_repeated_cancel_accepts_terminal_runner_record(self):
        node = component(operation="cancel", run_reference={"run_id": RUN}, task="")
        payload = json.dumps(result(status="cancelled", answer=None)).encode()
        with patch.object(
            shared_module._HTTP,
            "open",
            side_effect=error.HTTPError(
                "http://localhost", 502, "terminal", {}, Response(payload)
            ),
        ):
            self.assertEqual((await node.run_output()).data["status"], "cancelled")

    async def test_missing_runner_token_fails_before_request(self):
        with patch.dict(
            os.environ, {"LAOMEDO_RUNNER_TOKEN_FILE": "missing-token-file"}
        ):
            with patch.object(shared_module._HTTP, "open") as http:
                with self.assertRaisesRegex(
                    RuntimeError, "runner_api_token_file_unavailable"
                ):
                    await component().run_output()
                http.assert_not_called()


class AgentControlOwnershipTests(unittest.TestCase):
    def test_identity_and_manual_skills_are_not_exposed_controls(self):
        fields = {item.name: item.to_dict() for item in module.LaomedoCodexAgent.inputs}
        for name in ("request_id", "skill_id", "revision_id"):
            self.assertFalse(fields[name]["show"], name)
        self.assertTrue(fields["skill_reference"]["show"])

    def test_request_identity_is_generated_and_stable_within_build(self):
        node = component(
            skill_id="",
            revision_id="",
            skill_reference=shared_module.Data(
                data={
                    "skill_id": "connected-skill",
                    "revision_id": HASH,
                    "tree_hash": HASH,
                }
            ),
        )
        first = node._prepare_request()[1]
        second = node._prepare_request()[1]
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertEqual(
            str(shared_module.UUID(first["request_id"])), first["request_id"]
        )
        self.assertEqual(first["skill_ref"]["skill_id"], "connected-skill")


class ObsoleteAgentControlTests(unittest.TestCase):
    def test_global_codex_bridge_does_not_route_lifecycle_or_other_providers(self):
        with patch.dict(
            shared_module.os.environ, {"LAOMEDO_BRIDGE_URL": "http://localhost:8767"}
        ):
            for operation in ("resume", "status", "cancel"):
                self.assertEqual(component(operation=operation)._bridge_base(), "")
            node = component(operation="fresh")
            node.supports_join_bridge = False
            self.assertEqual(node._bridge_base(), "")

    def test_backend_bridge_configuration_overrides_legacy_node_value(self):
        node = component(bridge_url="http://localhost:8766")
        with patch.dict(
            shared_module.os.environ, {"LAOMEDO_BRIDGE_URL": "http://localhost:8767"}
        ):
            self.assertEqual(node._bridge_base(), "http://localhost:8767")
        with patch.dict(shared_module.os.environ, {"LAOMEDO_BRIDGE_URL": ""}):
            self.assertEqual(node._bridge_base(), "")

    def test_hidden_overrides_cannot_drive_execution(self):
        node = component(
            request_id="legacy-id",
            skill_reference=shared_module.Data(
                data={
                    "skill_id": "authoritative",
                    "revision_id": HASH,
                    "tree_hash": HASH,
                }
            ),
            skill_id="old-skill",
            revision_id="old-revision",
        )
        payload = node._prepare_request()[1]
        self.assertNotEqual(payload["request_id"], "legacy-id")
        self.assertEqual(payload["skill_ref"]["skill_id"], "authoritative")
        payload = component(skill_reference=None)._prepare_request()[1]
        self.assertEqual(payload["skill_refs"], [])
        self.assertNotIn("skill_ref", payload)


class AgentDropdownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.catalog_patch = patch.object(
            module.LaomedoCodexAgent,
            "_model_catalog",
            return_value={
                "gpt-6-luna": ["low", "high"],
                "gpt-6-sol": ["low", "high", "ultra"],
                "new-runtime-model": ["new-runtime-effort"],
            },
        )
        self.catalog_patch.start()
        self.addCleanup(self.catalog_patch.stop)

    async def test_offline_component_upgrade_preserves_saved_choices(self):
        new = {
            "display_name": "Laomedo Codex Agent",
            "template": {
                "code": {"type": "code", "value": "new"},
                "model": {"type": "str", "value": ""},
                "effort": {"type": "str", "value": ""},
            },
        }
        old = deepcopy(new)
        old["template"]["model"]["value"] = "saved-model"
        old["template"]["effort"]["value"] = "saved-effort"
        with patch.object(
            module.LaomedoCodexAgent,
            "_model_catalog",
            side_effect=ValueError(
                "runner_model_catalog_unavailable_check_runner_connection"
            ),
        ):
            updated = await component().update_frontend_node(new, old)
        self.assertEqual(updated["template"]["model"]["options"], ["saved-model"])
        self.assertEqual(updated["template"]["effort"]["options"], ["saved-effort"])

    async def test_runner_change_queries_the_new_endpoint(self):
        config = {
            "runner_url": {"value": "http://localhost:1"},
            "model": {},
            "effort": {},
        }
        changed = await component().update_build_config(
            config, "http://localhost:2", "runner_url"
        )
        self.assertEqual(changed["runner_url"]["value"], "http://localhost:2")

    async def test_new_runtime_choices_are_discovered_without_code_changes(self):
        changed = await component().update_build_config(
            {"model": {"value": "new-runtime-model"}, "effort": {}}, None
        )
        self.assertIn("new-runtime-model", changed["model"]["options"])
        self.assertEqual(changed["effort"]["options"], ["new-runtime-effort"])

    async def test_unavailable_runner_does_not_fall_back_to_static_choices(self):
        with patch.object(
            module.LaomedoCodexAgent,
            "_model_catalog",
            side_effect=ValueError("catalog_unavailable"),
        ):
            with self.assertRaisesRegex(ValueError, "catalog_unavailable"):
                await component().update_build_config({"model": {}, "effort": {}}, None)

    async def test_model_switch_clears_incompatible_effort_without_defaulting(self):
        config = {"model": {"value": "gpt-6-sol"}, "effort": {"value": "ultra"}}
        changed = await component().update_build_config(config, "gpt-6-luna", "model")
        self.assertEqual(changed["effort"]["value"], "")
        self.assertNotIn("ultra", changed["effort"]["options"])
        self.assertFalse(changed["model"]["combobox"])

    async def test_compatible_effort_is_preserved(self):
        config = {"model": {"value": "gpt-6-sol"}, "effort": {"value": "high"}}
        changed = await component().update_build_config(config, "gpt-6-luna", "model")
        self.assertEqual(changed["effort"]["value"], "high")

    async def test_saved_unknown_selection_is_not_silently_replaced(self):
        config = {
            "model": {"value": "saved-model"},
            "effort": {"value": "saved-effort"},
        }
        changed = await component().update_build_config(config, None)
        self.assertEqual(changed["model"]["value"], "saved-model")
        self.assertIn("saved-model", changed["model"]["options"])
        self.assertEqual(changed["effort"]["options"], ["saved-effort"])

    async def test_codex_callback_does_not_modify_opencode_settings(self):
        node = component()
        node.discover_models_on_upgrade = False
        config = {"model": {"value": "provider/model"}, "effort": {"value": "default"}}
        self.assertEqual(
            await node.update_build_config(deepcopy(config), "other", "model"), config
        )

    async def test_component_update_preserves_saved_model_and_effort_options(self):
        new = {
            "display_name": "Laomedo Codex Agent",
            "template": {
                "code": {"type": "code", "value": "new"},
                "model": {
                    "type": "str",
                    "value": "gpt-6-luna",
                    "options": ["gpt-6-luna"],
                },
                "effort": {"type": "str", "value": "low", "options": ["low"]},
            },
        }
        old = {
            "display_name": "Laomedo Codex Agent",
            "template": {
                "code": {"type": "code", "value": "old"},
                "model": {"type": "str", "value": "gpt-6-sol"},
                "effort": {"type": "str", "value": "ultra"},
            },
        }
        updated = await component().update_frontend_node(new, old)
        self.assertEqual(updated["template"]["model"]["value"], "gpt-6-sol")
        self.assertEqual(updated["template"]["effort"]["value"], "ultra")
        self.assertIn("ultra", updated["template"]["effort"]["options"])

    async def test_malformed_model_change_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid_model_selection"):
            await component().update_build_config(
                {"model": {}, "effort": {}}, {"bad": "value"}, "model"
            )

    def test_main_controls_are_dropdowns_with_reported_options(self):
        inputs = {item.name: item.to_dict() for item in module.LaomedoCodexAgent.inputs}
        order = [item.name for item in module.LaomedoCodexAgent.inputs]
        self.assertEqual(order[order.index("effort") + 1], "skill_reference")
        self.assertFalse(inputs["bridge_url"]["show"])
        self.assertEqual(inputs["model"]["options"], [])
        self.assertEqual(inputs["effort"]["options"], [])
        self.assertFalse(inputs["model"]["combobox"])
        self.assertTrue(inputs["model"]["real_time_refresh"])
        self.assertFalse(inputs["effort"]["combobox"])


if __name__ == "__main__":
    unittest.main()


class ModelCatalogCredentialTests(unittest.TestCase):
    def test_bridge_enabled_discovery_uses_runner_token_only(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = Path(directory) / "runner-token"
            runner.write_text("fixture-runner")
            bridge = Path(directory) / "bridge-token"
            bridge.write_text("fixture-bridge")
            payload = json.dumps(
                {"models": [{"id": "test-model", "efforts": ["low"]}]}
            ).encode()
            with (
                patch.dict(
                    shared_module.os.environ,
                    {
                        "LAOMEDO_BRIDGE_URL": "http://localhost:8766",
                        "LAOMEDO_RUNNER_TOKEN_FILE": str(runner),
                        "LAOMEDO_BRIDGE_TOKEN_FILE": str(bridge),
                    },
                ),
                patch.object(
                    shared_module._HTTP, "open", return_value=io.BytesIO(payload)
                ) as opened,
            ):
                node = component(operation="fresh")
                self.assertTrue(node._bridge_base())
                self.assertEqual(
                    node._model_catalog(
                        {"runner_url": {"value": "http://localhost:8765"}}
                    ),
                    {"test-model": ["low"]},
                )
                self.assertEqual(
                    opened.call_args.args[0].get_header("Authorization"),
                    "Bearer fixture-runner",
                )
