"""Deployment boundaries checked before a private job enters Docker."""

import copy
import json
import asyncio
import os
from pathlib import Path
import tempfile
import time
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from support.docker import DockerTestContainer

from pydantic import ValidationError

from laomedo.integrations.langflow.execution.providers.container import (
    DockerProviderGraphWorker,
)
from laomedo.integrations.langflow.execution.worker.errors import GraphWorkerError
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings
from laomedo.integrations.langflow.execution.settings import DOCKER_CONTROL_OUTPUT_BYTES
from laomedo.github.node_runs.models import (
    GitHubNodeReadResult,
    GitHubNodeSelection,
)
from laomedo.github.node_runs.authority import GitHubRunAuthority
from test_github.test_node_runs.fixtures import NodeConnectionFixture
from test_langflow.test_execution.provider_fixtures import ProviderWorkerFixture
from test_langflow.test_execution.worker_fixtures import NativeWorkerFixture
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderRunAdmission,
)
from laomedo.agents.connections.models import BrowserProviderSession
from support.leases import LeaseServiceProcess


class DockerDeploymentTests(unittest.TestCase):
    """Refuse ambient credentials and weakened runtime confinement."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="laomedo-worker-settings-")
        self.addCleanup(self.directory.cleanup)
        self.settings = GraphWorkerSettings(
            image_id="sha256:" + "a" * 64,
            lease_state=Path(self.directory.name),
        )
        self.worker = ProviderWorkerFixture(self.settings).worker

    def sandbox(self):
        """A daemon inspection with the required independent isolation controls."""
        return {
            "Config": {"Image": self.settings.image_id, "User": "65532:65532"},
            "HostConfig": {
                "NetworkMode": "none",
                "ReadonlyRootfs": True,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges"],
                "Memory": 1024 * 1024 * 1024,
                "PidsLimit": 128,
                "NanoCpus": 2_000_000_000,
                "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=256m"},
            },
        }

    def test_weakened_daemon_configuration_refuses_before_dispatch(self):
        valid = self.sandbox()
        self.worker._verify_sandbox(valid)
        for section, key, value in (
            ("Config", "Image", "mutable:tag"),
            ("Config", "User", "root"),
            ("HostConfig", "NetworkMode", "bridge"),
            ("HostConfig", "ReadonlyRootfs", False),
            ("HostConfig", "CapDrop", []),
            ("HostConfig", "SecurityOpt", []),
            ("HostConfig", "Binds", ["/:/host"]),
            ("HostConfig", "Privileged", True),
            ("HostConfig", "NanoCpus", 0),
            ("HostConfig", "PortBindings", {"80/tcp": [{}]}),
            ("HostConfig", "Tmpfs", {}),
        ):
            with self.subTest(control=key):
                changed = copy.deepcopy(valid)
                changed[section][key] = value
                with self.assertRaises(GraphWorkerError):
                    self.worker._verify_sandbox(changed)
        with self.assertRaises(GraphWorkerError):
            self.worker._verify_sandbox(None)

    def test_docker_environment_does_not_inherit_provider_or_remote_authority(self):
        with patch.dict(
            os.environ,
            {
                "GH_TOKEN": "private",
                "OPENAI_API_KEY": "private",
                "DOCKER_HOST": "tcp://remote:2375",
                "DOCKER_CONTEXT": "remote",
            },
        ):
            environment = self.worker._environment()
        self.assertNotIn("GH_TOKEN", environment)
        self.assertNotIn("OPENAI_API_KEY", environment)
        self.assertNotIn("DOCKER_HOST", environment)
        self.assertEqual(environment["DOCKER_CONTEXT"], "desktop-linux")

    def test_environment_cannot_override_host_admitted_configuration(self):
        with patch.dict(os.environ, {"IMAGE_ID": "mutable:tag", "CPUS": "999"}):
            settings = GraphWorkerSettings(
                image_id=self.settings.image_id, lease_state=self.settings.lease_state
            )
        self.assertEqual(settings.cpus, 2.0)
        with self.assertRaises(ValidationError):
            GraphWorkerSettings(
                image_id="mutable:tag", lease_state=self.settings.lease_state
            )

    def test_installed_image_verification_only_inspects_the_admitted_local_digest(self):
        control = AsyncMock(
            side_effect=[
                SimpleNamespace(returncode=0, stdout=b'"unix:///var/run/docker.sock"'),
                SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps([{"Id": self.settings.image_id}]).encode(),
                ),
            ]
        )
        with (
            patch.object(self.worker, "_control", control),
            patch.dict(
                os.environ,
                {"GH_TOKEN": "synthetic-private", "HTTP_PROXY": "http://proxy.invalid"},
            ),
        ):
            self.assertEqual(
                asyncio.run(self.worker.verify_image()), self.settings.image_id
            )
        self.assertEqual(
            [call.args[0] for call in control.await_args_list],
            [
                [
                    "context",
                    "inspect",
                    "desktop-linux",
                    "--format",
                    "{{json .Endpoints.docker.Host}}",
                ],
                ["image", "inspect", self.settings.image_id],
            ],
        )
        self.assertEqual(
            control.await_args.args[1]["DOCKER_HOST"], "unix:///var/run/docker.sock"
        )
        self.assertNotIn("GH_TOKEN", control.await_args.args[1])
        self.assertNotIn("HTTP_PROXY", control.await_args.args[1])

    def test_missing_malformed_or_other_installed_image_is_not_readiness(self):
        for status, body in (
            (1, b"[]"),
            (0, b"not-json"),
            (0, b"{}"),
            (0, b"[]"),
            (0, b"[null]"),
            (0, b'[{"Id":"mutable:tag"}]'),
            (0, json.dumps([{"Id": self.settings.image_id}] * 2).encode()),
        ):
            with self.subTest(status=status, body=body):
                control = AsyncMock(
                    side_effect=[
                        SimpleNamespace(
                            returncode=0, stdout=b'"unix:///var/run/docker.sock"'
                        ),
                        SimpleNamespace(returncode=status, stdout=body),
                    ]
                )
                with (
                    patch.object(self.worker, "_control", control),
                    self.assertRaises(GraphWorkerError),
                ):
                    asyncio.run(self.worker.verify_image())

    def test_repository_state_is_not_a_private_lease_store(self):
        (Path(self.directory.name) / ".git").mkdir()
        with self.assertRaises(ValidationError):
            GraphWorkerSettings(
                image_id=self.settings.image_id,
                lease_state=Path(self.directory.name) / "runtime",
            )

    @unittest.skipUnless(
        os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
        "An explicitly built local worker image is required",
    )
    def test_exact_installed_image_is_ready_and_an_absent_digest_is_refused(self):
        image = os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"]
        settings = GraphWorkerSettings(
            image_id=image, lease_state=self.settings.lease_state
        )
        runtime = ProviderWorkerFixture(settings).worker
        self.assertEqual(asyncio.run(runtime.verify_image()), image)
        runtime.settings = settings.model_copy(
            update={"image_id": "sha256:" + "0" * 64}
        )
        with self.assertRaises(GraphWorkerError):
            asyncio.run(runtime.verify_image())


class SyntheticContainerReader:
    """Synthetic provider boundary; the supervisor and native worker remain real."""

    def __init__(self, connections):
        self.connections = connections
        self.calls = []

    async def read(self, scope, connection_id, **values):
        self.calls.append(values)
        authorization = await self.connections.authorize_read(scope, connection_id, 12)
        kind = values["kind"]
        item_path = "pull" if kind == "pr" else "issues"
        return GitHubNodeReadResult(
            authorization=authorization,
            payload={
                kind: {
                    "repository": self.connections.repository.full_name,
                    "number": 1,
                    "url": "https://github.com/"
                    + self.connections.repository.full_name
                    + f"/{item_path}/1",
                    "title": "Synthetic supervisor read",
                    "body": "Private pipe result",
                    "state": "open",
                    "labels": [],
                },
                "operation": {"status": "not_requested"},
            },
        )


class WorkerCancellationTests(unittest.IsolatedAsyncioTestCase):
    """Revocation interrupts delivery while retaining the actual host thread."""

    async def test_revocation_stops_pending_reply_and_drains_the_host_call(self):
        fixture = ProviderWorkerFixture()
        worker = fixture.worker
        started, release, stopped = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        def blocked_request(call):
            started.set()
            release.wait(3)
            stopped.set()

        fixture.dispatcher.request = blocked_request
        pending = asyncio.create_task(worker._request(object(), threading.Event()))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            fixture.plan.deadline = time.monotonic() - 1
            with self.assertRaises(GraphWorkerError):
                await asyncio.wait_for(pending, 1)
            self.assertFalse(stopped.is_set())
            self.assertEqual(len(worker._pending), 1)
        finally:
            release.set()
            await worker._finish_job(fixture.job.job_id)
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        self.assertTrue(stopped.is_set())


@unittest.skipUnless(
    os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "An explicitly built local worker image is required",
)
class DockerControlOutputTests(unittest.IsolatedAsyncioTestCase):
    """Container output cannot turn trusted Docker control into an unbounded buffer."""

    async def test_oversized_container_output_is_refused_without_returning_its_body(
        self,
    ):
        image = os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"]
        with tempfile.TemporaryDirectory(prefix="laomedo-control-limit-") as directory:
            runtime = ProviderWorkerFixture(
                GraphWorkerSettings(image_id=image, lease_state=Path(directory))
            ).worker
            for descriptor in (1, 2):
                with (
                    self.subTest(stream=descriptor),
                    DockerTestContainer() as container,
                ):
                    program = f"import os;os.write({descriptor}, b'x'*{DOCKER_CONTROL_OUTPUT_BYTES * 2})"
                    with self.assertRaises(GraphWorkerError):
                        await asyncio.wait_for(
                            runtime._control(
                                [
                                    *container.run_arguments(),
                                    *runtime._hardening_arguments(),
                                    "--entrypoint",
                                    "python",
                                    image,
                                    "-c",
                                    program,
                                ],
                                runtime._environment(),
                            ),
                            timeout=20.0,
                        )


@unittest.skipUnless(
    os.environ.get("LAOMEDO_TEST_GRAPH_WORKER_IMAGE"),
    "An explicitly built local graph worker image is required",
)
class ContainerSupervisorTests(unittest.IsolatedAsyncioTestCase):
    """Real Docker lifecycle and lease process, with synthetic GitHub responses.

    The test does not terminate the broker's process tree or claim crash recovery.
    Deployment must start the lease service independently of the broker tree.
    """

    async def test_admitted_read_revokes_authority_and_removes_its_container(self):
        for kind in ("issue", "pr"):
            with self.subTest(kind=kind):
                await self._verify_admitted_read(kind)

    async def _verify_admitted_read(self, kind):
        native = NativeWorkerFixture()
        self.addCleanup(native.close)
        native.github_graph(kind)
        connections = NodeConnectionFixture()
        native.graph["nodes"][0]["data"]["node"]["template"]["repository_url"][
            "value"
        ] = ("https://github.com/" + connections.repository.full_name)
        authority = GitHubRunAuthority(connections)
        job = native.job(native.graph, private=True)
        fixture = ProviderWorkerFixture(job=job)
        fixture.plan.profile_id = connections.owner
        fixture.plan.lease_hash = "synthetic-native-lease"
        selection = GitHubNodeSelection(
            vertex_id=native.node["id"],
            kind=kind,
            connection_id=connections.connection,
            repository=connections.repository,
            number=1,
        )
        reader = SyntheticContainerReader(connections)
        prepared = SimpleNamespace(
            github_nodes=(selection,), plan=fixture.plan, job=job
        )
        scope = connections.scope()
        admission = ProviderRunAdmission(
            scope,
            fixture.plan,
            browser=BrowserProviderSession(
                profile_id=connections.owner, lease_hash=fixture.plan.lease_hash
            ),
        )
        bridge = ProviderGitHubRun(authority, reader, prepared, admission)
        await bridge.open()
        self.addAsyncCleanup(bridge.drain)
        self.addCleanup(bridge.close)
        dispatcher = ProviderGraphDispatcher(
            fixture.controllers,
            "host-only",
            fixture.plan.graph_digest,
            admission=admission,
            private_github=bridge,
        )
        with LeaseServiceProcess() as lease:
            worker = DockerProviderGraphWorker(
                GraphWorkerSettings(
                    image_id=os.environ["LAOMEDO_TEST_GRAPH_WORKER_IMAGE"],
                    lease_state=lease.state,
                ),
                job,
                dispatcher,
            )
            sentinel = "synthetic-supervisor-ambient-credential"
            with (
                patch.dict(
                    os.environ, {"GH_TOKEN": sentinel, "GITHUB_TOKEN": sentinel}
                ),
                patch.object(worker, "_inspect", wraps=worker._inspect) as inspect,
                patch.object(
                    worker, "_verify_sandbox", wraps=worker._verify_sandbox
                ) as verify,
                patch.object(worker, "_exchange", wraps=worker._exchange) as exchange,
            ):
                result = await worker.run(job)
            verify.assert_called_once()
            (entry,) = verify.call_args.args
            _, environment = inspect.await_args_list[0].args
            self.assertEqual(entry["HostConfig"]["NetworkMode"], "none")
            self.assertFalse(entry["Mounts"])
            self.assertFalse(sentinel in json.dumps(entry["Config"]))
            exchange.assert_awaited_once()
            _, dispatched, _ = exchange.await_args.args
            self.assertFalse(sentinel in json.dumps(dispatched.private_payload()))
            absent = await worker._control(["inspect", entry["Id"]], environment)
            self.assertNotEqual(absent.returncode, 0, "Docker still sees the worker")
            self.assertRegex(absent.stderr.lower(), rb"no such (object|container):")
            await bridge.drain()
        self.assertEqual(result.event, "completed")
        self.assertIn("Private pipe result", result.model_dump_json())
        self.assertEqual(len(reader.calls), 1)
        self.assertEqual(reader.calls[0]["kind"], kind)
        self.assertNotIn(job.job_id, authority.workers)
        self.assertNotIn(job.job_id, authority.jobs)
        self.assertEqual(worker._jobs, {})
