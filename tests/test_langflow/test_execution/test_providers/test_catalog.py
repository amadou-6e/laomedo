"""Fixed installed metadata is captured without discovery or credential access."""

import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from support.paths import repository_root
from laomedo.integrations.langflow.execution.providers.catalog import (
    ProviderComponentCatalog,
)
from laomedo.skills.interface.sources.settings import Settings as SourceSettings
from laomedo.skills.interface.operations.settings import Settings as OperationSettings


class ProviderCatalogTests(unittest.TestCase):
    """Actual installed classes establish source pins before any graph construction."""

    def test_local_skill_metadata_uses_current_identity_without_discovery(self):
        self.original_read = Path.read_text
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        with (
            patch.object(Path, "read_text", autospec=True, side_effect=self._read),
            patch.object(
                SourceSettings,
                "__init__",
                side_effect=AssertionError("No source service during metadata capture"),
            ),
            patch.object(
                OperationSettings,
                "__init__",
                side_effect=AssertionError("No operations during metadata capture"),
            ),
            patch(
                "socket.socket.connect",
                side_effect=AssertionError("No network during metadata capture"),
            ),
        ):
            catalog = ProviderComponentCatalog(repository_root() / "components")
            with (
                patch(
                    "langflow.services.deps.get_catalog_policy_service",
                    return_value=SimpleNamespace(
                        snapshot=SimpleNamespace(blocked_component_keys=())
                    ),
                ),
                patch(
                    "langflow.api.v1.endpoints._filter_component_palette_by_catalog_policy",
                    side_effect=lambda snapshot, **kwargs: snapshot,
                ),
                patch(
                    "langflow.api.v1.endpoints._filter_component_palette_by_provider_policy",
                    new=AsyncMock(side_effect=lambda snapshot, **kwargs: snapshot),
                ),
            ):
                metadata = loop.run_until_complete(catalog.for_owner(uuid4()))
        self.assertIn("LaomedoLocalSkill", metadata["laomedo"])
        definition = deepcopy(metadata["laomedo"]["LaomedoLocalSkill"])
        graph = {
            "nodes": [
                {
                    "id": "skill",
                    "data": {
                        "id": "skill",
                        "type": "LaomedoLocalSkill",
                        "node": definition,
                    },
                }
            ],
            "edges": [],
        }
        effective = catalog.admission.effective_graph(graph)
        self.assertEqual(effective["nodes"][0]["id"], "skill")
        self.assertEqual(
            catalog.admission.classification("LaomedoLocalSkill"), "LaomedoLocalSkill"
        )
        self.assertEqual(
            catalog.admission.classification("LaomedoGitHubPR"), "LaomedoGitHubPR"
        )

    def _read(self, path, *args, **kwargs):
        """Refuse known credential files while allowing trusted component sources."""
        if path.name in {
            "api-token",
            "auth.json",
            ".credentials.json",
            ".env",
            "secret_key",
        }:
            raise AssertionError("Metadata cannot read credentials")
        return self.original_read(path, *args, **kwargs)
