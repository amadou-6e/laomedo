# Pull request records

HTTP clients, handlers, servers, Settings and trusted startup live in
`github/interface/pull_requests/`; see that leaf README for supported protocol and
object/method vocabulary. This package retains domain behavior and values.

## Canonical values

`GitHubPullRequest` is the canonical normalized PR value; `PullRequestHead` groups
its nullable source repository, branch and immutable commit identity. `models.py`
owns these values; `contract.pr_value()` keeps existing manual admission and safe
error categories, then calls `to_payload()` for the public dictionary contract.
All thirteen normalized PR fields remain present. A deleted head repository is
explicitly null, a null body is empty, and labels retain existing normalization.

`to_payload()` means serialization, not authorization. The gateway retains grants,
feedback tickets, selected-PR checks and unknown-write reconciliation. The shared
canonical JSON digest and historical journal readers remain unchanged.

Shared `GitHubOperationIntent` groups the existing authenticated intent hash
inputs. `PullRequestFeedbackContext` in `models.py` groups a newly reserved PR
snapshot and its two monotonic expiry markers. `to_payload()` preserves the
existing ticket context; historical ticket readers and authorization stay in
the gateway. These values neither create tickets nor perform an operation.

`PrivatePRContext` reuses the canonical PR snapshot/outcome envelope for the
isolated saved-account boundary. Its explicit requested operation is the
credential-free `GitHubNodeOperation`; host grant references and host-operation
model subclasses are refused. `context_value(..., private=True)` selects this
boundary only for an actual admitted private worker vertex. Default parsing
retains the configured-host `PRContextOperation` contract and required grant
reference. Earlier outcomes still never become new operations.

`prepare_feedback` optionally accepts a host reservation ID and monotonic job
deadline together. This saved-account path uses the approved job's remaining
lifetime and returns the same
live ticket for an identical reservation. Conflicting or expired reservations
fail rather than minting another effect identity. Legacy configured-host calls
retain their existing ticket payload and five-minute expiry. The gateway exposes
no worker route; the provider execution owner retains its tickets.
Applying a live ticket still requires the same currently valid exact-target
grant, including its renewable lease, at binding and dispatch. The ticket cannot
revive an expired or revoked grant; renewal of that same grant can support an
Agent turn longer than its initial lease.
