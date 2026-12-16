# Saved-provider graph execution

This package owns the isolated execution path shared by saved-account canvas
runs and the assistant. The credential broker admits and supervises each job;
its fresh worker receives no account IDs, credentials, grant tokens, host mounts,
network access or Docker socket. Adoption alone does not activate the private
canvas or install a native Langflow application inside the credential broker.

## Owners and operations

The configured-host bridge described here remains under implementation.
It uses the existing operator-owned Issue/PR services.
`HostGitHubRun` in `host.py` pins each `HostGitHubSelection`, exposes only finite
inspect/operate/reserve/apply calls and retains backend threads until `drain`.
`close` fences new dispatch; it does not replay a write or discard pending work.
Normal input can carry its existing opaque `grant_ref`; the service resolves and
validates it. The broker never mints, replaces or broadens that reference. Actual
tokens, service URLs and feedback tickets stay outside the worker. Host and saved
vertices have distinct routes, with no error-triggered fallback. Configured-host
feedback keeps its existing five-minute backend expiry and uses the original
Agent's completed proposal, after a broker-retained reservation.

`base.py` owns `BaseGitHubRun`, the shared abstract loop/thread lifecycle for
saved and configured runs. `_retained_thread` shields and retains actual work;
`_dispatch_read` bounds the bridge into its owning loop; `drain_calls` awaits
retained calls. Each concrete `check` keeps its own admission policy. This base
does not issue grants, resolve credentials or select a backend. The existing
`GitHubWriteAttempt` and `GitHubNodeOperationReceipt` retain effect uncertainty
and masked delivery; no second grant or operation-outcome model is introduced.

| Module | Objects and outcomes |
| --- | --- |
| `catalog.py` | `ProviderComponentCatalog.for_owner` returns native filtered metadata; assistant compilation stays with the assistant. |
| `admission.py` | `ProviderGraphAdmission.prepare` derives exact host selections and a credential-free snapshot from pinned catalog source. `check_resources` rechecks immutable Skill bytes. |
| `admission.py` | `ProviderRunAdmission.check` revalidates the initiating private lease and native profile. `check_dispatch` bridges host threads with the actual job deadline. |
| `browser.py` | `ProviderGraphInputBoundary` bounds mutations before parsing. `ProviderCanvasRoutes` shares owned snapshot/admission between preparation and execution; streams remain bounded and stops remain owner-scoped. |
| `executor.py` | `ProviderGraphExecutor` creates one durable job, owns resources through cleanup and persists final evidence. `reconcile` retries cleanup/evidence only. |
| `container.py` | `DockerProviderGraphWorker` owns the sole container lifecycle and correlated private pipe, using shared `BaseDockerRuntime` daemon control/hardening. |
| `native.py` | `NativeProviderGraphWorker` validates pinned source before parsing and before constructors, then runs the installed native scheduler. `ProviderProgressGraph` observes vertex operations without replacing scheduling. |
| `channel.py` | `ProviderWorkerChannel` matches native job/vertex identity and serial replies. `ProviderWorkerHttp` maps only admitted virtual addresses to pipe calls; it forwards no URL authority or headers. `ProviderWorkerEvents` bounds native progress. |
| `dispatcher.py` | `ProviderGraphDispatcher` derives account, model, effort, native request and run identity from the host plan. Native acknowledgement proves completion; worker text cannot. |
| `github.py` | `ProviderGitHubRun` composes canonical GitHub run authority, custody and gateways. It owns retained calls, per-vertex grants, renewal and revocation. |
| `mcp.py` | `RegisteredMcpTools` pins registered ownership/version, opens transports only for admitted execution and drains them on cleanup. `RegisteredMcpTool` exposes audited descriptors only. |
| `activity.py` | `ProviderGraphActivity` records host-observed node evidence with the existing activity owner. |
| `models.py` | Credential-free wire envelopes, host-only prepared selections, cleanup receipts and final evidence. |
| `settings.py` | Explicit typed deployment settings and fixed protocol bounds; environment/dotenv cannot supply admitted configuration. |

The image entry point is
`python -m laomedo.integrations.langflow.execution.providers`. There is no
standalone GitHub executor or capability-bearing worker bootstrap. Shared frame,
job and deployment contracts remain in `../worker/`.

## Admission and approval

The browser requires the actual private profile session, same-origin and CSRF
proof before body parsing. The private-session cookie and native-provider lease
remain distinct. Prepared source is checked before selecting an upstream subgraph;
unreachable edited source cannot disappear behind partial-run filtering.

Host preparation derives canonical GitHub selections and checks registered MCP
ownership/version without creating a job, model submission or MCP transport.
Read-only preparation returns an empty approval. Writes require a bounded,
one-use plan for the exact owner, initiating lease, graph and freshly derived
selections, passed only in `PROVIDER_GITHUB_APPROVAL_HEADER`. Read-only execution
refuses an extraneous write plan. Native job UUID uniqueness prevents replay.

The worker restores a saved operation on an unconnected private Issue or PR
input after validating the exact graph and before constructing its components.
Native handle-only fields otherwise omit literal values when building
parameters. An incoming edge still owns the value. The restored value is a
typed intent, and the broker still owns approval and dispatch.

Dispatch, resource use, progress, queued browser events and final output repeat
current admission. Losing access withholds private data, drains resources and
cannot authorize another effect. Public Issue reads use anonymous REST only.
Blank/explicit host selections preserve their existing configured-host contract;
a selected saved account never falls back.

### Canvas API outcomes

| Request or condition | Outcome |
| --- | --- |
| `POST /api/v2/workflows/prepare`, native `WorkflowRunRequest` | Safe `GitHubRunApproval`; read-only graphs return an empty approval without a job or write plan. |
| `POST /api/v2/workflows`, native `WorkflowRunRequest`, mode `stream`, protocol `agui` | 200 SSE through the installed AG-UI adapter; success requires host execution completion. |
| `POST /api/v2/workflows/stop`, native `WorkflowStopRequest` | 200 `WorkflowStopResponse`: cancellation requested, without claiming native settlement. |
| Missing authentication or failed browser admission | Native auth 401/403, or a fixed private-session refusal. Wrong origin returns 403 `private_request_refused` at the input boundary or `provider_request_refused` at the route. |
| Foreign/absent Flow or active Stop receipt | 404 without disclosing another owner's state. |
| Invalid or inconsistent content length | 400 `isolated_graph_unsupported` before parsing. |
| Body exceeds 16 MiB | 413 `graph_input_too_large` at the input boundary; the route's bounded reader uses `assistant_input_invalid`. |
| Malformed body or unsupported configuration | 422 `assistant_input_invalid` or `isolated_graph_unsupported`. |
| Mid-stream execution failure | AG-UI `RUN_ERROR` with a sanitized host machine code or fixed runtime fallback; no raw exception text. |

The fixed catalog reports `allow_custom_components=false`. Native editor-refresh
POSTs return 403 before their bodies are read or posted Python is evaluated.
Audited authoring MCP tools own supported configuration changes.

Pinned Skills use the canonical `SkillReference`, imported immutable registry and
exact direct Skill-to-Agent edge. Source bytes stay on the host and are checked
before model submission and output release. Registered MCP tools use canonical
resource bindings and profile/version checks; existing STDIO and SSRF policies
remain authoritative. Worker calls cannot supply server configuration.

## GitHub effects and feedback

The finite private pipe accepts read filters or a credential-free exact intent.
The host derives job/vertex authority, registers the dispatch guard before queueing
and serializes each vertex's intent. Lazy issuance pins the exact target and
current App permissions. Renewal is bounded by the actual job deadline. Failure
inactivates the issuer; it never substitutes another account or grant.

Gateway tasks and inner threads remain retained independently of caller
cancellation. Revocation precedes drainage. A transport timeout or lost response
cannot permit replay or erase a prior possible effect. Refusal classification
reads the existing durable effect journal off the event loop. Unavailable journal
proof remains unknown. Original gateway envelopes and effect identities remain
canonical; there is no parallel effect store.

Buffered private results require both native/browser admission and the last
canonical credential proof. Loss masks the result while preserving unknown
external-effect evidence. The dispatcher retains that safe diagnostic even if
cancellation prevents delivery to the worker.

`PreparedProviderGraph.feedbacks` retains host-only bindings from the shared
`PRFeedbackTopology` validator. Only the original PR/Agent return is exempted
from dependency-cycle rejection; every original Agent remains in the host plan
and must complete. The native scheduler's single-feedback-controller limit is
preserved. Feedback Agents accept independent read-only Skills; MCP inputs and
other consumers are not supported by this feedback topology.

The feedback pipe has two finite calls: `reserve_feedback`
checks the fresh PR digest before the Agent starts, and `apply_feedback` accepts
only its proposal. `ProviderGitHubRun` keeps the reservation request and ticket
in a host-only `ProviderFeedbackReservation`. The worker receives only a prepared
status. The host refuses to start a bound feedback Agent before its PR reservation
is retained. The dispatcher resolves the original Agent's actual completed native run
under the admitted account; its answer must equal the proposed operation before
the existing grant session and PR gateway may apply it. Ordinary operation calls
refuse feedback vertices. Reservation and effect use the same stable identity;
lost replies cannot authorize another write. Saved-account reservations follow
the approved job deadline and still require current admission, custody and grant.
Normal launcher activation remains unfinished. Native-Graph and confinement
checks use synthetic inference and HTTP; they do not establish live acceptance.

## Cleanup and deployment limits

`ProviderJobResources` in `models.py` groups each job's active worker, pending
worker cleanup, GitHub/MCP handles, native cleanup and final evidence. These
host-only handles are excluded from serialization and representations. The
executor keeps one job index; `cleanup_confirmed` requires every resource to
settle, and `finished` additionally requires execution and evidence persistence
to end. Active jobs remain protected from reconciliation through final storage.
Settled jobs retire from the index only after all three conditions hold.

The job also retains its actual host dispatcher observation journal. Final storage
refreshes node outcomes and failures after backend draining, including during a
later cleanup retry. A late possible effect must reach history without replaying
work or changing the original native completion. Malformed late diagnostics do
not replace an already retained safe fallback. The journal is excluded from
serialization and representations and is released with the settled job.

`ProviderGitHubHistory` records the broker's released saved-account Issue and PR
snapshots as native trace spans. `record` accepts only normalized gateway
records after the final dispatch fence and keeps the last snapshot per vertex
and action. `persist` verifies the job and flow owner and stores the trace and
spans in one operational transaction. Stable trace and span IDs allow cleanup
retries without creating duplicate history. Reads of retained history depend on
the current Laomedo profile session and remain available after GitHub disconnect.

`HostGitHubRun._request` preserves a definite pre-dispatch refusal reported by
the existing local client as a failed operation. Only that client call supplies
this classification; later admission loss cannot turn an actual write into a
failure. Prior possible effects for the same intent and masked delivery still
produce unknown outcomes. No attempt flags are reset and no effect is replayed.

Native preparation, gateway calls, MCP teardown and final evidence writes retain
actual tasks through repeated cancellation. Failed cleanup remains retryable;
`reconcile` never restores authority, replays execution or repeats a model request.
Final output validation cannot bypass revocation, and storage failure retains
original evidence rather than inventing a successful cleanup.

Revoked cleanup receipts are memory-only. A host restart relies on the native
controllers' durable recovery; it neither replays a graph nor restores its
admission from those receipts.

Startup retires the broker's old grant scope only under exclusive broker
ownership, before readiness. It is idempotent within that instance and settles
actual retirement before cancellation or retry can propagate.

Use a clean tracked source subdirectory inside a Git tree for native runners.
The broker supplies one host-owned `McpSettings` to registry/controllers; worker
requests cannot choose its private rendezvous directory. The normal private-write
launcher, matching approval/permission-upgrade UI and real integration acceptance
are not yet complete. Internal fixtures and
metadata checks do not establish container or model-backed acceptance.
