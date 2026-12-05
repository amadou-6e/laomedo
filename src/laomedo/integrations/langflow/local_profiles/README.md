# Local profile integration

This package adapts the pinned Langflow user and session implementation to local
setup profiles. It does not provide hosted accounts or a second identity store.
The canonical draft is [local profiles](https://github.com/amadou-6e/specs/blob/feat/410/projects/laomedo/subsystems/agent-execution/design/local-profiles.md).

`models.py` owns the boundary vocabulary: `ProfileCreateRequest` validates a
profile name and masked PIN pair; `ProfileSummary` exposes only an ordinary
profile identity and display name; `ProfileIndex` describes picker contents.
PINs are excluded from serialization and representations. A boundary must catch
validation errors and return catalogue codes, never Pydantic input payloads.
`settings.py` owns fixed local-profile policy, including the reserved system name.
`auth.py` owns `LocalProfileAuthService`, the narrow authentication adapter. Its create_token delegates signing and expiry to upstream and adds a unique per-issuance jti, so two same-profile browser sessions minted in one second remain distinct.

The startup adapter admits owned state before migrations and verifies the
internal actor before serving. Profile creation delegates to upstream user
creation. `ProfileRuntimeAdmission._upstream_tables()` identifies the pinned
upstream's mapped models by defining ownership, including those not re-exported
by its package, rather than treating unrelated feature tables
in SQLModel's shared metadata as profile admission prerequisites. Each feature
still owns initialization and validation of its own tables. Admission remains
read-only and still verifies upstream schema, revision and internal identity.
Profile login, hashing and token validation stay upstream-owned. The
authentication adapter refuses the internal actor without replacing ordinary
profile authentication. `runtime.py` composes these adaptations around the upstream
lifespan only for the opt-in local profile app. The React entry UI is implemented;
real registration, switching and restoration acceptance remain unverified.

## Object interfaces

- `ProfileCreateRequest.validate_name`: trim and reject empty/reserved names;
  display case is retained. Registry creation must additionally enforce
  case-insensitive uniqueness transactionally.
- `ProfileCreateRequest.validate_pin`: accept exactly the initial six ASCII
  digits; retain leading zeroes. `confirm_pin` checks equality without echoing it.
- `ProfileSummary`: safe projection, never an upstream user serialization.
- `ProfileIndex`: picker response; an empty list represents first run.
- `LocalProfileAuthService.authenticate_user`: delegates ordinary credentials and
  refuses the reserved actor without verifying its startup secret.
- `create_user_tokens`: checks ordinary active identity before upstream minting;
  inherited refresh uses this method too.
- `_authenticate_with_token` / `_authenticate_with_api_key`: validate through
  upstream, then refuse a non-profile principal. Direct upstream API-key callers
  still require startup admission; this adapter alone is not a complete boundary.

These boundary models and internal tests alone do not implement or validate the
registration, switching, restoration or recovery user stories.

- `ProfileRuntimeAdmission.verify_settings` verifies the effective database/auth
  policy; `verify_database` classifies state read-only; `prepare` sets the
  ephemeral in-process startup value after admission.
- `LocalProfileRuntime.configure` installs routes before the SPA fallback;
  `lifespan` verifies the initialized database and effective auth adapter before
  the application accepts requests.
- `LocalProfileRegistry.list_profiles` projects safe identities; `create_profile`
  serializes local registration and delegates the upstream committed transaction.
  Its optional `provision_owner` callback supports the separately installed
  operational store. It runs only after name uniqueness and internal-actor
  admission, inside the creation lock. The storage adapter prepares a UUID and
  default Folder before native identity creation, then verifies the returned
  identity matches. Native hashing, authorization and audit remain authoritative;
  an uncertain result is not retried or deleted. With no callback, registration
  retains its existing native transaction. The native-only request adapter lives
  in `operational_storage/models.py`, keeping these public boundary models usable
  without the optional Langflow runtime.
- `LocalProfileBoundary` validates exact browser entry origin/host and refuses
  unsupported direct identity mutations. `routes.py` is function-only composition.

The frontend installer preserves community links on the empty-flow page. Its
optional upstream click tracking writes the user record, so the installer checks
the existing profile-mode capability before tracking: profile mode and an
unavailable capability skip that write; ordinary mode retains upstream tracking.
This does not admit any user mutation through the profile boundary.

Forgotten-PIN recovery is intentionally deferred by the owner: entry is blocked,
but profile data remains preserved. No reset/deletion recovery is offered.

The credential invariant is that the app never mints an access/refresh JWT for
the internal actor. Fresh provisioning occurs before requests are accepted;
password login, refresh and token creation refuse that actor, and existing owned
state cannot contain internal API keys. The inspected upstream auth utilities
delegate WebSocket/SSE/MCP identity to the configured service; service-method
checks do not establish real transport acceptance. A local OS user directly
editing the database or signing credentials is outside this convenience-lock
trust boundary.

`ProfileCookieBoundary.outermost` moves its existing registration outside later
authentication middleware before the ASGI stack is built. It refuses missing,
duplicate or already-running registrations rather than adding a second translator.

`ProfileCookieBoundary` gives the upstream access, refresh and store-key cookies
and the private GitHub session cookie a port-specific browser name. The app
installs it outside the private session adapter, so both see canonical cookie
names. It translates only the selected preview cookies
at HTTP/WebSocket ingress and renames upstream Set-Cookie headers on egress,
preserving their attributes. `ProfileCookieResponse` owns response forwarding.
Foreign or unscoped auth cookies never supply a profile session; existing
previews require normal PIN entry once. Origin checks and OAuth callback URLs
stay at the exact 127.0.0.1 address. No cookies are copied between previews.

Profile-mode logout always contacts the server even if another preview set the
shared auto-login hint. An unavailable mode check also forces server logout;
normal non-profile auto-login behavior remains unchanged. HTTP-only cookie
erasure is confirmed by the server rather than a JavaScript clear operation.
