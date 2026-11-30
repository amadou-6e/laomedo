# Saved-account GitHub node runs

This package owns saved-account authority for the Issue and PR graph nodes
(#286): approval plans, admitted runs, job-only worker capabilities and the
buffered node reads they authorize. Its specification is
[specs PR427](https://github.com/amadou-6e/specs/pull/427). The bridge is not yet
wired into the native canvas.

`GitHubNodeAccess` is the single browser-read owner for Issue and PR discovery
and inspection, including the PR account selector and viewer. Both use the
existing domain gateways and the same bounded credential-custody and response
fences; there is no separate saved-account PR reader.
Its optional monotonic `clock` dependency is passed unchanged to each canonical
read session; production defaults remain the standard monotonic clock.

It depends on [`../connections/`](../connections/README.md) only through
`GitHubConnectionService` public methods (`authorize_read`, `authorize_operation`, `selected_repository`,
`confirm_read`, `read_access_token`, `run_generation_current`). It never reads
the connection journal, commit lock or credential helpers directly; the
structural guard in `tests/test_github/test_connections/test_boundaries.py`
enforces this. The connections package never imports this package.

## Layout and objects

```text
node_runs/
  models.py         GitHubNodeReadRequest, GitHubWorkerReadRequest, GitHubNodeReadResult,
                    GitHubWorkerOperationRequest, GitHubWorkerFeedbackRequest,
                    GitHubNodeSelection, GitHubNodeAdmission,
                    GitHubNodeGrant, GitHubWorkerLease, GitHubNodeRun
  errors.py         GitHubNodeAuthorizationError, GitHubNodeOperationNotApproved
  settings.py       Fixed approval, pending-plan and operation/lease bounds
  authority.py      GitHubRunAuthority
  access.py         GitHubNodeAccess, GitHubNodeReadSession (browser reads)
  worker_access.py  GitHubWorkerAccess, GitHubWorkerReadSession, GitHubWorkerWriteSession
  operations.py     GitHubWriteAttempt, GitHubGrantSession, GitHubWriteSession,
                    GitHubFeedbackSession, GitHubNodeGrantIssuer
```

## Models

`GitHubNodeSelection` is the exact vertex, selected connection, repository, target
and requested operation kinds. `GitHubNodeAdmission` adds its online-verified
connection generation. Neither is a reusable credential or grant. `GitHubNodeRun`
holds an admitted job's trusted scope, exact graph digest and node admissions only
in broker memory; its scope and opaque reference are excluded from serialization.
`node_for_vertex` returns the admitted node for one native vertex, or `None`.
Normal profile history may retain results after disconnect; history is not live
GitHub authority. `GitHubWorkerLease` keeps only the SHA-256 of a worker
capability and its absolute monotonic deadline.

`GitHubNodeAuthorizationError` (code `github_node_authorization_unavailable`)
means the admission is missing, expired, stale or mismatched. It inherits
`GitHubConnectionError`, so existing connection-route failure mapping applies.
No credential lookup or alternate account follows from it.

## Run authority

`authority.py` owns `GitHubRunAuthority`. `digest_graph` fingerprints an
effective JSON graph rather than accepting a supplied digest. The native adapter
owns graph projection and selection extraction. `prepare` verifies each derived
selection online and creates an expiring, owner/lease-bound plan. `admit`
consumes that plan once, after the caller has confirmed the listed modifications,
and binds it to the exact flow, graph digest and native job. `_resolve` internally
revalidates its stored scope and current connection generation before returning
one exact node's repository authorization. It never chooses an account from
ambient authentication, mints a mediation grant, dispatches a write or accepts a
serialized run as proof.

`admit` additionally compares the complete canonical selections derived again by
the host. A worker graph intentionally omits account identifiers, so its digest
alone cannot bind a changed account, repository or operation envelope. Online
preparation retains the verified principal in `GitHubNodeAdmission`; admission
and later resolution recheck that numeric account identity. The principal is
safe approval display data, never a credential or an independent permission.
Changed selections consume the submitting owner's plan without creating a run.

`GitHubRunApproval` is the browser's safe approval description: an optional
one-use reference and the verified node admissions. An empty read-only response
has neither a reference nor targets. A write plan includes at least one permitted
operation. The reference is not a GitHub credential; it still requires the exact
owner, initiating lease, executable graph and freshly derived selections.
It is never stored in a graph definition, URL or browser storage.

Pending write approval is bounded per owner. New preparation replaces only the
same owner's unconsumed write plan on the same initiating lease; active runs and
other leases or profiles are untouched. Read-only preparation is an immediate
host admission path, independent of the browser write-plan allowance. A profile
cannot fill a shared approval counter and prevent another profile from running.

`run_for_job` returns the admitted run bound to a native job, and
`worker_remaining` the seconds left on that job's worker lease; callers use these
instead of the authority's internal dictionaries. `validate_job_graph` compares
the actual worker graph before any vertex executes. Workers authenticate only
through `resolve_worker`; a job ID or browser plan reference never authenticates a
worker. `finish_job` releases terminal job bindings and their internal index.
`finish` removes live authority without deleting normal owner-profile history.

`issue_worker` creates one separate masked capability for an already admitted
job. Only its hash stays in the broker; approval-plan references cannot be used
as worker credentials. `resolve_worker` authenticates that capability, derives
the account and repository from the broker's admitted vertex, and reuses the
live lease/generation checks. `revoke_worker` removes worker access independently
of history; finishing a job also revokes it. These methods are broker-internal:
no browser endpoint may issue capabilities or authenticate with a job ID alone.
An admitted run retains the trusted run scope supplied at admission rather than
the short-lived browser JWT callback used to prepare its approval plan.
`revalidate_worker` also fences worker/lease/generation at credential custody
without performing network calls or reentering the connection commit lock.
Issuance requires the actual native job's absolute monotonic deadline. The
broker refuses access at that deadline even if a terminal hook is lost and the
profile lease is still live. Rotating a worker key cannot extend the first
admitted job deadline. This is execution-timeout enforcement, not a model-turn
budget or verification gate. The native adapter must supply trusted job/vertex
identities and keep references out of graph parameters, persisted job metadata
and Agent workspaces.

This is an incomplete integration, not a process-isolation claim. The owner
selected trusted catalog nodes plus a separate credential broker. Langflow must
not share the broker's OS vault/state access, and a saved-account worker must be
isolated from every other job. A same-user unrestricted subprocess is insufficient.
The worker capability must never enter shared graph parameters, upstream job
metadata, browser responses, logs, Agent workspaces or another worker. Broker
scope checks remain authoritative even if a worker supplies a different graph.

## Reads

`access.py` owns `GitHubNodeAccess`, the browser's selected-account read
capability. `read` verifies the profile, exact consented repository and current
account online, then composes the existing Issue/PR gateway with its unchanged
filtering and projection rules. Its `GitHubNodeReadSession` supplies credentials
only on a worker thread; every token lookup goes through
`GitHubConnectionService.read_access_token`, which revalidates the original scope
and connection generation on the broker loop under the commit lock. A finite read
deadline cannot reset between requests. The read adapter has no grant resolver
and cannot dispatch modify/close operations. Graph-run writes will use the run
authority and existing mediation contracts; this read path never substitutes for
them.

`worker_access.py` owns `GitHubWorkerAccess.inspect`, the broker's read-only
worker dispatcher, and `GitHubWorkerReadSession`, its per-call scope bridge.
`GitHubWorkerReadSession.authorize` returns one host-only
`GitHubWorkerAuthorization`: the current provider read authorization, canonical
vertex selection and revalidating scope. These values cannot be serialized into
worker authority. The group is still read admission, not a mediation write grant.
`GitHubWorkerReadRequest` accepts only job/vertex selectors and existing read
filters and an optional read reference. Owner, account, repository, grants and
provider URLs are not worker-controlled fields. An admitted picker target must
match the runtime reference; when no picker target was admitted, read-only
references may select within that same consented repository. This never broadens
write targets or creates a write grant. The dispatcher derives its authority from
the admitted selection, reuses `GitHubNodeAccess.read`, and rechecks worker
authority before releasing a buffered result. Revocation during a read stops its
next credential lookup or response release. This path cannot prepare approval
plans or dispatch writes.

Isolated provider runs can supply a host-owned `run_in_thread` method to
`GitHubWorkerAccess.inspect` and `GitHubNodeAccess.read`. That owner retains the
actual gateway thread through caller cancellation and drains it before confirming
job cleanup. Browser reads keep their existing bounded thread path. This method
is an in-process lifecycle capability, never a field accepted from a worker or
browser request; it does not change credentials or gateway authority.

`operations.py` owns `GitHubWriteAttempt`, the thread-safe lifecycle guard for a
future mediated effect. `check_active` checks readiness; `before_dispatch`
atomically refuses an inactive attempt or records that dispatch could begin.
`deactivate` atomically blocks later dispatch guards and returns whether a write
could already be in flight. This is conservative dispatch evidence, not proof
that GitHub received a request. An already-entered transport cannot be retracted.
The guard alone dispatches nothing and grants no access. Full write activation
still requires the scoped gateway, inner-thread tracking and cleanup drainage.

`GitHubWorkerOperationRequest` extends the existing read selectors with an exact
target, credential-free `GitHubNodeOperation`, bounded intent ID and optional
content digest. It accepts no account, repository or grant. The host must derive
job and vertex from its actual pipe and check the approved operation envelope
before using this request. Its declaration alone exposes no write route.

`GitHubWorkerWriteSession` in `worker_access.py` reuses the existing worker proof
and permits only the operation kinds and exact picker target admitted by the
host. `authorize` returns the canonical host-only authorization after these checks;
it does not issue a grant, release a credential or dispatch an effect. Issue
operations refuse the PR-only expected-content field. Out-of-bounds intents raise
`GitHubNodeOperationNotApproved` (`github_node_operation_not_approved`) before a
mediation effect can be created. Missing worker authority retains its existing
distinct authorization failure.
Modify intents admit only title, body and labels. Closing uses the explicit close
action, so a state patch cannot bypass a run that approved only modifications.

`GitHubWorkerOperationRequest.effect_id` binds a caller's intent to its actual job
and vertex using a fixed canonical hash. Reusing an intent with a changed patch
retains that identity so the existing gateway can reject a conflicting payload;
it cannot evade conflict detection by manufacturing a second effect ID.

`GitHubNodeGrant` groups the host-only mediation binding, original admission and
opaque reference/token/lease. Its fields are excluded from serialization and
representations. `resolve` admits only that reference and explicitly projects the
existing gateway's token/run binding. No worker request can supply this model.

`GitHubWriteSession` in `operations.py` delivers one already-approved intent with
an already-issued exact grant through the existing Issue/PR gateway. `prepare`
binds the original node admission and actual job deadline. `current_read_session`
resolves a fresh worker proof; `token` checks the original grant identity before
using the canonical credential reader with that current proof. Proven renewal
therefore does not pass an old generation into a current-proof token lookup.
`execute` runs on a retained host thread, stamps the host reference/effect identity
and uses the existing journal and final transport guard. It issues no grant;
the provider execution owner composes issuance and masked operation delivery.
Normal launch activation remains unfinished work.

Before every write-session credential lookup, `current_read_session` calls the
connection owner's `authorize_operation` for the selected Issue/PR capability.
Its App permission proof is current and remains host-only; ordinary browser reads
do not require write permission. `GitHubRunAuthority.monotonic_time` provides the
same monotonic deadline clock through an owner method instead of exposing the
authority's internal clock implementation to callers. The provider execution
owner retains the worker's lease lifecycle and masked result delivery; normal
launch activation remains unfinished.

`GitHubNodeGrantIssuer` in `operations.py` owns one admitted job's exact grants.
`issue` registers the attempt before awaiting, checks current operation access,
and serializes issuance per vertex. PR grants pin a fresh host-read head/base;
Issue grants name only their admitted issue. References and lease tokens are
unique per vertex and never leave the host. `renew` rechecks current authority
and App permissions and uses `renew_lease` with the actual job deadline; it never
uses an uncapped grant renewal. `current` is the synchronous journal admission
callback and never calls into the event loop while SQLite holds a transaction.
`close` inactivates every registered attempt before cleanup can await. After all
retained issuance, renewal and delivery threads settle, `revoke` retires the run's
grants. The caller must use its retained `run_in_thread` owner for all those
threads. Startup must revoke the broker's old lease scope under exclusive broker
ownership before this issuer is activated. The issuer does not acquire that
ownership, expose a route or start a renewal loop by itself.
An uncertain issuance reply closes the issuer before allowing any retry, including
when cancellation hid a committed grant. All registered attempts become inactive;
the owner still drains the retained thread and revokes every grant for that job.
A renewal failure, including a transient online verification failure, also closes
the whole issuer. This deliberately favors access safety over continued writes;
it never renews another account or reconstructs authority from old metadata.

`GitHubRunAuthority.worker_capability_current` exposes a synchronous check of the
actual job/vertex capability and deadline for this journal callback. It does not
replace online account checks or the initiating profile/lease revalidation used
by credential custody.
This synchronous check is side-effect-free: expired worker retirement remains on
the owning event loop's normal resolution/cleanup path.

`GitHubNodeOperationReceipt` is a host-only buffered result with an excluded
inactivation/outcome callback. `response(private_allowed=...)` projects the
existing gateway payload only after the caller's actual release checks succeed.
Its excluded private-release callback independently repeats the canonical
credential-proof fence; a missing or failed callback cannot release the payload.
Otherwise it inactivates dispatch and returns the existing minimal Issue/PR
envelope without account, target, text or grant material. An unsettled or possible
effect stays unknown, including cached prior success; only a settled refusal
can be reported failed. The callback and private result cannot serialize.
`GitHubWriteAttempt.waiting` marks an unresolved operation before it is queued;
`observe_outcome` retains possible historical dispatch for succeeded/unknown
gateway results. `mask_unknown` inactivates atomically and observes both states.
Injected write-session guards must use the same authority clock and a deadline
no later than the session's actual job bound; `require_bound` enforces that.

`GitHubWorkerFeedbackRequest` describes a PR feedback reservation before an Agent
has proposed any operation. It requires an exact target and prior content digest,
accepts no operation or credential fields, and derives one stable host reservation
identity from job/vertex and the existing one-roundtrip lifecycle. This data
contract alone does not admit feedback topology or expose a worker action.

`GitHubGrantSession` is the shared host-only grant/custody lifecycle in
`operations.py`; its request authorization is abstract. `GitHubWriteSession`
keeps the existing concrete operation checks and delivery. `GitHubFeedbackSession`
requires the read-only feedback request, an exact PR target, nonempty approved
actions and an explicit host-prepared feedback flag. `reserve` reuses the same
gateway and ticket journal before any proposal exists. This host flag must come
from trusted topology admission; no worker payload may set it. The session alone
does not add a route or admit a feedback cycle.
Reservation checks current App write permission before starting the Agent: it
prepares a run that may change the PR. Ordinary private reads remain separate.
The issuer accepts only the shared grant-session contract, and both concrete
session types reuse the same per-vertex grant and renewal owner.
