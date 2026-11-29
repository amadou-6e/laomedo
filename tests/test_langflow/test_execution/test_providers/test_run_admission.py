"""Actual durable browser expiry at the isolated execution authority boundary."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from pydantic import SecretStr, ValidationError

from laomedo.agents.connections.errors import ProviderConnectionError
from laomedo.agents.connections.models import GraphRunPlan
from laomedo.integrations.langflow.authentication.models import PrivateBrowserContext
from laomedo.integrations.langflow.authentication.policy import (
    PrivateAccessPolicy,
    PrivateGitHubRunAdmission,
)
from laomedo.integrations.langflow.authentication.settings import PrivateBrowserSettings
from laomedo.integrations.langflow.authentication.store import PrivateSessionStore
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderRunAdmission,
)
from laomedo.integrations.langflow.execution.providers.mcp import RegisteredMcpTools
from laomedo.integrations.langflow.execution.providers.models import GraphMcpSelection
from laomedo.integrations.langflow.graph_admission.models import ResourceBinding
from laomedo.integrations.langflow.execution.providers.settings import (
    ProviderAppSettings,
)
from laomedo.integrations.langflow.execution.worker.settings import GraphWorkerSettings


class ProviderLiveLeaseTests(unittest.IsolatedAsyncioTestCase):
    """Expiry and deactivation refuse real admission, not only provider revocation."""

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.clock = Mock(return_value=100.0)
        self.owner = uuid4()
        self.user = SimpleNamespace(
            id=self.owner, username="local", is_active=True, is_superuser=False
        )
        self.store = PrivateSessionStore(
            Path(self.directory.name) / "leases.db", now=self.clock
        )
        issued = self.store.issue(self.owner, expires_at=200.0)
        self.context = PrivateBrowserContext(
            session=issued.session,
            cookie=issued.cookie,
            upstream_token=SecretStr("initiating-token-not-retained"),
        )
        self.policy = PrivateAccessPolicy(
            self.store,
            PrivateBrowserSettings(
                origin="http://127.0.0.1:17866",
                runtime_root=Path(self.directory.name),
            ),
        )
        self.run = PrivateGitHubRunAdmission(self.policy, self.context)
        self.scope = self.run.scope()
        self.plan = GraphRunPlan(
            profile_id=self.owner,
            lease_hash=self.scope.lease_binding.get_secret_value(),
            flow_id=uuid4(),
            graph_digest="sha256:" + "a" * 64,
            deadline=time.monotonic() + 60,
            nodes=(),
        )
        self.admission = ProviderRunAdmission(self.scope, self.plan)
        self.runtime = patch.object(self.policy, "verify_runtime")
        self.runtime.start()
        self.addCleanup(self.runtime.stop)
        self.sessions = patch("langflow.services.deps.session_scope", self.database)
        self.sessions.start()
        self.addCleanup(self.sessions.stop)
        self.users = patch(
            "langflow.services.database.models.user.crud.get_user_by_id",
            new=AsyncMock(return_value=self.user),
        )
        self.users.start()
        self.addCleanup(self.users.stop)

    @asynccontextmanager
    async def database(self):
        yield object()

    async def test_durable_expiry_blocks_host_thread_without_provider_logout(self):
        await asyncio.to_thread(self.admission.check_dispatch)
        self.assertFalse(hasattr(self.run.context, "upstream_token"))
        self.clock.return_value = 201.0
        with self.assertRaisesRegex(
            ProviderConnectionError, "provider_session_required"
        ):
            await asyncio.to_thread(self.admission.check_dispatch)

    async def test_active_profile_and_exact_lease_are_required_after_start(self):
        await self.admission.check()
        self.user.is_active = False
        with self.assertRaises(ProviderConnectionError):
            await self.admission.check()
        for changed in (
            self.plan.model_copy(update={"profile_id": uuid4()}),
            self.plan.model_copy(update={"lease_hash": "another-lease"}),
        ):
            with self.subTest(plan=changed), self.assertRaises(ProviderConnectionError):
                ProviderRunAdmission(self.scope, changed)

    async def test_host_loop_bridge_refuses_deadlock_and_elapsed_deadline(self):
        with self.assertRaises(ProviderConnectionError):
            self.admission.check_dispatch()
        self.admission.deadline = time.monotonic() - 1
        with self.assertRaises(ProviderConnectionError):
            await asyncio.to_thread(self.admission.check_dispatch)

    async def test_expired_durable_lease_prevents_mcp_decryption_and_discovery(self):
        prepared = SimpleNamespace(
            plan=self.plan,
            mcps=(
                GraphMcpSelection(
                    vertex_id="tools",
                    name="fixture",
                    binding=ResourceBinding(kind="mcp", id=str(uuid4()), version="1"),
                    targets=("agent",),
                ),
            ),
        )
        resources = RegisteredMcpTools(Mock(), prepared, admission=self.admission)
        self.clock.return_value = 201.0
        with (
            patch(
                "laomedo.integrations.langflow.execution.providers.mcp.McpRegistry.current",
                return_value=Mock(),
            ),
            patch(
                "langflow.services.auth.mcp_encryption.decrypt_mcp_config"
            ) as decrypt,
            patch("lfx.base.mcp.util.update_tools", new=AsyncMock()) as discover,
        ):
            with self.assertRaises(ProviderConnectionError):
                await resources.prepare()
        decrypt.assert_not_called()
        discover.assert_not_awaited()
        self.assertEqual(resources.clients, [])


class ProviderDeploymentSourceTests(unittest.TestCase):
    """A graph process environment cannot select the operator's code or image."""

    def test_environment_cannot_supply_missing_deployment_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = GraphWorkerSettings(
                image_id="sha256:" + "a" * 64,
                lease_state=Path(directory) / "worker-state.json",
            )
            with patch.dict(
                "os.environ", {"COMPONENTS": directory, "FRONTEND": directory}
            ):
                with self.assertRaises(ValidationError):
                    ProviderAppSettings(worker=worker)
                settings = ProviderAppSettings(
                    components=Path(directory) / "installed",
                    frontend=Path(directory) / "compiled",
                    worker=worker,
                )
                self.assertEqual(settings.components, Path(directory) / "installed")
