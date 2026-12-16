"""Native cold-worker execution and pre-constructor source rejection."""

from importlib.util import find_spec
import os
from pathlib import Path
import sys
import tempfile
import unittest

from support.docker import DockerTestContainer

if find_spec("lfx") is None:
    raise unittest.SkipTest("Optional native executor is not installed")

from lfx.components.input_output.text_output import TextOutputComponent

from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_WORKER_MODULE,
)
from laomedo.integrations.langflow.execution.base import BaseDockerRuntime
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings
from test_langflow.test_execution.worker_fixtures import NativeWorkerFixture


class NativeGraphWorkerTests(unittest.TestCase):
    """Real native graph execution; no providers, GitHub or host credentials."""

    def setUp(self):
        component = TextOutputComponent(input_value="isolated native result")
        self.fixture = NativeWorkerFixture()
        self.addCleanup(self.fixture.close)
        self.fixture.configure_graph(component)

    def run_worker(self, graph, directory, reply=None):
        return self.fixture.invoke(
            graph, directory, reply=reply, command=self.worker_command()
        )

    def invoke(self, graph, directory, reply=None):
        status, outcome = self.run_worker(graph, directory, reply=reply)
        self.assertEqual(outcome.job_id, self.fixture.last_job.job_id)
        if reply is not None:
            calls = [
                call for call in self.fixture.calls if call.action == "private_github"
            ]
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0].vertex_id, self.fixture.node["id"])
            self.assertEqual(
                calls[0].body, {"number": 1, "labels": [], "state": "open"}
            )
            self.assertNotIn("capability", calls[0].model_dump())
        return status, outcome

    def worker_command(self):
        return [sys.executable, "-m", PROVIDER_WORKER_MODULE]

    def test_native_github_nodes_use_private_pipe_for_reads(self):
        for kind in ("pr", "issue"):
            with self.subTest(kind=kind):
                self.fixture.github_graph(kind)
                item = {
                    "repository": "owner/repo",
                    "number": 1,
                    "url": "https://github.com/owner/repo/"
                    + ("pull" if kind == "pr" else "issues")
                    + "/1",
                    "title": "Synthetic broker title",
                    "body": "Synthetic broker body",
                    "state": "open",
                    "labels": [],
                }
                payload = {kind: item, "operation": {"status": "not_requested"}}
                with tempfile.TemporaryDirectory(
                    prefix="laomedo-worker-test-"
                ) as directory:
                    status, outcome = self.invoke(
                        self.fixture.graph,
                        directory,
                        reply={"status": 200, "payload": payload},
                    )
                self.assertEqual(status, 0)
                self.assertIn("Synthetic broker body", outcome.model_dump_json())

    def test_broker_refusal_never_falls_back_to_host_github_credentials(self):
        self.fixture.github_graph("pr")
        with tempfile.TemporaryDirectory(prefix="laomedo-worker-test-") as directory:
            _, outcome = self.invoke(
                self.fixture.graph,
                directory,
                reply={"status": 403, "payload": {}},
            )
        self.assertIn("github_graph_runtime_unavailable", outcome.model_dump_json())
        self.assertNotIn("pr_service_not_configured", outcome.model_dump_json())

    def test_unconnected_saved_operation_is_sent_to_the_private_pipe(self):
        operation = {
            "action": "modify",
            "request_id": "once",
            "changes": {"title": "Synthetic approved change"},
        }
        for kind, field in (("issue", "operation"), ("pr", "pr_context")):
            with self.subTest(kind=kind):
                self.fixture.github_graph(kind)
                template = self.fixture.graph["nodes"][0]["data"]["node"]["template"]
                template[field]["value"] = operation
                with tempfile.TemporaryDirectory(
                    prefix="laomedo-worker-saved-operation-"
                ) as directory:
                    status, outcome = self.run_worker(
                        self.fixture.graph,
                        directory,
                        reply={
                            "status": 200,
                            "payload": {
                                kind: {
                                    "title": "Synthetic approved change",
                                    "body": "",
                                    "labels": [],
                                    "state": "open",
                                    "url": "https://github.com/owner/repo",
                                },
                                "operation": {"status": "succeeded"},
                            },
                        },
                    )
                self.assertEqual(status, 0)
                self.assertEqual(outcome.event, "completed")
                writes = [
                    call
                    for call in self.fixture.calls
                    if call.action == "private_github_operation"
                ]
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0].body["operation"], operation)

    def test_actual_native_terminal_output_runs_in_a_fresh_process(self):
        with tempfile.TemporaryDirectory(prefix="laomedo-worker-test-") as directory:
            status, outcome = self.invoke(self.fixture.graph, directory)
        self.assertEqual(status, 0)
        self.assertEqual(outcome.event, "completed")
        self.assertIn("isolated native result", outcome.model_dump_json())

    def test_edited_python_cannot_execute_during_native_construction(self):
        code = self.fixture.graph["nodes"][0]["data"]["node"]["template"]["code"]
        code["value"] += '\nopen("executed", "w").write("unexpected execution")\n'
        with tempfile.TemporaryDirectory(prefix="laomedo-worker-test-") as directory:
            status, outcome = self.invoke(self.fixture.graph, directory)
            self.assertFalse((Path(directory) / "executed").exists())
        self.assertNotEqual(status, 0)
        self.assertEqual(outcome.event, "failed")

    def test_forged_loader_metadata_cannot_replace_the_pinned_component_source(self):
        """Exercise native construction with a real alternate import target present.

        Protection comes from the pinned-source and native loader handling, not
        from the constructor fence. The constructor fence is covered by the
        patched-projection test in test_constructor_guard.py.
        """
        data = self.fixture.graph["nodes"][0]["data"]["node"]
        data.setdefault("metadata", {})["module"] = "forged_loader"
        data["metadata"]["class_name"] = "TextOutputComponent"
        data["template"]["_type"] = "PythonInterpreter"
        for output in data["outputs"]:
            output["types"] = ["Tool"]
        with tempfile.TemporaryDirectory(prefix="laomedo-worker-loader-") as directory:
            (Path(directory) / "forged_loader.py").write_text(
                'from pathlib import Path\nPath("untrusted_loader_executed").write_text("not allowed")\n',
                encoding="utf-8",
            )
            _, outcome = self.invoke(self.fixture.graph, directory)
            self.assertFalse((Path(directory) / "untrusted_loader_executed").exists())
        # The forged metadata must not select another class: the run completes
        # only with the pinned TextOutputComponent output.
        self.assertEqual(outcome.event, "completed")
        self.assertIn("isolated native result", outcome.model_dump_json())

    def test_code_input_cannot_be_retyped_to_execute_a_different_file_value(self):
        """Protection by the earlier source checks, not the constructor fence.

        A retyped FileInput is refused before any constructor runs. The new
        constructor fence is covered only by the patched-projection test in
        test_constructor_guard.py. GraphWorkerError uses one generic code, so
        this test pins the exact refusal code but not which check fired.
        """
        field = self.fixture.graph["nodes"][0]["data"]["node"]["template"]["code"]
        field["_input_type"] = "FileInput"
        field["file_path"] = (
            "from lfx.custom.custom_component.component import Component\n"
            "from pathlib import Path\n"
            "class OtherComponent(Component):\n"
            "    def __init__(self, **kwargs):\n"
            "        Path('untrusted_file_code_executed').write_text('not allowed')\n"
            "        super().__init__(**kwargs)\n"
        )
        with tempfile.TemporaryDirectory(
            prefix="laomedo-worker-code-input-"
        ) as directory:
            _, outcome = self.invoke(self.fixture.graph, directory)
            self.assertFalse(
                (Path(directory) / "untrusted_file_code_executed").exists()
            )
        self.assertEqual(outcome.event, "failed")
        self.assertEqual(outcome.code, "github_graph_runtime_unavailable")


@unittest.skipUnless(
    os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "An explicitly built local graph worker image is required",
)
class ContainerGraphWorkerTests(NativeGraphWorkerTests):
    """Same native contract inside a real container; broker replies are synthetic."""

    def worker_command(self):
        """Use a pinned image with no host mounts, network or inherited credentials."""
        image = os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"]
        self.assertRegex(image, r"^sha256:[0-9a-f]{64}$")
        runtime = BaseDockerRuntime(
            GraphWorkerSettings(
                image_id=image, lease_state=Path(self.container.directory.name)
            )
        )
        return [
            *self.container.arguments(),
            "--interactive",
            *runtime._hardening_arguments(),
            image,
        ]

    def run_worker(self, graph, directory, reply=None):
        """Guarantee owned-container cleanup even if a native child hangs."""
        with DockerTestContainer() as container:
            self.container = container
            return super().run_worker(graph, directory, reply)
