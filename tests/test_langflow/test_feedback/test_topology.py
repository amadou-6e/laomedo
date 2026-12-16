"""Current pure feedback rules; no component execution, provider or model calls."""

from copy import deepcopy
import unittest

from laomedo.integrations.langflow.feedback.models import (
    PRFeedbackTopology,
    PRFeedbackPolicy,
)


class PRFeedbackTopologyTests(unittest.TestCase):
    """Only the original direct PR/Agent cycle can receive a binding."""

    @staticmethod
    def node(identifier, kind, **values):
        return {
            "id": identifier,
            "data": {
                "type": kind,
                "node": {
                    "template": {
                        name: {"value": value} for name, value in values.items()
                    }
                },
            },
        }

    @staticmethod
    def edge(source, target, output, field):
        return {
            "source": source,
            "target": target,
            "data": {
                "sourceHandle": {"name": output},
                "targetHandle": {"fieldName": field},
            },
        }

    def setUp(self):
        self.graph = {
            "nodes": [
                self.node("pr", "LaomedoGitHubPR"),
                self.node("agent", "LaomedoCodexAgent"),
            ],
            "edges": [
                self.edge("pr", "agent", "pr", "task"),
                self.edge("agent", "pr", "answer", "pr_context"),
            ],
        }

    def binding(self, graph=None):
        policy = PRFeedbackPolicy(
            allowed_agent_kinds=frozenset(
                {"LaomedoCodexAgent", "LaomedoClaudeAgent", "LaomedoOpenCodeAgent"}
            ),
            allowed_agent_outputs=frozenset({"answer"}),
            reject_static_operation=True,
        )
        return PRFeedbackTopology.from_payload(graph or self.graph).binding(
            "pr", policy=policy
        )

    def test_direct_binding_keeps_original_vertices_and_independent_readonly_skills(
        self,
    ):
        self.graph["nodes"].append(self.node("skill", "LaomedoLocalSkill"))
        self.graph["edges"].append(
            self.edge("skill", "agent", "skill", "skill_reference")
        )
        binding = self.binding()
        self.assertEqual(binding.pr_vertex, "pr")
        self.assertEqual(binding.agent_vertex, "agent")
        self.assertEqual(binding.agent_output, "answer")
        self.assertEqual(binding.skill_vertices, ("skill",))

    def test_ordinary_upstream_operation_is_not_a_feedback_binding(self):
        self.graph["nodes"].append(self.node("operation", "TextInput"))
        self.graph["edges"] = [self.edge("operation", "pr", "text", "pr_context")]
        self.assertIsNone(self.binding())

    def test_closed_feedback_returns_controller_but_preserves_downstream_outputs(self):
        topology = PRFeedbackTopology.from_payload(self.graph)
        self.assertEqual(topology.terminal_feedback_vertices(), ["pr"])
        self.graph["nodes"].append(self.node("consumer", "TextOutput"))
        self.graph["edges"].append(self.edge("pr", "consumer", "pr", "input_value"))
        self.assertEqual(
            PRFeedbackTopology.from_payload(self.graph).terminal_feedback_vertices(), []
        )
        self.graph["edges"].append(
            self.edge("agent", "consumer", "answer", "input_value")
        )
        with self.assertRaisesRegex(ValueError, "pr_agent_loop_invalid"):
            PRFeedbackTopology.from_payload(self.graph).terminal_feedback_vertices()

    def test_multiple_returns_static_context_and_extra_agent_consumers_refuse(self):
        graphs = []
        graph = deepcopy(self.graph)
        graph["edges"].append(self.edge("agent", "pr", "answer", "pr_context"))
        graphs.append(graph)
        graph = deepcopy(self.graph)
        graph["nodes"][0]["data"]["node"]["template"]["pr_context"] = {
            "value": {"action": "close", "request_id": "literal"}
        }
        graphs.append(graph)
        graph = deepcopy(self.graph)
        graph["nodes"].append(self.node("consumer", "TextOutput"))
        graph["edges"].append(self.edge("agent", "consumer", "answer", "input_value"))
        graphs.append(graph)
        for index, graph in enumerate(graphs):
            with (
                self.subTest(index=index),
                self.assertRaisesRegex(ValueError, "^pr_agent_loop_invalid$"),
            ):
                self.binding(graph)

    def test_unsupported_agent_input_or_editable_dependent_skill_refuses(self):
        for kind, values, field, upstream in (
            ("TextInput", {}, "task", False),
            ("LaomedoLocalSkill", {"operation": "modify"}, "skill_reference", False),
            (
                "LaomedoLocalSkill",
                {"edit_request": "change it"},
                "skill_reference",
                False,
            ),
            ("LaomedoLocalSkill", {}, "skill_reference", True),
        ):
            graph = deepcopy(self.graph)
            graph["nodes"].append(self.node("extra", kind, **values))
            graph["edges"].append(
                self.edge(
                    "extra",
                    "agent",
                    "skill" if field == "skill_reference" else "text",
                    field,
                )
            )
            if upstream:
                graph["edges"].append(self.edge("pr", "extra", "pr", "unused"))
            with (
                self.subTest(kind=kind, values=values, upstream=upstream),
                self.assertRaisesRegex(ValueError, "^pr_agent_loop_invalid$"),
            ):
                self.binding(graph)

    def test_longer_cycle_and_wrong_private_agent_or_output_refuse(self):
        graph = deepcopy(self.graph)
        graph["nodes"].append(self.node("middle", "TextOutput"))
        graph["edges"] = [
            self.graph["edges"][0],
            self.edge("agent", "middle", "answer", "input_value"),
            self.edge("middle", "pr", "text", "pr_context"),
        ]
        with self.assertRaisesRegex(ValueError, "^pr_agent_loop_invalid$"):
            self.binding(graph)
        graph = deepcopy(self.graph)
        graph["nodes"][1]["data"]["type"] = "TextInput"
        with self.assertRaisesRegex(ValueError, "^pr_agent_loop_invalid$"):
            self.binding(graph)
        graph = deepcopy(self.graph)
        graph["edges"][1]["data"]["sourceHandle"]["name"] = "run"
        with self.assertRaisesRegex(ValueError, "^pr_agent_loop_invalid$"):
            self.binding(graph)

    def test_configured_host_does_not_inherit_private_provider_output_constraints(self):
        self.graph["nodes"][1]["data"]["type"] = "CustomConfiguredAgent"
        self.graph["edges"][1]["data"]["sourceHandle"]["name"] = "operation"
        binding = PRFeedbackTopology.from_payload(self.graph).binding("pr")
        self.assertEqual(binding.agent_vertex, "agent")
        self.assertEqual(binding.agent_output, "operation")
