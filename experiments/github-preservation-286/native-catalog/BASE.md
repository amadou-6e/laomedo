# Base view and builder inputs: next design (G2/G3/G4/G8), fresh Linux only

Status: design approved by recheck `d836b374` (BB-1 to BB-5 resolved; BB-6/BB-7
non-blocking). The pure-data `BaseView` reader and the `RuntimeEntry` record
are now authored as source only. Initial source review `8a293315` approves the reader through `c27bd295`. Subsequent shared-path and bounded-trailer refinements pass 124 synthetic unit checks and the pinned formatter on 13 owned files; focused recheck `2a46fe88` approves those refinements through `e7299f7f`;
the design approval does not cover the code. A separately scoped R0 public
metadata invocation has since passed at source `1affd610`; recorded evidence
review `20b47a11` approves that metadata result only (reported observations,
not reviewer reproduction). R1 rootfs export, R2 acquisition, builds and native execution
remain unperformed and require their own concrete scopes. R0 proves no image
layers, native runtime, existing-installation preservation or whole-PR readiness.

**Context:**
- Manifest pure-data source is approved through `1d80cb85` (reviews `defc79ef`, `6b240009`).
- B1 is decided: in-place, with verified backup and recovery.
- Q4 is answered: preserve recognized known API keys and provider settings unchanged in protected identity storage. Unknown or unclassified secrets, including operational flow configuration, still block. The exact native field classification and provenance remain unfinished.
- Neither decision grants credential access, apply or downtime.

## 0. What was actually read vs inferred

**Read (copied text or tracked files):**
- `BASE-BUILDER-SOURCE-NOTES.md`, which summarizes:
  - Docker `cp`/`export` docs
  - the pinned base `python:3.12.12-slim-bookworm@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301`
  - PyPI metadata for hatchling 1.27.0 (wheel SHA `d3a2f356…`; requires packaging>=24.2, pathspec>=0.10.1, pluggy>=1, trove-classifiers)
  - the lock candidates packaging 24.2, pluggy 1.6.0, setuptools 83.0.0, wheel 0.47.0
  - pip 25.0 `operations/install/wheel.py` lines 390-650
- Earlier in this conversation: `BUILD.md`, `README.md`, `models.py`, `manifest.py`, `Dockerfile.native` and the core `pyproject.toml`/`setup.py`.

**Inference only, not adopted:**
- That a never-started container's `docker cp` output equals the image rootfs.
- That pip 25.0 is the base image's pip.
- That pip on CPython 3.12 uses `sysconfig` schemes.
- That `docker save` layer blobs hash to `RootFS.Layers` diff IDs.

**Facts and remaining adoption gates** (source/provenance evidence is required before accepting a real base view; a separately reviewed fail-closed pure-data reader can precede observations):
- **M1 registry part settled by R0:** the fixed digest is a Linux/amd64 platform manifest, with config `9cb180cb...649a`. The engine image binding passed the predeclared store-specific checks in Phase A; its evidence review is pending. This does not establish rootfs/runtime provenance.
- **M2:** whether the base pip version and its `RECORD` hashes are complete, read from base bytes rather than labels.
- **M3:** the shared-library closure of `lib-dynload/_sqlite3*.so` (libsqlite3, libc and others). No ELF parser exists and none should be invented.
- **M4:** the exact pinned-pip options for an isolated `pip check` and for the scheme report.
- **M5:** the build-system tables of the four sdist-only packages (`cuid` 0.4, `ibm-cos-sdk`, `-core` and `-s3transfer` 2.14.3).
- **M6:** whether Docker-injected files appear in `cp` or `export` of a created container.
  - **Observed in the reviewed public export:** six leaves: `.dockerenv`, `dev/console`, `etc/hosts`, `etc/hostname` and `etc/resolv.conf` (regular, zero size, 0755, owner 0:0), and `etc/mtab` (a symlink to `/proc/mounts`, 0777, 0:0).
  - **D-3** (`WorkingDir` absent, no volumes) is closed as a sourced inference under the qualified engine, not as a live config observation.
  - **The parser** (README, M6 section, source unreviewed): `BaseView` refuses all six by default. It accepts them only against the exact fixed six-record profile, reports them separately, and supports restricted local PAX `path`/`linkpath` through a strict map. Format and identity are fixed (M6-4); the interpreter is pinned to CPython 3.12.10 (MD-7).
  - **Still open:** acceptance of the real archive and the caller-side provenance binding.

## 1. Trust roots, stated explicitly

1. **A qualified local Docker engine is the explicit trust root for flattening base layers.** Its scope is reading one digest-pinned image from one owned, never-started container. Choose BB-1 option (b): establish the registry descriptor/config chain independently through R0 before R1. Engine inspect must agree with the verified config and diff IDs; those strings cannot establish the chain themselves. The engine is not an independent builder-output provenance source.
2. **The registry digest** binds the exact registry index/manifest and its descriptor chain. Platform-manifest layer descriptors hash transferred layer blobs; the config separately records uncompressed `rootfs.diff_ids`. These are distinct digests. Both chains need verification; image inspect strings alone are not independent registry verification.
3. **Lock `--hash` values and reviewed PyPI hashes** bind wheels and sdists.
4. **Git blob hashes** bind the native and core sources and the harness.

Image labels, tags, `PYTHON_VERSION`/`ENV` strings and `sqlite3.sqlite_version`
are never bindings. An image ID alone never proves the completeness of the
CPython 3.12 closure.

### Recorded R0 binding for the fixed base (M1)

The exact root digest `sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301`
is already an OCI platform manifest, 1,752 bytes. Its verified config digest is
`sha256:9cb180cb36bd45dc786105b834d3cb5f3b1d69a6a63c79ca10fc64f108aa649a`,
5,676 bytes; the config proves Linux/amd64. Four stored gzip descriptors total
45,421,745 bytes, and there are four separate uncompressed diff IDs.
The layer bytes have not been acquired or verified by this metadata observation.

R0 evidence and limits: `../registry-metadata/evidence/20261206-r0-verified.json`;
review `20b47a11` approves its internal consistency against reviewed source.
For R1, the engine's exact public `RepoDigests` membership must match this root,
its ordered `RootFS.Layers` must match these diff IDs, and its `Id` must match
the predeclared rule for the qualified store. The observed Docker Desktop 27.3.1
engine reports the `io.containerd.snapshotter.v1` driver-type entry. This R1
phase therefore requires `Id` to equal the **root/platform-manifest digest**;
R0 independently binds that manifest to the config. It does not expect the
containerd inspect ID to expose the config digest directly. An unknown store
or different ID refuses; no rule is selected after inspecting the image.

For a separately qualified classic store the ID would instead be the config
digest; that store is outside this concrete run. A tag, version or inspect
string alone cannot replace independent registry descriptor/config binding.
Store-mode observation: `evidence/20261206-engine-store.json`. Matching public
Moby v27.3.1 `daemon/containerd/image.go` constructs the returned image with
`image.ID(desc.Target.Digest)` in `GetImage`; source observation is not binary
attestation of the trusted local engine.

## 2. Base view (G3/G8): data-only read from a never-started owned container

Answer to the question: **plausibly yes, but not yet qualified.** The Docker
docs allow `cp` from a stopped container. They do not state that a *created,
never-started* container's rootfs equals the image layers, or how
engine-injected files appear (M6). The gate stays open until reviewed
observations settle M1 and M6. If they cannot, use an existing standard OCI
tool, reviewed and pinned, rather than a custom parser.

**Proposed bindings (receipt fields; no secrets, no environment values):**
- **Engine:** pin the client executable/version and use an explicit local `--host` endpoint; on Windows qualify the Docker Desktop named-pipe endpoint and Linux server VM rather than assuming a context name proves locality. Use an owned empty `DOCKER_CONFIG`, an environment excluding all inherited `DOCKER_*` and `*_PROXY` overrides, and no credential helpers or saved registry authentication. Record only fixed, safe server version, OS/arch, storage-driver and proxy/mirror-presence summaries from `docker version` and `docker info`; do not export raw URLs, credentials or logs. Engine-side proxy/mirror behavior is a separate qualification fact. Endpoint/environment/daemon qualification is mandatory before create or network operations; an explicitly identified local endpoint only. Do not infer locality from the context name or inherit `DOCKER_HOST`, `DOCKER_CONTEXT`, TLS/auth overrides or CLI-injected proxy settings; endpoint and child environment must be qualified before create or network operations.
- **Image:** `docker image inspect` must show `RepoDigests` containing the pinned digest, plus the exact store-specific `Id` (the root digest for this qualified containerd store), `Os`, `Architecture`, `RootFS.Layers` (diff IDs), and empty `Config.Volumes`. The config is independently bound by R0, not falsely equated with the containerd image ID.
- **Container:** `docker create --platform linux/amd64 --pull never --network none --entrypoint /nonexistent <image@digest>`, never started:
  - no `-v`, `--mount`, `-e`, `--env-file`, ports or secrets;
  - the container is inspected before any read, and must be in state `created` with no mounts;
  - removal uses the owned ID only (`rm --force <id>`), the same owned-ID lifecycle as `OwnedContainer`.
- **Read:** the whole root filesystem, through `docker export <id>` or a separately qualified `docker cp <id>:/ -`. Choose export for the first proposed R1. The archive goes to bounded stdout through `DockerCommand`; propose a 1 GiB transfer ceiling, subject to input sizing review. M3 does not determine the read set. After reading, package-manager data inside the base (dpkg status, package .list and md5sums records) may identify candidate runtime-library files. Such records are ownership/discovery evidence only: weak md5sums are not integrity proofs, and uncovered libraries keep G8 open. Do not execute ldd or implement an ELF parser.
  - Links are recorded as data, never followed or extracted. Export semantics must be qualified; no cp link-follow flag is assumed.
- **Excluded from the next request:** parsing docker save or OCI archives. Its encoding and relation to compressed descriptor digests versus uncompressed diff IDs are not qualified here. Do not compare arbitrary save-member hashes directly with RootFS.Layers. Use separately qualified tooling if that verification is later needed.

**Installed-package and mapped-file manifest paths:** `FileDigest` uses ASCII
relative POSIX paths and preserves the exact spelling. Pinned public inputs
required internal spaces and the literal characters `[]!&()`: examples are
the base `usr/bin/[`, DOCX `[Content_Types].xml`, Langflow avatar and
`Document Q&A.json` assets, LiteLLM dashboard filenames, and setuptools
`script (dev).tmpl`. These names are handled as verified data. Each segment
must have no leading or trailing spaces; empty, dot and parent segments,
absolute paths, control characters, backslashes, colons and Unicode remain
outside this manifest contract. Base tar inventory paths use a separate
validation rule.

**Base reader (future source, separate from `BuildTransfer`, which stays unchanged):**
- stdlib `tarfile`, the same plain-USTAR and end-of-archive rules, and bounds;
- regular files hashed;
- symlinks and hardlinks recorded as `(path, link target)` without filesystem following. Resolve hardlink content only from a validated regular-file target in the same complete in-memory inventory; refuse missing targets, cycles or conflicting identities. Symlink targets remain explicit records, never extraction instructions;
- directories ignored;
- devices, FIFOs, PAX/GNU extensions and whiteouts initially refuse. Do not assume Docker emits USTAR only: any observed PAX keys/xattrs are a review hold point. A later closed allowlist (for example path/linkpath/mtime if justified) must use stdlib tarfile semantics and obtain source review before acceptance. BuildTransfer remains unchanged;
- engine-injected paths (M6) handled by an explicit reviewed list, never silently.

**Two outputs, kept distinct:**
- **Site-packages FileSets** (base pip and anything else) are injected into `InventoryAttribution`. Expected bytes come from base data, not from the base RECORD.
- **The runtime-critical closure** (interpreter, `libpython`, stdlib, `lib-dynload/_sqlite3*`, `libsqlite3` and its closure) needs link-aware records. `FileDigest` has no link kind, and the collector refuses symlinks, while the base has `/usr/local/bin/python → python3`. A new reviewed record, plus a collector extension, is a G8 source block; it is not a `FileSet` waiver.

**Refusal codes:**
- `engine_unqualified`, `base_digest_mismatch`, `base_platform_mismatch`
- `base_container_state_invalid`, `base_read_too_large`, `base_entry_unsafe`
- `base_injected_path_unexplained`, `base_layer_hash_mismatch`, `cleanup_failed`

No output contains environment values, host paths or engine logs.

## 3. Builder trust prerequisites (G4)

The builder may produce expected data only after the base view binds:
- the interpreter, stdlib and `libsqlite3` bytes, through the runtime-critical closure above;
- the base pip distribution: its files and version from base bytes (M2), not from a label.

**Pip protocol: the same vector `A` as BUILD.md §3, unchanged:**

    --no-index --find-links /in/wheels --require-hashes --no-deps
    -r /in/requirements.txt --ignore-installed --root /out/root --no-compile

- Selection is `pip install --dry-run --report /out/report.json A`; installation is `pip install A`.
- **Scheme query:** the scheme paths come from a reviewed command of the pinned pip and interpreter, recorded in the report receipt. Candidates are `python -I -m sysconfig` and pip's report fields. Which one pip actually uses is M4; it is not guessed.
- **Isolated `pip check`:** the exact supported option for checking only `/out/root/.../site-packages` is M4. If the pinned pip has no such option, consistency is a reviewed gap; it is not an ad-hoc `sys.path` hack.

**G4 counterexample observations, to run later and only after review, in the hardened builder with synthetic wheels only:**
- (a) a wheel with each `.data` key, comparing installed paths with the scheme receipt;
- (b) a wheel with `RECORD.jws` (pip 25.0 source suggests it is copied as an ordinary member);
- (c) `--root` with `--ignore-installed` over the base pip, checking that report and tree agree;
- (d) a console-script wrapper and a `#!python` rewrite;
- (e) no `direct_url.json` or `.pyc`.

## 4. Build closure (G2), with nothing dropped

- **hatchling 1.27.0 closure** for sdk, lfx and langflow-base: hatchling (PyPI wheel SHA `d3a2f356…`, still to be confirmed against downloaded bytes), packaging 24.2, pathspec, pluggy 1.6.0, trove-classifiers. Each must be exact and hashed, and the closure checked from the fetched wheels' METADATA.
- **Core:** setuptools, candidate 83.0.0 from the lock, hashed; plus `DockerBuildPy` inputs, which are present in the core export.
- **The four sdist-only packages:**
  1. acquire the exact lock-hashed sdists;
  2. read `pyproject.toml`/`setup.cfg`/`PKG-INFO` as **data only** (no execution) to list build backends (M5);
  3. hash-pin that backend closure;
  4. build only in the isolated builder.

  If any uses arbitrary `setup.py` logic, building it executes package code. That needs explicit review, or a reviewed reduced native closure that proves these packages are not needed. They are never silently dropped.

## 5. Ordered hold points and the smallest pure-data source block

**H0. Independent review of the corrected design.** This is the hold point; no resource operation below runs before it. BB-1 option (b) uses R0 independently verified public metadata, not an engine assertion.

**R0. Public registry metadata only, proposed separately from image acquisition.** Anonymous read of the one full pinned reference: fetch index if applicable, the unique linux/amd64 platform manifest, and config JSON. Require SHA-256 of exact raw response bytes to match every descriptor, refuse missing/ambiguous platform, unsupported media type, oversized or malformed JSON and unqualified redirects. Record safe digest/platform/diff-ID metadata only; no Docker, image/layer download, saved authentication or private input. This is a finite JSON metadata-chain check, not an OCI archive or layer parser. Establish explicit scope before requests; this design does not itself execute or grant a request.

**R1. Engine and base read** (one session, owned objects only):
- **Inputs:** the pinned digest; the platform `linux/amd64`.
- **Commands:** `docker version` and `docker info` (fixed fields); `docker pull --platform linux/amd64 <repo>@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301` (the only network step, separately approved); `image inspect`; `create` (flags above); `container inspect`; `export <id>` (whole rootfs, bounded); `rm --force <id>`.
- **Receipt:** the engine fields; the digest, platform, config `Id` and diff IDs; the container's inspect summary; the tar SHA-256 and size; the distinction between descriptor hashes and diff IDs (not asserted equal); the cleanup result.
- **Hold points:**
  - after `image inspect`, review M1;
  - after the first export, review M6, link inventory, special entries and any PAX keys/xattrs before broader acceptance. The initial reader must already have source review and fail closed; an unsupported archive is evidence for review, not permission to relax it.

**R2. PyPI acquisition** (separately approved, network only here):
- exact hatchling closure wheels, setuptools 83.0.0 and the four sdists;
- each hash-verified against the lock or a reviewed PyPI hash;
- metadata read as data only.
- **Receipt:** filename, SHA-256, size, source URL class; no credentials.

**Smallest source block after H0, before any R1 observation:**
- a pure-data BaseView reader class, separate from BuildTransfer, with strict initial refusal of PAX/GNU/devices/whiteouts and all unexplained engine-injected paths (initial allowlist empty);
- a proposed link-aware canonical runtime record in models.py;
- synthetic in-memory archive tests only. No path opens, extraction, Docker calls, collector extension, orchestration, ManifestPreparer or builder. The reader can be checked and reviewed before any real archive exists, avoiding a reader-before-observation cycle.

Only after separately reviewed R0/R1/R2 evidence may a collector extension, builder vector/scheme receipt or later orchestration be proposed. No current source authoring approval or resource authorization is inferred.

No orchestration, `ManifestPreparer` or placeholder authorization is written until those exist.

## 6. Still open

- G2: hashed backend closures and the four sdists (M5).
- G3: base layers bound (R1, M1, M6).
- G4: pinned pip facts M2 and M4, and observations (a) to (e).
- G5: class-G trust.
- G6: core wheel build.
- G7: real-container NC-4 evidence.
- G8: the runtime-critical closure, link records and the M3 library closure.
- MD-7: `TarFile.offset` upgrade gate.
- Q4: exact native field classification and provenance.
- The whole PR, private acceptance, Windows custody and recovery.

### R1 Phase A observation — 2026-12-06

One exact public digest pull completed using the requalified local engine, an
owned empty client config and a cleared child environment. The fixed safe inspect
projection passed all five predeclared checks. No container was created or run.
Evidence: `evidence/20261206-image-binding.json`. Independent evidence review
is pending. The engine/proxy remain trusted host components; empty client config
does not independently attest daemon authentication. No layer bytes were independently
hashed by this operator. Hold before create/export pending evidence review.
