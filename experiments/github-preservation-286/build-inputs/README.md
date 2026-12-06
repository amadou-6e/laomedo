# Public build-input acquisition and isolated wheel builder

Binary result-transfer containers use `--log-driver none`, checked in the
pre-start inspect projection. Live attached stdout remains the bounded result
stream; the daemon must not retain a second, JSON-encoded copy of the archive.
This limits duplicate disk use; it does not prove a stalled daemon is recovered.

This experiment prepares hash-verified public files for the isolated native
database test. The human explicitly deferred independent review until the test
and its results are complete. All code and results here remain unreviewed.

## Acquisition (`acquire.ps1`)

`acquire.ps1` reads an already hash-bound native-lock descriptor plan and public
PyPI metadata. It selects:
- the four required sdists;
- the locked universal wheels for packaging, pluggy, setuptools and wheel;
- the published wheels for hatchling 1.27.0, pathspec 0.12.1 and the observed
  trove-classifiers release.

The hashes of those last three are PyPI TLS metadata roots, not lockfile roots;
the receipt keeps that distinction explicit. No chosen artifact is an
installation claim.

The script uses the standard .NET HTTPS client with certificate and hostname
verification, fixed public hosts, and no redirects, proxy, cookies or
credentials. It bounds response bytes and time, verifies exact sizes and
SHA-256 values, writes only new owned files, and records the result. It never
imports, extracts, installs or executes package code. No user GitHub or
local-profile data is read.

**Modes:** `BackendsAndSources` (above), `NativeWheels` (the locked candidate
plan) and `CoreOverrides`.
- `CoreOverrides` fetches only the PyPI JSON metadata at
  `https://pypi.org/pypi/pyjwt/2.15.1/json` and
  `https://pypi.org/pypi/truststore/0.10.4/json`, plus the single universal
  `py3-none-any` wheel each names. These are the core `fc216…`
  `pyproject.toml` (SHA `35725143…268b`) pins `PyJWT[crypto]==2.15.1` and
  `truststore==0.10.4`, which the native lock does not satisfy.
- Their hashes are **PyPI TLS metadata roots** (`hash_root ==
  pypi_https_metadata`), distinct from the native lock root (`05a1…41f8`,
  unchanged). No core `uv.lock` exists.
- The plan must also carry `core_revision` and `core_requirements_sha256`
  equal to those constants. The result records both, `mode == CoreOverrides`,
  exactly 2 metadata records and 2 artifacts. No backend or sdist target is
  fetched in this mode.
- The integrated 336-wheel descriptor (`assembled_hash_verified`,
  `IntegratedWheels`) is assembled by the coordinator from the native and
  core results; it is not a network acquisition.

**How to call it:** pass an explicit existing descriptor-plan path and a new
output directory `r2-inputs-<32 hex>` beneath either this checkout's ignored
`.local`, or exactly the approved public scratch root
`D:/LaomedoScratch/preservation-286-<fork>-<32hex>`
(C: is full). No other path is accepted. The parent must already exist, and
neither it nor any ancestor may be a link.
- Existing directories refuse, including partial runs: inspect the retained
  state rather than replaying into it.
- Files and raw metadata stay ignored; only sanitized results may be committed.

## Wheel builder (`builder/`): unreviewed; real build pending

**Status:** source written by the implementer with source-only tools. Nothing
was executed by that implementer. The coordinator has now passed all 20 local
checks using synthetic protocols and owned temporary files. Real build is pending; review is
deferred by the human until results exist.

### What it produces

This stage builds **exactly eight wheels**, plus the prepared backend
environment inside the container:
- the four sdists: `cuid` 0.4, `ibm-cos-sdk`, `ibm-cos-sdk-core` and
  `ibm-cos-sdk-s3transfer` 2.14.3;
- the three native workspace projects: `langflow-sdk` 0.4.0, `lfx` 1.12.3 and
  `langflow-base` 1.12.3, built with hatchling;
- the core `laomedo` 0.1.0, built with setuptools 83.

It does not cover the final native runtime, the 331 runtime wheels or any native
import. Metadata alone is not proof of a build.

### Read-only input image (COPY-only derived image)

The earlier stdin-unpack design is **withdrawn**: it put verified inputs under
the writable `/in`, owned by the same UID that runs untrusted `setup.py`,
which could then alter later inputs. Inputs now live in a read-only `/in`.
- The verified transfer tar **is the build context**. Its root `Dockerfile`
  (fixed in `settings.DOCKERFILE`) is `FROM <exact pinned reference>` followed
  only by `COPY builder|backend|sdist|native|core /in/<same>`. It has no `RUN`,
  no `# syntax` (builtin frontend only), no secrets, build args or SSH.
- `docker build --platform linux/amd64 --network none --pull=false
  --iidfile <workspace>/image.iid -` reads the context on
  stdin. No package code runs at build time.
- Files are root-owned 0644 (0755 for Git executable files) in the image; the container root is `--read-only`
  and runs as `65532:65532`, so `/in` cannot be changed by the child or by any
  build backend. Only the `/out` tmpfs is writable.
- **Observed builder:** with the isolated empty configuration, Docker 27.3.1
  selects its legacy builder because no CLI plugin is discoverable. The argv
  uses common build flags, without BuildKit's `--progress`. The trusted daemon
  processes this COPY-only context; the derived image is checked afterward.
  The first attempt refused the unsupported flag before creating a container.
- The derived image is **retained** as a local artifact; its ID is in the
  receipt. It is never pushed and never removed by the builder.

### Modules

Run from `build-inputs/`, with `experiments/github-preservation-286/base-export`
and `experiments/github-preservation-286/native-catalog` **appended** to
`sys.path` (e.g. `PYTHONPATH`). Base-export is a flat package (`export`,
`models`, `settings`, `errors`). The builder uses only the qualified names
`builder.*`, so those flat names refer to base-export only. The controller
reuses `catalog.manifest.BuildTransfer.complete_end` for the tar trailer.

| Module | Classes and records |
|---|---|
| `builder/settings.py` | Fixed constants: the 11 input pins, the 8 targets, the source revisions and totals, container limits, the bootstrap and closure programs, and the inspect template. |
| `builder/errors.py` | Stdlib only (copied into the image). `BuilderFailure(reason)` (host, code `native_builder_failed`) and `ChildStop(reason)` (in-container, code `native_builder_child_failed`, reasons `plan_invalid`, `input_mismatch`, `step_timeout`, `step_failed`, `backend_closure`, `wheel_unexpected`, `unexpected_failure`). A child stop does not roll back tmpfs work; it is discarded with the container. |
| `builder/models.py` | Strict, frozen Pydantic records: `BuilderBinding` (caller input), `ArtifactPin`, `BuildTarget`, `SourceFile`, `BuilderContainerFacts`, `DerivedImageFacts`, `ChildStep`, `ChildWheel`, `ChildReceipt`, `BuiltWheel` and `BuildReceipt`. |
| `builder/sources.py` | `PathGuard`, `PublicInputs`, `SourceTree` and `TransferArchive`. |
| `builder/controller.py` | `InputFeeder`, `StreamingCommand`, `OutputArchive` and `NativeWheelBuilder`. |
| `builder/child.py` | `BuilderChild`. Stdlib only; runs **only inside the container**, imported from `/in` by the bootstrap. Imports the stdlib-only `ChildStop` from `builder.errors` and uses read-only `INPUT=/in`. |

### Public API

```python
NativeWheelBuilder(binding: BuilderBinding, workspace: Path, popen=subprocess.Popen,
                   clock=time.monotonic, identifier=uuid.uuid4).run() -> BuildReceipt
```

- **The constructor** does no I/O.
- **`BuilderBinding`** takes absolute paths to:
  - the qualified `docker.exe`;
  - the R2 input directory;
  - the native source root (`…/source`) and its `source-manifest.json`;
  - the core source root and its manifest.
- **`workspace`** must be absolute and must not exist.
- **`run()`** is the only effectful call. It never retries.

### `NativeWheelBuilder.run` steps

1. **Workspace** (`workspace_unsafe`/`workspace_exists`): exclusive creation of
   `docker-config/` (empty), `tmp/` and the `scope.json` marker. Linked parents
   refuse. A failure here raises, with no other effect.
2. **Public inputs** (`PublicInputs.verify`, `input_unbound`): the 11 fixed file
   names, sizes and SHA-256 values. Each file is read once. Linked or
   non-regular files refuse, as does any extra `.whl` or `.tar.gz` file. Other
   files, such as acquisition receipts, are ignored and not transferred.
3. **Git exports** (`SourceTree.verify`, `source_unbound`):
   - **Manifest:** strict JSON, no duplicate keys, the exact revision, file
     count and byte total.
   - **Every listed file** has a safe relative POSIX path, mode `100644` or
     `100755` (no symlink `120000`), is a regular non-link non-junction file,
     and has the exact size and SHA-256.
   - **The tree:** a walk that does not follow links must equal the manifest's
     set exactly; an extra file, link or junction refuses.
   - **Native only:** `uv.lock` must have the pinned SHA-256.
   - **Selected for transfer:** native files under `src/sdk/`, `src/lfx/` and
     `src/backend/base/`, and every core file. Their bytes are read once, and
     the verified buffers go straight into the transfer tar.
4. **Build context tar** (`TransferArchive`): written with the stdlib `tarfile` PAX
   writer, using fixed mtime 0, root ownership and mode 0644.
   - **Contents:**
     - `Dockerfile` (context only, never copied, not in `plan.files`);
     - `builder/__init__.py`, `builder/child.py`, `builder/errors.py`, read
       once from the host module directory;
     - `builder/plan.json`: the targets, pins, settings and `files`, the
       SHA-256 of every file copied to `/in` except `plan.json` itself;
     - `builder/backend-requirements.txt`: the 7 backends `==` with
       `--hash=sha256:`;
     - `backend/*.whl` and `sdist/*.tar.gz`;
     - `native/src/...` and `core/...`.
   - **Bound:** 256 MiB.
   - **Receipt:** its SHA-256 is recorded.
5. **Qualification** reuses base-export by **binding to its private methods** on
   a `BaseExport` constructed over the same workspace layout:
   `_verify_client`, `_verify_engine` and `_verify_image`.
   - These check the client SHA `f5de6066…`, the explicit pipe, Docker Desktop
     27.3.1, containerd, overlayfs, the known proxies, no mirrors, and the R0
     image ID and diff IDs.
   - `BaseExport.run`, `_prepare_workspace`, `_create` and `_export` are
     **never** called.
   - **This is a private-API binding:** any change to those methods requires
     re-checking this caller.
   - Qualification runs **before** any build or create.
6. **Image build** (`_build_image`, `image_build_failed`): one `docker build`
   (argv above) through `StreamingCommand`: the context file is fed to stdin,
   stdout+stderr go to the new bounded `logs/image-build.log` (16 MiB, 600 s).
   Non-zero, timeout, overflow or an incomplete feed refuses. The iidfile must
   not pre-exist, must be a regular unlinked file holding exactly
   `sha256:<64 hex>` (optional trailing newline). No retry.
7. **Image inspect** (`DerivedImageFacts`, `image_unbound`): only that ID.
   The inspected `Id` must equal the iidfile ID (no root/config digest
   substitution; if the engine reports a different digest kind, the run
   refuses rather than guessing), `linux/amd64`, no volumes, and `RootFS`
   diff IDs equal to the R0 diff IDs followed by exactly five COPY layers.
8. **Create** exactly one container from the **derived image ID**:
   ```
   create --platform linux/amd64 --pull never --network none --read-only
          --user 65532:65532 --cap-drop ALL --security-opt no-new-privileges
          --pids-limit 64 --memory 2147483648 --memory-swap 2147483648 --cpus 2
          --tmpfs /out:rw,nosuid,nodev,noexec,size=1g,mode=1777
          --workdir / --entrypoint /usr/local/bin/python
          --name <name> --label laomedo.native-builder=<name>
          <derived image ID> -I -B -c <BOOTSTRAP>
   ```
   No `--interactive`. `BOOTSTRAP` inserts `/in` into `sys.path`, imports
   `BuilderChild` from `builder.child` and exits with its `run()` code.
   - There are no ports, devices, socket, host binds, environment or secrets.
   - **Ambiguous output** (non-zero, timeout, malformed ID) gives
     `create_unresolved`. The generated name is kept; nothing is inspected,
     removed or retried.
9. **Inspect** only the returned ID (`BuilderContainerFacts`; the template uses
   the typed `.ID` field, the known Docker 27 fallback fix).
   - **Ownership:** ID, name and own label (`container_unowned`). If ownership
     is not proven, the container is left as an unresolved candidate.
   - **Hardening** (`container_unhardened`):
     - the image ID equals the derived image ID;
     - state `created`, never started;
     - network `none`; no mounts, binds, ports or devices; no added
       capabilities; not privileged;
     - a read-only root; user `65532:65532`; `CapDrop` `ALL`; no-new-privileges;
     - pids 64, memory and swap 2 GiB, 2 CPUs;
     - the exact tmpfs map, workdir `/`, entrypoint and `Cmd`;
     - `OpenStdin` false, `Tty` false.
10. **Run** (`StreamingCommand`): `start --attach <ID>`.
   - **Data flow:** the CLI's stdin is closed immediately (`InputFeeder` with
     no source); the base-export `OutputPump` and `ArchiveSink` stream stdout
     to a new `output.tar.partial` and hash it. stderr is discarded.
   - `InputFeeder` writes through a memoryview loop; a short/no-progress write
     or close failure is a failed feed, and a feed is never reported complete
     unless every byte was accepted.
   - **Bounds:** 512 MiB within 1800 s.
   - **On timeout, overflow or a stream failure:** only the owned CLI process
     is killed, with a bounded wait for it and for the pump (`run_timeout`,
     `output_too_large`, `output_failed` or `stream_unconfirmed`).
   - **What is not proven:** that the container stopped, or that any daemon-side
     state was rolled back.
11. **Output verification** (`OutputArchive`), with a stdlib `tarfile` reader:
   - **Members:** only regular `receipt.json`, `wheels/<name>.whl` and
     `logs/<step>.log`, with no duplicates, links, extended headers or unsafe
     names, and a complete zero trailer (`BuildTransfer.complete_end`).
   - **Per-member bounds before reading:** receipt 256 KiB, wheel 128 MiB,
     log 64 KiB; plus the 512 MiB whole-output bound.
   - **The child receipt** is strictly validated (`ChildReceipt`).
   - **Exactly the 8 expected wheels,** each with:
     - a whole-file SHA-256 and size matching the receipt;
     - a pure `py3`/`py2.py3-none-any` tag;
     - a zip with safe names and a single `.dist-info`, whose `METADATA` Name
       and Version and `WHEEL` `Root-Is-Purelib: true` match.
12. **Persist:** `wheels/*.whl`, `logs/child-*.log` and `child-receipt.json` are
    written exclusively. A wheel is only ever written after verification.
13. **Cleanup:** `rm --force <ID>`, only for the proven owned container ID;
    `--force` is needed because the container has run. The derived image is
    kept. A cleanup failure gives `cleanup_failed`, and an earlier reason is
    always kept.
14. **`receipt.json`** is written exclusively and last. If that write fails,
    `receipt_write_failed` is raised.

### `BuilderChild` (inside the container)

1. **Check inputs:** every input under `/in` must match `plan.json` hashes
   and the exact file set (`input_mismatch`).
2. **Create the venv:** `python -I -m venv --without-pip /out/venv`.
3. **Install backends:** the official base pip (25.0.1) with
   `--python /out/venv/bin/python`, running
   `install --no-index --no-deps --require-hashes --only-binary=:all: --find-links /in/backend -r …`.
4. **Check backend consistency** with the official base pip's
   `--python /out/venv/bin/python check`, then enumerate installed identities
   with stdlib `importlib.metadata`. The installed set must equal the seven
   backends exactly. There is no custom dependency checker.
5. **Build each target:** copy each source project to `/out/work/<key>`, then run
   `pip --python … wheel --no-deps --no-build-isolation --no-index --find-links /in/backend --wheel-dir /out/wheels <target>`,
   one bounded call per target.
   - Each build must add exactly one wheel with the expected name, version and
     tag (`wheel_unexpected`).
6. **Environment for every subprocess:** fixed and clean: `PATH`,
   `HOME=/out/home`, `TMPDIR=/out/tmp`, `SOURCE_DATE_EPOCH`,
   `PIP_CONFIG_FILE=/dev/null`, no version check, no cache, no input and
   `PYTHONDONTWRITEBYTECODE`. There are no secrets.
   - **Output:** each call's stdout and stderr go to `/out/logs/<step>.log`.
   - **Timeout:** each call has its own; a timeout fails the build with
     `step_timeout`.
7. **stdout carries only** a USTAR tar of `receipt.json`, `wheels/` and
   `logs/` (each log keeps its last 64 KiB).
8. **Exit code:** 0 only for `built`, otherwise 2.
9. **Final dependency check:** the official `python -I -m pip check` belongs to
   the later assembled runtime, after file binding. It is not part of this
   stage, and no custom `sys.path` checker is used.

### Receipts and outcomes

`BuildReceipt.outcome` is `built` only when all of these hold:
- the inputs, sources and engine are verified;
- the derived image is built and bound (`builder_image_id`, `image_bound`);
- the container is owned and hardened;
- exit code 0, with complete output;
- all 8 wheels are verified and persisted;
- `cleanup == "removed"`.

Otherwise the outcome is `failed`, with one fixed reason. The receipt holds
hashes, sizes, booleans, fixed codes, names and versions only. It holds no host
paths, environment values, stderr or daemon JSON.

### Limits (not claimed away)

- **Trust roots:** the Docker client, Desktop, the daemon and the base image are
  trusted. Hash binding of the inputs and sources does not prove builder
  behaviour.
- **Unqualified inspect fields:** the container template is new. In particular
  `NanoCpus`, `PidsLimit`, `MemorySwap` and the `Tmpfs` string are untested
  against Docker 27.3.1, and a mismatch refuses.
- **Possible build failures:** the IBM core `setup.py` imports its own
  `ibm_botocore`, and hatchling or a project may reference files outside the
  copied project directory. Either fails closed; neither is worked around.
- **Manifest binding:** the receipt records each manifest's SHA-256. Revision
  and counts do not authenticate a manifest; binding it to a fixed SHA is the
  coordinator's invocation guard.
- **Derived image ID kind:** whether the containerd-store iidfile and
  `image inspect .Id` report the same digest on Docker 27.3.1 is unobserved;
  a mismatch refuses (`image_unbound`).
- **Fake tests only:** `tests/test_builder/test_host.py` uses fakes and replaces
  input verification and qualification. It is not acceptance.

## Native-wheel candidate acquisition

`acquire.ps1 -Mode NativeWheels` consumes a locked candidate plan instead of
fetching build-backend metadata. It accepts at most 500 wheel files, at most
64 MiB each and 512 MiB total, over the same fixed public HTTPS transport. The
observed target has CPython 3.12.12, glibc 2.36 and 987 pip compatibility tags.
Installed trusted pip 25.0.1 (the target's pip version) and its standard candidate
evaluator prepared 327 locked compatible candidates (360,925,460 bytes); the
four source-only dependencies are built separately. This is prefetch planning,
not final target selection or installation acceptance. The later target pip
report/install must validate the supplied wheelhouse. No package code runs in
acquisition. Existing run directories always refuse.

The child now uses the official base pip `--python /out/venv/bin/python check`
for backend dependency consistency, plus a stdlib enumeration for exact installed
backend identities. It does not implement a replacement dependency checker.
Built wheels are verified through the existing canonical `WheelArchive`,
including RECORD and member hashes; the builder does not maintain a second
wheel validator. Source contexts preserve Git executable bits.
