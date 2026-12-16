"""Curated provider application built on the API-only credential broker."""

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID
from copy import deepcopy
from pathlib import Path
import stat

from fastapi import Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse
from laomedo.agents.agents.base.utils import _git_tree
from langflow.services.auth.utils import get_current_active_user, get_optional_user
from langflow.services.deps import get_settings_service

from laomedo.integrations.langflow.authentication.broker import PrivateBrokerRuntime
from laomedo.integrations.langflow.authentication.errors import PrivateSessionError
from laomedo.integrations.langflow.authentication.private_requests import (
    read_private_json,
)
from laomedo.integrations.langflow.execution.providers.catalog import (
    ProviderComponentCatalog,
)
from laomedo.integrations.langflow.execution.providers.executor import (
    ProviderGraphExecutor,
)
from laomedo.integrations.langflow.execution.providers.settings import (
    PROVIDER_GRAPH_BODY_BYTES,
    ProviderAppSettings,
)
from laomedo.integrations.langflow.operational_storage.service import OperationalStorage
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)


class ProviderBrowserRoutes:
    """Fixed metadata and pure-data Flow adapters, with no component execution APIs."""

    def __init__(self, catalog, policy):
        self.catalog, self.policy = catalog, policy

    async def components(self, user=Depends(get_current_active_user)):
        """Return only fixed installed, owner-policy-filtered component metadata."""
        return await self.catalog.for_owner(UUID(str(user.id)))

    async def examples(self):
        """No uncurated native starter graphs are installed in this deployment."""
        return []

    async def configuration(self, user=Depends(get_optional_user)):
        """Report the fixed catalog's real editing policy using native config fields."""
        from langflow.api.v1.endpoints import get_config

        response = await get_config(user=user)
        return response.model_dump(mode="json") | {"allow_custom_components": False}

    async def disabled_component_refresh(self, user=Depends(get_current_active_user)):
        """Reject native code-refresh hooks before reading or evaluating posted code."""
        raise HTTPException(
            403, detail="Custom component refresh is disabled in this catalog-only app."
        )

    async def disabled_auto_login(self):
        """Tell the existing UI to use explicit profile login without minting tokens."""
        raise HTTPException(403, detail={"auto_login": False})

    async def health(self, request: Request):
        """Report the broker lifespan's readiness without constructing graph services."""
        if not request.app.state.laomedo_provider.ready:
            raise HTTPException(503, detail="unavailable")
        return {"status": "ok"}

    async def unknown_api(self):
        """Keep absent APIs absent instead of returning the SPA's HTML fallback."""
        raise HTTPException(404, detail="Not Found")

    async def validation_failure(self, request: Request, error: RequestValidationError):
        """Never reflect rejected graph fields or credential-shaped input in errors."""
        code = (
            "isolated_graph_unsupported"
            if request.url.path.startswith(("/api/v1/flows", "/api/v2/workflows"))
            else "provider_request_refused"
        )
        return JSONResponse(
            {"detail": {"code": code}},
            status_code=422,
            headers={"Cache-Control": "no-store"},
        )

    async def admit_history_read(
        self,
        request: Request,
        response: Response,
        user=Depends(get_current_active_user),
    ):
        """Require a private browser lease before returning saved run history."""
        try:
            await self.policy.authorize(request, user)
        except PrivateSessionError as error:
            raise HTTPException(403, detail={"code": error.code}) from None
        response.headers["Cache-Control"] = "no-store"

    async def read_builds(self, flow_id: UUID, user=Depends(get_current_active_user)):
        """Load retained native builds through the owner-only repository query."""
        from langflow.services.database.models.vertex_builds.crud import (
            get_vertex_builds_by_flow_id,
        )
        from langflow.services.database.models.vertex_builds.model import (
            VertexBuildMapModel,
        )
        from langflow.services.deps import session_scope

        async with session_scope() as session:
            builds = await get_vertex_builds_by_flow_id(session, flow_id, user.id)
            return VertexBuildMapModel.from_list_of_dicts(builds)

    async def admit_flow_write(
        self, request: Request, user=Depends(get_current_active_user)
    ):
        """Refuse publication, filesystem bindings and untrusted code before persistence."""
        try:
            context = await self.policy.authorize(request, user)
            self.policy.mutation(request, context, methods=frozenset({"POST", "PATCH"}))
        except PrivateSessionError as error:
            raise HTTPException(403, detail={"code": error.code}) from None
        try:
            payload = await read_private_json(
                request, max_bytes=PROVIDER_GRAPH_BODY_BYTES
            )
            if not isinstance(payload, dict) or any(
                payload.get(field)
                for field in (
                    "fs_path",
                    "mcp_enabled",
                    "a2a_enabled",
                    "webhook",
                    "is_component",
                    "endpoint_name",
                )
            ):
                raise ValueError
            if payload.get("access_type") not in (None, "PRIVATE"):
                raise ValueError
            if payload.get("data") is not None:
                self.catalog.admission.effective_graph(payload["data"])
                # Native Flow persistence can also stage MCP credentials. Use
                # its pure extractor to refuse that effect before its writer.
                from langflow.api.utils.mcp.flow_secrets import (
                    extract_and_strip_mcp_secrets,
                )

                carried, variables = extract_and_strip_mcp_secrets(
                    deepcopy(payload["data"])
                )
                if carried or variables:
                    raise ValueError
                from laomedo.integrations.langflow.execution.providers.mcp import (
                    RegisteredMcpTools,
                )

                await RegisteredMcpTools.check_saved_graph(
                    getattr(user, "id", None), payload["data"], self.catalog.admission
                )
            selected = request.path_params.get("flow_id")
            if selected is not None:
                from langflow.services.database.models.flow.model import Flow
                from langflow.services.deps import session_scope

                async with session_scope() as session:
                    existing = await session.get(Flow, UUID(str(selected)))
                    if existing is None or existing.user_id != UUID(str(user.id)):
                        raise ValueError
                    if any(
                        getattr(existing, field)
                        for field in (
                            "fs_path",
                            "mcp_enabled",
                            "a2a_enabled",
                            "webhook",
                            "is_component",
                        )
                    ):
                        raise ValueError
        except Exception:
            raise HTTPException(
                422, detail={"code": "assistant_input_invalid"}
            ) from None

    def install(self, app):
        """Mount explicit safe handlers, never the native router or graph application."""
        from langflow.api.v1.endpoints import get_version
        from langflow.api.v1.flows import (
            read_flows,
            read_flow,
            create_flow,
            update_flow,
        )
        from langflow.api.v1.folders import router as folders
        from langflow.api.v1.projects import read_projects, read_project
        from langflow.api.v1.traces import get_trace, get_traces
        from laomedo.integrations.langflow.authentication.history import (
            ProviderHistoryReads,
        )
        from langflow.services.database.models.folder.model import (
            FolderListRead,
            FolderReadWithFlows,
        )
        from langflow.services.database.models.folder.pagination_model import (
            FolderWithPaginatedFlows,
        )

        app.add_exception_handler(RequestValidationError, self.validation_failure)
        app.add_api_route("/api/v1/all", self.components, methods=["GET"])
        app.add_api_route("/api/v1/config", self.configuration, methods=["GET"])
        app.add_api_route(
            "/api/v1/custom_component/update",
            self.disabled_component_refresh,
            methods=["POST"],
        )
        app.add_api_route("/api/v1/version", get_version, methods=["GET"])
        app.add_api_route("/health", self.health, methods=["GET"])
        app.add_api_route("/health_check", self.health, methods=["GET"])
        app.add_api_route(
            "/api/v1/auto_login", self.disabled_auto_login, methods=["GET"]
        )
        app.add_api_route(
            "/api/v1/flows/basic_examples/", self.examples, methods=["GET"]
        )
        for path in ("/api/v1/flows", "/api/v1/flows/"):
            app.add_api_route(path, read_flows, methods=["GET"])
            app.add_api_route(
                path,
                create_flow,
                methods=["POST"],
                status_code=201,
                dependencies=[Depends(self.admit_flow_write)],
            )
        app.add_api_route("/api/v1/flows/{flow_id}", read_flow, methods=["GET"])
        app.add_api_route(
            "/api/v1/flows/{flow_id}",
            update_flow,
            methods=["PATCH"],
            dependencies=[Depends(self.admit_flow_write)],
        )
        # The folder listing is data-only. No folder mutation/upload or native
        # component/template/validation/run route is mounted in this process.
        for route in folders.routes:
            if (
                getattr(route, "methods", set()) == {"GET"}
                and getattr(route, "path", None) == "/folders/"
            ):
                app.add_api_route("/api/v1/folders/", route.endpoint, methods=["GET"])
        app.add_api_route(
            "/api/v1/projects/",
            read_projects,
            methods=["GET"],
            response_model=list[FolderListRead],
        )
        app.add_api_route(
            "/api/v1/projects/{project_id}",
            read_project,
            methods=["GET"],
            response_model=FolderWithPaginatedFlows | FolderReadWithFlows,
        )
        history = ProviderHistoryReads()
        for path, handler in (
            ("/api/v1/monitor/traces", get_traces),
            ("/api/v1/monitor/traces/{trace_id}", get_trace),
            ("/api/v1/monitor/builds", self.read_builds),
            ("/api/v1/monitor/messages", history.messages),
            ("/api/v1/monitor/messages/sessions", history.message_sessions),
            ("/api/v2/workflows", history.workflow_status),
        ):
            app.add_api_route(
                path,
                handler,
                methods=["GET"],
                dependencies=[Depends(self.admit_history_read)],
            )

    def install_fallback(self, app):
        """Install only after every trusted API and before the SPA catch-all."""
        app.add_api_route(
            "/api/{unknown:path}",
            self.unknown_api,
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        )


class ProviderBrokerRuntime(PrivateBrokerRuntime):
    """Opt-in catalog-only app: credentials and Python execution never co-reside.

    Ordinary custom-code Langflow deployments remain a separate mode. This app
    does not install native graph/template/editor/validation/MCP lifecycle APIs.
    Its only executable graph backend is the independently supervised worker.
    """

    def __init__(
        self, profile_runtime, private_settings, settings: ProviderAppSettings
    ):
        super().__init__(
            profile_runtime,
            private_settings,
            operational_storage=OperationalStorage(
                OperationalStorageSettings(
                    identity_database=profile_runtime.admission.database,
                    database=profile_runtime.admission.root / "operations" / "flow.db",
                )
            ),
        )
        self.settings = settings
        self.ready = False
        self.executor = self.canvas = None
        self.upstream = None

    @staticmethod
    def admit_source(source):
        """Refuse repository metadata, environment files and linked source trees.

        Models receive copies of this explicit source. Do not copy a checkout's
        ignored credentials or follow links outside the selected clean export.
        """
        try:
            if not source.is_dir() or not _git_tree(source):
                raise ValueError
            for path in (source, *source.parents):
                if path.is_symlink() or (
                    getattr(path.stat(), "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    raise ValueError
            pending = [source]
            while pending:
                for path in pending.pop().iterdir():
                    if (
                        path.name.casefold() == ".git"
                        or path.name.casefold().startswith(".env")
                        or path.is_symlink()
                        or getattr(path.stat(), "st_file_attributes", 0)
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        raise ValueError
                    if path.is_dir():
                        pending.append(path)
        except (OSError, ValueError):
            raise ValueError(
                "Provider source must be a clean, unlinked Git subdirectory."
            ) from None

    def admit_public_roots(self, *, config_root=None):
        """Keep static assets and installed code disjoint from all private state."""
        private = (
            self.profile_runtime.admission.root.resolve(),
            self.private_runtime.settings.runtime_root.resolve(),
            self.settings.worker.lease_state.resolve(),
        )
        if config_root is not None:
            private += (config_root.resolve(),)
        try:
            for root in (self.settings.components, self.settings.frontend):
                if not root.is_absolute() or not root.is_dir():
                    raise ValueError
                for path in (root, *root.parents):
                    if (
                        path.is_symlink()
                        or getattr(path.stat(), "st_file_attributes", 0)
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        raise ValueError
                public = root.resolve()
                if any(
                    public.is_relative_to(item) or item.is_relative_to(public)
                    for item in private
                ):
                    raise ValueError
            if not (self.settings.frontend / "index.html").is_file():
                raise ValueError
            pending = [self.settings.frontend]
            while pending:
                for path in pending.pop().iterdir():
                    if (
                        path.name.casefold() == ".git"
                        or path.name.casefold().startswith(".env")
                        or path.is_symlink()
                        or getattr(path.stat(), "st_file_attributes", 0)
                        & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        raise ValueError
                    if path.is_dir():
                        pending.append(path)
        except (OSError, ValueError):
            raise ValueError(
                "Provider public roots must be unlinked, compiled and separate from private state."
            ) from None

    def create_app(self):
        self.admit_public_roots()
        source = self.profile_runtime.provider_source
        roots = (
            *self.private_runtime.settings.public_roots,
            *self.private_runtime.settings.agent_mounts,
            self.settings.components,
            self.settings.frontend,
        )
        if source is not None:
            roots += (source,)
        for database in (
            self.operational_storage.settings.identity_database,
            self.operational_storage.settings.database,
        ):
            if any(
                database.resolve().is_relative_to(root.resolve())
                or root.resolve().is_relative_to(database.resolve())
                for root in roots
            ):
                raise ValueError(
                    "Provider databases must be separate from public and Agent roots."
                )
        if source is not None:
            source = source.resolve()
            for private in (
                self.profile_runtime.admission.root,
                self.private_runtime.settings.runtime_root,
            ):
                private = private.resolve()
                if source.is_relative_to(private) or private.is_relative_to(source):
                    raise ValueError(
                        "Provider source must be separate from private runtime state."
                    )
            self.admit_source(self.profile_runtime.provider_source)
        catalog = ProviderComponentCatalog(self.settings.components)
        app = super().create_app()
        config_root = get_settings_service().settings.config_dir
        if config_root is None:
            raise ValueError(
                "Provider app requires an explicit native configuration directory."
            )
        self.admit_public_roots(config_root=Path(config_root))
        from laomedo.agents.mcp.registry import McpRegistry
        from laomedo.agents.mcp.settings import McpSettings

        mcp_settings = McpSettings(
            directory=self.profile_runtime.admission.root / "mcp"
        )
        McpRegistry.install(app, mcp_settings)
        app.state.provider_connections.controllers.mcp_settings = mcp_settings
        executor = ProviderGraphExecutor(
            self.settings.worker,
            catalog,
            app.state.provider_connections.controllers,
            github_nodes=app.state.private_github_nodes,
        )
        self.executor = executor
        app.state.laomedo_provider = self
        self.configure_app(app, catalog, executor)
        from laomedo.integrations.langflow.execution.providers.browser import (
            ProviderGraphInputBoundary,
        )

        app.add_middleware(
            ProviderGraphInputBoundary, policy=self.private_runtime.policy
        )
        from laomedo.integrations.langflow.local_profiles.cookies import (
            ProfileCookieBoundary,
        )

        ProfileCookieBoundary.outermost(app)
        routes = ProviderBrowserRoutes(catalog, self.private_runtime.policy)
        routes.install_fallback(app)
        from langflow.main import setup_static_files
        from mimetypes import add_type

        add_type("text/javascript", ".js")
        setup_static_files(app, self.settings.frontend)
        self.upstream = app.router.lifespan_context
        app.router.lifespan_context = self.graph_lifespan
        return app

    def configure_app(self, app, catalog, executor):
        """Install curated data and isolated canvas routes before the SPA fallback."""
        from laomedo.integrations.langflow.execution.providers.browser import (
            ProviderCanvasRoutes,
        )
        from laomedo.agents.activity.routes import install_activity_routes

        ProviderBrowserRoutes(catalog, self.private_runtime.policy).install(app)
        self.canvas = ProviderCanvasRoutes(
            self.private_runtime.settings.origin, executor, self.private_runtime.policy
        )
        self.canvas.install(app)
        install_activity_routes(app, get_current_active_user)

    @asynccontextmanager
    async def graph_lifespan(self, app):
        """Drain this app's work before account controllers and native services close."""
        async with self.upstream(app) as state:
            if self.executor is not None:
                await self.executor.start()
            self.ready = True
            try:
                yield state
            finally:
                self.ready = False
                tasks = (
                    tuple(receipt.task for receipt in self.canvas.jobs.values())
                    if self.canvas is not None
                    else ()
                )
                for task in tasks:
                    task.cancel()
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                if self.executor is not None:
                    await self.executor.close()
                    await self.executor.reconcile()
