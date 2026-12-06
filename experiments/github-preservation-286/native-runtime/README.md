# Expected manifest and COPY-only runtime image (source only, never run)

**Status:** written by the source implementer with Read/Glob/Grep/Edit/Write
only. Nothing was executed. Fake tests are not acceptance. Review is deferred
by the human until results exist.

## Scope

Prepare, **before any runtime candidate exists**:
1. the trusted expected `catalog.models.BuildManifest` (plus a
   `ManifestReceipt` of per-file attributions), from independently verified
   inputs only;
2. a COPY-only runtime build context and, optionally, its derived image.

No container is created, nothing native runs, no bootstrap, migration,
sign-in or `pip check` (that belongs to the later assembled runtime). The
manifest is reproducibility evidence about a builder inventory with pip's
generated files (G) explicitly trusted; it is not an attestation of package
behaviour, and it is not acceptance.

## Inputs (`RuntimeBinding`, all caller-pinned)

| Field | Meaning |
|---|---|
| `client_path` | Absolute qualified `docker.exe`. |
| `install` | The `native_install.models.InstallBinding` used for the install (re-verifies the 335-wheel closure from the pinned documents). |
| `install_workspace`, `install_receipt_sha256` | The successful native-install workspace and its `receipt.json` SHA. |
| `base_archive` | Public base `rootfs.tar`; pinned SHA `5a6ec713…d10e`, exactly 125586944 bytes (settings). |
| `harness_directory`, `harness_files` | The `native-catalog/catalog` directory and `{filename: sha256}` for exactly its 9 tracked `.py` files. |

## Method (`RuntimePreparer`)

1. **Install evidence** (`InstallEvidence`, `install_unbound`):
   - `receipt.json` exact pinned SHA, strict `InstallReceipt`: `installed`,
     `cleanup == removed`, report and schemes verified, and its
     `state_sha256`/`builder_receipt_sha256` equal the given `InstallBinding`.
   - The closure is re-verified with `ClosureInputs.lineage()/wheels()`;
     each wheel's verified bytes become a canonical `WheelArchive`.
   - `output.frame` re-hashed against the receipt; `InstallFrame` →
     child receipt `installed`; `ReportCheck`, `SchemeCheck`;
     `BuildTransfer` gives the regular installed files.
   - `inventory.json` SHA and count equal the receipt, and every entry
     equals the transfer bytes' SHA/size. Nothing is learned from a runtime.
2. **Base sets** (`BaseSets`, `base_unbound`): exact SHA and size re-check of
   a regular unlinked bounded read, then
   `BaseView(data, EngineEffect.qualified_profile())` (the canonical
   restricted parser).
   - The only distribution under `usr/local/lib/python3.12/site-packages`
     must be `pip-25.0.1.dist-info`; any other refuses.
   - pip's `RECORD` (stdlib `csv`) rows are normalized lexically with
     `posixpath` from the site directory (`../../../bin/pip` →
     `usr/local/bin/pip`); every row must stay under `usr/local/`, be unique,
     and name a **regular** BaseView entry. Its digest comes from BaseView.
   - Set `pip==25.0.1`: those paths, prefix-relative. Set `unowned`: every
     other regular site-packages file. Any non-regular site entry refuses.
   - The full BaseView entries are retained on the object for later checks.
3. **Harness** (`HarnessSource`, `harness_unbound`): the directory holds
   exactly the 9 named regular unlinked `.py` files (no `__pycache__`, no
   other entries), each with the caller's SHA. `FileSet("harness")` paths are
   `catalog/<file>`; bytes are kept for the context.
4. **Attribution**: existing
   `InventoryAttribution(schemes, (pip, unowned), harness).attribute(wheels,
   install.files)`; any refusal is `attribution_failed`. Manifest: version 1,
   native `fec71…`, Python `3.12.12`, SQLite `3.40.1`, `entry_points == ()`.
   `expected-manifest.json` and `manifest-receipt.json` are written
   exclusively **before** any image build.
5. **Context** (`RuntimeContext`): stdlib PAX writer, fixed metadata, regular
   files only: `Dockerfile`, `prefix/<path>` for every verified install file,
   `catalog/<file>` for the harness. Dockerfile: `FROM <pinned 2986…>`,
   `COPY prefix /usr/local`, `COPY catalog /opt/native-catalog/catalog`. No RUN,
   `# syntax`, build args, secrets or SSH. Bounds 2 GiB, 400 000 members,
   512 MiB per member.
   - **Mode choice (explicit):** every install file is `0755`, every harness
     file `0644`, owner root. The manifest hashes bytes, not modes. Modes
     are not taken from the install tar (BuildTransfer drops them).
6. **Image** (optional `build_image=True`): composes a `NativeInstall`
   (never `.run()`) for its private `_qualify`, `_build_image` and `_query`,
   with this workspace's `context.tar`. Inspect `.Id` == iidfile, linux/amd64,
   no volumes, R0 diff IDs + exactly 2 layers (`image_unbound`). The image is
   retained; no container is created.

`RuntimeReceipt` records hashes, counts and booleans; `prepared` needs steps
1–5, `built` additionally needs the bound image.

## Imports

Run from `native-runtime/` with `../native-install`, `../build-inputs`,
`../base-export` and `../native-catalog` on `sys.path`. The host imports
installed Pydantic/packaging (and `catalog.models`' production `laomedo`
models); never downloaded package code.

## Gaps

- Nothing run. Real pip RECORD contents (e.g. listed `__pycache__` entries
  being present), the real harness file list and real attribution outcome are
  unobserved; any mismatch refuses rather than adapts.
- The whole base archive (≈120 MiB) and whole output frame (≤ 2 GiB) are read
  into memory once.
- Executable modes are a uniform choice, not proven per file.

Expected manifests now also bind root-relative mapped-file origins from regular/hardlink base entries and verified installed files. Noncanonical base resource names cannot occur in admitted mapping observations; their bytes remain bound by the complete public base archive. Each observed native-child mapping must match this independent map before sealing. Harness membership is the exact caller-pinned tracked file set, with a protocol size bound instead of a historical file count.

The pinned public base pip RECORD retains 411 hashless bytecode references whose cache files were removed. All have verified source files. BaseCacheRecord admits only that exact RECORD SHA and pip namespace, and both preparation and collection omit only missing hashless cache entries with existing regular source. Missing sources, other files, hash-bearing omissions and changed RECORDs refuse. The runtime catalog launcher now proves ID/name/label ownership separately before cleanup and enforces 2 GiB memory, two CPUs and 64 PIDs.
