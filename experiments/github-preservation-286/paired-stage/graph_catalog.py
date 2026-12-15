"""Report default rendered shapes for two trusted shipped GitHub components."""

from hashlib import sha256
import json
from pathlib import Path
import sys

from catalog.bootstrap import StdoutGuard


class ShippedGraphCatalog:
    """Build only image-bound component templates, without discovery or execution."""

    ROOT = Path("/opt/native-catalog/catalog")
    COMPONENT_GROUPS = {
        "github": {
            "github_issue": "LaomedoGitHubIssue",
            "github_pr": "LaomedoGitHubPR",
        },
        "agent": {
            "codex_agent": "LaomedoCodexAgent",
            "claude_agent": "LaomedoClaudeAgent",
            "opencode_agent": "LaomedoOpenCodeAgent",
            "skill": "LaomedoLocalSkill",
        },
    }

    @classmethod
    def main(cls) -> int:
        guard = StdoutGuard()
        try:
            guard.install()
            if len(sys.argv) > 2:
                raise ValueError()
            selected = cls.COMPONENT_GROUPS[
                sys.argv[1] if len(sys.argv) == 2 else "github"
            ]
            pins = json.loads((cls.ROOT / "graph_catalog_overlay.json").read_bytes())
            if pins.keys() != selected.keys():
                raise ValueError()
            components = [
                cls.describe(filename, kind, pins[filename])
                for filename, kind in selected.items()
            ]
            outcome = {"outcome": "passed", "components": components}
        except Exception:
            outcome = {"outcome": "failed", "components": []}
        guard.emit(json.dumps(outcome, sort_keys=True))
        return int(outcome["outcome"] != "passed")

    @classmethod
    def describe(cls, filename: str, kind: str, pin: str) -> dict:
        """Report public defaults from exact shipped source only."""
        from lfx.custom.custom_component.component import Component
        from lfx.custom.utils import build_custom_component_template
        from laomedo.integrations.langflow.graph_admission.settings import (
            GITHUB_GRAPH_COMPONENT_TYPES,
            GITHUB_NODE_TEMPLATE_FIELDS,
        )

        source = (cls.ROOT / f"{filename}.component").read_bytes()
        if sha256(source).hexdigest() != pin:
            raise ValueError()
        code = source.decode("utf-8")
        rendered, component = build_custom_component_template(Component(_code=code))
        fields = rendered["template"]
        if (
            component.name != kind
            or kind not in GITHUB_GRAPH_COMPONENT_TYPES
            or (
                kind in GITHUB_NODE_TEMPLATE_FIELDS
                and set(fields) != GITHUB_NODE_TEMPLATE_FIELDS[kind]
            )
            or fields["code"]["value"] != code
        ):
            raise ValueError()
        return {
            "component": kind,
            "source_sha256": pin,
            "rendered": rendered,
            "node_keys": sorted(rendered),
            "fields": {
                name: (
                    {
                        "keys": sorted(field),
                        "value_type": type(field.get("value")).__name__,
                        "load_from_db": bool(field.get("load_from_db")),
                        "password": bool(field.get("password")),
                        "dynamic": bool(field.get("dynamic")),
                    }
                    if isinstance(field, dict)
                    else {"value_type": type(field).__name__}
                )
                for name, field in fields.items()
            },
        }


if __name__ == "__main__":
    raise SystemExit(ShippedGraphCatalog.main())
