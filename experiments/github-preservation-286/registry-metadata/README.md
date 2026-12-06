# R0 public registry metadata chain (issue 286, experiment)

Status: **source only.** Full source review `ff4a5e5f` approves implementation,
security, design and tests through `68a60f29`; it read the entire seven-file diff.
Focused recheck `68150c94` approves the single-owner digest-pattern cleanup
through `d830f646` and resolves the host-name evidence question; no host was added.
Review `99cd4e3f` approves the later M1.5 model-field descriptions through
`b7ccc538`. Invoker review `20105beb` and focused `37a20b8f` cover source
through `5b4419bf`. Focused recheck `e394cd39` approves the later typed-envelope and helper
documentation corrections at `1270194b`; real acceptance remains partial below.
The coordinator inspected
the source and ran 31 synthetic, fake-HTTP unit tests: all pass. Pinned Black
26.10.1 formatting and check pass on the six Python files. These checks imported
the helper and exercised injected fake connections; they made no network request.
Approving this source does **not** grant an R0 request. A future R0 invocation
needs its own concrete scope and an outer hard deadline.

**RM-1 host evidence:** the Docker [official allowlist](https://docs.docker.com/desktop/enterprise/allow-list/)
retrieved on 2026-12-05 lists `https://production.cloudfront.docker.com` for
“Docker Pull/Push”, alongside `auth.docker.io` and `registry-1.docker.io`.
This supports the existing host spelling; no host was added. It does not prove
which CDN an actual request will use. A different redirect still refuses and
requires a separate scope decision rather than automatic allowlist expansion.

This implements `native-catalog/BASE.md` R0 (BB-1 option (b)) and nothing more.
It is metadata only. It is not trust in rootfs bytes, an OCI archive parser,
image acquisition, a runtime closure or a catalogue admission. The R1 and R2
gates, and the package acquisition, native and build gates, all stay open.

## Real public-only acceptance

Source review `e154a8bb` approves the Windows ROOT-only TLS change at `1affd610`.
A new invocation bound to those exact reviewed bytes passed with exit 0 and zero
stderr. The original failed scope and receipt remain unchanged in their checkout.
The pinned root is already the OCI Linux/amd64 platform manifest (1,752 bytes),
so no separate manifest file exists. Its config is 5,676 bytes; the verifier and
coordinator independently matched both public files to their expected SHA-256.
The receipt has four stored-layer descriptors and four separate uncompressed
diff IDs; no layer bytes were acquired or verified.

Safe actual receipt and independent hashes:
[`20261206-r0-verified.json`](evidence/20261206-r0-verified.json).
This establishes the R0 metadata path for this pin, not R1/R2, native provenance,
Windows preservation, private GitHub acceptance or whole-PR readiness.
Independent review of this new real-workflow evidence is pending.

## What it verifies

There is exactly one input, which is fixed:
`library/python:3.12.12-slim-bookworm@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301`.
Requests use the digest only. The tag is recorded as the reference label and
is **not** verified.

1. An anonymous pull token is fetched from the fixed endpoint
   `https://auth.docker.io/token?service=registry.docker.io&scope=repository%3Alibrary%2Fpython%3Apull`.
2. `GET /v2/library/python/manifests/<pinned digest>` is requested on
   `registry-1.docker.io`. The SHA-256 of the exact raw bytes must equal the
   pinned digest **before** the JSON is parsed.
3. **If the root is an index or manifest list (OCI or Docker):**
   - Exactly one `linux/amd64` descriptor is selected. Other platforms are
     skipped, including attestation descriptors with platform `unknown/unknown`;
     nothing assumes they are absent.
   - A descriptor without a platform, a second `linux/amd64` descriptor, or a
     variant on the selected descriptor refuses.
   - The selected platform manifest is fetched. Its length and SHA-256 must
     match the descriptor before parsing.
   - A nested index refuses. There is no recursion.
4. **If the root is a platform manifest:** it is accepted directly. The config
   must then prove `linux/amd64`, and it is checked in every case anyway.
5. The config blob is fetched with `GET /v2/library/python/blobs/<config digest>`.
   - Its exact size and SHA-256 are checked before parsing.
   - It must have `os=linux`, `architecture=amd64` and `rootfs.type=layers`.
   - `rootfs.diff_ids` must be well-formed `sha256` digests.
   - The number of diff IDs must equal the number of manifest layers, between
     1 and 128.

There are two distinct chains, and both are output separately:
- **Manifest layer digests** are the digests of the registry blobs *as stored*.
  These are often compressed (gzip or zstd), but an accepted OCI `tar` layer is
  not.
- **`rootfs.diff_ids`** are the digests of the *uncompressed* layer tars.

No layer is downloaded or verified. No relation between the two chains is
inferred, even where a stored layer happens to be uncompressed. Foreign or `urls` layer descriptors refuse.

What this establishes is a public TLS registry trust chain: the pinned digest,
then the selected manifest, then the config, then the claimed layer and diff-ID
digests. It proves nothing about layer bytes that were never downloaded, and
nothing about any engine's local copy. That is R1's job.

## Modules

Each module holds either classes or plain constants. Imports come from the
defining module. Run the tests from this directory with
`python -m unittest discover -s tests -t .`. The coordinator runs them; the
author has not.

### `settings.py`: fixed protocol and security values (constants only, not configurable)

- **Fixed values:** the hosts and the reference, the auth URL and paths, and the
  accepted media types, which are closed sets.
- **Limits:**
  - the token body may be at most 64 KiB;
  - each metadata body may be at most 2 MiB;
  - at most 8 requests;
  - 120 s overall budget, and 10 s sockets;
  - at most 128 layers;
  - at most 1 CDN redirect hop.

These limits are experiment-local only. They are never a turn cap for a normal
runner.

### `errors.py`: `RegistryMetadataError` and its subclasses

Each error has a stable `code` and one fixed `reason` from a closed set.

| Class | `code` | When it is raised |
|---|---|---|
| `TransportRefused` | `registry_transport_refused` | an unexpected status or redirect, the host or scheme, encoding, content type, a size bound, the deadline, the request count, or a connection or TLS failure |
| `AuthRefused` | `registry_auth_refused` | the token response is missing or malformed |
| `DigestMismatch` | `registry_digest_mismatch` | the raw bytes don't match the expected length or SHA-256 |
| `DocumentRefused` | `registry_document_refused` | malformed UTF-8 or JSON, duplicate keys, NaN or Infinity, a bool where an integer is expected, a closed shape, a media type, a digest format, a layer or diff-ID count |
| `PlatformRefused` | `registry_platform_refused` | the platform is missing, ambiguous or wrong, or a nested index |

Messages and arguments contain only the fixed reason. They never contain a URL,
header, body, token or signed query. Errors are raised `from None`, so no
transport exception is chained into the cause.

Python can still keep an internal `__context__` or frame locals. Nothing is
claimed to erase them. Formatting a traceback prints neither locals nor the
suppressed context.

### `models.py`: strict, frozen, closed Pydantic models (`extra="forbid"`, strict)

- **`Descriptor`:** `media_type`, `digest` (`sha256` hex) and `size`, a positive
  integer that rejects bool.
- **`RegistryReceipt`:** the canonical public receipt. It holds:
  - the fixed repository and reference label;
  - the root digest and its media type;
  - the selected manifest `Descriptor`, which for a direct root has the root's
    digest and size;
  - the config `Descriptor`;
  - `linux` and `amd64`;
  - the `layers` and `diff_ids` tuples.

  It holds no token, headers, raw config, environment, URLs, hosts' signed
  queries, paths or logs. Its validator enforces equal, non-empty, bounded
  counts and well-formed diff IDs.
- **`PublicDocuments`:** the raw, verified public bytes kept for independent
  hash inspection: `root`, `manifest` (`None` for a direct root) and `config`.
  - Every field has `repr=False`, and each is bounded to 2 MiB.
  - The auth response is never included.
- **`MetadataVerification`:** the `receipt`, plus the `documents` with
  `repr=False`.

### `metadata.py`: behaviour, classes only

**`StrictJson`** (classmethods):
- `loads(raw)`: strict UTF-8, refusing duplicate keys and NaN/±Infinity; parse
  failures and recursion refuse.
- `integer(value, low, high)`: rejects bool and anything outside the bounds.
- `digest(value)`: `sha256:` followed by 64 lowercase hex digits.
- `object_with(value, allowed, required)`: closed shapes only where this
  contract owns the shape.

**`RegistryMetadataVerifier`:**
- **`__init__(connection_factory=None, clock=None)`:** stores the factory and
  clock only. It makes **no connection** and reads no environment variable.
  - The default factory is `http.client.HTTPSConnection` on port 443 with a
    10 s timeout. Each connection gets a fresh context from `_tls_context()`.
    The context is not cached, and the constructor does no I/O.
  - Coordinator checks: 65 synthetic tests pass, zero skips; pinned Black 26.10.1
    format and check pass on eight Python files. These are supporting checks.
  - **`_tls_context()`** (private classmethod; source review `e154a8bb` approves
    through `1affd610`):
    - It builds `PROTOCOL_TLS_CLIENT` with a minimum of TLS 1.2.
      `CERT_REQUIRED` and hostname checking keep their enabled defaults.
    - **Windows (`sys.platform == "win32"`):** it reads
      `ssl.enum_certificates("ROOT")` only. It loads an entry through
      `load_verify_locations(cadata=…)` only when both of these hold:
      - `encoding == "x509_asn"`;
      - `trust is True`, or `ssl.Purpose.SERVER_AUTH.oid in trust`.

      Other encodings and other key-usage entries are filtered out, not treated
      as errors. It never reads the `CA` store, never calls
      `set_default_verify_paths`/`load_default_certs`, never reads
      `SSL_CERT_FILE`/`SSL_CERT_DIR` or the OpenSSL default paths, and has no
      fallback.
    - **Strict failure (TW-1, deliberately chosen):** the whole context is
      refused if any of these happens:
      - enumeration fails;
      - **any** eligible entry is malformed or fails to load;
      - zero eligible roots are loaded.

      It is refused with one fixed `ssl.SSLError` raised `from None`. The
      existing `OSError` boundary in `_exchange` reports it only as
      `connection_failed`.
      - Nothing is written to stderr: no `warnings`, `print` or logging, and no
        certificate contents.
      - A bad entry is never silently skipped. The reviewer judged skipping safe
        as an optional alternative; this source deliberately trades
        availability for fail-closed behaviour.
    - **Other platforms:** the existing `context.load_default_certs()`,
      unchanged.
  - **Why:** in a clean environment, the default Windows load (the CA and ROOT
    stores plus the default paths) failed against `auth.docker.io` with an
    expired alternate chain, although every certificate the server sent was
    valid. A ROOT-only context verified the same host with hostname checking
    and `CERT_REQUIRED` unchanged. The exact local source of the expired
    certificate is not proven.
    - ROOT-only is a **subset** of the previous trust anchors. It adds no CA,
      pin, bundle, peer root, partial-chain flag or host, and it changes nothing
      on the machine.
    - The coordinator subsequently checked all three fixed hosts with the same
      ROOT-only policy: each token-free TLS handshake passed with verification
      enabled. The changed client subsequently passed its source review and a new real
      metadata invocation (see real acceptance above). The earlier handshake
      preflight alone was not that acceptance. Diagnostic evidence:
      [`20261206-windows-root-tls.json`](evidence/20261206-windows-root-tls.json).
  - It does not use `create_default_context`, which would honour
    `SSLKEYLOGFILE`.
  - `http.client` uses no proxy, netrc or cookies.
- **`verify() -> MetadataVerification`:**
  - Runs the chain above.
  - The token lives only in a local variable of `verify` and the request
    headers built for the registry host. It is never assigned to `self`, a
    model, an error or a document.
  - There is no retry and no automatic re-authentication.
- **`_exchange(...)`** (with `_anonymous_token` and `_config_bytes`): sends one GET.
  - Request headers are fixed: `Accept`, `Accept-Encoding: identity` and
    `User-Agent`.
  - `Authorization: Bearer` is added only when the host is exactly
    `registry-1.docker.io`.
  - It checks the status, `Content-Encoding` (absent or `identity`), the
    `Content-Type` closure and `Content-Length`. `Content-Length` must be ASCII
    digits, at most 16 of them, and is checked before `int()` so that an
    oversized header refuses with `content_length`.
  - Reads are bounded chunks, with the deadline checked between operations and
    chunks.
  - The response and connection are closed in `finally`.
  - There is no automatic redirect, because `http.client` never follows one.
- **`_cdn_location(location)`:** accepts a config redirect only when all of
  these hold:
  - the target is `https://production.cloudfront.docker.com`;
  - there is no userinfo, port or fragment;
  - the location is absolute.

  Only one hop is allowed, and the CDN response must be 200. The Bearer token is
  never sent to the CDN. The signed query stays in a local variable only.
  - **Refused:** any other host, a downgrade to plain HTTP, a relative redirect,
    or any redirect on the auth, root or manifest request.
- **Document checks:** `_index_selection`, `_manifest` and `_config` apply the
  rules above. Every integer from a schema is bound-checked and rejects bool.
  Annotations stay allowed (an object of strings) but are not interpreted.

## Outer probe (`probe.py`): reviewed source and real public metadata check

**Status:** full source review `20105beb` approves the original invoker;
`37a20b8f` verifies PR-1 at `5b4419bf`, and `e394cd39` verifies ST-1/ST-2 at
`1270194b`. Implementation, security, specification, design, tests and selected
standards are source-approved through that revision. The later TLS source repair
is approved by `e154a8bb` through `1affd610`; 65 synthetic checks pass with no
skips, and pinned Black 26.10.1 format and check pass on eight Python files.

One real public-only invocation at `1270194b` reached the verified-copy child and
returned `registry_transport_refused / connection_failed`, with no stderr or
receipt. A separate token-free TCP/TLS diagnostic to `auth.docker.io:443` reached
TLS and returned `certificate_verification_failed` with platform-default trust.
No verification was bypassed or hosts added. That attempt was not automatically
retried; a later source-reviewed repair and separately scoped invocation passed.
The safe record and limited conclusions are in
[`evidence/20261206-r0-refusal.json`](evidence/20261206-r0-refusal.json).
This proves startup and refusal paths, **not successful registry acceptance**.
The later corrected invocation established the descriptor/config chain and
public-byte persistence; see real public-only acceptance above. The original
refusal remains separate historical evidence.

### Dependency direction

`probe.py` imports **only the standard library** at module load. After the
source binding succeeds, the parent imports `settings`, `errors`, `models` and
`metadata` from its own verified copy. No production module is imported.
Nothing imports `probe.py` except the child's fixed source.

### Entry point

Run `<bound base python.exe> -I -S -X utf8 -B <worktree>/experiments/github-preservation-286/registry-metadata/probe.py`.
It takes no arguments.
- **Interpreter:** use the qualified **base** CPython interpreter directly. A
  venv `Scripts/python.exe` redirector, `py.exe`, a shim or a shell are all
  excluded.
- **Before launch:** the coordinator independently checks the hash of this entry
  script. A script checking its own hash is not a root of trust, and that check
  remains future work.

### `RegistryProbe` (parent)

**Methods:** `main` → `run` → `_bind` → `_probe` → `_launch`, then `_payload`,
`_verified`, `_write` and `_emit`. Construction does no I/O.

**Binding (`_bind`), stdlib only.** Each failure gives a fixed bootstrap result:
code `registry_probe_bootstrap_refused`, a fixed reason, exit 1. No traceback
or exception text is shown.
1. **Flags.** `main` checks that the interpreter flags `-I -S -X utf8 -B` are
   all set (`interpreter_flags`).
2. **Scope** (`scope_invalid`).
   - It reads the ignored operator scope `<worktree>/.local/registry-metadata-scope.json`,
     at most 64 KiB, as strict JSON with no duplicate keys.
   - It must have exactly 7 keys: `schema_version` (1), `source_commit`,
     `interpreter_path`, `interpreter_sha256`, `dependency_directory`,
     `pydantic_version` and `files`.
   - `files` must name exactly `settings.py`, `errors.py`, `models.py`,
     `metadata.py` and `probe.py`.
   - The scope is trusted operator or coordinator input. It is never a graph,
     browser or agent API.
3. **Interpreter** (`interpreter_unbound`). `sys.executable` must equal
   `interpreter_path`, and that file's SHA-256 must equal `interpreter_sha256`.
4. **Sources** (`source_unbound`). The five files are read **once each**, as
   bytes, and their SHA-256 values are compared with the scope. The scope's
   file names are fixed by this class; no other name is ever opened.
5. **Run directory** (`path_unsafe`).
   - It creates `<worktree>/.local/registry-metadata-r0/<uuid4 hex>/`.
   - Every component must not be a symlink or junction and must resolve under
     the workspace.
   - The UUID directory is created exclusively and then checked again.
   - It creates `src/` and `tmp/`, then copies **only** the five verified buffers
     into `src/` with `open(..., "xb")`.
6. **Feature import** (`feature_import_failed`).
   - It refuses if any feature module name is already in `sys.modules`, so a
     cached, unverified module is never used silently.
   - It appends `dependency_directory` **after** the standard-library paths and
     inserts `src/` first.
   - It imports `settings` from the copy, then sets
     `PYDANTIC_DISABLE_PLUGINS=__all__` in its own process environment.
   - Only then does it import `errors`, `models` and `metadata`, each checked to
     come from `src/`.
   - It verifies the loaded Pydantic version and dependency-directory origin, and
     checks `source_commit` against the verified settings pattern before launch.
   - It never calls `site` or processes `.pth` files.

**Bootstrap rule ownership:** the protocol for the scope keys and the five file
names has one owner, the stdlib-only `RegistryProbe`. It cannot use the
unverified `settings` file before binding. All other probe constants are owned
by `settings.py` and used only after binding.

**Launch (`_launch`).** The parent starts exactly one owned child:
```
[interpreter_path, -I, -S, -X, utf8, -B, -c, PROBE_CHILD_SOURCE, <run>/src, dependency_directory]
```
- `Popen` runs with `shell=False`, `stdin=DEVNULL`, stdout and stderr piped,
  `close_fds=True` and `cwd=<run>`, plus `CREATE_NO_WINDOW` on Windows.
- Paths are separate arguments, never interpolated.
- **Environment:** a new empty mapping.
  - On Windows, `SYSTEMROOT` and `WINDIR` are each read by name and must match
    a drive path. `TEMP` and `TMP` point to `<run>/tmp` (`TMPDIR` on POSIX).
  - The fixed `PYDANTIC_DISABLE_PLUGINS=__all__` is added; it is never
    inherited.
  - Nothing else is passed. The parent's environment is never enumerated or
    copied.
- **Deadline:** `communicate(timeout=120)`.
  - On timeout it kills **only** the owned child, then waits 10 s to collect it.
  - Captured bytes are discarded either way.
  - The result is `deadline_exceeded`, or `kill_unconfirmed` if the child could
    not be collected.
  - Communication errors also kill only that child and attempt the same 10 s
    collection. They report `launch_failed` if collected, otherwise
    `kill_unconfirmed`. No raw exception or captured output is retained.
  - There is no retry.

**Validation (`_payload`, `_verified`)**, in order, stopping at the first
failure:
1. Any stderr byte gives `child_stderr`. stderr is never decoded, echoed or
   persisted; only its length is recorded.
2. stdout over 9 MiB gives `output_too_large`. This check runs *after*
   `communicate` has buffered everything, so it is **not** a hard memory limit.
   The bound rests on the reviewed child output (three documents of at most
   2 MiB each, about 8.4 MiB in base64) and on the deadline.
3. The rest gives `output_malformed` on failure:
   - exactly one JSON line, first checked by `StrictJson.loads` for duplicate
     keys and non-finite numbers;
   - then validated in strict JSON mode as the canonical
     `models.ProbeChildEnvelope` (§ "Child envelope" below);
   - the child's exit code must equal `envelope.exit_code`: `verified` with 0,
     `refused` with 3, `failed` with 4;
   - for `verified`, `documents.public()` decodes the base64 to `PublicDocuments`.

   Validation errors are never rendered; only the fixed reason is kept.
4. The parent rehashes the documents (`digest_mismatch`):
   - the root against the fixed pin and the receipt;
   - the selected manifest against its descriptor's digest and size, or the
     direct root's identity;
   - the config against its descriptor.

   This is not a second registry parser.

**Persistence (`_write`).**
- Writes are exclusive into the run directory: `root.bin`, `manifest.bin`
  (only when present) and `config.bin`, holding verified **public** bytes only.
- `record.json` is written **last**, as a `ProbeRecord`. It holds the source and
  interpreter hashes, the outcome with its code and reason or the receipt, the
  stdout and stderr byte counts, and UTC seconds.
  - It holds no path, username, environment name or value, token, header,
    query string, stderr content or Pydantic version.
  - A refusal before the models are bound writes no record.
- There is no overwrite, deletion, move or replay. A write failure gives
  `persist_failed`.
- The parent prints one JSON line containing the outcome, code, reason and run
  UUID. It exits with 0 only for `verified`.

### `ProbeChild` (child)

- **`run`:** imports the feature modules and checks that each resolves under
  `argv[1]`.
  - An import failure writes **nothing** and exits with 4. The parent then
    refuses with `output_malformed`.
  - Otherwise it calls `outcome(RegistryMetadataVerifier, errors, models)`,
    writes `envelope.line()` and exits with `envelope.exit_code`. The `models`
    module it passes is the verified copy that it has already loaded.
- **`outcome`:** calls `verify()` **once** and returns a `ProbeChildEnvelope`:
  - **verified:** built by `ProbeChildEnvelope.verified(verification)`;
  - **refused:** built by `ProbeChildEnvelope.refused(error)`, carrying only
    the error class's fixed `code` and the `reason`;
  - **failed:** returned by `ProbeChildEnvelope.failed()` for any other
    `Exception` (an unnamed catch). The same applies when the refusal fails
    the registry check, for example `ProbeRefused`.

  It never formats a traceback, captures a frame, keeps exception text or
  serializes the auth response.

### Child envelope (`models.py`): one canonical wire model

`ProbeChildEnvelope` is a strict, frozen `RootModel` over a union of three
variants, discriminated on `outcome`. Each variant forbids extra keys, and
every field has a description.

| Variant | Wire JSON (unchanged) | `exit_code` |
|---|---|---|
| `VerifiedChildPayload` | `{"outcome":"verified","receipt":{…},"documents":{"root":b64,"manifest":b64\|null,"config":b64}}` | 0 |
| `RefusedChildPayload` | `{"outcome":"refused","code":…,"reason":…}` | 3 |
| `FailedChildPayload` | `{"outcome":"failed","code":"probe_child_unexpected"}` | 4 |

- **`EncodedDocuments`:** the documents in their wire form. `manifest` is
  required but may be `null`.
  - Every value must be strict base64 (validated) that decodes to at most 2 MiB.
  - `from_public(PublicDocuments)` encodes; `public()` decodes back to
    `PublicDocuments`.
- **`RefusedChildPayload`:** validation requires
  `RegistryMetadataError.registered(code, reason)`.
- **Envelope methods:** `verified`, `refused`, `failed`, `line`, `exit_code`,
  `matches_exit(returncode)` (a pure comparison with no process effect) and
  `summary`. The parent reads `receipt` and `documents.public()` from the
  verified variant.
- **Ownership:** the registry of the five verifier refusal classes has one
  owner, `RegistryMetadataError.verifier_refusals()` in `errors.py`.
  `ProbeRefused` is excluded. `models.py` imports `errors`, which imports
  nothing, so no cycle exists.
- **Before binding:** the operator scope stays a stdlib dictionary, and no model
  is used.

### `ProbeRefused` (in `errors.py`), code `registry_probe_refused`

Its reasons are `environment_invalid`, `launch_failed`, `deadline_exceeded`,
`kill_unconfirmed`, `child_stderr`, `output_too_large`, `output_malformed`,
`digest_mismatch`, `persist_failed` and `unexpected_failure`.

Unexpected exceptions after binding produce only `unexpected_failure`, with a
best-effort fixed record. If record construction or persistence also fails,
there may be no completion marker. Diagnostic exception text is not emitted.
This assumes stdout itself remains writable; a broken output channel cannot
guarantee delivery of the fixed result.

### Additional real failure-path coverage (PR-2)

The real refusal established the `main` flag gate, successful verified-copy
imports and child origin checks. The corrected invocation additionally verified
the real successful child payload and public-artifact persistence. A deliberate
real child-import refusal has not been exercised. The source review and
synthetic tests alone establish neither network success nor Windows custody.

### Trust limits (explicit, not claimed away)

- **The host toolchain is a trust root.**
  - `interpreter_sha256` binds only that `python.exe`.
  - `python3xx.dll`, the standard library and the installed Pydantic and
    `pydantic_core` in `dependency_directory` are trusted and not
    independently hash-qualified.
  - This is not G3 or G8, and it proves nothing about interpreter or library
    integrity.
- **Descendant processes are an assumption.** The reviewed child code starts no
  subprocess, and the trusted toolchain is *assumed* not to start one either.
  The probe neither detects nor contains descendants: there is no process
  enumeration, Job Object or `ctypes`. Killing and collecting the direct child
  is not a deadline for a whole process tree.
- **Custody is not proven.** Path and junction checks plus exclusive creation
  narrow mistakes. They are not proof that the operating system keeps out
  another process running as the same user, or that the interpreter wasn't
  tampered with.
- **Toolchain qualification is separate:** the coordinator successfully imported
  existing Pydantic 2.13.5 and pydantic_core 2.46.5 using base CPython 3.12.10
  with site and plugins disabled. This checks import compatibility, not dependency
  integrity, a real probe child, or network behavior. The invocation scope must
  bind its independently checked interpreter path, hash and dependency version.
- **Tests are not acceptance:** `tests/test_probe.py` uses a fake `Popen`, fake
  verifiers and disposable directories only. It proves nothing about Windows
  custody, a real child or the network, and it never executes the default
  interpreter.
  - It binds the already-imported test modules through the explicit
    `_prepare_imports` and `_import` override in `FixtureProbe`.
  - The production verified-copy import is covered only by its refusal of
    cached modules.

## Limits that are not claimed

- **Blocking operations:** socket timeouts and between-chunk deadline checks do
  **not** bound blocking DNS resolution or a slow header drip. A future harness
  must hard-stop the process after 120 s.
- **Environment:** a future invocation must run in a clean child environment.
  It must have no `SSLKEYLOGFILE`, `SSL_CERT_FILE`/`SSL_CERT_DIR`, proxy,
  provider or auth override, and it must not access Docker, a session, a
  browser profile or a vault.
- **Trust:**
  - On Windows, trust comes from the existing `ROOT` collection, filtered to
    server-authentication roots. That collection includes the **current
    user's** ROOT store (TW-3), which a process running as the same user can
    modify after a confirmation prompt. It is a host trust root, not proof
    against same-user compromise.
  - On other platforms, trust comes from the platform defaults, unchanged.
  - Nothing pins certificates. OpenSSL, not Windows CryptoAPI, validates the
    chain, so no revocation guarantee is claimed and no missing issuer is
    fetched through AIA. A chain that is incomplete locally simply fails
    closed.
  - The earlier R0 refusal record stays as it is. There is no automatic rerun,
    and a new R0 invocation needs its own reviewed scope. The probe's fresh
    environment and interpreter flags are unchanged.
- **Protocol facts:** these come from the public documents the coordinator
  read: the distribution token authentication spec, manifest v2.2, and the
  Docker Hub allow-list hosts. Any unsupported case fails closed rather than
  inventing a format.
- **Tests:** `tests/test_metadata.py` uses in-memory JSON and fake connections
  only. Those tests are not a real integration acceptance.
