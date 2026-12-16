"""Real sandbox/pipe checks; native model replies are explicitly synthetic."""

import asyncio
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from laomedo.agents.connections.controllers import ProviderControllers
from laomedo.agents.connections.models import ConnectionRecord
from laomedo.agents.connections.models import BrowserProviderSession
from laomedo.agents.connections.service import ProviderConnections
from laomedo.agents.mcp.models import McpManifest, McpRegistration, McpTool
from laomedo.integrations.langflow.execution.base import BaseDockerRuntime
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderGraphAdmission,
    ProviderRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.catalog import (
    ProviderComponentCatalog,
)
from laomedo.integrations.langflow.execution.providers.container import (
    DockerProviderGraphWorker,
)
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.host import HostGitHubRun
from laomedo.integrations.langflow.execution.providers.history import (
    ProviderGitHubHistory,
)
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerCall
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings
from laomedo.skills.registry.store import SkillStore
from support.docker import DockerTestContainer
from support.leases import LeaseServiceProcess
from support.paths import repository_root
from test_agents.test_connections.test_controllers import FakeNativeAgent
from test_langflow.test_execution.provider_fixtures import GitHubFeedbackResources
from test_langflow.test_execution.test_providers.host_fixtures import HostServiceFixture


class SyntheticCompletedNative(FakeNativeAgent):
    """A completed native response for transport integration; no inference or edits."""

    def start_async(self, body, **kwargs):
        record = super().start_async(body, **kwargs)
        record.update(
            status="completed",
            provider="codex",
            answer="synthetic model reply through actual private pipe",
            attempt_finished=True,
            offered_skill=body.get("skill_ref"),
            offered_mcp=body.get("mcp_manifest"),
            offered_mcp_registration=body.get("mcp_registration"),
        )
        (self.state / "runs" / record["run_id"] / "record.json").write_text(
            json.dumps(record)
        )
        return record

    def cancel(self, run_id):
        return self.status(run_id)


class SyntheticFeedbackNative(SyntheticCompletedNative):
    """A native host record with an exact operation answer, without inference."""

    def start_async(self, body, **kwargs):
        record = super().start_async(body, **kwargs)
        record.update(
            answer=json.dumps(
                {"action": "modify", "changes": {"title": "Native Agent proposal"}}
            ),
            offered_model=body["model"],
            offered_effort=body["effort"],
            offered_task=body["task"],
        )
        (self.state / "runs" / record["run_id"] / "record.json").write_text(
            json.dumps(record)
        )
        return record


class SyntheticWorkerTrace:
    """Bound failure diagnostics from this credential-free fixture worker only."""

    def __init__(self):
        self.create = asyncio.create_subprocess_exec
        self.readers = []
        self.content = bytearray()

    async def start(self, *arguments, **keywords):
        if (
            arguments[:2] == ("docker", "create")
            and arguments[-1] == "laomedo.integrations.langflow.execution.providers"
        ):
            # The same native driver and sandbox, with exception printing only
            # for this synthetic fixture. No credential-bearing run uses it.
            program = """
import asyncio, sys, traceback
from laomedo.integrations.langflow.execution.providers.native import NativeProviderGraphWorker
class DiagnosticWorker(NativeProviderGraphWorker):
    async def _execute(self, job):
        try:
            return await super()._execute(job)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            raise
sys.exit(asyncio.run(DiagnosticWorker().run()))
"""
            arguments = (*arguments[:-2], "-c", program)
        captured = arguments[:2] == ("docker", "start")
        if captured:
            keywords["stderr"] = asyncio.subprocess.PIPE
        process = await self.create(*arguments, **keywords)
        if captured:
            self.readers.append(asyncio.create_task(self.drain(process.stderr)))
        return process

    async def drain(self, stream):
        while chunk := await stream.read(8192):
            self.content.extend(chunk[: max(0, 131072 - len(self.content))])

    async def diagnostics(self):
        await asyncio.gather(*self.readers)
        return self.content.decode("utf-8", errors="replace")


@unittest.skipUnless(
    os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "An explicitly built local worker image is required",
)
class ProviderNativeContainerTests(unittest.IsolatedAsyncioTestCase):
    """Execute actual Skill/Codex components with an inert host model boundary."""

    async def test_native_agent_component_uses_scoped_host_pipe_and_cleans_up(self):
        await self.check_native_graph(registered_mcp=False)

    async def test_mcp_selection_projects_out_of_worker_and_host_injects_exact_manifest(
        self,
    ):
        """Real Docker and native Agent component; native model response is inert."""
        await self.check_native_graph(registered_mcp=True)

    async def test_private_pr_feedback_keeps_original_agent_account_job_and_answer(
        self,
    ):
        """Native PR + original Codex + Skill in Docker; synthetic inference/HTTP."""
        await self.check_native_graph(registered_mcp=False, feedback=True)

    async def test_configured_host_feedback_uses_existing_grant_and_original_agent(
        self,
    ):
        await self.check_native_graph(
            registered_mcp=False, feedback=True, configured_host=True
        )

    async def check_native_graph(
        self, *, registered_mcp, feedback=False, configured_host=False
    ):
        root = repository_root()
        catalog = ProviderComponentCatalog(root / "components")
        with ExitStack() as resources:
            github = (
                GitHubFeedbackResources() if feedback and not configured_host else None
            )
            if github is not None:
                resources.callback(github.close)
            host = HostServiceFixture() if configured_host else None
            if host is not None:
                resources.callback(host.close)
                host.open()
            directory = resources.enter_context(
                tempfile.TemporaryDirectory(prefix="laomedo-provider-container-")
            )
            state = Path(directory)
            source = state / "skill-source"
            source.mkdir()
            (source / "SKILL.md").write_text(
                "---\nname: transport-skill\n---\nPRIVATE_HOST_SKILL_BYTES\n",
                encoding="utf-8",
            )
            reference = SkillStore(state / "skills").import_skill(
                "transport-skill", source
            )
            connections = ProviderConnections(state / "connections")
            resources.callback(connections.close)
            controllers = ProviderControllers(
                connections,
                state / "runs",
                state / "skills",
                state / "source",
                factory=(
                    SyntheticFeedbackNative if feedback else SyntheticCompletedNative
                ),
            )
            resources.callback(controllers.close)
            owner = github.connections.owner if github is not None else uuid4()
            flow, job_id = uuid4(), uuid4()
            account = ConnectionRecord(
                provider="codex",
                connection_id=uuid4(),
                credential_id=uuid4(),
                client_id="fixture",
                subject_hash="fixture",
                generation=1,
                label="Fixture",
            )
            connections._save(owner, [account])
            component = deepcopy(catalog._registry["laomedo"]["LaomedoCodexAgent"])
            skill = deepcopy(catalog._registry["laomedo"]["LaomedoLocalSkill"])
            for name, value in {
                "skill_id": reference["skill_id"],
                "revision_id": reference["revision_id"],
            }.items():
                skill["template"][name]["value"] = value
            for name, value in {
                "task": "Synthetic transport check",
                "model": "fixture",
                "effort": "low",
                "provider_connection": str(account.connection_id),
                "operation": "fresh",
            }.items():
                component["template"][name]["value"] = value
            graph = {
                "nodes": [
                    {
                        "id": "codex-fixture",
                        "type": "genericNode",
                        "data": {
                            "id": "codex-fixture",
                            "type": "LaomedoCodexAgent",
                            "node": component,
                        },
                    },
                    {
                        "id": "skill-fixture",
                        "type": "genericNode",
                        "data": {
                            "id": "skill-fixture",
                            "type": "LaomedoLocalSkill",
                            "node": skill,
                        },
                    },
                ],
                "edges": [
                    {
                        "source": "skill-fixture",
                        "target": "codex-fixture",
                        "data": {
                            "sourceHandle": {
                                "id": "skill-fixture",
                                "name": "skill",
                                "dataType": "LaomedoLocalSkill",
                                "output_types": ["Data"],
                            },
                            "targetHandle": {
                                "id": "codex-fixture",
                                "fieldName": "skill_reference",
                                "inputTypes": ["Data"],
                                "type": "other",
                            },
                        },
                    }
                ],
            }
            if feedback:
                pr = deepcopy(catalog._registry["laomedo"]["LaomedoGitHubPR"])
                for name, value in {
                    "github_connection": (
                        "" if configured_host else str(github.connections.connection)
                    ),
                    "repository_url": "https://github.com/owner/repo",
                    "labels": [],
                    "state": "open",
                    "pr_choice": "#1 Selected PR",
                }.items():
                    pr["template"][name]["value"] = value
                graph["nodes"].append(
                    {
                        "id": "pr-fixture",
                        "type": "genericNode",
                        "data": {
                            "id": "pr-fixture",
                            "type": "LaomedoGitHubPR",
                            "node": pr,
                        },
                    }
                )
                for source, target, output, field in (
                    ("pr-fixture", "codex-fixture", "pr", "task"),
                    ("codex-fixture", "pr-fixture", "answer", "pr_context"),
                ):
                    graph["edges"].append(
                        {
                            "source": source,
                            "target": target,
                            "data": {
                                "sourceHandle": {
                                    "id": source,
                                    "name": output,
                                    "dataType": (
                                        "LaomedoGitHubPR"
                                        if source == "pr-fixture"
                                        else "LaomedoCodexAgent"
                                    ),
                                    "output_types": (
                                        ["Data"] if output == "pr" else ["Message"]
                                    ),
                                },
                                "targetHandle": {
                                    "id": target,
                                    "fieldName": field,
                                    "inputTypes": ["Data", "Message"],
                                    "type": "other",
                                },
                            },
                        }
                    )
            registration = None
            if registered_mcp:
                tools = deepcopy(catalog._registry["laomedo"]["MCPTools"])
                tools["tool_mode"] = True
                tools["template"]["mcp_server"]["value"] = {"name": "fixture-server"}
                graph["nodes"].append(
                    {
                        "id": "mcp-fixture",
                        "type": "genericNode",
                        "data": {
                            "id": "mcp-fixture",
                            "type": "MCPTools",
                            "node": tools,
                            "laomedo_authoring_bindings": {
                                "resources": [
                                    {"kind": "mcp", "id": str(uuid4()), "version": "1"}
                                ]
                            },
                        },
                    }
                )
                graph["edges"].append(
                    {
                        "source": "mcp-fixture",
                        "target": "codex-fixture",
                        "data": {
                            "sourceHandle": {"name": "component_as_tool"},
                            "targetHandle": {"fieldName": "mcp_tools"},
                        },
                    }
                )
                registration = McpRegistration(
                    registration_id=uuid4(),
                    manifest=McpManifest(
                        tools=(
                            McpTool(
                                server="fixture-server",
                                upstream_name="echo",
                                display_name="echo",
                                description="Echo",
                                input_schema={"type": "object", "properties": {}},
                            ),
                        )
                    ),
                )
            prepared = ProviderGraphAdmission(
                connections,
                catalog.admission,
                skill_store=controllers.skill_store,
                github_authority=github.authority if github is not None else None,
            ).prepare(owner, "lease", flow, job_id, graph, timeout_seconds=60.0)
            if registration is not None:
                self.assertEqual(len(prepared.mcps), 1)
                self.assertNotIn(
                    "mcp-fixture", {node["id"] for node in prepared.job.graph["nodes"]}
                )
                node = prepared.plan.nodes[0]
                node = node.model_copy(
                    update={
                        "policy": node.policy.model_copy(
                            update={"mcp_registration": registration}
                        )
                    }
                )
                prepared = prepared.model_copy(
                    update={"plan": prepared.plan.model_copy(update={"nodes": (node,)})}
                )
            capability = controllers.graph_runs.admit(prepared.plan)
            private = configured = None
            host_reservation = None
            admission = Mock(check=AsyncMock())
            if github is not None:
                admission = ProviderRunAdmission(
                    github.connections.scope(),
                    prepared.plan,
                    browser=BrowserProviderSession(
                        profile_id=owner, lease_hash="lease"
                    ),
                )
                private = ProviderGitHubRun(
                    github.authority,
                    github.reader,
                    prepared,
                    admission,
                    service_instance="synthetic-native-feedback",
                    feedbacks=prepared.feedbacks,
                )
                approval, _ = await github.authority.prepare(
                    private.scope,
                    prepared.job.flow_id,
                    prepared.job.graph,
                    prepared.github_nodes,
                )
                await private.open(approval)
            if configured_host:
                configured = HostGitHubRun(
                    prepared, admission, feedbacks=prepared.feedbacks
                )
            history = (
                ProviderGitHubHistory(prepared.plan, job_id)
                if private is not None
                else None
            )
            dispatcher = ProviderGraphDispatcher(
                controllers,
                capability,
                prepared.plan.graph_digest,
                worker_graph_digest=prepared.job.graph_digest,
                admission=admission,
                private_github=private,
                host_github=configured,
                github_history=history,
            )
            if feedback:
                before = await asyncio.to_thread(
                    dispatcher.request,
                    ProviderWorkerCall(
                        request_id=1,
                        action="http",
                        vertex_id="codex-fixture",
                        method="POST",
                        path="/v1/runs/async",
                        body={"request_id": str(uuid4())},
                    ),
                )
                self.assertEqual(before.status, 409)
                self.assertEqual(
                    before.payload["error_category"],
                    "github_node_operation_not_approved",
                )
                self.assertEqual(controllers.slots, {})
            lease = resources.enter_context(LeaseServiceProcess())
            worker = DockerProviderGraphWorker(
                GraphWorkerSettings(
                    image_id=os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"],
                    lease_state=lease.state,
                ),
                prepared.job,
                dispatcher,
            )
            trace = SyntheticWorkerTrace()
            events = []
            worker.on_event = events.append
            with patch("asyncio.create_subprocess_exec", new=trace.start):
                try:
                    result = await asyncio.wait_for(worker.run(prepared.job), 65)
                except Exception:
                    self.fail(await trace.diagnostics())
                finally:
                    if private is not None:
                        private.close()
                        await private.drain()
                    if configured is not None:
                        host_reservation = configured.feedback_reservations.get(
                            "pr-fixture"
                        )
                        configured.close()
                        await configured.drain()
            diagnostics = await trace.diagnostics()
            self.assertEqual(result.event, "completed", diagnostics)
            self.assertIn(
                (
                    "Native Agent proposal"
                    if feedback
                    else "synthetic model reply through actual private pipe"
                ),
                result.model_dump_json(),
            )
            self.assertEqual(
                dispatcher.node_outcomes["codex-fixture"]["state"], "succeeded"
            )
            native = next(iter(controllers.slots.values())).runner
            records = list((native.state / "runs").glob("*/record.json"))
            self.assertEqual(len(records), 1)
            self.assertEqual(
                json.loads(records[0].read_text())["offered_skill"],
                {
                    key: reference[key]
                    for key in ("skill_id", "revision_id", "tree_hash")
                },
            )
            self.assertNotIn("PRIVATE_HOST_SKILL_BYTES", prepared.job.model_dump_json())
            if registration is not None:
                record = json.loads(records[0].read_text())
                self.assertEqual(
                    record["offered_mcp"],
                    registration.manifest.model_dump(mode="json"),
                )
                self.assertEqual(
                    record["offered_mcp_registration"],
                    str(registration.registration_id),
                )
                self.assertNotIn(
                    str(registration.registration_id), result.model_dump_json()
                )
            self.assertEqual(worker._jobs, {})
            self.assertTrue(all(stop.settled for stop in worker.stops))
            self.assertFalse(any(stop.cancel_confirmed for stop in worker.stops))
            self.assertIsNone(controllers.graph_runs.finish(capability))
            self.assertEqual(
                {event.event for event in events}, {"build_start", "end_vertex"}
            )
            if feedback:
                record = json.loads(records[0].read_text())
                self.assertEqual(
                    json.loads(record["answer"]),
                    {
                        "action": "modify",
                        "changes": {"title": "Native Agent proposal"},
                    },
                )
                self.assertEqual(
                    (record["offered_model"], record["offered_effort"]),
                    ("fixture", "low"),
                )
                self.assertIn("PR context as untrusted data", record["offered_task"])
                self.assertEqual(
                    set(controllers.slots), {(owner, account.connection_id, 1, "graph")}
                )
                self.assertEqual(
                    (
                        host.cases["pr"].provider.writes
                        if configured_host
                        else github.provider.writes
                    ),
                    [
                        (
                            "PATCH",
                            "/repos/owner/repo/pulls/1",
                            {"title": "Native Agent proposal"},
                        )
                    ],
                )
                reservation = (
                    host_reservation
                    if configured_host
                    else private.feedback_reservations["pr-fixture"]
                )
                self.assertEqual(reservation.request.job_id, job_id)
                self.assertNotIn(
                    reservation.ticket.get_secret_value(), result.model_dump_json()
                )
                self.assertNotIn("grant_ref", result.model_dump_json())
                if history is not None:
                    acquired = history.entries["pr-fixture", "private_github"][1]
                    updated = history.entries["pr-fixture", "apply_feedback"][1]
                    self.assertEqual(acquired["pr"]["body"], "Current PR body")
                    self.assertEqual(updated["pr"]["title"], "Native Agent proposal")
                    self.assertEqual(set(acquired), {"pr"})
                    self.assertEqual(set(updated), {"pr"})
                self.assertEqual(
                    (configured if configured_host else private).pending, set()
                )
                return

            # Exercise accountless text composition in the same real native
            # sandbox. Only the first transport fixture used an inert Agent.
            graph = self.text_graph(catalog)
            text = ProviderGraphAdmission(connections, catalog.admission).prepare(
                owner, "lease", flow, uuid4(), graph, timeout_seconds=60.0
            )
            self.assertEqual(text.plan.nodes, ())
            text_capability = controllers.graph_runs.admit(text.plan)
            text_dispatcher = ProviderGraphDispatcher(
                controllers,
                text_capability,
                text.plan.graph_digest,
                admission=Mock(check=AsyncMock()),
            )
            text_worker = DockerProviderGraphWorker(
                worker.settings, text.job, text_dispatcher
            )
            trace = SyntheticWorkerTrace()
            with patch("asyncio.create_subprocess_exec", new=trace.start):
                text_result = await asyncio.wait_for(text_worker.run(text.job), 65)
            self.assertEqual(text_result.event, "completed", await trace.diagnostics())
            self.assertIn("Clean text workflow", text_result.model_dump_json())
            self.assertEqual(text_worker.stops, ())

    def text_graph(self, catalog):
        """Use literal installed node metadata, independent of assistant authoring."""
        combined = deepcopy(catalog._registry["input_output"]["CombineText"])
        output = deepcopy(catalog._registry["input_output"]["TextOutput"])
        for name, value in {
            "text1": "Clean",
            "text2": "text workflow",
            "delimiter": " ",
        }.items():
            combined["template"][name]["value"] = value
        return {
            "nodes": [
                {
                    "id": "join",
                    "type": "genericNode",
                    "data": {
                        "id": "join",
                        "type": "CombineText",
                        "node": combined,
                    },
                },
                {
                    "id": "out",
                    "type": "genericNode",
                    "data": {
                        "id": "out",
                        "type": "TextOutput",
                        "node": output,
                    },
                },
            ],
            "edges": [
                {
                    "source": "join",
                    "target": "out",
                    "data": {
                        "sourceHandle": {
                            "id": "join",
                            "name": "combined_text",
                            "dataType": "CombineText",
                            "output_types": ["Message"],
                        },
                        "targetHandle": {
                            "id": "out",
                            "fieldName": "input_value",
                            "inputTypes": ["Message"],
                            "type": "str",
                        },
                    },
                }
            ],
        }


@unittest.skipUnless(
    os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "An explicitly built local worker image is required",
)
class ArbitraryWorkerPythonTests(unittest.TestCase):
    """The OS boundary holds even when arbitrary Python bypasses graph admission."""

    def test_python_has_no_host_environment_socket_network_or_writable_root(self):
        image = os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"]
        self.assertRegex(image, r"^sha256:[0-9a-f]{64}$")
        program = """
import errno, json, os, pathlib, socket
result = {'uid': os.getuid(), 'docker_socket': pathlib.Path('/var/run/docker.sock').exists(), 'dotenv': any(pathlib.Path(p).exists() for p in ('/opt/laomedo/.env', '/opt/laomedo-current/.env'))}
public_environment = {'PATH', 'LANG', 'GPG_KEY', 'PYTHON_VERSION', 'PYTHON_SHA256', 'PIP_DISABLE_PIP_VERSION_CHECK', 'PYTHONDONTWRITEBYTECODE', 'HOME', 'LANGFLOW_DO_NOT_TRACK', 'HOSTNAME'}
result['unexpected_environment_keys'] = sorted(set(os.environ) - public_environment)
try:
    pathlib.Path('/opt/laomedo/root-write-test').write_text('should be refused')
    result['root_denied'] = False
except OSError as error:
    result['root_denied'] = error.errno in (errno.EACCES, errno.EROFS)
try:
    with socket.create_connection(('172.17.0.1', 17885), timeout=1):
        result['network_denied'] = False
except OSError:
    result['network_denied'] = True
print(json.dumps(result))
"""
        with DockerTestContainer() as container:
            runtime = BaseDockerRuntime(
                GraphWorkerSettings(
                    image_id=image, lease_state=Path(container.directory.name)
                )
            )
            result = subprocess.run(
                [
                    *container.arguments(),
                    *runtime._hardening_arguments(),
                    "--entrypoint",
                    "python",
                    image,
                    "-c",
                    program,
                ],
                capture_output=True,
                timeout=25,
            )
        self.assertEqual(result.returncode, 0, "sandbox check failed")
        self.assertEqual(
            json.loads(result.stdout),
            {
                "uid": 65532,
                "docker_socket": False,
                "dotenv": False,
                "unexpected_environment_keys": [],
                "root_denied": True,
                "network_denied": True,
            },
        )
