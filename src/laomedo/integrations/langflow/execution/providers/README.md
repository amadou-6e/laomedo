# Saved-provider graph execution

This shared execution owner is being integrated beneath the assistant feature.
The package's adoption alone does not activate the private canvas or install a
native Langflow graph application in the credential broker.

`ProviderComponentCatalog.for_owner` returns the native API's filtered metadata
dictionary. Assistant-specific metadata compilation stays with the assistant;
this owner does not import its compiler or duplicate its models.
Shared `NodeResourceBindings` live with `ResourceBinding` in
`graph_admission/models.py`. The installed local Skill identity is
`LaomedoLocalSkill`; saved historical node names do not create a compatibility
requirement.

`github.py` owns `ProviderGitHubRun`, a per-job adapter to the existing
`GitHubRunAuthority` and `GitHubWorkerAccess`. `open` online-verifies the host's
canonical selections against the exact worker graph and issues a host-only
capability with the real job deadline. `inspect` admits only the pipe's bound
vertex and read filters; `inspect_dispatch` bridges its worker thread to the
owning loop with a finite deadline. `close` revokes authority before cleanup.

`ProviderGitHubRun.run_in_thread` retains the actual gateway task, independently
of its awaiting dispatcher thread or coroutine. Cancellation shields that task;
`drain` releases the retained task only after its underlying thread finishes.
The container revokes the private run before draining outer dispatcher requests.
`ProviderGraphExecutor.github_resources` retains active or unresolved private
runs. `_close_github` revokes and drains them even during repeated cancellation;
failed teardown remains a receipt for `reconcile`. Job cleanup is confirmed only
after provider workers, MCP resources and these GitHub tasks have all settled.
Reconciliation never reopens authority or repeats a provider request.

`ProviderGraphExecutor.start` revokes the fixed node-grant lease scope before
creating this broker instance's identity. The application calls it only after
entering the exclusive broker lifespan, before marking itself ready. Repeated
startup on the same executor is idempotent and cannot revoke an active job.
Cancellation retains and settles the actual startup thread while holding the
startup lock before it can propagate or a retry can become ready. The same
`_finish_preparation` method preserves that rule for native preparation.
`ProviderGitHubRun.grant_for` registers the actual write attempt, lazily owns one
`GitHubNodeGrantIssuer`, and starts its bounded-lease renewal task. It is a
host-only method, not a worker route. `close` inactivates all attempts and the
issuer before cancelling renewal and revoking job authority. `drain` settles
renewal and every retained inner thread before revoking all run grants on its
own retained cleanup task. Failed or cancelled cleanup stays retryable through
the existing executor receipt; it never confirms cleanup while revocation fails.

The finite `private_github_operation` pipe action carries only labels, state,
number, a credential-free intent and an optional PR digest. `operate_dispatch`
derives the actual job/vertex and registers the same guard before queueing;
timeout inactivates it before cancelling its future. `operate` serializes each
vertex's full intent, reuses `grant_for` and the retained gateway thread, and
buffers its result behind the last canonical credential proof. The dispatcher
checks native/browser admission and the receipt repeats exact private release
authorization before delivering any private bytes. Loss of either fence yields
the existing minimal masked unknown/failed envelope rather than a generic lost
reply. No grant, account, repository URL or retry authority is accepted from the
worker. Renewal failures retain only a safe code for this result path.
A fresh pre-dispatch refusal first checks the local effect journal for this exact
job/vertex/intent. A prior possible or confirmed effect keeps a masked unknown
outcome; only proven absence or a rejected effect permits failed. Journal-read
failure stays unknown. This lookup cannot dispatch, revive authority or replay.
Operation waits use the actual job deadline so multi-step PR effects can settle;
the pipe remains occupied until settlement or that deadline. Credential and HTTP
suboperations keep their existing finite bounds. Timeout is uncertainty, never
permission to retry. Unexpected post-check exceptions also mask the receipt.
Local journal classification uses the same retained-thread owner when called
from the event loop. That private helper can settle a read after revocation;
normal gateway calls still require live admission before entering it.

`ProviderOperationFailure` in `models.py` projects host-observed failures into
the existing three-field job metadata. The dispatcher records masked unknown
effects even when cancellation prevents the worker receiving its reply; later
failures cannot overwrite an unknown effect. This is diagnostic evidence, never
permission to retry or a substitute for the durable mediation journal.

`ProviderNativeCleanup` in `models.py` retains a host-only capability and the
actual native `finish_graph` task when preparation fails before a worker exists.
`_close_native` drains that task through cancellation and retains failed or
unsettled cleanup for an explicit cleanup retry. It never prepares or runs a graph.
`ProviderFinalEvidence` retains the final node outcomes, failure diagnostics and
terminal status until `_record_final` persists them with confirmed cleanup.
`final_evidence` and all cleanup receipts stay in executor memory, never the graph
or worker payload. `_cleanup_confirmed` combines the native, worker, GitHub and
MCP gates; reconciliation retries evidence persistence after those gates settle.
`_drain_task` owns the shared shield-until-finished behavior for cleanup and
evidence writes, so cancelling finalization cannot leave an older metadata write
racing reconciliation. Resource-specific methods retain their distinct receipts.
Final evidence is validated only after resource cleanup, so malformed diagnostics
cannot bypass revocation. A final storage failure retains valid evidence for retry
and preserves an already-propagating run failure or cancellation.
Invalid final diagnostic shapes retain a minimal failed terminal receipt after
cleanup instead of stranding the job in progress. The validation error propagates
when finalization otherwise succeeds; a storage or activity failure can take
precedence when there was no earlier run error. An existing run error remains
primary. Failed persistence retains the safe fallback for reconciliation without
replaying work or storing invalid data.
The worker receives vertex routes only, never a saved account ID or capability.
This intermediate path can bind an explicitly prepared write plan and deliver
its finite effects through host-only mediation grants. Matching approval UI,
remaining feedback integration and live acceptance must be completed before
normal launch activation.

`PreparedProviderGraph.feedbacks` retains validated private PR/Agent topology
bindings only on the host. Admission and native feedback helpers share
`PRFeedbackTopology`; only the exact original Agent return is removed from the
host's dependency-cycle check. Every other dependency remains, and every original
Agent remains in the native plan and must complete. Private providers accept
their operation-producing Answer output; configured-host feedback keeps its
independent supported output contracts. The binding does not expose a feedback
pipe or authorize an operation by itself.
Preparation also preserves the pinned native scheduler's existing single
feedback-controller limitation; it does not approve multiple independent cycles
that the worker cannot execute. Ordinary non-feedback nodes remain unaffected.

`ProviderCanvasRoutes.prepare` and `run` share `handle`: the same authenticated,
CSRF-protected, bounded native request, owned snapshot, full catalog validation,
input projection and registered-resource checks. Preparation returns an empty
read-only description or calls `ProviderGraphExecutor.prepare_github` to verify
one exact combined write plan online. It creates no job, Agent, MCP transport or
write grant. Run carries that reference only in `PROVIDER_GITHUB_APPROVAL_HEADER`;
`ProviderGitHubRun.open` consumes it for the exact freshly projected selections
and actual job. An unowned reference is never retained or revoked by its caller.
Read-only runs create no write plan and reject an extraneous approval header.
Online plan preparation and actual-job admission use the existing finite
authorization timeout; cancellation cannot leave an unowned run reference.

`ProviderAppSettings` accepts explicit typed startup arguments only. Environment,
dotenv and secret-file settings sources are disabled, preserving the deployment
boundary instead of turning graph or process environment into configuration.
Provider-pipe model fields retain their existing wire values and constraints;
their descriptions identify virtual routes and host-only authority explicitly.

This capability adapts the shared isolated native worker to saved Agent accounts
and anonymous public Issue reads. It never starts a native Langflow application
inside the account broker. The isolated worker has no network, host mounts,
Docker socket, account stores, runner tokens or review grants.

`ProviderRunAdmission` in `admission.py` binds the authenticated browser adapter's
host-only `GitHubConnectionScope` to the exact plan owner. The native provider cookie is separately bound to the plan
lease; its digest is never compared to the independent private-session cookie. Its `check`
revalidates the durable private lease and active ordinary profile; it does not
retain the initiating JWT. `check_dispatch` bridges worker threads back to the
host loop with the plan deadline, refusing calls from that loop instead of
deadlocking it. No scope or callback is serialized into a worker or graph.
`ProviderCanvasRoutes.snapshot` checks catalog policy and the complete effective
graph before selecting a node Run's ancestors. Disconnected or otherwise
unreachable edited source cannot disappear behind partial-run filtering.
The executor requires this explicit admission before creating a job. Dispatch,
MCP discovery/calls, worker progress, queued browser events and final output
repeat the check. Expiry withholds output and drains cleanup without replay.
Browser run and stop requests require the private policy's same-origin and CSRF
proof before parsing their bodies. Cancelling cleanup remains possible after
revocation; revocation cannot restore authority for another effect.
Canvas preparation maps refused GitHub selections and untrusted source to the
same fixed unsupported-graph response, without reflecting rejected input or
creating an execution job.

## Layout and responsibilities

`ProviderGraphInputBoundary` in `browser.py` bounds graph mutations before native
request parsing, including chunked requests. `ProviderGraphBody` replays the
bounded bytes once and retains normal disconnect delivery. These classes do not
grant profile or run authority; the routes still require explicit admission.

`models.py` owns the credential-free `ProviderWorkerJob`, per-vertex virtual
routes and private request/reply envelopes. The parent binds the job's pipe to
`ProviderGraphRuns`; its actual capability never crosses into the worker.
`channel.py` owns `ProviderWorkerChannel` and its local HTTP-compatible adapter.
The adapter forwards only this job's virtual vertex/path/body on the private
pipe; it cannot open a host URL. `native.py` specializes `NativeGraphWorker` so
the same catalog/digest/constructor checks run before component instantiation.

`dispatcher.py` owns host-only `ProviderGraphDispatcher`: it derives profile,
account generation, model/effort, source run and host request UUID from the
approved plan. Starts use the controller's gated native reservation. Review
staging keeps patch bytes, native requests and grants in the host; only the
semantic hash reaches the worker. Reads and cancellation resolve only a run
acknowledged under the requested vertex. Worker aliases never become native
request authority. Anonymous Issue dispatch uses only a host-approved public
selection and the credential-free REST transport.

`admission.py` owns `ProviderGraphAdmission`. It derives the plan from the actual
effective graph and trusted host catalog, then separates profile-owned account
bindings from the credential-free execution snapshot. Only supported native
text/prompt plumbing, fresh saved-provider nodes and anonymous public Issue reads
are admitted here. Saved GitHub Issue/PR reads additionally require the host's
canonical GitHub selection and per-job authority. Write-capable selections require
the exact one-use plan; mediated writes themselves remain unavailable.
Review sources come from exact Run Reference edges. Account
IDs, local authoring bindings and account-choice metadata stay on the host.
Unsupported resource/operation edges refuse instead of falling back to another
execution path.

The pinned local Skill path uses the existing `LaomedoLocalSkill` reference output and
canonical `SkillReference` model. `ProviderGraphAdmission._skill` verifies the
configured imported registry's immutable revision; `_node` derives Agent Skill
bindings only from a direct `Skill.skill` -> `Agent.skill_reference` edge. Source
URLs, private connections, incoming edges and operations are unavailable here.
The reference component performs no I/O on this admitted path. Registry contents
stay on the host; the graph worker receives only public identity/hash references.
`GraphNodePolicy.native_request` checks exact singular/list reference equality
before native preparation; Claude verified-review targets still forbid Skills.
The host materializer rechecks bytes before a model starts.
`ProviderGraphAdmission.check_resources` rechecks registry availability at output
release without rewriting a completed native outcome. The imported registry is
the existing host-wide local registry exposed by assistant Skill discovery;
this path does not expand private GitHub Skill-source access across profiles.
Registered MCP execution is a separate host-owned boundary. `GraphMcpSelection`
in `models.py` retains the existing canonical resource binding, installed node
identity, registered name and exact Agent targets. `RegisteredMcpTools` in
`mcp.py` checks profile/lease/server/version without releasing configuration
during readiness. Only an approved run decrypts the selected registration and
opens its native transport. Native STDIO/SSRF policies remain mandatory.
The resource owner's constructor retains the admitted plan without opening a
transport; the tool adapter's constructor pins only its audited native descriptor.
Native HTTP policy refusals become `McpError` at this resource boundary, without
exposing HTTP details or weakening the policy.
`prepare` creates invocation-local native clients and exact per-Agent manifests;
`check` fences discovery, each tool call and output release; `close` revokes its
registrations before closing only its owned clients/session managers. Tool
arguments and results are not copied into new activity records.
`check_saved_graph` permits data-only autosave of name-only owner/version-pinned
references, including unconnected draft nodes. It rejects embedded configuration
before native Flow persistence can stage credentials. Execution additionally
requires every selected MCP node to have an admitted Agent target.

The execution projection removes registered MCP selection nodes and their tool
edges from the worker graph: their host owner resolves them, without evaluating
MCP component code in the credential broker. The approved selection digest stays
bound to the host plan; the worker separately verifies its projected graph.
`GraphNodePolicy.native_request` rejects worker-supplied manifests/registrations
and injects only the host-prepared registration. Request aliases and cancellation
correlation describe worker intent, not native credentials or tool authority.
For MCP sources the worker-visible request hash covers that validated intent;
native history retains the separate semantic hash including the approved tool
manifest. Host review provenance is recomputed from native workspace snapshots,
never inferred from the projected hash. `check_dispatch` repeats metadata and
account-generation checks on the app loop before a worker-thread start.
It refuses calls from that loop itself rather than blocking it. The admission
owner's `check_mcp_parameters` rejects connection overrides before persistence,
including drafts that have not selected a server; empty selection is not a way
to retain headers or other connection settings in flow data.
The resource owner keeps queued, unclaimed registrations alive while earlier
nodes run. `_maintain_registrations` rechecks live authority before calling the
registry's unclaimed-only renewal; native claimed-run heartbeats stay independent.
`close` cancels that supervisor before revoking grants and closing clients.
Verified-review Claude targets cannot acquire external tools. No endpoint,
command, header, credential or native client crosses into the graph worker.

Text-only graphs use the same isolated worker and browser lease without granting
any Agent authority. The fixed native Combine Text component joins instructions
and external Issue data before the Agent task; posted code cannot add a component.
Readiness dry-plans this deployment's supported graph without creating a Job,
issuing a graph capability or starting an Agent. Unsupported resources therefore
remain visible before a user approves a run.

`catalog.py` owns `ProviderComponentCatalog`. It builds metadata only from fixed
operator-installed classes and component files at startup. It never accepts a
browser component dictionary, component path or Python string for evaluation.
`ProviderGraphCatalog` extends only host selection admission with `MCPTools`;
the shared GitHub worker catalog still refuses that class. MCP metadata uses
the installed native Component base without running the transport constructor.
The same immutable host snapshot supplies assistant authoring and worker code
identities; worker-produced metadata cannot establish trust.

`executor.py` owns `ProviderGraphExecutor`: the API-only broker injects this
backend into existing assistant actions. It verifies the current browser lease,
uses the approved Flow snapshot and exact run UUID, admits one private worker,
and returns the existing native RunResponse shape. It retains supervisors whose
native cleanup remains uncertain. Neither worker output nor a retained request
can grant a new run or substitute a saved account. All provider vertices must
complete; conditional provider execution is not supported in this initial path.
The existing native Job UUID is the durable execution replay barrier. Its metadata
retains only host-observed terminal node outcomes and explicit native cleanup
confirmation, so existing assistant diagnostics can read partial completion
without treating a worker message as evidence. Actual node outputs keep the
existing bounded assistant evidence owner. Revoked cleanup receipts are currently
memory-only; host restart relies on the native controllers' durable recovery and
does not replay a graph or restore its admission.

`browser.py` owns the curated canvas run adapter. It authenticates the current
browser, authorizes the owned Flow, validates the exact canvas snapshot and runs
only the same isolated executor. Native AG-UI adapters render job-scoped progress;
native graph builders are never imported as an execution fallback. Disconnect or
an owner-scoped Stop cancels that exact local task and retains uncertain cleanup.
Unsupported execution modes and resource overrides refuse before dispatch.
`ProviderCanvasResponse` explicitly closes its execution iterator when ASGI send
fails or disconnects. A task completion callback removes the active receipt even
if the consumer cannot finish. `ProviderCanvasProgress` drops excess observations
and reports the count; a stalled consumer cannot abort the underlying run.

The canvas API contract is deliberately narrow:

| Route / outcome | Response |
| --- | --- |
| `POST /api/v2/workflows` with native `WorkflowRunRequest`, mode `stream`, protocol `agui` | 200 SSE using the installed AG-UI adapter; terminal success requires host execution completion. |
| `POST /api/v2/workflows/stop` with native `WorkflowStopRequest` | 200 native `WorkflowStopResponse`, cancellation requested; no claim of native settlement. |
| Missing authentication / wrong origin | Native auth 401/403, or 403 `provider_request_refused`. |
| Foreign/absent Flow or active Stop receipt | 404 without disclosing the other owner's state. |
| Body exceeds 16 MiB | 413 `assistant_input_invalid`. |
| Malformed body / unsupported configuration | 422 `assistant_input_invalid` / `isolated_graph_unsupported`. |
| Mid-stream execution failure | AG-UI `RUN_ERROR` with a sanitized host machine code or fixed runtime fallback; no raw exception text. |

Worker progress and output text are observations, not proof of workspace changes.
Before worker startup, the executor drains a zero-turn native catalog preflight
for every selected account, including on cancellation. No Agent can start before
all pinned model/effort choices pass. `ProviderGraphDispatcher.failures` retains
only sanitized host machine codes for each vertex/action; an unknown effect
supersedes an earlier refusal and cannot be overwritten. The existing
Job metadata records these refusals without task text, exception strings or paths.
If the worker fails, the graph reports the code from the last retained refusal;
metadata preserves the first refusal for each distinct vertex/action pair.
The canvas may show a sanitized host failure code instead of the generic runtime
code; worker messages cannot select that public code.
The host's acknowledged native records decide Agent completion; the independently
verified snapshot-derived patch remains the evidence supplied to the reviewer.

`ProviderWorkerEvents` in `channel.py` forwards only native build-start/end events
on the existing private job pipe. These events describe the worker's progress;
they grant no native authority. Host-observed Agent terminal records still decide
whether a graph completed. The shared native driver owns graph construction and
accepts an optional event manager, avoiding a second graph execution loop.
`ProviderProgressGraph` observes the native batch vertex operation because LFX's
batch runner does not emit the start/end events its sequential runner provides.
The native scheduler, parser checks and vertex results remain the shared owners.

`activity.py` owns `ProviderGraphActivity`, the host-only bridge to the existing
Activity store/capture. It reserves exact profile/flow/job/vertex identity before
dispatch and binds only host-acknowledged native run/attempt IDs. It reads the
existing exact native controller, never a worker URL or worker-provided identity.
The same normalized attempt projection powers the existing read-only Activity UI.
After dispatch, observation failures are retained best-effort and never replace
the native execution outcome. Cleanup seals any reservation not yet bound to a
native attempt, including when cancellation arrives before the first status poll.

`container.py` specializes the shared sandbox supervisor hooks and private
exchange. It validates the actual graph, checks lease/deadline while requests
are active, revokes before cleanup, and cancels only this job's native request
receipts. The shared supervisor remains the single owner of container hardening,
lease registration, inspection and exact cleanup. Normal native run history
survives job revocation; unknown cancellation is never claimed as settlement.

The fixed catalog reports `allow_custom_components=false`. Native editor refresh
POSTs receive an explicit 403 understood by the existing frontend, before any
body is read; posted component code is never evaluated. Configuration choices
remain available through the audited authoring MCP tools.

The selected source must be a clean subdirectory inside a Git tree, matching
the native runner's source contract. Keep repository metadata outside that
subdirectory; startup rejects a detached export before any model submission.

The broker passes one host-owned `McpSettings` object to its registry and native
controllers. Each provider passes that object to `BaseAgent`, whose MCP admission
reads only that fixed private rendezvous directory; request bodies cannot select it.

This integration is under development. The ordinary native-process review
binding remains disabled until the isolated app and actual graph path are
verified. Host policy/dispatcher tests are separate from real container and
model-backed end-to-end acceptance.
