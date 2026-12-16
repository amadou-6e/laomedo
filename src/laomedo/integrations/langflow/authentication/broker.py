"""Trusted credential process application, without native graph execution APIs."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from langflow.api.v1.login import (
    get_session,
    login_to_get_access_token,
    logout,
    refresh_token,
)
from langflow.api.v1.schemas import Token
from langflow.api.v1.users import read_current_user
from langflow.services.database.models.user.model import UserRead
from langflow.services.rate_limit import get_rate_limiter
from langflow.services.utils import initialize_services, teardown_services
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.concurrency import run_in_threadpool

from laomedo.integrations.langflow.authentication.runtime import PrivateBrowserRuntime
from laomedo.integrations.langflow.authentication.settings import PrivateBrowserSettings
from laomedo.integrations.langflow.local_profiles.routes import profile_mode
from laomedo.integrations.langflow.local_profiles.runtime import LocalProfileRuntime
from laomedo.integrations.langflow.local_profiles.cookies import ProfileCookieBoundary
from laomedo.integrations.langflow.local_profiles.registry import LocalProfileRegistry
from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.service import OperationalStorage


class PrivateBrokerRuntime:
    """Compose trusted identity and custody without creating a Langflow graph app."""

    def __init__(
        self,
        profile_runtime: LocalProfileRuntime,
        settings: PrivateBrowserSettings,
        *,
        operational_storage: OperationalStorage | None = None,
    ):
        """Use admitted explicit runtime objects, never ambient account credentials."""
        self.profile_runtime = profile_runtime
        self.private_runtime = PrivateBrowserRuntime(settings)
        self.operational_storage = operational_storage

    def create_app(self):
        """Expose identity/private controls only; unknown native APIs remain absent.

        In particular, importing native login handlers does not install the
        main application's graph builders, component editors or MCP lifecycle.
        Profile and private runtime configuration occurs before serving traffic.
        """
        app = FastAPI(
            title="Laomedo credential broker",
            docs_url=None,
            redoc_url=None,
            openapi_url=None,
            lifespan=self.lifespan,
        )
        app.state.limiter = get_rate_limiter()
        app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
        app.add_api_route(
            "/api/v1/login",
            login_to_get_access_token,
            methods=["POST"],
            response_model=Token,
            include_in_schema=False,
        )
        app.add_api_route("/api/v1/refresh", refresh_token, methods=["POST"])
        app.add_api_route("/api/v1/logout", logout, methods=["POST"])
        app.add_api_route("/api/v1/session", get_session, methods=["GET"])
        app.add_api_route(
            "/api/v1/users/whoami",
            read_current_user,
            methods=["GET"],
            response_model=UserRead,
        )
        app.add_api_route("/api/v1/laomedo/profile-mode", profile_mode, methods=["GET"])
        self.profile_runtime.configure(app)
        if self.operational_storage is not None:
            app.state.local_profile_registry = LocalProfileRegistry(
                provision_owner=self.operational_storage.provision_owner
            )
            app.state.provision_login_project = (
                self.operational_storage.provision_login_project
            )
        self.private_runtime.configure(app)
        app.add_middleware(
            ProfileCookieBoundary, port=self.profile_runtime.admission.marker.port
        )
        return app

    @asynccontextmanager
    async def lifespan(self, app):
        """Initialize trusted database/auth services without graph startup tasks."""
        if self.operational_storage is not None:
            async with self.storage_lifespan():
                yield
            return
        await initialize_services()
        try:
            yield
        finally:
            await teardown_services()

    @asynccontextmanager
    async def storage_lifespan(self):
        """Route after native migration and before profile or operational writes."""
        from langflow.services.deps import (
            get_db_service,
            get_settings_service,
            session_scope,
        )
        from langflow.services.utils import (
            clean_transactions,
            clean_vertex_builds,
            setup_superuser,
        )
        from lfx.services.manager import get_service_manager

        storage = self.operational_storage
        await run_in_threadpool(storage.preflight)
        initialized = False
        try:
            database = get_db_service()
            await initialize_services(skip_superuser_setup=True)
            initialized = True
            if get_db_service() is not database:
                raise OperationalStorageError()
            settings = get_settings_service()
            self.profile_runtime.admission.verify_settings(settings)
            await storage.install(database)
            async with session_scope() as session:
                await setup_superuser(settings, session)
                await session.commit()
            async with session_scope() as session:
                await clean_transactions(settings, session)
                await clean_vertex_builds(settings, session)
                await session.commit()
            yield
        finally:
            try:
                if initialized:
                    await teardown_services()
                else:
                    # Incomplete schema/bootstrap cannot safely run identity cleanup.
                    await get_service_manager().teardown()
            finally:
                await storage.close()
