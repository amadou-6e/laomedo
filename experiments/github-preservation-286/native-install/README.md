# Native offline install over 336 integrated wheels (source only, never run)

Binary result transfer uses `--log-driver none`, verified before start, to avoid
an additional daemon-side JSON copy of the installed archive. The bounded live
attached stream remains the result channel. Earlier receipts do not establish
this added condition; a new real run must exercise it.

## Current profile: integrated native + core pins (336)

The earlier 335-wheel run is point-in-time evidence only; its real
`pip check` found that core `laomedo` (`fc216…`, `pyproject.toml` SHA
`35725143…268b`) requires `PyJWT[crypto]==2.15.1` and `truststore==0.10.4`,
which the native lock (`05a1…41f8`, unchanged) does not provide (it selects
PyJWT 2.13.0). It is **not** claimed to have been dependency-accepted.

The current closure is the union, 328 third-party + 8 built = **336**:
- 326 native-lock wheels (all 327 except PyJWT 2.13.0), `hash_root == native_lock`;
- 2 core-registry wheels (`pyjwt 2.15.1`, `truststore 0.10.4`) whose hashes come
  from official PyPI HTTPS JSON metadata (`acquire.ps1 -Mode CoreOverrides`),
  `hash_root == pypi_https_metadata`, a root distinct from the lock;
- the same 8 built wheels and builder receipt as before.

The coordinator assembles the descriptor `result.json` with
`status == assembled_hash_verified`, `mode == IntegratedWheels`, the native
header (`source_revision`, `lock_sha256`, `plan_sha256`), the core header
(`core_revision == fc216…`, `core_requirements_sha256 == 35725143…`), exactly
the 2 metadata records (`source == https://pypi.org/pypi/<name>/<version>/json`,
64-hex `response_sha256`) and 328 artifacts. Assembly is not a network
acquisition. Metadata labels are lineage; the caller-retained document SHA is
the root. `ClosureWheel.lineage` is the lock SHA for native wheels and
`<core_requirements_sha256>:<response_sha256>` for core-registry wheels. No
core `uv.lock` exists and none is invented. Whether the 336 set passes
`pip check` is decided only by the later assembled runtime.

The sections below describe the current integrated profile.


**Status:** written by the source implementer with Read/Glob/Grep/Edit/Write
only. Nothing was executed: no tests, Docker, pip or package code. The
coordinator runs the fake tests and decides on the real run. Review is
deferred by the human until results exist. Fake tests are not acceptance.

## Scope

One bounded run that lets the **official base pip 25.0.1** select and install
the full frozen closure of 336 wheels inside one owned, hardened, network-less
container whose inputs live in a read-only derived image, then returns the
installed tree to the host as data for the existing
`catalog.manifest.InventoryAttribution`.

- 328 locked binary runtime wheels (native acquisition `result.json`, mode
  `NativeWheels`, lock `05a1b076â€¦41f8`);
- 8 wheels from the successful offline build: 4 built sdist dependencies
  (`cuid`, `ibm-cos-sdk`, `ibm-cos-sdk-core`, `ibm-cos-sdk-s3transfer`), 3
  native workspace projects (`langflow-sdk`, `lfx`, `langflow-base`) and core
  `laomedo`.

Not in scope: the native bootstrap, runtime start, migrations, `pip check`
(it belongs to the later assembled runtime), attribution itself.

## Trust roots (lineage is not authentication)

The caller pins, by host SHA-256, **two independently retained documents**:
the acquisition `result.json` and the builder `receipt.json`; plus the
acquisition `plan_sha256` and both source-manifest SHA-256 values. The
receipts are lineage: they say which files were meant, and the caller's SHA
is the root. Every wheel byte is re-hashed on the host and verified with the
existing `catalog.manifest.WheelArchive` (identity, METADATA, RECORD); no
second wheel parser exists here.

- **State** (`receipt_unbound` on any mismatch): exact pinned SHA; strict
  JSON, no duplicate keys; `status == acquired_hash_verified`,
  `mode == NativeWheels`, `lock_sha256 == 05a1â€¦`, `source_revision == fec71â€¦`,
  `plan_sha256 ==` pinned, `package_execution == false`; exactly 328
  artifacts, each `hash_root == native_lock`, safe `.whl` filename, 64-hex
  SHA, size.
- **Builder receipt:** exact pinned SHA; validated by the existing
  `builder.models.BuildReceipt` (strict); `outcome == built`, no reason,
  `cleanup == removed`, 8 wheels; manifest SHAs equal the pinned ones;
  source identities: sdists by their pinned sdist SHA, sources
  `fec71â€¦:native/src/...` or `fc216â€¦:core`.
- **Files** (`input_unbound`): each acquisition directory `.whl` set equals
  exactly the 328 names; each built directory `.whl` set equals the 8 names;
  regular, unlinked, exact size/SHA; then `WheelArchive` (`wheel_invalid`).
- **Closure** (`closure_invalid`): 336 distinct filenames and 336 distinct
  canonical names (328 + 8; any overlap refuses); `WheelArchive` name/version
  equal the lineage name/version.
- **Requirements** are constructed once: `name==version --hash=sha256:<wheel
  SHA>` per wheel. This **replaces** the lock's source-only hashes for the 4
  sdists with their built-wheel hash; lineage keeps the sdist SHA.

## Objects

| Module | Contents |
|---|---|
| `native_install/settings.py` | Fixed identities, counts, container limits, Dockerfile, bootstrap, templates, frame, bounds. |
| `native_install/errors.py` | Stdlib only (copied into the image): `InstallFailure` (host, code `native_install_failed`) and `InstallChildStop` (child, code `native_install_child_failed`). |
| `native_install/models.py` | Strict Pydantic: `InstallBinding`, `LockedArtifact`, `AcquisitionState`, `ClosureWheel`, `InstallContainerFacts`, `InstallImageFacts`, `ChildStep`, `ChildReceipt`, `InstallReceipt`. |
| `native_install/inputs.py` | `ClosureInputs` (lineage + file verification â†’ closure), `InstallContext` (COPY-only build context writer). |
| `native_install/output.py` | `InstallFrame` (fixed wrapper), `ReportCheck` (pip report), `SchemeCheck`. |
| `native_install/controller.py` | `NativeInstall`. |
| `native_install/child.py` | `InstallChild` (stdlib; runs only in the container from `/in`). |

Imports: run from `native-install/` with `../build-inputs`, `../base-export`
and `../native-catalog` on `sys.path`. Reused, not duplicated:
`builder.controller.StreamingCommand`/`InputFeeder`, `builder.sources.PathGuard`,
`builder.models.BuildReceipt`/`BuilderContainerFacts`/`DerivedImageFacts`
(subclassed for this stage's limits), base-export `BaseExport` private
qualification (`_verify_client`, `_verify_engine`, `_verify_image`,
`_single_line`) and `DockerClient`, `catalog.manifest.WheelArchive`,
`BuildTransfer`. Host imports only installed Pydantic/packaging; downloaded
package code is never imported on the host.

## Public API

```python
NativeInstall(binding: InstallBinding, workspace: Path, popen=subprocess.Popen,
              clock=time.monotonic, identifier=uuid.uuid4).run() -> InstallReceipt
```

Constructor: no I/O. `workspace` must be absolute and new (a failed prior
scope is never overwritten). `run()` is the only effect and never retries.

## `run()` steps and outcomes

1. Workspace: exclusive `docker-config/`, `tmp/`, `logs/`, `scope.json`.
2. `ClosureInputs.verify` (above) â†’ 336 `ClosureWheel` + requirements.
3. `InstallContext`: one new PAX tar (fixed metadata, â‰¤ 1.5 GiB):
   `Dockerfile` (context only), `native_install/{__init__,child,errors}.py`,
   `requirements.txt`, `wheels/*.whl`, `plan.json` (`files` = SHA of every
   copied file except itself; wheel list; scheme names; step timeout).
   Wheels are read, verified and written one at a time.
4. Qualification via base-export privates (before any build).
5. `docker build --platform linux/amd64 --network none --pull=false
   --iidfile <new> -`, context on stdin, no `--progress` (the isolated empty
   config uses the legacy builder). Dockerfile: `FROM <pinned 2986â€¦>` then
   only `COPY native_install`, `COPY wheels`, `COPY requirements.txt`,
   `COPY plan.json` into `/in`. No RUN, `# syntax`, build args, secrets, SSH.
   Log bounded (16 MiB) to `logs/image-build.log`, 900 s.
6. Inspect the iidfile ID: same `Id`, linux/amd64, no volumes, R0 diff IDs
   + exactly 4 layers (`image_unbound`).
7. Create from the derived ID: `--read-only --user 65532:65532 --network none
   --cap-drop ALL --security-opt no-new-privileges --pids-limit 64 --cpus 2
   --memory 4GiB --memory-swap 4GiB --tmpfs /out:rw,nosuid,nodev,noexec,size=3g,mode=1777
   --workdir / --entrypoint /usr/local/bin/python`, label/name, `-I -B -c
   BOOTSTRAP`. No stdin, ports, mounts, devices, env.
8. Inspect (`.Id` template on this daemon) ownership, then every isolation
   fact, before start. Unowned is never removed.
9. `start --attach`; stdout to `output.frame.partial` (â‰¤ 2 GiB + 16 MiB,
   1800 s); stdin closed at once.
10. `InstallFrame`: magic, then length-prefixed `receipt.json`,
    `schemes.json`, `logs.json` (each â‰¤ 4 MiB), then the install tar to EOF,
    parsed only by `BuildTransfer(kind="install")` (2 GiB, 400 000 entries,
    512 MiB/member, regular files only, no links/specials/duplicates).
11. Child receipt strict; exit 0 and `built` required (`child_failed`).
12. `ReportCheck`: pip report `version == "1"`, `pip_version == "25.0.1"`,
    exactly 336 items; each `download_info.url == file:///in/wheels/<file>`,
    `archive_info.hashes.sha256` = verified SHA, metadata name/version equal,
    `requested`, not `is_direct` (`report_invalid`).
13. `SchemeCheck`: per wheel name `purelib == platlib ==
    lib/python3.12/site-packages`, `scripts == bin`, `data == ""`, `headers`
    under `include/python3.12/` (`scheme_invalid`); re-keyed by filename.
14. Inventory: no `.pyc`, `__pycache__` or `direct_url.json`
    (`output_invalid`). Persist exclusively `report.json`, `schemes.json`
    (by filename), `inventory.json` (path â†’ SHA, size), `closure.json`,
    child receipt and logs. The installed tree is never written as files.
15. Cleanup `rm --force` only the proven owned container ID; the derived
    image is retained. `receipt.json` last.

`built` requires every proof above and `cleanup == removed`; otherwise
`failed` with one fixed reason (`InstallFailure.reasons`).

## Child (inside the container)

Verifies `/in` equals `plan.files` by SHA; creates fresh `/out/{home,tmp,logs,root}`;
clean env (`HOME`, `TMPDIR`, `LANG=C.UTF-8`, `PIP_CONFIG_FILE=/dev/null`,
`PIP_NO_INPUT`, `PIP_NO_INDEX`, `PIP_NO_CACHE_DIR`,
`PIP_DISABLE_PIP_VERSION_CHECK`, `PYTHONDONTWRITEBYTECODE`). Shared argv A =
`--no-index --find-links /in/wheels --require-hashes --no-deps -r
/in/requirements.txt --ignore-installed --root /out/root --no-compile`.
Steps: `select` = `pip install --dry-run --report /out/report.json A`;
`install` = `pip install A`; `schemes` = pip's own
`pip._internal.locations.get_scheme(name)` per wheel name, prefix-relative to
`/usr/local`. No custom dependency check. Tree: only regular files under
`/out/root/usr/local`, PAX (local path only)-encodable names, no symlinks/specials, pyc or
`direct_url.json` (`tree_unexpected`). Output frame as above; logs keep a
64 KiB tail. A stop does not roll back tmpfs work.

## Gaps (not claimed)

- Nothing run. The pip report field set, `get_scheme` headers value and PAX (local path only)
  name lengths of 336 real wheels are unobserved.
- Whether every real wheel passes `WheelArchive` bounds is unobserved.
- Host memory: the whole output (â‰¤ 2 GiB) is read once for `BuildTransfer`.
- The builder receipt is validated with the current `builder.models`; a
  schema drift from the run that produced it refuses (`receipt_unbound`).
- `docker build` trusts Docker Desktop's builder; checked only after the fact.
