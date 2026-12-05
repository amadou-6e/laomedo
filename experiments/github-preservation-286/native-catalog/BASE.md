# Base view and builder inputs: next design (G2/G3/G4/G8), fresh Linux only

Status: design proposal only, fully unreviewed — reviewer pending. Nothing here was run, fetched, built or
inspected. This is not acceptance, approval or authorization.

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

**Missing facts that block adoption** (each must be sourced before any code):
- **M1:** whether `2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301` is an image-index or a platform-manifest digest, and which `linux/amd64` manifest and config it resolves to.
- **M2:** whether the base pip version and its `RECORD` hashes are complete, read from base bytes rather than labels.
- **M3:** the shared-library closure of `lib-dynload/_sqlite3*.so` (libsqlite3, libc and others). No ELF parser exists and none should be invented.
- **M4:** the exact pinned-pip options for an isolated `pip check` and for the scheme report.
- **M5:** the build-system tables of the four sdist-only packages (`cuid` 0.4, `ibm-cos-sdk`, `-core` and `-s3transfer` 2.14.3).
- **M6:** whether Docker-injected files (`/.dockerenv`, `/etc/hosts`, `/etc/hostname`, `/etc/resolv.conf`) appear in `cp` or `export` of a created container.

## 1. Trust roots, stated explicitly

1. **A qualified local Docker engine is the explicit trust root for flattening
   base layers.** Its scope is reading the bytes of one digest-pinned image
   from one owned, never-started container. It is not trusted for provenance
   of the image beyond the digest, nor for the builder.
2. **The registry digest** binds the exact registry index/manifest and its descriptor chain. Platform-manifest layer descriptors hash transferred layer blobs; the config separately records uncompressed `rootfs.diff_ids`. These are distinct digests. Both chains need verification; image inspect strings alone are not independent registry verification.
3. **Lock `--hash` values and reviewed PyPI hashes** bind wheels and sdists.
4. **Git blob hashes** bind the native and core sources and the harness.

Image labels, tags, `PYTHON_VERSION`/`ENV` strings and `sqlite3.sqlite_version`
are never bindings. An image ID alone never proves the completeness of the
CPython 3.12 closure.

## 2. Base view (G3/G8): data-only read from a never-started owned container

Answer to the question: **plausibly yes, but not yet qualified.** The Docker
docs allow `cp` from a stopped container. They do not state that a *created,
never-started* container's rootfs equals the image layers, or how
engine-injected files appear (M6). The gate stays open until reviewed
observations settle M1 and M6. If they cannot, use an existing standard OCI
tool, reviewed and pinned, rather than a custom parser.

**Proposed bindings (receipt fields; no secrets, no environment values):**
- **Engine:** server version, OS/arch and storage driver from `docker version` and `docker info` (fixed `--format` fields only); an explicitly identified local endpoint only. Do not infer locality from the context name or inherit `DOCKER_HOST`, `DOCKER_CONTEXT`, TLS/auth overrides or CLI-injected proxy settings; endpoint and child environment must be qualified before create or network operations.
- **Image:** `docker image inspect` must show `RepoDigests` containing the pinned digest, plus the exact `Id` (config digest), `Os`, `Architecture`, `RootFS.Layers` (diff IDs), and empty `Config.Volumes`.
- **Container:** `docker create --platform linux/amd64 --pull never --network none --entrypoint /nonexistent <image@digest>`, never started:
  - no `-v`, `--mount`, `-e`, `--env-file`, ports or secrets;
  - the container is inspected before any read, and must be in state `created` with no mounts;
  - removal uses the owned ID only (`rm --force <id>`), the same owned-ID lifecycle as `OwnedContainer`.
- **Read:** `docker cp <id>:<path> -` for fixed subtrees only: `/usr/local` and the M3-derived library paths. The archive goes to stdout through the existing bounded `DockerCommand`; the budget for `/usr/local` is to be reviewed, with about 512 MiB proposed.
  - Without `-L`: links are recorded, never followed.
- **Excluded from the next request:** parsing docker save or OCI archives. Its encoding and relation to compressed descriptor digests versus uncompressed diff IDs are not qualified here. Do not compare arbitrary save-member hashes directly with RootFS.Layers. Use separately qualified tooling if that verification is later needed.

**Base reader (future source, separate from `BuildTransfer`, which stays unchanged):**
- stdlib `tarfile`, the same plain-USTAR and end-of-archive rules, and bounds;
- regular files hashed;
- symlinks and hardlinks recorded as `(path, link target)` without following them;
- directories ignored;
- devices, FIFOs, PAX/GNU extensions and whiteouts refused (`cp` output should have none);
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

## 5. Smallest next reviewable block: an acquisition and observation request, not code

**H0. Independent review of this document.** This is the hold point; nothing below runs before it.

**R1. Engine and base read** (one session, owned objects only):
- **Inputs:** the pinned digest; the platform `linux/amd64`.
- **Commands:** `docker version` and `docker info` (fixed fields); `docker pull --platform linux/amd64 <repo>@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301` (the only network step, separately approved); `image inspect`; `create` (flags above); `container inspect`; `cp <id>:/usr/local -` (bounded); `rm --force <id>`.
- **Receipt:** the engine fields; the digest, platform, config `Id` and diff IDs; the container's inspect summary; the tar SHA-256 and size; the distinction between descriptor hashes and diff IDs (not asserted equal); the cleanup result.
- **Hold points:**
  - after `image inspect`, review M1;
  - after the first `cp`, review M6 and the link inventory before any reader source is accepted.

**R2. PyPI acquisition** (separately approved, network only here):
- exact hatchling closure wheels, setuptools 83.0.0 and the four sdists;
- each hash-verified against the lock or a reviewed PyPI hash;
- metadata read as data only.
- **Receipt:** filename, SHA-256, size, source URL class; no credentials.

**Authoring only, after review of R1/R2 evidence:**
- a base-reader class (separate from `BuildTransfer`);
- a proposed link-aware runtime record plus a collector extension (G8);
- a reviewed builder argv and scheme receipt record (G4).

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
