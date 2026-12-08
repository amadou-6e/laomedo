# Local Agent HTTP composition

`RunnerServer` binds the authenticated loopback-only local API to one concrete
Agent instance. Trusted host wiring may import the abstract base; public Agent
data contracts may not import this server or its implementation dependencies.

The module-level `RunnerRequestHandler` lives in `handler.py`. Its owner is an
explicit server instance reference, preserving the
existing routes, body limits, token comparison, response shapes and thread behavior.

The optional asynchronous resume operation is POST
`/v1/runs/{run}/resume/async`, returning an attempt observation with HTTP 202.
GET `/v1/runs/{run}/resume/{attempt}` reads the same durable observation.
These endpoints delegate to the base Agent's idempotent `ResumeDispatcher`;
synchronous resume shares their atomic per-run admission. These checks do not prove native integration
acceptance. `finished` describes completion of the resume call: inspect its
`result.status` for the provider outcome. `unknown` must not be replayed.
`do_GET` / `do_POST` are framework-mandated names; domain methods retain start,
resume, status, cancel and request-lookup meanings. Extraction is not a protocol change.

Readiness, execution outcome and cleanup are distinct. Async acknowledgement is
not completion; uncertain transport must be reconciled by existing identity.

Failed responses carry the existing `runner_diagnostics` envelope and HTTP
status. `RunnerRequestHandler` owns the boundary and translates admitted machine
codes and structured observations through Agent Anvil's `SafeError`. The app's
`RunnerDiagnostics` still owns the wire schema and category rules. Known and
bounded future typed domain codes remain available. Unclassified exceptions use
`runner_unclassified_failure`.

The envelope holds a host-generated diagnostic UUID, HTTP status, safe category,
fixed stage and failure kind, and numeric OS errno when available. The response
and its structured host log share the diagnostic UUID. Expected GET lookup
404s log at debug. Other failures log warnings. Access logs report the request
method and status without request targets. Private exception observations,
untyped exception text, paths, request bodies and credentials stay outside the
failure projection.

The shared error represents an unknown execution outcome unless the caller
has authoritative evidence. Existing application recovery uses the retained
run or operation identity. The HTTP handler does not initiate a new attempt.
