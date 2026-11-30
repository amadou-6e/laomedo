# Saved-account GitHub node runs

This package owns saved-account Issue/PR authority: exact approval plans,
admitted jobs, buffered reads and scoped effects. Requirements live in
[specs PR427](https://github.com/amadou-6e/specs/pull/427). The isolated execution
adapter lives in `integrations/langflow/execution/providers`; normal canvas
activation and complete live acceptance remain unfinished.

## Layout and operations

| Module | Objects and outcomes |
| --- | --- |
| `authority.py` | `GitHubRunAuthority.prepare` verifies canonical selections; `admit` consumes an exact one-use plan; worker issuance/resolution/revocation binds one actual job and deadline. |
| `access.py` | `GitHubNodeAccess.read` owns browser discovery/details through existing Issue/PR gateways. `GitHubNodeReadSession` bridges worker-thread custody back to the owning loop. |
| `worker_access.py` | `GitHubWorkerReadSession` derives host-only current authorization; `GitHubWorkerWriteSession` adds exact target/action checks; `GitHubWorkerAccess.inspect` reuses the canonical read owner. |
| `operations.py` | `GitHubWriteAttempt` guards readiness/dispatch and preserves uncertainty; `GitHubGrantSession` owns shared grant/custody; concrete write and feedback sessions keep their distinct admission. |
| `operations.py` | `GitHubNodeGrantIssuer` owns per-vertex issuance, bounded renewal, inactivation and revocation. |
| `models.py` | Strict credential-free selectors/intents, host-only admission/grants, private response receipts and safe approval descriptions. |
| `settings.py`, `errors.py` | Fixed operation/approval/lease bounds and stable domain failures. |

The sole connection dependency is `GitHubConnectionService`'s public interface:
`authorize_read`, `authorize_operation`, `selected_repository`, `confirm_read`,
`read_access_token` and `run_generation_current`. This package never reads its
journal, commit lock or credential helpers. The connection owner does not import
node runs. Both browser viewers reuse the same read owner and gateways.

## Plans, jobs and worker authority

`GitHubNodeSelection` names an exact vertex, account, repository, target and
permitted actions; `GitHubNodeAdmission` adds verified generation/principal.
Host-only `GitHubNodeRun` retains scope and original admissions in broker memory.
Its `node_for_vertex` returns the exact admitted node, or `None`.
Normal profile history may retain results after disconnect; history grants no
live access.

`GitHubRunAuthority.run_for_job` returns the run bound to a native job, or `None`;
`worker_remaining` returns its remaining worker-lease seconds, or `None` when no
lease exists. `validate_job_graph` refuses an effective graph whose digest does
not match that job's admission. Callers use these methods rather than inspecting
the authority's internal indexes.

Preparation online-verifies selections and bounds pending plans per owner.
Replacement affects only that owner's unconsumed plan on the same initiating
lease. Read-only admission does not consume the write-plan allowance. Admission
rechecks owner, lease, complete canonical selections, numeric account identity,
flow and effective graph digest. Changing host selections consumes the submitting
owner's plan without creating a run; foreign plans are never consumed.

`GitHubRunApproval` exposes only the safe verified write description and one-use
reference. It belongs neither in graph definitions nor URLs/browser storage.
The provider's read-only preparation returns an empty `GitHubRunApproval` and
creates no write plan or worker; writes require the exact one-use reference.
Workers authenticate with a separate masked capability; only its hash remains
in the broker. A job ID, plan reference or serialized model never authenticates.
Worker resolution rechecks the exact admitted vertex, live scope, generation and
actual absolute monotonic job deadline. Key rotation cannot extend that deadline.
`finish`/`finish_job` revoke live authority independently of retained history.

The native adapter supplies trusted job/vertex identities. It must isolate the
broker's vault/state and every worker from each other. A same-user unrestricted
subprocess is insufficient. No worker receives reusable credentials, host grants,
account selectors or references through graph parameters, metadata or workspaces.

## Reads and scoped effects

Browser reads verify the exact consented repository and online account, perform
bounded gateway calls off the owning loop, then fence buffered output release.
Every token lookup revalidates the original scope and generation through the
connection owner. A read deadline cannot reset between requests. Read sessions
cannot resolve operation grants.

Worker reads derive account/repository from admitted host state. Runtime read
references stay within the consented repository and must match an admitted picker
target. They cannot broaden write authority. Output release repeats worker and
credential checks. The execution owner may retain actual gateway threads through
cancellation; this lifecycle capability is never a wire field.

Write admission requires the approved exact target and action. Modify accepts
title, body and labels only; close remains a separate explicit action. Operation
identity binds job/vertex/intent independently of patch contents, allowing the
canonical gateway journal to reject changed-payload retries under the same ID.
`GitHubWriteAttempt` atomically blocks dispatch after inactivation/deadline and
never forgets possible historical dispatch. An entered transport cannot be undone.

`GitHubGrantSession.prepare` retains the original node binding and actual job
bound. Current custody repeats operation permission and renewal-continuity checks.
Its `token` bridge validates the original grant, then uses a fresh current proof.
`GitHubWriteSession.execute` stamps host-only grant/effect identity and calls the
existing gateway; it never issues its own grant. Gateway mediation, fresh PR
head/base pins and durable effect outcomes remain canonical.

`GitHubNodeGrantIssuer` serializes issuance per vertex, registers attempts before
awaiting and renews only exact grants within the job bound. Uncertain issuance or
renewal failure inactivates the issuer and all attempts. After retained threads
settle, revocation retires every grant for that job. Exclusive broker startup
ownership and the actual retained cleanup are the execution owner's responsibility.

`GitHubNodeOperationReceipt.response` releases buffered data only after the
caller's native/browser fence and its own last canonical credential-proof fence.
Failure returns a minimal masked envelope. A prior possible/confirmed effect stays
unknown; only proven absence or a settled rejection permits failed. Receipt
callbacks, private data and grant/token/lease fields cannot serialize.

## Feedback and errors

`GitHubWorkerFeedbackRequest` names the exact PR/content digest before a proposal;
its stable reservation ID belongs to the existing one-roundtrip lifecycle.
`GitHubFeedbackSession` requires this exact request type, nonempty approved PR
actions and an explicit host-prepared topology flag. `reserve` reuses the same
gateway/ticket journal and shared grant/custody lifecycle without a dummy action.
This session owns neither topology admission nor worker routing. The provider
execution owner derives those from the approved graph. `GitHubWriteSession` also
applies a retained feedback ticket through the same gateway, custody and outcome
tracking as a direct operation. `GitHubWorkerFeedbackRequest.operation_request`
stamps the host's fixed feedback intent identity onto a bounded proposal; it
accepts no worker-supplied identity or grant. The reservation and resulting
effect therefore share the canonical journal identity.

`GitHubNodeAuthorizationError` (`github_node_authorization_unavailable`) means
missing, stale, expired or mismatched authority, with existing connection-route
failure mapping. `GitHubNodeOperationNotApproved` distinguishes an out-of-bounds
operation before grant issuance. Neither permits fallback to another account.
User-facing explanations belong to the shared error catalogue.
