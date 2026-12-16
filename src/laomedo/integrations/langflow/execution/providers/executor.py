"""Isolated native execution backend for the API-only account broker's assistant."""

import asyncio
from uuid import UUID, uuid4

from pydantic import SecretStr, ValidationError

from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.errors import RunnerError
from laomedo.agents.interface.models import RunnerDiagnostics
from laomedo.github.contract import repository_from_url
from laomedo.github.node_runs.authority import GitHubRunAuthority
from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubRunApproval
from laomedo.github.node_runs.settings import GITHUB_NODE_LEASE_SCOPE
from laomedo.github.issues.gateway import GitHubIssueGateway
from laomedo.github.transport.rest.public import PublicGitHubIssueTransport
from laomedo.host.mediation.store import MediationStore
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderGraphAdmission,
    ProviderRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.container import (
    DockerProviderGraphWorker,
)
from laomedo.integrations.langflow.execution.providers.dispatcher import (
    ProviderGraphDispatcher,
)
from laomedo.integrations.langflow.execution.worker.errors import GraphWorkerError
from laomedo.integrations.langflow.execution.providers.mcp import RegisteredMcpTools
from laomedo.integrations.langflow.execution.providers.github import ProviderGitHubRun
from laomedo.integrations.langflow.execution.providers.host import HostGitHubRun
from laomedo.integrations.langflow.execution.providers.history import (
    ProviderGitHubHistory,
)
from laomedo.integrations.langflow.execution.providers.models import (
    ProviderFinalEvidence,
    ProviderJobResources,
    ProviderNativeCleanup,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
)


class ProviderGraphExecutor:
    """Start only approved snapshots; retain unresolved cleanup without replaying work."""

    def __init__(self, settings, catalog, controllers, *, github_nodes=None):
        self.settings = settings
        self.catalog = catalog
        self.controllers = controllers
        self.github_nodes = github_nodes
        self.github_authority = (
            GitHubRunAuthority(github_nodes.connections)
            if github_nodes is not None
            else None
        )
        self.admission = ProviderGraphAdmission(
            controllers.service,
            catalog.admission,
            skill_store=controllers.skill_store,
            github_authority=self.github_authority,
        )
        self.jobs = {}
        self.github_instance = None
        self.start_lock = asyncio.Lock()
        self.startup_task = None

    async def start(self):
        """Retire old broker grants under the caller's exclusive process ownership."""
        async with self.start_lock:
            if self.github_nodes is None or self.github_instance is not None:
                return
            self.startup_task = asyncio.create_task(
                asyncio.to_thread(
                    self.github_nodes.mediation.revoke_lease_scope,
                    GITHUB_NODE_LEASE_SCOPE,
                )
            )
            await self._finish_preparation(self.startup_task)
            self.github_instance = str(uuid4())

    def browser(self, owner):
        """Require the real verified browser context, not graph or MCP selectors."""
        from langflow.services.auth.context import (
            AUTH_METHOD_JWT,
            get_current_auth_context,
        )
        from laomedo.integrations.langflow.provider_connections.bindings import (
            ProviderGraphBindings,
        )

        authentication = get_current_auth_context()
        browser = ProviderGraphBindings.session.get()
        if (
            ProviderGraphBindings.service is not self.controllers.service
            or authentication is None
            or authentication.method != AUTH_METHOD_JWT
            or browser is None
            or browser.profile_id != owner
        ):
            raise ProviderConnectionError("provider_session_required")
        self.controllers.service.check_lease(browser.lease_hash)
        return browser

    def validate_graph(self, owner, flow_id, graph):
        """Dry-plan current isolated support without creating jobs or native authority."""
        browser = self.browser(owner)
        return self.admission.prepare(
            owner, browser.lease_hash, flow_id or uuid4(), uuid4(), graph
        )

    async def check_registered(self, prepared, *, scope):
        """Dry-check registered ownership/version without discovery or native grants."""
        admission = ProviderRunAdmission(
            scope, prepared.plan, browser=self.browser(prepared.plan.profile_id)
        )
        await admission.check()
        if prepared.mcps:
            await RegisteredMcpTools(
                self.controllers.service, prepared, admission=admission
            ).check()
        return admission

    async def prepare_github(self, prepared, *, scope):
        """Verify one combined write description without jobs, native grants or effects."""
        await scope.revalidate()
        if scope.owner_id != prepared.plan.profile_id:
            raise GitHubNodeAuthorizationError()
        if not any(node.operations for node in prepared.github_nodes):
            return GitHubRunApproval()
        if self.github_authority is None:
            raise GitHubNodeAuthorizationError()
        try:
            reference, nodes = await asyncio.wait_for(
                self.github_authority.prepare(
                    scope,
                    prepared.job.flow_id,
                    prepared.job.graph,
                    prepared.github_nodes,
                ),
                timeout=PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            raise GitHubNodeAuthorizationError() from None
        return GitHubRunApproval(reference=reference, nodes=nodes)

    async def execute(
        self,
        snapshot,
        request,
        actor,
        run_id,
        *,
        scope,
        on_event=None,
        github_approval=None,
    ):
        """Project the actual isolated result into the existing assistant evidence owner."""
        from lfx.graph.schema import RunOutputs
        from langflow.api.v1.schemas import RunResponse
        from langflow.services.deps import get_job_service
        from langflow.services.database.models.jobs.model import JobStatus

        owner, job_id = UUID(str(actor.id)), UUID(str(run_id))
        browser = self.browser(owner)
        if UUID(str(snapshot.user_id)) != owner or job_id in self.jobs:
            raise ProviderConnectionError("verified_review_unavailable")
        graph = snapshot.data
        if request.input_value:
            graph = self.admission.input_graph(
                graph, request.input_value, request.input_type
            )
        prepared = self.admission.prepare(
            owner, browser.lease_hash, UUID(str(snapshot.id)), job_id, graph
        )
        admission = ProviderRunAdmission(scope, prepared.plan, browser=browser)
        await admission.check()
        if github_approval is not None and not any(
            node.operations for node in prepared.github_nodes
        ):
            raise GitHubNodeAuthorizationError()
        if request.output_component in {item.vertex_id for item in prepared.mcps}:
            raise ProviderConnectionError("mcp_tool_not_selected")
        job = prepared.job.model_copy(
            update={
                "outputs": (
                    [request.output_component] if request.output_component else None
                )
            }
        )
        jobs = get_job_service()
        state = ProviderJobResources()
        self.jobs[job_id] = state
        worker = dispatcher = capability = activity = private_github = host_github = (
            None
        )
        created = succeeded = False
        failure_code = None
        original_error = None
        try:
            # Native job UUID uniqueness is the durable replay barrier. This
            # API-only app has no native queue consumer or graph recovery loop.
            await jobs.create_job(
                job_id,
                UUID(str(snapshot.id)),
                user_id=owner,
                initial_metadata={"execution_owner": "laomedo-isolated-provider"},
            )
            created = True
            await jobs.update_job_status(job_id, JobStatus.IN_PROGRESS)
            if prepared.github_nodes:
                private_github = ProviderGitHubRun(
                    self.github_authority,
                    self.github_nodes,
                    prepared,
                    admission,
                    service_instance=self.github_instance,
                    feedbacks=tuple(
                        item
                        for item in prepared.feedbacks
                        if item.pr_vertex in job.private_github
                    ),
                )
                state.github = private_github
                try:
                    await asyncio.wait_for(
                        private_github.open(github_approval),
                        timeout=PROVIDER_AUTHORIZATION_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    raise GitHubNodeAuthorizationError() from None
            if prepared.mcps:
                resources = RegisteredMcpTools(
                    self.controllers.service, prepared, admission=admission
                )
                state.mcp = resources
                plan = await resources.prepare()
                prepared = prepared.model_copy(update={"plan": plan})
            capability = self.controllers.graph_runs.admit(prepared.plan)
            await admission.check()
            await self._prepare_native(capability, prepared.plan.graph_digest)
            if prepared.host_nodes:
                host_github = HostGitHubRun(
                    prepared,
                    admission,
                    feedbacks=tuple(
                        item
                        for item in prepared.feedbacks
                        if item.pr_vertex in job.host_github
                    ),
                )
                state.host_github = host_github
            gateway = await asyncio.to_thread(self._public_gateway, prepared)
            from laomedo.agents.activity.settings import Settings as ActivitySettings
            from laomedo.integrations.langflow.execution.providers.activity import (
                ProviderGraphActivity,
            )

            database = ActivitySettings().database
            activity = (
                ProviderGraphActivity(database, self.controllers, prepared.plan, job_id)
                if database
                else None
            )
            dispatcher = ProviderGraphDispatcher(
                self.controllers,
                capability,
                prepared.plan.graph_digest,
                prepared.issues,
                gateway=gateway,
                activity=activity,
                worker_graph_digest=job.graph_digest,
                mcp_resources=state.mcp,
                private_github=private_github,
                host_github=host_github,
                github_history=(
                    ProviderGitHubHistory(prepared.plan, job_id)
                    if private_github is not None
                    else None
                ),
                admission=admission,
            )
            state.dispatcher = dispatcher
            worker = DockerProviderGraphWorker(self.settings, job, dispatcher)
            worker.on_event = on_event
            state.worker = worker
            result = await worker.run(job)
            if result.event != "completed":
                if dispatcher.failures:
                    raise RunnerError(list(dispatcher.failures.values())[-1]["code"])
                raise GraphWorkerError()
            succeeded = True
            # Native completion is independent of permission to release its outputs.
            await admission.check()
            await asyncio.to_thread(self.admission.check_resources, graph)
            if state.mcp is not None:
                await state.mcp.check()
            return RunResponse(
                outputs=[RunOutputs.model_validate(value) for value in result.outputs],
                session_id=str(job_id),
            )
        except BaseException as error:
            original_error = error
            if isinstance(error, Exception):
                failure_code = (
                    RunnerDiagnostics.safe_code(getattr(error, "code", None))
                    or "provider_runner_unavailable"
                )
            raise
        finally:
            try:
                # Capture the host's original evidence, but validate it only after
                # cleanup so malformed diagnostics cannot keep authority alive.
                nodes = (
                    list(dispatcher.node_outcomes.values())
                    if dispatcher is not None
                    else []
                )
                failures = (
                    list(dispatcher.failures.values())
                    if dispatcher is not None
                    else (
                        [{"operation": "preparation", "code": failure_code}]
                        if failure_code
                        else []
                    )
                )
                if private_github is not None:
                    state.github = private_github
                    await self._close_github(job_id)
                await self._close_github(job_id, resource="host_github")
                await self._close_mcp(job_id)
                if worker is None and capability is not None:
                    await self._close_native(job_id, capability)
                elif worker is not None and (
                    worker.stops is None
                    or any(not item.settled for item in worker.stops)
                ):
                    state.worker_cleanup_pending = True
                if created:
                    evidence_error = None
                    try:
                        evidence = ProviderFinalEvidence(
                            nodes=nodes,
                            failures=failures,
                            completed=succeeded,
                        )
                    except ValidationError as error:
                        evidence_error = error
                        evidence = ProviderFinalEvidence(
                            nodes=[],
                            completed=False,
                            failures=[
                                {
                                    "operation": "finalization",
                                    "code": failure_code
                                    or "provider_runner_unavailable",
                                }
                            ],
                        )
                    state.evidence = evidence
                if created:
                    try:
                        if activity is not None:
                            activity.close()
                    finally:
                        await self._record_final(job_id)
                    if evidence_error is not None:
                        raise evidence_error
            except Exception:
                if original_error is None:
                    raise
            finally:
                # Reconciliation must not race this job's final evidence writes.
                state.active = False
                self._retire_job(job_id)

    def _cleanup_confirmed(self, job_id):
        """Observe all resource receipts from this job's single lifecycle owner."""
        state = self.jobs.get(job_id)
        return state is None or state.cleanup_confirmed

    def _retire_job(self, job_id):
        """Forget only an inactive, settled job with no unpersisted evidence."""
        state = self.jobs.get(job_id)
        if state is not None and state.finished:
            self.jobs.pop(job_id)

    async def _record_final(self, job_id):
        """Persist all original final evidence; cleanup alone cannot complete a run."""
        from langflow.services.deps import get_job_service
        from langflow.services.database.models.jobs.model import JobStatus

        state = self.jobs[job_id]
        evidence = state.evidence
        if state.dispatcher is not None:
            try:
                # Gateway replies can settle during cleanup or a later retry.
                # Preserve the original native completion; refresh observations only.
                evidence = ProviderFinalEvidence(
                    nodes=list(state.dispatcher.node_outcomes.values()),
                    failures=list(state.dispatcher.failures.values()),
                    completed=evidence.completed,
                )
                state.evidence = evidence
            except ValidationError:
                # An earlier validation failure already retained a safe fallback.
                # Never replace that record with malformed late diagnostics.
                pass
        settled = self._cleanup_confirmed(job_id)
        jobs = get_job_service()
        if state.dispatcher is not None and state.dispatcher.github_history is not None:
            await self._drain_task(
                asyncio.create_task(
                    state.dispatcher.github_history.persist(evidence.completed)
                )
            )
        await self._drain_task(
            asyncio.create_task(
                jobs.update_job_metadata(job_id, evidence.to_metadata(settled))
            )
        )
        await self._drain_task(
            asyncio.create_task(
                jobs.update_job_status(
                    job_id,
                    JobStatus.COMPLETED if evidence.completed else JobStatus.FAILED,
                    finished_timestamp=True,
                )
            )
        )
        if settled:
            state.evidence = None

    async def reconcile(self):
        """Retry each inactive job's cleanup/evidence; never replay graph work."""
        for job_id, state in tuple(self.jobs.items()):
            if state.active:
                continue
            await self._close_mcp(job_id)
            await self._close_github(job_id)
            await self._close_github(job_id, resource="host_github")
            await self._close_native(job_id)
            if state.worker_cleanup_pending:
                try:
                    await state.worker._finish_job(job_id)
                except Exception:
                    continue
                if state.worker.stops is not None and all(
                    item.settled for item in state.worker.stops
                ):
                    state.worker_cleanup_pending = False
            if state.evidence is not None and state.cleanup_confirmed:
                try:
                    await self._record_final(job_id)
                except Exception:
                    continue
            self._retire_job(job_id)

    async def close(self):
        """Revoke/drain each retained job's private resources during app teardown."""
        for job_id in tuple(self.jobs):
            await self._close_github(job_id)
            await self._close_native(job_id)
            await self._close_mcp(job_id)

    def _public_gateway(self, prepared):
        """Use anonymous REST only; saved GitHub accounts are outside this example."""
        transports = {
            repository_from_url(issue.repository_url): PublicGitHubIssueTransport(
                repository_from_url(issue.repository_url)
            )
            for issue in prepared.issues
        }
        return GitHubIssueGateway(
            transports,
            MediationStore(self.controllers.root / "graph-public-issues.sqlite"),
            lambda reference: None,
        )

    async def _prepare_native(self, capability, graph_digest):
        """Drain bounded native discovery even if Stop is requested repeatedly."""
        preparation = asyncio.create_task(
            asyncio.to_thread(self.controllers.prepare_graph, capability, graph_digest)
        )
        return await self._finish_preparation(preparation)

    async def _finish_preparation(self, preparation):
        """Settle actual preparation before preserving cancellation or retrying it."""
        cancelled = False
        while not preparation.done():
            try:
                await asyncio.shield(preparation)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        if cancelled:
            if not preparation.cancelled():
                preparation.exception()
            raise asyncio.CancelledError()
        return preparation.result()

    async def _close_native(self, job_id, capability=None):
        """Drain native finish through cancellation; retain failed cleanup for retry."""
        state = self.jobs.get(job_id)
        if state is None:
            return
        receipt = state.native
        if receipt is None:
            if capability is None:
                return
            receipt = ProviderNativeCleanup(
                capability=SecretStr(capability),
                task=asyncio.create_task(
                    asyncio.to_thread(self.controllers.finish_graph, capability)
                ),
            )
            state.native = receipt
        elif receipt.task.done():
            receipt = receipt.model_copy(
                update={
                    "task": asyncio.create_task(
                        asyncio.to_thread(
                            self.controllers.finish_graph,
                            receipt.capability.get_secret_value(),
                        )
                    )
                }
            )
            state.native = receipt
        try:
            observations = await self._drain_task(receipt.task)
        except (Exception, asyncio.CancelledError):
            return
        if all(item.settled for item in observations):
            state.native = None

    async def _close_github(self, job_id, *, resource="github"):
        """Retain a revoked receipt until inner gateway threads have really stopped."""
        state = self.jobs.get(job_id)
        if resource not in {"github", "host_github"}:
            raise GitHubNodeAuthorizationError()
        resources = getattr(state, resource) if state is not None else None
        if resources is None:
            return
        try:
            resources.close()
        except Exception:
            return
        cleanup = asyncio.create_task(resources.drain())
        try:
            await self._drain_task(cleanup)
        except (Exception, asyncio.CancelledError):
            return
        setattr(state, resource, None)

    async def _close_mcp(self, job_id):
        """Drain exact resource teardown despite repeated cancellation; retain failures."""
        state = self.jobs.get(job_id)
        resources = state.mcp if state is not None else None
        if resources is None:
            return
        cleanup = asyncio.create_task(resources.close())
        try:
            await self._drain_task(cleanup)
        except (Exception, asyncio.CancelledError):
            return
        state.mcp = None

    async def _drain_task(self, cleanup):
        """Finish local cleanup or evidence storage despite repeated cancellation."""
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        return cleanup.result()
