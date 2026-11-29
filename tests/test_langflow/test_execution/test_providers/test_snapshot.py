"""Whole-graph trust precedes partial-run selection; no component source is executed."""

from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from langflow.services.database.models.flow.model import Flow

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.integrations.langflow.execution.providers.admission import (
    ProviderGraphAdmission,
)
from laomedo.integrations.langflow.execution.providers.browser import (
    ProviderCanvasRoutes,
)
from laomedo.integrations.langflow.graph_admission.catalog import GitHubGraphCatalog


class ProviderCanvasSnapshotTests(unittest.IsolatedAsyncioTestCase):
    """A node Run cannot hide modified source in disconnected canvas nodes."""

    def setUp(self):
        self.owner = SimpleNamespace(id=uuid4())
        self.source = "raise AssertionError('snapshot must never instantiate source')"
        self.catalog = GitHubGraphCatalog.capture(
            {
                "fixture": {
                    "TextInput": {"template": {"code": {"value": self.source}}},
                }
            }
        )
        self.graph = {
            "nodes": [self.node("selected"), self.node("unreachable")],
            "edges": [],
        }
        self.flow = Flow(
            id=uuid4(), user_id=self.owner.id, name="Partial run", data=self.graph
        )
        self.database = SimpleNamespace(get=AsyncMock(return_value=self.flow))
        self.executor = SimpleNamespace(
            catalog=SimpleNamespace(admission=self.catalog),
            admission=ProviderGraphAdmission(Mock(), self.catalog),
            execute=AsyncMock(),
        )
        self.routes = ProviderCanvasRoutes(
            "http://127.0.0.1:17885", self.executor, Mock()
        )
        self.payload = SimpleNamespace(
            flow_id=str(self.flow.id),
            data=None,
            stop_component_id="selected",
            input_value="",
        )
        for target, replacement in (
            ("langflow.services.deps.session_scope", self.session),
            ("langflow.services.authorization.ensure_flow_permission", AsyncMock()),
            ("langflow.api.v1.flows._validate_catalog_policy_for_write", Mock()),
            (
                "langflow.services.deps.get_catalog_policy_service",
                Mock(return_value=SimpleNamespace(snapshot=object())),
            ),
        ):
            current = patch(target, replacement)
            current.start()
            self.addCleanup(current.stop)

    @asynccontextmanager
    async def session(self):
        yield self.database

    def node(self, identifier):
        return {
            "id": identifier,
            "data": {
                "type": "TextInput",
                "node": {
                    "template": {
                        "code": {"value": self.source},
                        "input_value": {"value": "Safe text"},
                    }
                },
            },
        }

    async def test_partial_run_refuses_modified_disconnected_source(self):
        self.graph["nodes"][1]["data"]["node"]["template"]["code"][
            "value"
        ] += "\n# modified"
        with self.assertRaises(GitHubNodeAuthorizationError):
            await self.routes.snapshot(self.owner, self.payload)
        self.executor.execute.assert_not_awaited()

    async def test_valid_partial_run_retains_only_requested_ancestors_without_mutating_flow(
        self,
    ):
        before = deepcopy(self.graph)
        result = await self.routes.snapshot(self.owner, self.payload)
        self.assertEqual([node["id"] for node in result.data["nodes"]], ["selected"])
        self.assertEqual(self.flow.data, before)
        self.executor.execute.assert_not_awaited()
