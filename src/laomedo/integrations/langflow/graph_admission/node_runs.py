"""Extract saved-account approval bounds from the effective native graph."""

import json
import re
from uuid import UUID

from laomedo.github.node_runs.errors import GitHubNodeAuthorizationError
from laomedo.github.node_runs.models import GitHubNodeSelection
from laomedo.github.models import GitHubNodeOperation
from laomedo.github.contract import (
    GITHUB_CONNECTION_FIELD,
    HOST_CONNECTION,
    REPOSITORY_URL_FIELD,
    repository_from_url,
)
from laomedo.github.issues.contract import ISSUE_CHOICE_FIELD, ISSUE_OPERATION_FIELD
from laomedo.github.pull_requests.contract import PR_CHOICE_FIELD, PR_CONTEXT_FIELD
from laomedo.github.pull_requests.context import context_value
from laomedo.integrations.langflow.graph_admission.settings import (
    GITHUB_NODE_TEMPLATE_FIELDS,
)


class GitHubNodeRunAdmission:
    """Native graph projection; browser target lists are never authority."""

    # Canonical classification -> (selection kind, target picker, operation input).
    NODE_FIELDS = {
        "LaomedoGitHubIssue": ("issue", ISSUE_CHOICE_FIELD, ISSUE_OPERATION_FIELD),
        "LaomedoGitHubPR": ("pr", PR_CHOICE_FIELD, PR_CONTEXT_FIELD),
    }

    def __init__(self, authority, catalog):
        """Use the broker's run authority and the run's pinned host catalog."""
        self.authority = authority
        self.catalog = catalog

    def effective_graph(self, graph):
        """Pin source and native group expansion before deriving any authority."""
        return self.executable_graph(self.catalog.effective_graph(graph))

    @staticmethod
    def executable_graph(graph):
        """Discard known canvas-only geometry without dropping executable fields."""
        if not isinstance(graph, dict):
            raise GitHubNodeAuthorizationError()
        try:
            graph = json.loads(json.dumps(graph, allow_nan=False))
        except (TypeError, ValueError):
            raise GitHubNodeAuthorizationError() from None
        if not isinstance(graph.get("nodes"), list) or not isinstance(
            graph.get("edges"), list
        ):
            raise GitHubNodeAuthorizationError()
        graph.pop("viewport", None)
        for node in graph.get("nodes", []):
            if not isinstance(node, dict):
                raise GitHubNodeAuthorizationError()
            for name in (
                "position",
                "positionAbsolute",
                "selected",
                "dragging",
                "width",
                "height",
                "measured",
                "resizing",
                "zIndex",
            ):
                node.pop(name, None)
        for edge in graph.get("edges", []):
            if not isinstance(edge, dict):
                raise GitHubNodeAuthorizationError()
            edge.pop("selected", None)
        return graph

    async def prepare(self, scope, flow_id, graph):
        """Derive approval bounds from host-admitted effective node parameters."""
        graph = self.effective_graph(graph)
        nodes = {node["id"]: node for node in graph["nodes"]}
        if len(nodes) != len(graph["nodes"]):
            raise GitHubNodeAuthorizationError()
        selections = [
            selected
            for node in nodes.values()
            if (selected := self.selection(scope.owner_id, node, graph["edges"], nodes))
            is not None
        ]
        if not selections:
            return None
        return await self.authority.prepare(scope, flow_id, graph, selections)

    def selection(self, owner_id, node, edges, nodes):
        """Project one pinned effective node; no connection or target comes from a plan."""
        try:
            data = node.get("data", {})
            kind = self.catalog.classification(data.get("type"))
            if kind not in self.NODE_FIELDS:
                return None
            resource, choice_field, operation_field = self.NODE_FIELDS[kind]
            template = data["node"]["template"]
            connection = template.get(GITHUB_CONNECTION_FIELD, {}).get("value", "")
            if connection is None or connection in ("", HOST_CONNECTION):
                return None
            if (
                set(template) - GITHUB_NODE_TEMPLATE_FIELDS[kind]
                or any(
                    isinstance(field, dict) and field.get("load_from_db")
                    for field in template.values()
                )
                or data.get("tool_mode")
                or data.get("node", {}).get("tool_mode")
                or node.get("tool_mode")
            ):
                raise GitHubNodeAuthorizationError()
            connection_id = UUID(connection)
            repository = repository_from_url(template[REPOSITORY_URL_FIELD]["value"])
            selected = self.authority.connections.selected_repository(
                owner_id, connection_id, repository
            )
            if selected is None:
                raise GitHubNodeAuthorizationError()
            choice = template.get(choice_field, {}).get("value", "")
            match = (
                re.match(r"^#([1-9][0-9]*)(?: |$)", choice)
                if isinstance(choice, str)
                else None
            )
            operations = ()
            fixed_operation = None
            static_operation = template.get(operation_field, {}).get("value")
            if static_operation:
                if resource == "issue":
                    action = (
                        static_operation.get("action")
                        if isinstance(static_operation, dict)
                        else None
                    )
                    operations = (
                        (action,)
                        if action in {"modify", "close"}
                        else ("modify", "close")
                    )
                else:
                    context = context_value(static_operation, private=True)
                    if isinstance(context.operation, GitHubNodeOperation):
                        operations = (context.operation.action,)
            for edge in edges:
                if edge.get("target") != node["id"]:
                    continue
                handle = edge["data"]["targetHandle"]
                if (
                    isinstance(handle, dict)
                    and handle.get("fieldName") == operation_field
                ):
                    operations = ("modify", "close")
                    if resource == "pr":
                        fixed_operation = self.fixed_pr_operation(edge, edges, nodes)
            if fixed_operation is not None:
                operations = (fixed_operation.action,)
            return GitHubNodeSelection(
                vertex_id=node["id"],
                kind=resource,
                connection_id=connection_id,
                repository=selected,
                number=int(match[1]) if match else None,
                operations=operations,
                fixed_operation=fixed_operation,
                modify_fields=(
                    tuple(sorted(fixed_operation.changes or {}))
                    if fixed_operation is not None
                    and fixed_operation.action == "modify"
                    else None
                ),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GitHubNodeAuthorizationError() from None

    def fixed_pr_operation(self, edge, edges, nodes):
        """Decode only a pinned Text Input's complete, graph-bound PR operation."""
        source_id = edge["source"]
        source = nodes[source_id]["data"]
        if (
            self.catalog.classification(source["type"]) != "TextInput"
            or edge["data"]["sourceHandle"]["name"] != "text"
            or any(item["target"] == source_id for item in edges)
        ):
            return None
        template = source["node"]["template"]
        text = template.get("input_value", {})
        if (
            template.get("use_global_variable", {}).get("value", False) is not False
            or text.get("load_from_db")
            or not isinstance(text.get("value"), str)
        ):
            return None
        try:
            operation = context_value(text["value"], private=True).operation
        except ValueError:
            return None
        if not isinstance(operation, GitHubNodeOperation):
            return None
        if operation.action == "modify" and (
            not operation.changes
            or set(operation.changes) - {"title", "body", "labels"}
        ):
            return None
        return operation
