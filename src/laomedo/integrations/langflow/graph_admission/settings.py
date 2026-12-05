"""Host-owned execution classification; never inferred from browser payloads."""

# An explicit classification, not a name-based inference from browser payloads.
# Add a canonical host catalog type only after checking its execution behavior.
# Unknown types (including code interpreters and runtime flow loaders) refuse.
GITHUB_GRAPH_COMPONENT_TYPES = frozenset(
    {
        "LaomedoGitHubIssue",
        "LaomedoGitHubPR",
        "LaomedoCodexAgent",
        "LaomedoClaudeAgent",
        "LaomedoOpenCodeAgent",
        "LaomedoLocalSkill",
        "LaomedoHandoff",
        "LaomedoOutputContract",
        "LaomedoBoundedController",
        "ChatInput",
        "ChatOutput",
        "TextInput",
        "TextOutput",
        "CombineText",
        "Prompt",
        "Prompt Template",
    }
)

# Only these maintained node parameters may enter a saved-account constructor.
GITHUB_NODE_TEMPLATE_FIELDS = {
    "LaomedoGitHubIssue": frozenset(
        {
            "_type",
            "code",
            "github_connection",
            "repository_url",
            "labels",
            "state",
            "issue_choice",
            "issue_reference",
            "operation",
            "discovery_status",
            "public_service_only",
        }
    ),
    "LaomedoGitHubPR": frozenset(
        {
            "_type",
            "code",
            "github_connection",
            "repository_url",
            "labels",
            "state",
            "pr_choice",
            "pr_context",
            "discovery_status",
        }
    ),
}
