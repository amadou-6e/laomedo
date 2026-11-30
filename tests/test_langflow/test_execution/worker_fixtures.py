"""Fresh native graph and cold-process setup for the current worker protocol."""

from contextlib import ExitStack
import importlib.util
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.integrations.langflow.graph_admission.catalog import GitHubGraphCatalog
from laomedo.integrations.langflow.graph_admission.node_runs import (
    GitHubNodeRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderWorkerCall,
    ProviderWorkerJob,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_WORKER_MODULE,
)
from laomedo.integrations.langflow.execution.worker.channel import GraphWorkerChannel
from laomedo.integrations.langflow.execution.worker.models import GraphWorkerResult
from support.paths import repository_root


class NativeWorkerFixture:
    """Own component imports and a fresh job, without provider accounts or inference."""

    def __init__(self):
        """Own only this fixture's module imports, graph and captured pipe calls."""
        self.resources = ExitStack()
        self.calls = []

    def close(self):
        """Restore imported module state without touching another fixture."""
        self.resources.close()

    def configure_graph(self, component):
        """Pin the supplied installed component's current code and metadata."""
        self.node = component.to_frontend_node()
        self.catalog = GitHubGraphCatalog.capture(
            {"io": {self.node["data"]["type"]: self.node["data"]["node"]}}
        ).snapshot
        self.graph = GitHubNodeRunAdmission.executable_graph(
            {"nodes": [self.node], "edges": []}
        )

    def github_graph(self, kind):
        """Load one maintained Issue/PR component without opening a connection."""
        name = "isolated_worker_" + kind + "_" + uuid4().hex
        spec = importlib.util.spec_from_file_location(
            name, repository_root() / "components/laomedo" / ("github_" + kind + ".py")
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        self.resources.callback(sys.modules.pop, name, None)
        spec.loader.exec_module(module)
        component = (
            module.LaomedoGitHubPR if kind == "pr" else module.LaomedoGitHubIssue
        )()
        component.set(
            repository_url="https://github.com/owner/repo",
            labels=[],
            state="open",
            **{kind + "_choice": "#1 Selected target"},
        )
        self.configure_graph(component)

    def job(self, graph, *, private=False):
        """Create a fresh credential-free job, optionally admitting this GitHub vertex."""
        return ProviderWorkerJob(
            job_id=uuid4(),
            flow_id=uuid4(),
            graph=graph,
            graph_digest=GitHubRunAuthority.digest_graph(graph),
            catalog=self.catalog,
            providers=(),
            private_github=(self.node["id"],) if private else (),
            timeout_seconds=30.0,
        )

    def invoke(self, graph, directory, *, reply=None, command=None):
        """Feed known single-vertex replies; retain calls for explicit test assertions."""
        self.last_job = self.job(graph, private=reply is not None)
        bootstrap = BytesIO()
        GraphWorkerChannel.write_message(bootstrap, self.last_job.private_payload())
        responses = [{"status": 200, "payload": {}}]
        if reply is not None:
            responses.append(reply)
        responses.append({"status": 200, "payload": {}})
        for request_id, response in enumerate(responses, 1):
            GraphWorkerChannel.write_message(
                bootstrap, {"version": 2, "request_id": request_id, **response}
            )
        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
        }
        environment = {
            key: value for key, value in os.environ.items() if key.upper() in allowed
        }
        environment.update(
            PYTHONPATH=str(repository_root() / "src"),
            HOME=str(directory),
            LANGFLOW_CONFIG_DIR=str(Path(directory) / "config"),
            LFX_CONFIG_DIR=str(Path(directory) / "config"),
            LANGFLOW_DO_NOT_TRACK="true",
        )
        process = subprocess.run(
            command or [sys.executable, "-m", PROVIDER_WORKER_MODULE],
            input=bootstrap.getvalue(),
            cwd=directory,
            env=environment,
            capture_output=True,
            timeout=60,
        )
        incoming = BytesIO(process.stdout)
        self.calls = []
        while True:
            value = GraphWorkerChannel.read_message(incoming)
            if "event" in value:
                return process.returncode, GraphWorkerResult.model_validate(value)
            self.calls.append(ProviderWorkerCall.model_validate(value))
