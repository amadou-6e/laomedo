# R0 public registry metadata chain (issue 286, experiment)

Status: **source only.** Full source review `ff4a5e5f` approves implementation,
security, design and tests through `68a60f29`; it read the entire seven-file diff.
Focused recheck `68150c94` approves the single-owner digest-pattern cleanup
through `d830f646` and resolves the host-name evidence question; no host was added.
Later model field descriptions implement the selected M1.5 documentation rule;
their metadata-only delta awaits review with the next probe design packet.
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
    10 s timeout.
  - The TLS context is `PROTOCOL_TLS_CLIENT` with default certificates, hostname
    checks, required verification and at least TLS 1.2.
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

## Limits that are not claimed

- **Blocking operations:** socket timeouts and between-chunk deadline checks do
  **not** bound blocking DNS resolution or a slow header drip. A future harness
  must hard-stop the process after 120 s.
- **Environment:** a future invocation must run in a clean child environment.
  It must have no `SSLKEYLOGFILE`, `SSL_CERT_FILE`/`SSL_CERT_DIR`, proxy,
  provider or auth override, and it must not access Docker, a session, a
  browser profile or a vault.
- **Trust:** TLS trust comes from the platform's default CA store. Nothing pins
  certificates.
- **Protocol facts:** these come from the public documents the coordinator
  read: the distribution token authentication spec, manifest v2.2, and the
  Docker Hub allow-list hosts. Any unsupported case fails closed rather than
  inventing a format.
- **Tests:** `tests/test_metadata.py` uses in-memory JSON and fake connections
  only. Those tests are not a real integration acceptance.
