"""Fresh native services and real SQLite; no personal profiles or model calls."""

from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from langflow.services.authorization.service import LangflowAuthorizationService
from langflow.services.database.service import DatabaseService
from langflow.services.utils import setup_superuser
from lfx.services.settings.auth import AuthSettings
from lfx.services.settings.base import Settings
from lfx.services.settings.service import SettingsService
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import SQLModel

from laomedo.integrations.langflow.local_profiles.auth import LocalProfileAuthService
from laomedo.integrations.langflow.local_profiles.registry import LocalProfileRegistry
from laomedo.integrations.langflow.local_profiles.settings import SYSTEM_PROFILE_NAME
from laomedo.integrations.langflow.operational_storage.schema import OperationalSchema
from laomedo.integrations.langflow.operational_storage.service import OperationalStorage
from laomedo.integrations.langflow.operational_storage.settings import (
    OperationalStorageSettings,
)


class NativeStorageResources:
    """Own actual native database/auth services and restore their explicit bindings."""

    def __init__(self):
        self.temporary = TemporaryDirectory(prefix="laomedo-native-storage-")
        self.root = Path(self.temporary.name)
        self.bindings = ExitStack()
        self.database = self.storage = None
        self.provisioned = []

    async def open(self):
        """Create only temporary canonical state; native bootstrap uses routed sessions."""
        self.settings = OperationalStorageSettings(
            identity_database=self.root / "identity.db",
            database=self.root / "operations.db",
        )
        config = self.root / "config"
        config.mkdir()
        environment = {
            "LANGFLOW_CONFIG_DIR": str(config),
            "LANGFLOW_DATABASE_URL": "sqlite:///"
            + self.settings.identity_database.as_posix(),
            "LANGFLOW_DB_CONNECTION_SETTINGS": "{}",
            "LANGFLOW_SQLITE_PRAGMAS": "{}",
            "LANGFLOW_DATABASE_CONNECTION_RETRY": "false",
            "LANGFLOW_OTEL_DB_SPANS": "false",
        }
        with patch.dict(os.environ, environment, clear=True):
            native_settings = Settings()
            auth_settings = AuthSettings(
                CONFIG_DIR=str(config),
                SECRET_KEY=SecretStr(
                    "synthetic-native-test-signing-key-not-a-credential"
                ),
                AUTO_LOGIN=False,
                ENABLE_SIGNUP=False,
                NEW_USER_IS_ACTIVE=True,
                SUPERUSER=SYSTEM_PROFILE_NAME,
                SUPERUSER_PASSWORD=SecretStr("synthetic-bootstrap-password"),
                AUTHZ_ENABLED=False,
                AUTHZ_AUDIT_ENABLED=True,
                AUTHZ_AUDIT_DURABLE=True,
                _env_file=None,
            )
            self.settings_service = SettingsService(native_settings, auth_settings)
            self.database = DatabaseService(self.settings_service)
        self.auth = LocalProfileAuthService(self.settings_service)
        self.authorization = LangflowAuthorizationService(self.settings_service)
        for path, service in (
            ("lfx.services.deps.get_db_service", self.database),
            ("langflow.services.deps.get_authorization_service", self.authorization),
            ("langflow.api.v1.users.get_settings_service", self.settings_service),
            ("langflow.api.v1.users.get_auth_service", self.auth),
            ("langflow.api.v1.users.get_authorization_service", self.authorization),
            (
                "langflow.services.authorization.audit.get_settings_service",
                self.settings_service,
            ),
            ("langflow.services.utils.get_auth_service", self.auth),
        ):
            self.bindings.enter_context(patch(path, return_value=service))
        OperationalSchema.build()
        async with self.database.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        self.storage = OperationalStorage(self.settings)
        await self.storage.install(self.database)
        async with self.database._with_session() as session:
            await setup_superuser(self.settings_service, session)
            await session.commit()
        self.registry = LocalProfileRegistry(provision_owner=self.provision_owner)
        return self

    async def provision_owner(self, owner_id):
        """Record the exact broker-selected UUID while performing real provisioning."""
        self.provisioned.append(owner_id)
        await self.storage.provision_owner(owner_id)

    async def close(self):
        """Release only owned engines, class event listener, bindings and temporary files."""
        try:
            if self.storage is not None:
                await self.storage.close()
        finally:
            try:
                if self.database is not None:
                    await self.database.engine.dispose()
                    event.remove(Engine, "connect", self.database.on_connection)
            finally:
                self.bindings.close()
                self.temporary.cleanup()
