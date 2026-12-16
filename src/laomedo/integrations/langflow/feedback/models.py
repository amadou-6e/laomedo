"""Pure shared PR feedback topology; no component execution or credential access."""

from pydantic import BaseModel, ConfigDict, Field


class PRFeedbackNode(BaseModel):
    """Only graph observations needed to validate a feedback participant."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    id: str = Field(
        min_length=1,
        description="Actual native graph vertex identity, never authority.",
    )
    kind: str = Field(
        min_length=1,
        description="Catalog classification at host admission, or native component type.",
    )
    operation_requested: bool = Field(
        description="Whether the original template has a static operation/context value."
    )
    edit_requested: bool = Field(
        description="Whether the original template requests a Skill edit."
    )

    @classmethod
    def from_template(cls, identifier, kind, template):
        """Project flags without retaining code, private context or task content."""
        operation_field = "pr_context" if kind == "LaomedoGitHubPR" else "operation"
        return cls(
            id=identifier,
            kind=kind,
            operation_requested=bool(template.get(operation_field, {}).get("value")),
            edit_requested=bool(
                str(template.get("edit_request", {}).get("value") or "").strip()
            ),
        )


class PRFeedbackEdge(BaseModel):
    """One current graph edge, with each handle's actual field/output name."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    source: str = Field(min_length=1, description="Existing source vertex identity.")
    target: str = Field(min_length=1, description="Existing target vertex identity.")
    source_output: str = Field(
        min_length=1, description="Selected output name on the actual source."
    )
    target_field: str = Field(
        min_length=1, description="Selected input field on the actual target."
    )


class PRFeedbackBinding(BaseModel):
    """The original two-node feedback participants and permitted Skill roots."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    pr_vertex: str = Field(
        description="Original PR controller vertex in the admitted graph."
    )
    agent_vertex: str = Field(
        description="Original Agent vertex; no replacement Agent may be substituted."
    )
    agent_output: str = Field(
        description="Exact selected return output, not an invented task or result."
    )
    skill_vertices: tuple[str, ...] = Field(
        description="Independent read-only Skill vertices retained in the native subgraph."
    )


class PRFeedbackPolicy(BaseModel):
    """Explicit boundary constraints; native errors keep their existing routing."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    allowed_agent_kinds: frozenset[str] | None = Field(
        default=None,
        description="Host catalog subset, or no extra restriction for configured-host feedback.",
    )
    allowed_agent_outputs: frozenset[str] | None = Field(
        default=None,
        description="Host-verified operation-producing outputs, or existing native output selection.",
    )
    reject_static_operation: bool = Field(
        default=False,
        description="Reject literal-plus-return before host dispatch; native mode defers to its existing structured roundtrip refusal.",
    )


class PRFeedbackTopology(BaseModel):
    """Validate the same feedback rules at JSON admission and native execution."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    nodes: dict[str, PRFeedbackNode] = Field(
        description="Graph participants, containing no executable source or private task."
    )
    edges: tuple[PRFeedbackEdge, ...] = Field(
        description="Actual current graph edges projected at the owning boundary."
    )

    @classmethod
    def from_payload(cls, graph):
        """Read current JSON data handles; malformed or retired shapes refuse."""
        try:
            nodes = [
                PRFeedbackNode.from_template(
                    node["id"], node["data"]["type"], node["data"]["node"]["template"]
                )
                for node in graph["nodes"]
            ]
            edges = tuple(
                PRFeedbackEdge(
                    source=edge["source"],
                    target=edge["target"],
                    source_output=edge["data"]["sourceHandle"]["name"],
                    target_field=edge["data"]["targetHandle"]["fieldName"],
                )
                for edge in graph["edges"]
            )
            return cls._snapshot(nodes, edges)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("pr_agent_loop_invalid") from None

    @classmethod
    def from_native(cls, graph):
        """Read an existing Graph's vertices/handles without creating components."""
        try:
            nodes = [
                PRFeedbackNode.from_template(
                    vertex.id,
                    vertex.data["type"],
                    vertex.full_data["data"]["node"]["template"],
                )
                for vertex in graph.vertices
            ]
            edges = tuple(
                PRFeedbackEdge(
                    source=edge.source_id,
                    target=edge.target_id,
                    source_output=edge.source_handle.name,
                    target_field=edge.target_handle.field_name,
                )
                for edge in graph.edges
            )
            return cls._snapshot(nodes, edges)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("pr_agent_loop_invalid") from None

    @classmethod
    def _snapshot(cls, nodes, edges):
        """Refuse duplicate or dangling identities rather than silently drop them."""
        indexed = {node.id: node for node in nodes}
        if len(indexed) != len(nodes) or any(
            edge.source not in indexed or edge.target not in indexed for edge in edges
        ):
            raise ValueError("pr_agent_loop_invalid")
        return cls(nodes=indexed, edges=edges)

    def binding(self, pr_vertex, *, policy=None):
        """Return a direct feedback binding, None for eager input, or a fixed refusal."""
        policy = policy if policy is not None else PRFeedbackPolicy()
        if type(policy) is not PRFeedbackPolicy:
            raise ValueError("pr_agent_loop_invalid")
        controller = self.nodes.get(pr_vertex)
        if controller is None or controller.kind != "LaomedoGitHubPR":
            raise ValueError("pr_agent_loop_invalid")
        operations = [
            edge
            for edge in self.edges
            if edge.target == pr_vertex and edge.target_field == "pr_context"
        ]
        if len(operations) > 1:
            raise ValueError("pr_agent_loop_invalid")
        starts = [
            edge
            for edge in self.edges
            if edge.source == pr_vertex and edge.source_output == "pr"
        ]
        returns = [
            edge
            for edge in operations
            if any(start.target == edge.source for start in starts)
        ]
        if operations and starts and not returns:
            pending = [edge.target for edge in starts]
            seen = {pr_vertex}
            while pending:
                current = pending.pop()
                if current in seen:
                    continue
                seen.add(current)
                if current == operations[0].source:
                    raise ValueError("pr_agent_loop_invalid")
                pending.extend(
                    edge.target for edge in self.edges if edge.source == current
                )
        if not returns:
            return None
        if len(returns) != 1 or (
            policy.reject_static_operation and controller.operation_requested
        ):
            raise ValueError("pr_agent_loop_invalid")
        returned = returns[0]
        agent = self.nodes[returned.source]
        if (
            policy.allowed_agent_kinds is not None
            and agent.kind not in policy.allowed_agent_kinds
        ) or (
            policy.allowed_agent_outputs is not None
            and returned.source_output not in policy.allowed_agent_outputs
        ):
            raise ValueError("pr_agent_loop_invalid")
        if any(
            edge.target != pr_vertex or edge.target_field != "pr_context"
            for edge in self.edges
            if edge.source == agent.id
        ):
            raise ValueError("pr_agent_loop_invalid")
        skills = set()
        tasks = 0
        for edge in self.edges:
            if edge.target != agent.id:
                continue
            if edge.source == pr_vertex:
                if edge.target_field != "task" or edge.source_output != "pr":
                    raise ValueError("pr_agent_loop_invalid")
                tasks += 1
                continue
            skill = self.nodes[edge.source]
            if (
                edge.target_field != "skill_reference"
                or edge.source_output != "skill"
                or skill.kind not in {"LaomedoLocalSkill", "LaomedoGitHubSkill"}
                or skill.operation_requested
                or skill.edit_requested
                or any(incoming.target == skill.id for incoming in self.edges)
            ):
                raise ValueError("pr_agent_loop_invalid")
            skills.add(skill.id)
        if tasks != 1 or len(skills) > 16:
            raise ValueError("pr_agent_loop_invalid")
        return PRFeedbackBinding(
            pr_vertex=pr_vertex,
            agent_vertex=agent.id,
            agent_output=returned.source_output,
            skill_vertices=tuple(sorted(skills)),
        )

    def terminal_feedback_vertices(self):
        """Return closed PR controllers without hiding real downstream consumers."""
        terminals = []
        for node in self.nodes.values():
            if node.kind != "LaomedoGitHubPR":
                continue
            binding = self.binding(node.id)
            if binding is not None and all(
                edge.target == binding.agent_vertex
                for edge in self.edges
                if edge.source == node.id
            ):
                terminals.append(node.id)
        return terminals
