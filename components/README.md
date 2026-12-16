# Laomedo Codex Agent for Langflow

The GitHub Issue and PR components declare a hidden `github_connection` field
for the saved-account controls. In the isolated provider worker their read
methods use `ProviderWorkerChannel.inspect`; public Issue reads retain the
separate anonymous route. A saved account refuses execution outside its worker,
including when the legacy host service is available. This intermediate graph
bridge grants no modify/close authority; combined run approval and mediated
writes remain unfinished under #286.

Locally installed custom component for pinned Langflow 1.12.3. This wraps the
existing local Docker Codex runner; it does not replace Langflow's built-in Agent
or implement its tool interface. The `LaomedoRunner` embedded in
`examples/skill-agent-pilot/pilot-flow.json` now uses the same private runner
API token; its historical model-turn evidence predates that change.

## Output Contract and precheck

`LaomedoOutputContract` exposes Success, Failure, Rejection and Recovery
Data ports. The separate `LaomedoOutputContractLegacy` retains explicit
Precheck Requirements and Validation Outcome ports. Install this repository's Laomedo package in the Langflow
runtime before loading it: the node and Codex requirements input import the
same `laomedo.agents.interface.output.utils` evaluator used by the host runner. Mounting only
component files is insufficient for this component. A missing package fails
visibly at import rather than falling back to a different validator.

For new graphs, connect Agent Submission directly to one downstream Output
Contract. The Codex adapter discovers its static form through native Langflow
metadata before dispatch and installs the existing precheck automatically. The
contract exposes Success, Failure, Rejection and Recovery routes. Incomplete
execution takes Recovery precedence, even if no valid form was produced.
No extra requirements node or outcome router is needed. Multiple contracts,
dynamic form inputs and conflicting explicit pins refuse before dispatch.

The new `examples/langflow-contract-routing/flow.json` displays only the four
route ports. For compatibility, LaomedoOutputContractLegacy retains Precheck Requirements
and Validation Outcome. Current legacy examples use it with explicit wiring;
existing saved exports retain their embedded original class. Do not replace
legacy instances with the new four-route class automatically.
A contract edit after launch rejects a completed submission with pin mismatch.
The integrated routes require the connected Codex adapter's retained runner
result; model-supplied executor/evidence fields cannot promote a result.
This is not a security boundary against arbitrary custom Python components.
Publication still requires independent host validation and scoped access.

The native Codex dynamic precheck tool returns bounded path/code feedback within
a request. A completed invalid form can receive one additional same-thread
continuation by default, configurable from zero through eight. Continuations
count against the existing operator-set model-turn ledger. Task failure,
uncertain execution, external-write capability, command/file-change receipts
or unknown tool effects do not trigger automatic correction. Consequently a
coding task that already ran commands normally routes its invalid form to the
graph rather than automatically repeating work. Infrastructure retries remain
separate. Credential-free tests establish the transport and evaluator behavior;
live Codex/model acceptance is not claimed by these tests.

Mount this directory read-only into the Langflow container and configure
`LANGFLOW_COMPONENTS_PATH=/app/custom_components`. The category package is
`laomedo/`, containing `__init__.py` and `codex_agent.py`. Restart the test server
after code updates; inspect its component catalog for `LaomedoCodexAgent` before
importing a flow. The runtime must have the existing local runner reachable at
`http://host.docker.internal:8765`; native local installations use localhost.

This deployment example requires its own runtime checks before acceptance.
Keep the existing server and its data volume separate from the acceptance server.
Do not mount Codex credentials, native sessions, the Docker socket or private runner
state into Langflow. Mount only the private `api-token` file read-only and set
`LAOMEDO_RUNNER_TOKEN_FILE` to that path. The component needs the authenticated
loopback runner API.

## Inputs and outputs

Connect Laomedo Skill's Skill Reference output to the agent's Skill Reference
input. The Skill node takes an existing Skill ID and exact SHA-256 revision and
emits a structured reference; it does not load credentials, expose host paths or
claim that a revision exists. The runner resolves and verifies the immutable
whole bundle before a model turn. Legacy inline bindings remain readable in serialized flows; conflicting wired
and inline references fail explicitly. New graphs configure Skills on the Skill
node. Migrate conflicting legacy bindings in the saved flow before connecting it. Each bundle's `SKILL.md` frontmatter
`name` must equal its pinned skill ID to avoid ambiguous Codex discovery.

Fresh takes a task, with optional pinned Skill references. Model and effort
choices come from runner discovery. Request identity is assigned automatically.
Resume requires a completed prior structured Run Reference with its thread,
model/effort and exact post-run hash. Status/cancel need a known run ID and spend
no model turn. Existing serialized flows and API requests can carry this reference;
the current node hides those legacy input controls and has no run selector.
The node does not automatically reconstruct a missing reference.

Answer is a Langflow Message; Run Reference is Data containing answer, run/thread
IDs, state, post-run hash, model/effort, skill revision/use evidence, artifact/trace
references, error category and unknown usage. Both outputs share one dispatch per
component build. A new explicit build submits a new request; automatic
infrastructure retry is not implemented. Output correction, when requirements
are connected, follows the separate bounded policy above. Trace references are
opaque identifiers, not raw transcripts.
For multiple skills, the legacy `skill_revision` and `skill_use_evidence` fields
are single-skill-only and may be empty; use the per-skill `skills` array.

Invalid input fails before HTTP. Runner failures raise errors naming known run ID
and category; transport timeouts cannot establish whether remote execution stopped.
For a known failed invocation, `RunnerResultError.run_reference` retains the
public run/thread identity, state and partial trace reference. It omits private
profile/workspace fields and does not turn failure into an Answer. A resume
transport timeout retains the known run/trace with an unknown outcome, without
retrying. Status and cancel remain available using that reference. Responses for
another run, or a completed resume naming another native thread, are refused.
The exception's structured reference is available to code calling the component.
The legacy Answer/Run Reference ports retain that exception behavior; existing
saved flows need no migration. Connect the new Submission / Outcome Data port
to an Output Contract or router to receive known runtime failures as data.
Selecting legacy ports too can still fail the graph; their exceptions are not
silently changed. All three ports share one dispatch within a component build.

The new port emits `schema_version: laomedo.agent-submission.v1`, `submission`,
`answer`, `task_outcome`, `executor_status`, `evidence_complete`, `run_reference`
and `error_category`, plus `requirements_revision` and `precheck`. The latter
contains a separately reported `installed` boolean and nonnegative `call_count`, or `unknown`
when unreported; a supplied form does not prove a precheck tool was called.
The requirement revision is null when unreported. `submission` is the JSON object in the agent's final answer,
or null for absent, malformed or non-object JSON. The reported `task_outcome`
is read only from that object's `task_outcome: success|failure` field; normal
prose and process exit never imply task success. An incomplete executor cannot
promote a success claim. A reported failure is routable even when the executor
completed. This port does not validate the form; downstream Output Contract
remains authoritative, and submitted content is untrusted result data.

The run reference retains native run/request/thread/trace references and, when
reported by the join bridge, invocation, Laomedo run and trace IDs. Missing IDs
remain null. Evidence completeness is the runner's exact boolean, or `unknown`
when unreported; snapshot readiness is not a substitute. A poll disconnect
retains the last bound run and partial answer/trace, sets executor status to
unknown and clears the artifact reference. A lost initial acknowledgement keeps
the request UUID without inventing a run or redispatching. Stable error codes
are emitted without copying raw exception text or unbound error identities.
There is no PR-reference field and no fabricated publication claim.

Input validation still refuses before dispatch. Framework cancellation from
Playground Stop still propagates so it cannot continue downstream execution;
an explicit cancel/status operation can supply its known runtime outcome to
the new port. Transport uncertainty is not permission to retry. No automatic
output correction or infrastructure retry is added by this port alone.
The fresh route uses early native acknowledgement, then read-only polling.
Bounded installed-runtime tests showed visible Playground Stop cancelling one
active Codex turn and one prepared turn. Do not infer a remote stop from client
interruption alone; the runner's exact terminal evidence is required.

## Opt-in Playground join prototype

Fresh/start calls can use a host-owned [join service](../src/laomedo/integrations/langflow/join/service.py).
Its address comes from provider host configuration (`LAOMEDO_BRIDGE_URL` for
Codex), rather than a visible Join Bridge URL control on the node. The bridge takes a separate read-only token file in Langflow at
`/run/secrets/laomedo-bridge-token`; the host service reads its own copy, a
runner API token file and a private run store outside Git. The host independently
hashes the saved-flow export, reserves the run before its native POST, and binds
the client UUID, invocation, native request/run and trace. The saved export does
not attest the executing editor graph. Stop persists by client UUID even when
the first bridge acknowledgement is missing. The service is opt-in and has not
been activated for the existing server. While a Stop intent is pending, a
bridge status GET may reconcile the exact native request and send its cancel;
it never starts another native request.

The [historical prepared/active checks](https://github.com/amadou-6e/laomedo/blob/exp/archives/agents-205/retired-agent-probes/files/experiments/exp117/RESULTS.md) compose visible
Stop with the durable host/native/Langflow join at both prepared and active
points, including a disposable SQLite restart with no redispatch. The active
probe retains an inconclusive classifier result plus a separately reviewed
retrospective failed-read explanation. Earlier independent results remain
archived. This bounded local observation does not attest the executing graph,
production authentication or orphan cleanup. The service remains opt-in; no
existing server is silently reconfigured.

## Checks

Run `python tests/test_langflow/test_codex_component.py` inside the pinned Langflow
image with this repository available. It uses a synthetic runner and no credentials
or model turns. Run the existing `python -m unittest discover -s tests` on the host as well.
Real imported-flow acceptance needs a separately authorized model-turn ledger.

The durable cross-store join and restart checks remain tracked in
[follow-up #22](https://github.com/amadou-6e/laomedo/issues/22).

Reference: [Langflow custom components](https://docs.langflow.org/components-custom-components).
Newer documentation features must be checked against the installed 1.12.3 runtime.
# Multiple skills

Connect several Laomedo Skill outputs to the agent's Skill References list port.
Each reference pins one whole immutable bundle. Up to sixteen distinct IDs are
supported; repeated IDs and mixed multi-reference/inline selections fail before
dispatch. The runner materializes all bundles before a turn and records each in
`skills`. Resume retains the original set. Availability is reported as offered,
not proof that the model used every skill. Existing single-reference flows remain
compatible. Two-node graph wiring and runner restart/resume are covered by
credential-free tests; a multi-skill model-backed turn has not yet been run.

## Explicit handoffs and bounded loops

`LaomedoHandoff` selects a completed origin answer/task and outputs provenance.
Connect both Task and Provenance to the next agent, and connect its Skill inputs
independently. Each fresh agent has its own workspace and native thread. Provenance
and selected artifact manifests persist in the downstream runner record.

`LaomedoBoundedController` implements bounded scheduling without cyclic visual
edges, persists turn reservations and partial outcomes, and exposes exact stop
reason/cancellation evidence. It requires the Laomedo runtime package on Langflow's
Python path and private execution storage. The [Agent builder](../examples/agents/README.md) constructs current lifecycle
and handoff graphs. Internal tests exercise graph builds with synthetic HTTP;
these do not establish real execution acceptance. Historical chain/loop campaign
records are preserved on `exp` with their original limitations.

## Direct Contract Success to Draft PR Publisher

Connect Output Contract Success directly to the publisher's Accepted Output
input. The publisher unwraps the route internally and retains its existing
accepted/success/completed/evidence checks. Non-success or malformed routed
inputs refuse without an HTTP publication request. Existing raw validation
inputs remain compatible. The current live builder omits Accepted Validation,
Requirements and the separate router; frozen historical exports are unchanged.
The host still independently validates the run and publication authority.

## Shared Agent implementation

Codex, Claude and OpenCode keep their existing component class names, inputs and
outputs. Each imports the provider-neutral `AgentComponent` from the installed
`laomedo.integrations.langflow.agent.component` package. Install the matching
runtime revision alongside the component category; mounting component files alone
is insufficient. The shared base is outside this category and is not a new node.
For old embedded Claude/OpenCode code that inherits Codex, run the explicit
[module migration](../docs/architecture/package-layout.md#one-time-migration)
on a copy before loading. Historical executed exports remain unchanged.

## Saved-account worker bridge (#286, incomplete)

`LaomedoGitHubIssue._execution` and `LaomedoGitHubPR._execution` use the private
one-job `GraphWorkerChannel` when running in an isolated worker. Existing
reference/picker consistency checks remain; the broker independently derives the
account/repository and enforces any admitted picker target. The channel carries
read data only and never falls back to a configured host service when refused.
Write/feedback dispatch is disabled in this unfinished worker path until broker
mediation and once-per-run approval are integrated. Ordinary configured-host
execution outside a worker retains its existing client path.

Saved-account editor refresh preserves browser-loaded choices and does not query
the configured host service. Both Issue and PR accept the current compact `#123`
picker identity as well as `#123 Title`; the broker checks the selected target
independently.
