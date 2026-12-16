"""Compose the existing catalog broker in a fresh filtered foreground process."""

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from pydantic import TypeAdapter, ValidationError

from laomedo.host.leases.client import LeaseClient
from laomedo.integrations.langflow.execution.base import BaseDockerRuntime
from laomedo.integrations.langflow.execution.utils import private_state_path
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings
from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.local_profiles.models import (
    CatalogProfileMarker,
    ProfileRuntimeMarker,
)
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)
from laomedo.integrations.langflow.operational_storage.maintenance.restart import (
    CatalogRestartAdmission,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)


class CatalogAppLauncher:
    """Admit explicit state and compose only the credential-safe catalog app."""

    def __init__(self, settings: Settings):
        if (
            not settings.private_connections
            or sys.platform != "win32"
            or sys.version_info < (3, 11)
        ):
            raise ValueError("Private mode requires the supported local runtime.")
        self.settings = settings
        self.worker = GraphWorkerSettings(
            image_id=settings.worker_image, lease_state=settings.worker_lease_state
        )
        self.catalog_marker: CatalogProfileMarker | None = None

    def admit_state(self) -> None:
        """Preserve recognized identity; only a caller-selected empty root is fresh."""
        self.catalog_marker = None
        assert_startable(self.settings.state)
        self.settings.validate_paths()
        self.admit_activity()
        root = self.settings.state
        marker_path = root / PROFILE_RUNTIME_MARKER_NAME
        marker = ProfileRuntimeMarker(
            purpose="laomedo-local-profiles", version=1, port=self.settings.port
        )
        private_state_path(marker_path)
        if root.exists() and any(root.iterdir()):
            try:
                existing = TypeAdapter(
                    ProfileRuntimeMarker | CatalogProfileMarker
                ).validate_json(marker_path.read_text(encoding="utf-8-sig"))
                if isinstance(existing, CatalogProfileMarker):
                    if existing.port != marker.port:
                        raise ValueError(
                            "Existing profile identity, history or origin could not be verified."
                        )
                    CatalogRestartAdmission(root).verify(existing)
                    self.catalog_marker = existing
                    return
                key = root / "langflow" / "secret_key"
                private_state_path(key)
                operations = root / "operations" / "flow.db"
                private_state_path(operations)
                if (
                    existing != marker
                    or not key.is_file()
                    or key.stat().st_size == 0
                    or not operations.is_file()
                    or operations.stat().st_size == 0
                ):
                    raise ValueError(
                        "Existing profile identity, history or origin could not be verified."
                    )
                with closing(
                    sqlite3.connect(operations.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    tables = {
                        row[0]
                        for row in db.execute(
                            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        )
                    }
                if tables != OPERATIONAL_TABLES:
                    raise ValueError(
                        "Existing profile identity, history or origin could not be verified."
                    )
            except (OSError, ValidationError, sqlite3.Error):
                raise ValueError(
                    "Existing profile identity, history or origin could not be verified."
                ) from None
        else:
            root.mkdir(parents=True, exist_ok=True)
            with marker_path.open("x", encoding="utf-8") as output:
                output.write(marker.model_dump_json())

    def admit_activity(self) -> None:
        """Refuse identity/custody or unrelated databases before activity writes."""
        settings = self.settings
        path = settings.activity_db or settings.state / "activity.db"
        private_state_path(path)
        blocked = tuple(
            settings.state / name
            for name in (
                "langflow",
                "private-github",
                "provider-connections",
                "provider-runs",
                "mcp",
                "registry",
            )
        ) + (settings.worker_lease_state,)
        if any(path.resolve().is_relative_to(root.resolve()) for root in blocked):
            raise ValueError(
                "Activity history must be separate from identity and credential state."
            )
        for reserved in (
            settings.state / PROFILE_RUNTIME_MARKER_NAME,
            settings.state / "operations" / "flow.db",
        ):
            if path.resolve() == reserved.resolve() or (
                path.exists() and reserved.exists() and path.samefile(reserved)
            ):
                raise ValueError(
                    "Activity history cannot replace another runtime store."
                )
        if not path.exists():
            return
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("Activity history could not be verified.")
                tables = {
                    row[0]
                    for row in db.execute(
                        "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    )
                }
                if any(not name.startswith("agent_activity_") for name in tables):
                    raise ValueError(
                        "The selected file is not an activity history database."
                    )
        except sqlite3.Error:
            raise ValueError("Activity history could not be verified.") from None

    def create_app(self):
        """Reuse the catalog factory; do not construct native arbitrary-code routes."""
        from laomedo.integrations.langflow.authentication.provider import (
            ProviderBrokerRuntime,
        )
        from laomedo.integrations.langflow.authentication.settings import (
            PrivateBrowserSettings,
        )
        from laomedo.integrations.langflow.execution.providers.settings import (
            ProviderAppSettings,
        )
        from laomedo.integrations.langflow.local_profiles.runtime import (
            LocalProfileRuntime,
        )
        import laomedo

        settings = self.settings
        namespace = str(settings.components / "laomedo")
        if namespace not in laomedo.__path__:
            laomedo.__path__.append(namespace)
        return ProviderBrokerRuntime(
            LocalProfileRuntime(
                settings.state,
                provider_source=settings.provider_source,
                catalog_marker=self.catalog_marker,
            ),
            PrivateBrowserSettings(
                origin=f"http://127.0.0.1:{settings.port}",
                runtime_root=settings.state / "private-github",
                public_roots=(
                    settings.state / "registry",
                    settings.frontend,
                    settings.components,
                ),
                agent_mounts=(
                    (settings.provider_source,)
                    if settings.provider_source is not None
                    else ()
                ),
            ),
            ProviderAppSettings(
                components=settings.components,
                frontend=settings.frontend,
                worker=self.worker,
            ),
        ).create_app()

    def run(self) -> None:
        """Verify prerequisites, admit state and serve the fixed loopback origin."""
        assert_startable(self.settings.state)
        self.settings.validate_paths()
        LeaseClient.service_info(self.settings.worker_lease_state)
        asyncio.run(BaseDockerRuntime(self.worker).verify_image())
        self.admit_state()
        import uvicorn

        uvicorn.run(
            self.create_app,
            factory=True,
            host="127.0.0.1",
            port=self.settings.port,
            access_log=False,
            workers=1,
        )
