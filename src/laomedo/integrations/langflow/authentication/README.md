# Private browser session admission

The catalog-only `ProviderBrokerRuntime` composes `OperationalStorage` using the
admitted profile identity file and a distinct `operations/flow.db` under the
broker's private profile root. `PrivateBrokerRuntime.lifespan` checks existing
data read-only before native initialization, pins the native database instance,
initializes with superuser setup deferred, installs routing and then runs native
superuser setup. Native configured transaction/build retention runs in a separate
operational session; native identity audit cleanup remains in initialization.
The profile registry receives `provision_owner` before serving. For login, the
private app binds the same operation to the request's verified profile, using
its own operational transaction before the native login writes identity state.
This retains the native missing-project and legacy-name handling for migrated
profiles, including profiles that have deleted their last project.
No existing flow/history data is moved: preflight refuses it for explicit
maintenance. Partial startup closes native services without schema-dependent
identity cleanup. Normal shutdown retains routing through native teardown and
then restores the original bindings and closes the operations engine, after the
outer graph lifespan has drained its work. Credential-only brokers without this
composition retain their native single-store lifecycle.

`ProviderBrowserRoutes.install` exposes native authorized project reads with
their canonical response models, so the existing folder-list redirect works.
It serves both the launcher's `/health` and the frontend's `/health_check` from
the same broker readiness check.
Trace list and detail reads require a live private browser session. They use
the native owner-filtered trace queries against the operational database and
return uncached responses. Trace deletion is unavailable.
Saved vertex build reads use that same browser admission and the native
owner-filtered build query. The response retains the native canvas shape.
Requests for another profile's flow return an empty build map.
`ProviderHistoryReads` also serves private message pages, session names and
workflow job status. `messages` and `message_sessions` require the owning flow
and honor explicit message ownership when present. Message paging and wire
rendering use the native conventions. `workflow_status` requires both job and
flow ownership, renders stored output events, and never reconstructs a graph
from saved code. Legacy build results remain available through the
owner-scoped build read. Jobs without an established owner stay private.
Project mutation and project authentication settings remain unavailable. Both
database files are excluded from declared public roots and Agent mounts. This
composition does not itself select a normal launcher or migrate an existing
runtime; real startup/HTTP checks cover fresh synthetic state only.

`connections.connection_capability` publishes deployment booleans only: saved
account support and whether each explicit host Issue/PR service URL is configured.
It never tests a credential, exposes a URL, or grants access. Connection selectors
use this metadata to distinguish an unconfigured host service from a saved account.

`provider.py` owns the opt-in `ProviderBrokerRuntime` application and its
`ProviderBrowserRoutes`. It extends the credential-only factory with fixed
installed metadata, private data-only Flow reads/writes, and the isolated v2
canvas adapter. It never mounts native graph execution, component evaluation,
file upload, publication or dynamic template APIs. `configuration` disables
custom components; `admit_flow_write` validates trusted effective source and
refuses filesystem/publication/MCP credential fields before native persistence.
Flow mutations require the current private browser policy and CSRF proof;
PATCH is admitted only by this explicit Flow caller, not private controls by
default. Bounded duplicate-free JSON uses the shared private request reader.
`validation_failure` suppresses native validation inputs so rejected values
cannot reflect credential-shaped text in an error response.
`ProviderGraphInputBoundary` bounds Flow/canvas input before FastAPI buffering
and model parsing, checking both declared length and streamed bytes. It rejects
foreign origins without reading the body, then replays only a bounded body to
the native handler; authentication and CSRF remain mandatory before effects.
`ProviderBrokerRuntime.admit_source` checks the explicit clean source export for
links, repository metadata and environment files. `create_app` installs the
shared MCP registry, host executor and curated browser routes; `configure_app`
is the trusted composition hook for a dependent feature's additional routes.
No assistant compiler or runtime is imported here. `graph_lifespan` wraps the
completed application lifespan, including its MCP registry. It owns readiness,
cancels/drains its canvas tasks and closes/reconciles revoked worker resources
before native service teardown. An inactive launcher cannot select this app
implicitly; normal custom-code deployments remain separate.
After the upstream lifespan claims the exclusive broker process lock,
`graph_lifespan` awaits the executor's stale grant-scope revocation before exposing
readiness. No graph job is admitted as a consequence of startup or cleanup.
`admit_public_roots` requires absolute installed component/frontend directories,
disjoint from profile and private state. The compiled frontend must contain its
index and no repository metadata, environment files, links or reparse points.
This prevents a mistaken static-root selection from publishing private state.
The worker lease service's explicitly selected state and the native service's
effective config/key directory are also excluded from public roots. The existing
profile settings verification pins its database under the admitted profile root.

`broker.py` owns `PrivateBrokerRuntime`, the trusted process application factory.
It installs one port-specific cookie translator after its profile/private
consumers; derived applications move that existing translator outside later
middleware instead of relying on a viewer to have installed it.
`create_app` builds a separate FastAPI application with only explicit native login/session
routes, the current-profile projection, owned profile registration and private
GitHub/Skill controls. It never calls `langflow.main.create_app`, mounts graph
execution/component editing APIs, starts native graph recovery, or initializes
MCP servers. `lifespan` reuses native database/auth service initialization and
teardown; the existing profile and private runtimes retain their admission,
ordinary-profile auth, lease, vault ownership and exclusive process lock checks.
The native auto-login handler is not installed. Profile admission also refuses
auto-login, authentication bypass and external identity configuration at startup.
`create_app` receives explicit profile-runtime and private-browser settings;
it does not discover credentials or another runtime from the environment.

The credential-only factory remains API-only. The maintained explicit private
launch mode composes `ProviderBrokerRuntime`, its compiled frontend, curated
canvas routes and isolated single-job worker. The ordinary viewer rejects private
connections before constructing Langflow and no longer embeds profile runtimes:
its in-process graph execution cannot safely share the credential vault.
Installed-command and live account acceptance remain separate verification;
earlier factory checks do not establish this launcher's completion.
No graph code may execute in the
broker, and reusable credentials or private-session cookies may not be forwarded
to the untrusted runtime. Starting a second unrestricted same-user Python process
is not isolation. Existing state is not moved or rewritten by the factory.
The broker's profile database, password hashes, signing keys and lease store are
broker-only state. An untrusted Langflow runtime must have its own separate
database and may never mount or write that identity store. The proxy must derive
profile identity from broker authentication, never from a worker's user records
or JWTs. The startup regression pins the full real broker route inventory so a
future owned runtime cannot silently install a code-evaluation endpoint.

Saved-account graph admission (`GitHubGraphCatalog`, `GitHubNodeRunAdmission`)
is owned by [`../graph_admission/`](../graph_admission/README.md); it is not
authentication. This package supplies only the run scope it consumes.

`PrivateGitHubRunAdmission` is minted only from an already JWT-admitted browser
context. It retains the canonical `IssuedPrivateSession` lease/cookie projection,
not that request's short-lived access JWT. Its `revalidate` delegates to
`PrivateAccessPolicy.revalidate_run`: require the current durable lease and the
same active ordinary profile from upstream's user lookup. This allows an admitted
job to outlive access-token rotation while logout, lease expiry, profile removal
or deactivation still prevents its next private request. New browser admissions
and buffered browser responses retain their existing current-JWT checks.
Normal browser lease renewal retains the same cookie/digest, so it preserves the
job's initiating lease. A new explicit login is a different admission.

`private_nodes.py` owns buffered Issue/PR discovery and inspection at the private
GitHub-node API. `private_node_read` requires the ordinary profile, live browser
lease and CSRF proof before parsing `GitHubNodeReadRequest`; it binds the returned
payload to its exact authorized connection generation before response release.
`runtime.py` composes `GitHubNodeAccess` and the existing mediation store under
the admitted private root. This route cannot start a graph or authorize a write.
The native workflow admission and graph writes remain unfinished in #286.

The opt-in GitHub connections runtime requires Python 3.11 or later and the
`private-sources` dependencies. Python 3.10 is refused before private state is opened;
the rest of the application retains its existing Python support.

This package supplements upstream authentication with the revocable private
browser lease required by SC01 of the GitHub account-connection contract. It
does not authenticate passwords or validate upstream JWTs. The opt-in native
runtime installs the upstream login, refresh and logout adapter. GitHub connection
and private content integration are implemented for the opt-in local pilot;
live private Skill acceptance remains pending.

`models.py` defines `PrivateSession` (owner and lifetime) and
`IssuedPrivateSession` (the session plus a masked, nonserializable cookie).
`store.py` defines `PrivateSessionStore`, the durable SQLite lease authority:

- `issue` creates an unpredictable cookie and persists only its SHA-256 digest.
- `resolve` returns a live lease only for the authenticated matching owner.
- `renew` extends a live lease after upstream refresh; it cannot revive an
  expired, missing or revoked lease.
- `revoke` durably fences that browser lease; other leases remain independent.
- `revoke_browser` invalidates the exact incoming browser capability without
  requiring a still-valid access JWT, so expired-login logout remains possible.
- `is_revoked` checks a retained fence before forwarding refresh.

`adapter.py` owns `PrivateSessionAdapter`, the ASGI login/refresh/logout adapter.
It observes response headers without reading password bodies or replacing
upstream authentication. Successful login requires an outgoing access cookie
validated by the supplied upstream policy; lease expiry follows the outgoing
refresh cookie. A process-local policy lock serializes authentication responses
and logout. Refresh never mints a missing lease; known revoked leases are refused
before upstream refresh. Logout fences its incoming lease before upstream work;
failure stays unconfirmed. The opt-in runtime installs this adapter in the app.

`PrivateSessionAdapter._refresh_expiry` parses only the outgoing refresh cookie's
absolute expiry; `_cookie_headers` creates a persistent, HttpOnly, SameSite=Lax
loopback cookie or its deletion. `_refuse` emits a safe no-store failure.

`settings.py` defines `PrivateBrowserSettings`, explicit trusted origin and runtime
paths without dotenv or credential loading. `policy.py` defines
`PrivateAccessPolicy`: `verify_runtime` admits the native PIN-profile deployment;
`same_origin` checks browser request origin; `owner_from_token` delegates to the
upstream authentication service; `authorize` binds that validated profile to a
live private lease; `revalidate` repeats upstream activity and lease checks before
release. `_ordinary_profile` excludes the internal startup actor and superusers.
`PrivateBrowserContext` retains masked request credentials in process only and
serializes the safe session projection. No browser-supplied owner is admitted.

Writes serialize through SQLite transactions across store instances. Refresh
cannot overwrite a committed revocation. The adapter additionally serializes
authentication responses against logout; the store alone does not provide that
response ordering. The opt-in readiness route uses private authorization and
response-release checks. Connection-specific consent and generation checks must
also be installed before any private content is exposed.

`errors.py` contains the stable domain exception. Trusted callers provide an
absolute database path outside Git and public registry roots. The runtime owner
must additionally admit its private directory before constructing this store.
No cookie, credential or upstream token belongs in graphs, logs or settings.

Concern-owned tests cover persistence, owner/lifetime checks and concurrent
refresh/revocation. They are internal controls, not real browser acceptance.

The private cookie uses SameSite=Lax so a top-level GitHub OAuth return can
carry its initiating browser lease. Private reads still require exact same-origin
request metadata; the OAuth callback additionally requires its one-use state and
lease binding. New mutating controls require their separate CSRF proof. Cookie
SameSite alone does not authorize a read, callback or mutation.

`boundary.py` owns `PrivateResponseBoundary`. Its `_private_path` recognizes only
the owned private API namespaces. Before a successful response starts, the guard
requires the route's `PrivateBrowserContext`, revalidates it under the shared
policy lock, and holds that lock until the response finishes. `_refuse` replaces
an unauthorized response with a safe no-store error and discards its body.
This does not authorize a connection mutation: its service must recheck session,
consent and generation before committing as well as before response release.

`runtime.py` owns opt-in `PrivateBrowserRuntime`: `configure` installs the policy,
adapters and status route before the SPA fallback; `_admit_directory` admits only
the marked private directory, disjoint from declared public roots/agent mounts;
`_claim_process` and `_release_process` hold one native Windows broker lock;
`lifespan` verifies the final upstream profile adapter before serving.
`PrivateRuntimeMarker` binds persistent private state to its exact loopback origin.
`routes.py` owns the authenticated `private_session_status` safe readiness check.
The host must declare every configured public source root and Agent mount; the
isolated profile launcher clears external bindings and declares its public registry.
Unknown external deployments are not admitted by this setup recipe.

`PrivateGitHubAdmission` projects a verified browser context into the connection
service's trusted scope, binding the exact lease digest and a host revalidation
method. `PrivateAccessPolicy.csrf` derives a private mutation proof; `mutation`
requires it plus exact browser origin. `callback` separately admits only a fixed
top-level return with a current upstream profile and live initiating lease; the
connection service still must validate and consume one-use state/PKCE.
`PrivateGitHubResponsePolicy` checks owner metadata revisions, connection results,
pending attempts and read authorization before releasing private responses.
The shared commit lock orders these checks against logout and connection changes.

`private_requests.py` holds the request handling shared by the connection,
private Skill and private GitHub-node routes. `admit_private_request` derives the
owner/lease scope from upstream authentication (and CSRF proof for mutations)
before any body is read. `read_private_json` bounds JSON and refuses duplicate
fields before manual Pydantic validation in `parse_private_payload`, so
validation errors never echo a token or app secret. `private_failure_response`
projects only catalogued fixed codes. Route modules import these functions from
this module, never from one another.

`connections.py` owns the authenticated connection HTTP adapter. `connection_index`
returns only the current profile/lease's broker metadata; `connection_action`
dispatches the fixed setup/provision/begin/edit/inventory/token/confirm/cancel/
refresh/verify/disconnect/cleanup actions after browser admission and CSRF
verification. The shared private-request helpers bound JSON and validate models
manually so errors never echo token or app-secret inputs.
`connection_callback` admits the fixed top-level OAuth return, consumes its bound
attempt, and redirects to the fixed manager without code/state query parameters.
`connection_capability` exposes only whether this explicit private runtime exists.
No public service bearer token can call these controls as a human owner.

`private_skills.py` owns `private_skill_action`, the fixed discover/revisions/
inspect/history/compare browser adapter. It reuses admission and bounded manual
validation before invoking `PrivateSkillAccess`; the upstream authenticated user
supplies the owner. Successful replies are fully buffered JSON and carry the
exact read authorization into the existing release fence. No public dispatcher,
private editing, materialization or streaming path is added.

Graph execution never inherits private browser authority through request context.
Saved-account Issue/PR execution requires the admitted isolated worker channel;
without that channel the component refuses before invoking a host service.
Private browser discovery and viewers retain their explicit authenticated routes.
