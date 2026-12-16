"""Typed PR-node records; public identities never authorize a write."""

from laomedo.github.contract import issue_digest
from laomedo.github.contract import labels_value
from laomedo.github.pull_requests.models import GitHubPullRequest
from laomedo.github.pull_requests.models import PullRequestHead
from datetime import datetime
import re

pr_digest = issue_digest


# Langflow template field names of the PR node, read by graph admission.
PR_CHOICE_FIELD = "pr_choice"
PR_CONTEXT_FIELD = "pr_context"


def pr_value(raw, repository, number):
    if (
        not isinstance(raw, dict)
        or type(number) is not int
        or number < 1
        or raw.get("number") != number
        or raw.get("html_url", "").lower()
        != f"https://github.com/{repository}/pull/{number}".lower()
        or not isinstance(raw.get("node_id"), str)
        or not raw["node_id"]
        or not isinstance(raw.get("updated_at"), str)
        or not raw["updated_at"]
        or not isinstance(raw.get("title"), str)
        or raw.get("body") is not None
        and not isinstance(raw["body"], str)
        or raw.get("state") not in {"open", "closed"}
        or type(raw.get("draft")) is not bool
        or not isinstance(raw.get("labels"), list)
    ):
        raise ValueError("pr_response_invalid")
    head, base = raw.get("head") or {}, raw.get("base") or {}
    if (
        not isinstance(head.get("ref"), str)
        or not head["ref"]
        or not isinstance(head.get("sha"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", head["sha"])
        or not isinstance(base.get("ref"), str)
        or not base["ref"]
        or (base.get("repo") or {}).get("full_name", "").lower() != repository.lower()
    ):
        raise ValueError("pr_response_invalid")
    head_repository = (head.get("repo") or {}).get("full_name")
    if head_repository is not None and not isinstance(head_repository, str):
        raise ValueError("pr_response_invalid")
    try:
        labels = labels_value([label["name"] for label in raw["labels"]])
    except (KeyError, TypeError, ValueError):
        raise ValueError("pr_response_invalid") from None
    if raw.get("merged_at") is not None and not merged_value(raw):
        raise ValueError("pr_response_invalid")
    return GitHubPullRequest(
        repository=repository,
        number=number,
        url=raw["html_url"],
        node_id=raw["node_id"],
        title=raw["title"],
        body=raw.get("body") or "",
        labels=labels,
        state=raw["state"],
        draft=raw["draft"],
        merged=merged_value(raw),
        updated_at=raw["updated_at"],
        head=PullRequestHead(
            repository=head_repository, branch=head["ref"], sha=head["sha"]
        ),
        base=base["ref"],
    ).to_payload()


def merged_value(raw):
    """Only closed records with a valid provider merge timestamp qualify."""
    timestamp = raw.get("merged_at")
    if raw.get("state") != "closed" or not isinstance(timestamp, str):
        return False
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        return "T" in timestamp and parsed.tzinfo is not None
    except ValueError:
        return False


def matches_state(pr, state):
    """Apply the same normalized PR filter at discovery and execution."""
    if state == "merged":
        return pr["state"] == "closed" and pr.get("merged") is True
    return state == "all" or pr["state"] == state


def validate_patch(value):
    if (
        not isinstance(value, dict)
        or not value
        or not set(value) <= {"title", "body", "labels", "state"}
    ):
        raise ValueError("pr_patch_invalid")
    if "state" in value and value != {"state": "closed"}:
        raise ValueError("pr_patch_invalid")
    if "title" in value and (
        not isinstance(value["title"], str)
        or not value["title"].strip()
        or len(value["title"]) > 256
    ):
        raise ValueError("pr_patch_invalid")
    if "body" in value and (
        not isinstance(value["body"], str) or len(value["body"].encode()) > 256 * 1024
    ):
        raise ValueError("pr_patch_invalid")
    if "labels" in value:
        labels_value(value["labels"])
    return value


ERROR_CODES = frozenset(
    {
        "repository_url_invalid",
        "pr_context_invalid",
        "pr_context_upstream_failed",
        "repository_connection_unavailable",
        "labels_invalid",
        "selected_label_unavailable",
        "pr_state_invalid",
        "selected_pr_invalid",
        "pr_operation_invalid",
        "pr_operation_conflict",
        "pr_grant_unavailable",
        "selected_pr_no_longer_matches",
        "github_discovery_incomplete",
        "pr_response_invalid",
        "pr_patch_invalid",
        "selected_pr_required",
        "pr_reference_mismatch",
        "pr_service_not_configured",
        "github_pr_unavailable",
        "github_node_authorization_unavailable",
        "github_node_operation_not_approved",
        "github_graph_runtime_unavailable",
        "pr_write_unknown",
        "invalid_request",
        "unauthorized",
    }
)
PRE_DISPATCH_ERRORS = ERROR_CODES - {
    "github_graph_runtime_unavailable",
    "github_pr_unavailable",
    "pr_write_unknown",
    "pr_response_invalid",
    "github_discovery_incomplete",
}
ERROR_CODES = ERROR_CODES | {
    "pr_agent_loop_invalid",
    "pr_agent_failed",
    "pr_agent_cancelled",
    "pr_changed_since_agent_read",
}
PRE_DISPATCH_ERRORS = PRE_DISPATCH_ERRORS | {
    "pr_agent_loop_invalid",
    "pr_agent_failed",
    "pr_agent_cancelled",
    "pr_changed_since_agent_read",
}
ERROR_CODES = ERROR_CODES | {"pr_feedback_not_configured", "pr_feedback_ticket_invalid"}
PRE_DISPATCH_ERRORS = PRE_DISPATCH_ERRORS | {
    "pr_feedback_not_configured",
    "pr_feedback_ticket_invalid",
}
