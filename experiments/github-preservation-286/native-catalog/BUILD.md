# BUILD: independent BuildManifest preparation and the NC-4 cold proof (design)

Status: design. BD-1 to BD-3 and NC-4 source were approved by review `4802` at `4f961914` (source only). No
package acquisition, build, install or native run has occurred for it. The
harness source was approved at `a850943f` (source only). The NC-4 guard (§6)
has not been exercised in a real container. Native execution
stays gated (§7). B1 is decided: in-place, preserving the file name and
FileId, with verified backup and recovery. That grants no inspection, apply
or downtime. Q4 now selects preserving known credentials unchanged in the protected store and refusing unknown or unclassified secrets. Exact native classification is still agent-owned work. The scope is fresh Linux only.

## 1. Goal and rule

`BuildManifest.verify` requires every installed file to match exactly: each
distribution's RECORD set, the `unowned` site-packages files and the
`harness`. The expected side must come from independently verified inputs and
must exist **before** any runtime candidate does. Labels, version strings and
image tags are not file bindings. Two identical builds prove determinism only;
integrity comes only from verified input hashes and the attribution in §3.

## 2. Inputs and their verification

| Input | Status | Trust root |
|---|---|---|
| Native source `fec71dca` (2322 files) | present | Git blob IDs + SHA-256 (`source-manifest.json`) |
| Lock export (`requirements-native.txt` sha `6bb57eb9…`; `uv.lock` `05a1b076…`) | present | frozen offline export receipt; per-line `--hash` values |
| Lock metadata inventory | present (coordinator, packaging 24.2, CPython 3.12.12 / Linux x86_64 marker environment) | 350 logical requirements, 331 active, 19 inactive. No locked wheel for `cuid` 0.4 or `ibm-cos-sdk`, `ibm-cos-sdk-core`, `ibm-cos-sdk-s3transfer` 2.14.3 (sdist only). Wheel counts elsewhere are **not** target compatibility |
| Third-party wheels for the target | missing | each wheel equals one `--hash` of its pinned lock line |
| Native build backend: hatchling 1.27.0 + closure | missing, unhashed | gate G2 |
| Core build backend `setuptools>=68` | missing, unpinned | gate G2: an exact version with hash |
| Core source `fc216dd7` | **present**: `.local/q3-core-source-fc216`, 634 files, 3,561,180 bytes, raw Git blob + SHA-256 verified, every `docker/images.json`-registered input present | source bytes only. No wheel has been built; `DockerBuildPy` still runs only in a future isolated build |
| Base `python:3.12.12-slim-bookworm@sha256:2986c55f…` | digest pinned, no layer data | gate G3 |
| Harness `catalog/**` | tracked | Git blob bytes at the reviewed exp commit |
| Existing image `sha256:8e01905f…` | no provenance | not used |

## 3. Mechanism: a separately controlled clean builder

A **builder** container runs the base image's pinned pip to install the
verified wheelhouse into an isolated output root. The host then **attributes**
every output file. The inventory is fixed before the runtime image exists.

1. **One shared pip argument vector (BD-1).** Selection and installation use
   the same vector `A`:
   `--no-index --find-links /in/wheels --require-hashes --no-deps -r /in/requirements.txt --ignore-installed --root /out/root --no-compile`.

   - Selection is `pip install --dry-run --report /out/report.json A`. Installation is `pip install A`. Those are the **only** differences.
   - `--no-deps` is deliberate: the requirements file (lock export plus workspace and core wheels by name and hash) is the full closure, and selection stays pip's. No bespoke marker, tag or Requires-Dist parsing exists.
   - `--ignore-installed` stops distributions already in the builder (base `pip`, `setuptools`, `wheel`) from causing a "satisfied, skip" that would differ between the report and the tree.
   - **Consistency:** `pip check` runs in a second interpreter invocation whose `sys.path` sees only `/out/root/usr/local/lib/python3.12/site-packages` (`python -I` with an explicit path). It is part of gate G4. Its exact argv is not yet reviewed or executed. A missing or failed check refuses.
   - Whether pip honours every flag combination exactly as stated is a G4 review item, not an assumption.
2. **Output tree.** `/out/root/usr/local/...` has the same relative paths as a
   runtime install. It is transferred as a bounded tar stream (§4).
3. **Host attribution is pure: zip and tar data only, no execution.** Each
   output file must be exactly one of:
   - **W: wheel member (BD-2).** The installed path is the member's scheme destination, taken from pinned pip's own scheme for the immutable target: prefix `/usr/local`, CPython 3.12, not a user install, not a venv. The scheme paths come from the base image's pip/`sysconfig` scheme (`purelib`, `platlib`, `headers`, `scripts`, `data`) recorded in the G4 report, never guessed in host code:
     - root members of a `Root-Is-Purelib: true` wheel go to `purelib`, otherwise to `platlib`
     - `<name>.data/purelib/**` goes to `purelib`, `<name>.data/platlib/**` to `platlib`
     - `<name>.data/headers/**` goes to `headers`, `<name>.data/data/**` to `data` (the prefix)
     - `<name>.data/scripts/**` goes to `scripts`, which is class G when rewritten
     - any other `.data` subdirectory refuses

     Bytes must equal the member, and the member must match its own wheel RECORD row. Rows without a hash are allowed only for `RECORD` itself and for the signature files `RECORD.jws` and `RECORD.p7s`. Signatures are optional and never trusted as identity; when present they are attributed as W members like any other file. A missing or extra member refuses.
   - **G: generated by pinned pip**, from a fixed closed list. G bytes are trusted to the pinned base pip, which is explicit and needs reviewer acceptance (G5):
     - the installed `*.dist-info/RECORD`, `INSTALLER`, `REQUESTED`
     - `scripts/<name>` for a `console_scripts`/`gui_scripts` name in that wheel's `entry_points.txt`
     - a `.data/scripts` member whose only difference is the first line, rewritten from `#!python`

     `direct_url.json` and any `.pyc` refuse.
   - **B: base file.** Equal to the verified base layer data at that path. The data comes from a qualified OCI reader, not from this harness (§5). Base site-packages files are not assumed RECORD-owned or correctly hashed. With no injected base data, the run refuses; `unowned` is never declared empty.
   - **H: harness.** Git blob bytes.

   An unattributed, extra or missing file refuses.
4. **Runtime image (later).** A new reviewed recipe builds FROM the same base
   digest and installs the same wheelhouse with the same vector `A`, minus
   `--root`. Each `RUN` uses `--network=none`, with no secrets and a context
   of exactly the verified files. If the runtime install differs from the
   builder, it refuses.

## 4. Builder and workspace-wheel containers (bounded; future)

**Wheel builds:** sdk, lfx and langflow-base use hatchling; the core uses setuptools with `DockerBuildPy`, which needs the `docker/` inputs now present in the core export. All run `pip wheel --no-deps --no-build-isolation --no-index --find-links /in/backend`. The four sdist-only packages need an explicitly reviewed build closure, or a reviewed smaller native closure (G2/G4). They are never dropped silently.

Hardening:
- a fixed reviewed builder image
- `--network none`, read-only root, non-root uid, `--cap-drop ALL`, `no-new-privileges`, `--pull never`
- no Docker socket and no host state
- **read-only** bind mounts of only the verified inputs
- one bounded tmpfs `/out`
- fixed `SOURCE_DATE_EPOCH`
- inspected before start against the exact expected mounts
- `rm --force` by owned ID

The transfer is a tar of `/out` on stdout, read through the bounded `DockerCommand`. Entries that are non-regular or links, absolute, contain `..`, are duplicates, fall outside the expected names, or exceed the N/B bounds all refuse. The host never executes packages.

## 5. Pure-data source block (BD-3; source approved, unit checked)

Authored after the 4f961914 review approved this block. Full source review `defc79ef` and focused recheck `6b240009` approve the manifest block through `1d80cb85`; MD-1 and MD-3 are resolved. At checkpoint `1d0fdc66` the coordinator ran the then-existing
unit tests on synthetic data; that is code-unit execution, not pip, wheel,
build or native acceptance. Fixes for coordinator findings MDI-1 to MDI-5
(GNU/PAX extended tar headers, file ancestors at any depth, the
`Wheel-Version` grammar, fixture wording, method cohesion) passed the coordinator's 109 synthetic unit tests (zero skips) and pinned Black 26.10.1 check of 12 owned Python files. The subsequent MD-1/MD-3 correction passes 112 synthetic unit tests and is independently source-approved. Per-wheel scheme paths are injected data.
RECORD signature members are attributed as W and must be installed; whether
pip installs them is a G4 item. No Docker builder, orchestration or
`ManifestPreparer` exists, and none may be written until gates G2 to G6 exist.
- **`catalog/models.py`:** `WheelInput(filename, sha256, origin)`, `FileAttribution(set_name, file: FileDigest, source, origin)` and `ManifestReceipt(wheels, attributions, manifest_sha256)`. `FileDigest`, `FileSet` and `BuildManifest` are reused unchanged.
- **`catalog/settings.py`:** tar bounds, the closed G list, allowed transfer-name patterns, and the `.data` scheme keys.
- **`catalog/manifest.py`** (class-only):
  - `WheelArchive`: zip reading and RECORD verification.
  - `BuildTransfer`: bounded tar parsing that refuses links.
  - `InventoryAttribution`: takes the scheme paths and an **injected** base map; missing either refuses.

There is no OCI or base-layer code. The base binding comes from a qualified reader under G3 and G8.

Unit tests use in-memory zips and tars only:
- member or RECORD mismatches
- each `.data` scheme destination
- an unknown `.data` key
- RECORD and signature rows
- an unexplained file, `direct_url.json` and `.pyc`
- a tar link, `..` or oversize
- a missing base map
- console-script attribution

Refusal codes:
- `wheel_hash_mismatch`, `wheel_record_mismatch`
- `wheel_scheme_unknown`
- `transfer_entry_unsafe`, `transfer_too_large`
- `file_unattributed`, `generated_unexpected`, `pyc_unexpected`, `direct_url_unexpected`
- `base_data_missing`

## 6. NC-4 cold proof (source approved; not exercised in a container)

`ProcessQuiescence` runs inside the owned container only. The host first
requires the default private `PidMode` and `HostConfig.Init` absent, `None` or
`False`.

The parent checks, in order:
1. **Before spawning, and again after the child's bounded wait:**
   `getpid() == 1` and `readlink("/proc/self") == "1"`.
2. **Mount proof:** exactly one `/proc` line in a byte-bounded, complete-line `/proc/self/mountinfo`, with:
   - mount root `/` and type `proc`
   - mount flags and optional fields from fixed allowlists
   - superblock options only `rw`/`ro`/`hidepid=0`/`hidepid=off` (absent `hidepid` is accepted; any other value, `subset=`, `gid=` or unknown option refuses)
3. **Listing:** one entry-bounded `scandir("/proc")` whose numeric names are exactly `{"1"}`.

Only then is the receipt read: non-blocking, with a fixed `poll` deadline and
byte bound. Refusal codes:
- guard: `proc_namespace_mismatch`, `proc_visibility_unproven`, `proc_listing_too_large`, `descendant_present`
- receipt: `receipt_timeout`, `receipt_read_failed`, `receipt_too_large`

Nothing is killed, reaped or read from other processes; zombies refuse
safely. Premises: Docker, kernel proc and `pid_namespaces(7)` documentation,
plus no concurrent external actor such as `docker exec`. None of this has been
executed, and no host-wide exclusion is claimed. A process-group kill is not
used: it misses `setsid` descendants and does not wait for their handles to
close.

## 7. Gates before any build or native run

| Gate | Requirement |
|---|---|
| G1 | Independent review of this revised design and of the NC-4 source |
| G2 | Hashes for the hatchling 1.27.0 and setuptools backend closures, and the sdist-only build closure or a reduced reviewed closure |
| G3 | Base OCI manifest and layers acquired by digest in a separately approved step, verified, and read by a qualified reader |
| G4 | The reviewed vector `A`, the requirements file, the scheme/selection report and the isolated `pip check` argv |
| G5 | Reviewer acceptance of class G trust |
| G6 | Core export present, as recorded above. Wheel build still gated by G2/G4 |
| G7 | NC-4 source reviewed, and later evidenced in a real owned container |
| G8 | Base, rootfs and runtime closure bound by bytes (no label waiver) |

B1 and Q4 are decided: in-place with verified backup and recovery; preserve recognized known credentials unchanged in protected identity storage and refuse unknown or unclassified secrets. Exact native schema/field classification, exclusion, custody, journal, fault and durability requirements remain unfinished.

The manifest data block's review returned REVISE for MD-1 (unparsed tar
tail). The correction passes 112 synthetic unit tests with zero skips and the pinned Black check on 12 owned files; focused recheck `6b240009` approves the delta through `1d80cb85`. The `BuildTransfer` end-of-archive rule: total length a multiple of
512, and a zero-only tail of at least two blocks after the last parsed
member.
