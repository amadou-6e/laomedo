"""Provider job driver reusing pinned native catalog and constructor admission."""

from lfx.graph import Graph

import asyncio
from contextlib import redirect_stdout
import json
import sys
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.models import GitHubNodeOperation
from laomedo.github.pull_requests.context import context_value
from laomedo.integrations.langflow.feedback.models import PRFeedbackTopology
from laomedo.integrations.langflow.graph_admission.catalog import GitHubGraphCatalog
from laomedo.integrations.langflow.graph_admission.node_runs import (
    GitHubNodeRunAdmission,
)
from laomedo.integrations.langflow.execution.worker.channel import GraphWorkerChannel
from laomedo.integrations.langflow.execution.worker.errors import GraphWorkerError
from laomedo.integrations.langflow.execution.worker.models import GraphWorkerResult
from laomedo.integrations.langflow.execution.providers.channel import (
    ProviderWorkerChannel,
    ProviderWorkerEvents,
)
from laomedo.integrations.langflow.execution.providers.models import ProviderWorkerJob


class NativeProviderGraphWorker:
    """Install only a credential-free provider pipe in this fresh process."""

    job_model = ProviderWorkerJob
    channel_type = ProviderWorkerChannel

    def _graph_class(self):
        return ProviderProgressGraph

    def _event_manager(self, job):
        from lfx.events.event_manager import create_default_event_manager

        channel = self.channel_type._active
        if channel is None or channel.job.job_id != job.job_id:
            from laomedo.integrations.langflow.execution.worker.errors import (
                GraphWorkerError,
            )

            raise GraphWorkerError()
        return create_default_event_manager(ProviderWorkerEvents(channel))

    @staticmethod
    def _check_graph(catalog, job, payload):
        """Normalize the actual native payload and check its approved digest/source."""
        effective = GitHubNodeRunAdmission.executable_graph(
            catalog.effective_graph(payload)
        )
        if GitHubRunAuthority.digest_graph(effective) != job.graph_digest:
            raise GraphWorkerError()
        return effective

    @staticmethod
    def _bind_saved_operations(graph, catalog, job, nodes):
        """Restore typed literals skipped by native handle-only parameter projection."""
        for node_id in job.private_github:
            data = nodes[node_id]
            vertex = graph.get_vertex(node_id)
            kind = catalog.classification(data["type"])
            resource, _, field = GitHubNodeRunAdmission.NODE_FIELDS[kind]
            if vertex.get_incoming_edge_by_target_param(field) is not None:
                continue
            entry = data["node"]["template"].get(field, {})
            value = entry.get("value")
            if not value:
                continue
            if entry.get("type") != "other":
                raise GraphWorkerError()
            if resource == "issue":
                intent = GitHubNodeOperation.model_validate(value)
            else:
                intent = context_value(value, private=True)
                if not isinstance(intent.operation, GitHubNodeOperation):
                    continue
            vertex.update_raw_params(
                {field: intent.model_dump(mode="json", exclude_unset=True)},
                overwrite=True,
            )

    async def _execute(self, job):
        """Run from the pinned snapshot after native parsing and before construction.

        Native migration/substitution can alter source before constructors. Parse
        with construction disabled, validate the actual resulting graph, then
        instantiate using the pinned native warm-graph construction interface.
        No upstream profile identity, broker cookie or credential is installed.
        """
        catalog = GitHubGraphCatalog(job.catalog)
        effective = self._check_graph(catalog, job, job.graph)
        graph = self._graph_class().from_payload(
            effective,
            flow_id=str(job.flow_id),
            user_id=str(job.job_id),
            instantiate_components=False,
            emit_extension_events=False,
        )
        self._check_graph(catalog, job, graph.raw_graph_data)
        nodes = {node["id"]: node["data"] for node in effective["nodes"]}
        if len(nodes) != len(effective["nodes"]) or set(graph.vertex_map) != set(nodes):
            raise GraphWorkerError()
        if any(
            graph.get_vertex(node_id).data != data for node_id, data in nodes.items()
        ):
            raise GraphWorkerError()
        # Native parameter projection can interpret posted field metadata or
        # edges after the raw source check. The constructor executes params, so
        # fence its actual input before any vertex is allowed to instantiate.
        if any(
            graph.get_vertex(node_id).params.get("code")
            != data["node"]["template"]["code"]["value"]
            or "code" in graph.get_vertex(node_id).load_from_db_fields
            for node_id, data in nodes.items()
        ):
            raise GraphWorkerError()
        self._bind_saved_operations(graph, catalog, job, nodes)
        feedback_outputs = PRFeedbackTopology.from_payload(
            effective
        ).terminal_feedback_vertices()
        terminals = list(
            dict.fromkeys([*graph.get_terminal_nodes(), *feedback_outputs])
        )
        if job.outputs is not None and not set(job.outputs) <= set(terminals):
            raise GraphWorkerError()
        graph.set_run_id(job.job_id)
        graph.persist_messages = False
        graph._instantiate_components_in_vertices()
        graph._instantiate_components_on_initialize = True
        results = await graph.arun(
            inputs=job.inputs,
            outputs=job.outputs if job.outputs is not None else terminals,
            session_id=str(job.job_id),
            fallback_to_env_vars=False,
            event_manager=self._event_manager(job),
        )
        return [result.model_dump(mode="json") for result in results]

    async def run(self, incoming=None, outgoing=None):
        """Read one private bootstrap, run once, and emit only a bounded outcome.

        Standard graph prints go to stderr, outside the control channel. The
        host must discard/private-scope stderr and independently enforce timeout
        and container cleanup; the worker's timeout is not that security boundary.
        """
        incoming = sys.stdin.buffer if incoming is None else incoming
        outgoing = sys.stdout.buffer if outgoing is None else outgoing
        try:
            job = self.job_model.model_validate_json(
                json.dumps(GraphWorkerChannel.read_message(incoming), allow_nan=False)
            )
            self.channel_type.install(job, incoming, outgoing)
        except Exception:
            return 1
        try:
            with redirect_stdout(sys.stderr):
                outputs = await asyncio.wait_for(
                    self._execute(job), timeout=job.timeout_seconds
                )
            result = GraphWorkerResult(
                event="completed", job_id=job.job_id, outputs=outputs
            )
        except asyncio.TimeoutError:
            result = GraphWorkerResult(
                event="timed_out", job_id=job.job_id, code=GraphWorkerError.code
            )
        except Exception:
            result = GraphWorkerResult(
                event="failed", job_id=job.job_id, code=GraphWorkerError.code
            )
        try:
            GraphWorkerChannel.write_message(outgoing, result.model_dump(mode="json"))
        except GraphWorkerError:
            return 1
        return 0 if result.event == "completed" else 1


class ProviderProgressGraph(Graph):
    """Observe native vertex construction without reimplementing native scheduling.

    LFX's batch `arun` path passes the event manager to components but emits no
    vertex start/end events. Its sequential `async_start` path does. Observe the
    existing batch vertex operation so the worker retains its native scheduler.
    """

    async def build_vertex(self, vertex_id, *, event_manager=None, **kwargs):
        if event_manager is not None:
            event_manager.on_build_start(data={"id": vertex_id})
        result = await super().build_vertex(
            vertex_id, event_manager=event_manager, **kwargs
        )
        if event_manager is not None:
            event_manager.on_end_vertex(
                data={
                    "build_data": {
                        "id": vertex_id,
                        "valid": result.valid,
                        "data": result.result_dict.model_dump(mode="json"),
                    }
                }
            )
        return result
