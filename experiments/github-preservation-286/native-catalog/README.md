# Native catalog harness (Q3, exp only)

**Status:** source approved at `a850943f` by focused recheck `0004f07c` after
full source and test reviews at `847268a9`. NC-1, NC-7 and TG-1 are resolved.
This is source approval only: native execution remains gated by the cold-handle
proof (NC-4), independent build/base/runtime provenance and the hashed build inputs
listed below. The NC-4 guard source was approved by review `4802` (source
only; never run in a container). The manifest data block is source-approved: full review `defc79ef` covers `4f961914`→`65e91a0f`, and focused recheck `6b240009` approves `65e91a0f`→`1d80cb85`, resolving MD-1 and MD-3 (see "Manifest data block").
The coordinator ran 86 unit tests using fakes and owned in-memory
SQLite after the corrections: all pass, with no skips. These include exporter,
child receipt and cold-file coverage for TG-1. Pinned Black format/check passes for all 10 owned Python
files. No Docker, native import, SQLite bootstrap or build has run. Design
approval 8ab636f2 covers authoring only. Building or running requires the
coordinator's own source inspection and an independent source review first.
B1 is decided: the owner allows an in-place design that preserves the file
name and FileId, with verified backup and recovery. That decision grants no
personal inspection, apply or downtime, and exclusion, custody, journal, fault
and durability requirements still apply. Q4 is decided: preserve recognized known credentials unchanged in the protected identity database, while unknown or unclassified secret data still blocks preservation. Exact native schema/field classification and its provenance remain unimplemented; the owner decision does not supply that evidence. This is not a production loader,
caller, CLI, journal change or preservation authority.

Pinned inputs: native `fec71dca`, reviewed production core `fc216dd7`
(`maintenance/{models,inspection,settings,errors}.py`), design
`catalog-design/README.md`, review 8ab636f2 (CD-1..CD-6).

## Native field evidence

[`FIELDS.md`](FIELDS.md) records the source-bound credential candidates and the
complete authorization-reference gate inventory. Recheck `a6faef86` approves
the gate inventory only. Encoding review `cf0bc731` and focused recheck
`049be0b9` approve the corrected source facts through `b0086baa`, resolving FE-1
and FE-4, while explicitly leaving source coverage, schema binding and actual
field admission incomplete. These notes add no executable classifier or caller.

## Boundary

Collects the exact `sqlite_schema` + FK inventory of a **fresh Linux native
installation** produced by the pinned native `initialize_database()` inside a
fresh hardened container, and seals it only when two independent candidates and
the trusted build manifest agree. It never reads a personal installation, host
credentials or row values. A sealed artifact means "DDL collected", nothing
more: no Windows equivalence, no upgraded-history coverage, no secret absence,
no classification (seeded tables still require explicit schema-bound classification; the owner selected preservation of known credentials).

## Modules and objects (class-only; `__init__.py` empty)

| File | Objects | Role |
|---|---|---|
| `catalog/settings.py` | constants | fixed paths, URLs, budgets, container flags, child environment |
| `catalog/errors.py` | `CatalogPhase`, `CatalogFailure` | fixed phase/code failure, no diagnostics |
| `catalog/models.py` | `FileDigest`, `FileSet`, `BuildManifest`, `SidecarObservation`, `ColdState`, `NativeReceipt`, `CatalogCandidate`, `CandidateEnvelope`, `SealedCatalog`, `VariantOutcome` | strict frozen records; reuse core `CatalogObject`, `CatalogForeignKey`, `TableCount`, `InspectionRefusal` |
| `catalog/native.py` | `NativeBootstrapChild` | **only** module importing native code; runs as a child process inside the container |
| `catalog/bootstrap.py` | `StdoutGuard`, `FileSetCollector`, `SchemaExporter`, `NativeCatalogBootstrap` | container parent: FD capture, child spawn, cold state, stdlib export, installed-file binding |
| `catalog/variants.py` | `CatalogVariantDriver` | container: sealed artifact on stdin, baseline equality, cold copy, one mutation, reviewed core |
| `catalog/coordinator.py` | `FixedArgumentParser`, `DockerCommand`, `DockerCli`, `OwnedContainer`, `CatalogCoordinator` | host: fixed-code CLI parsing, streamed bounded docker CLI processes, owned hardened containers, exit-status checks, candidate comparison, binding check, sealing |

### Call shapes (implemented)

- Container image entry (fixed): `python -E -s -c <BOOT> catalog.bootstrap` or
  `... catalog.variants <variant>`; `BOOT` inserts `/opt/native-catalog` into
  `sys.path` and runs the module. The parent spawns `... catalog.native` itself
  with an exact environment. Non-Linux or non-65532 execution refuses before any
  native import.
- Host: `python -m catalog.coordinator seal --image sha256:<id> --manifest
  <trusted.json> --output <artifact.json>` and `python -m catalog.coordinator
  variant --image sha256:<id> --manifest <trusted.json> --sealed
  <artifact.json> --variant <name>`. No shell, fixed `docker` argv, bounded
  output and timeouts, no retry or replay. Invalid arguments print only
  `{"phase":"environment","code":"arguments_invalid"}` (exit 1); argv text,
  paths and parser messages are never printed.

## Contracts

1. **Output (CD-3):** after the Linux/uid-65532 check and before any native
   import or native/SQLite write, the parent `dup`s fd 1 to a saved descriptor
   and `dup2`s a tmpfs capture file over fds 1/2. Module-load imports of the
   stdlib, Pydantic, the production core models and the harness run **before**
   the guard; they make no native call and read no credentials, and an import
   failure yields no envelope, which the host refuses. No earlier third-party
   guard is claimed. The single JSON envelope (candidate or fixed failure) is written only to
   the saved descriptor. The child's fds 1/2 are capture files; its receipt goes
   over an inherited pipe. Write volume is bounded by the tmpfs size, the
   coordinator's timeout and output limit; logs, keys, DB bytes and messages are
   never exported.
2. **Native child:** exact environment (no inherited variables, image `ENV`
   included) is set by the parent and re-validated by the child before native
   imports; `/run/fc/{db,config,home,cwd,capture}` are created fresh. It imports
   `lfx.log.logger` (which self-configures at CRITICAL on import), then calls the
   public `configure(log_level="DEBUG", log_env="container_json",
   output_file=<capture>, cache=False)` before any service exists. It verifies
   the entry-point set, obtains services through native getters, asserts exact
   `DatabaseService` type, lfx getter returns the same object, exact async URL
   `sqlite+aiosqlite:////run/fc/db/langflow.db` (CD-2: produced by native
   `_sanitize_database_url`; Alembic receives it and `env.py` runs its async
   loop; no sync conversion is invented) and config dir, then awaits native
   `initialize_database()` (metadata creation then migrations; no fix,
   downgrade or recovery). It then checks heads via native
   `get_current_alembic_heads`, an independent `alembic check`, and that every
   `SQLModel.metadata` table exists, scans its own capture for fixed swallow
   markers, and **exits**. Child exit (not best-effort teardown) is the
   cold-handle mechanism inside one fresh container; it proves nothing about
   host writers or personal preservation.
   **NC-4 quiescence guard (authored, unreviewed, not run in a real container):** before
   spawning, the parent requires `getpid() == 1` and `readlink("/proc/self")
   == "1"`. After the child's bounded wait, and **before any receipt read**,
   `ProcessQuiescence` checks, in order:
   1. the same namespace proof;
   2. exactly one `/proc` line in `/proc/self/mountinfo`, read with a byte
      bound and complete lines only: whole-filesystem root, type `proc`,
      mount flags and optional fields from fixed allowlists, superblock
      options only `rw`/`ro`/`hidepid=0`/`hidepid=off` (absent `hidepid` is
      fine; any other value, `subset=`, `gid=` or unknown option refuses);
   3. one bounded `scandir("/proc")` whose numeric names are exactly `{"1"}`.

   It reads no process content or descriptors and exports no IDs or paths;
   failures are fixed `cold_state` codes. Zombies refuse; nothing is killed
   or reaped. The receipt is then read non-blocking with a fixed `poll`
   deadline and byte bound. The host refuses `HostConfig.Init` true.
   Premise, not proof: no other actor (for example `docker exec`) injects a
   process into the owned container. No host-wide exclusion is claimed.
3. **Cold state (CD-4):** after child exit and before any stdlib open, record
   `-wal`/`-shm`/`-journal` presence/size and header bytes 18/19. A non-empty
   or unreadable WAL or any journal refuses; nothing is deleted. Sidecars are
   recorded again after the stdlib `mode=ro` export.
4. **Export:** `sqlite_schema` rows (outer-strip only, validated through core
   `CatalogObject`), ordered FK tuples, `integrity_check` = ok, empty
   `foreign_key_check`, version row exactly `386662af02e9`, AUTOINCREMENT
   tables, per-table counts and `seeded_tables` (populated tables other than
   `alembic_version`). Counts are never a secret-absence proof.
5. **Binding (CD-1):** after the last native/core operation, collect **every
   installed file** of every distribution (full `RECORD`, including resources,
   `alembic/versions`, dist-info and compiled files), every site-packages file
   not owned by a `RECORD` (reported as the `unowned` set), and the harness
   files. Paths are package-relative; symlinks, absolute or `..` paths, and
   files outside the root refuse. The host compares these sets exactly against
   an **independently supplied** `BuildManifest`; missing, extra, unmapped or
   mismatched files refuse. The coordinator verifies the supplied **derived**
   image ID, not its base ancestry. This harness does **not** bind the standard
   library, interpreter or SQLite runtime files. Independently verified base
   and runtime identity are an explicit external manifest/provenance gate
   before any build or run; version strings alone do not satisfy it. Loaded
   modules are not used as proof. Provenance is reproducibility, not
   authentication.
6. **Containers:** exact image ID; `docker create` with `--network none
   --read-only --user 65532:65532 --cap-drop ALL --security-opt
   no-new-privileges --tmpfs /run/fc:<bounded>`, no ports, binds, volumes or
   socket, explicit environment; the created container is **inspected and
   verified before start**; only that owned container is removed. An ambiguous
   create/start/wait is reported and never retried.
   **Host process bound:** each docker CLI call is a `DockerCommand`: `Popen`
   with stdin/stdout pipes and stderr discarded, a feeder thread and a reader
   thread. The reader stores at most `MAX_ENVELOPE_BYTES` and stops at the
   first chunk that would exceed it. The caller waits only on events and
   `wait` with the remaining wall-clock budget (60 s per command, 900 s for
   `start`), never on an unbounded join or `communicate`. Timeout, overflow
   or a read error kills only that CLI process (bounded wait) and refuses
   with `docker_timeout`, `docker_output_too_large` or `docker_output_failed`.
   A short or broken stdin refuses with `docker_stdin_failed` even if the exit
   is 0. A missing client gives `docker_unavailable`. After any verify or
   start failure the owned container is removed with `rm --force`. If that
   removal also fails, the result is `cleanup_failed_after_failure`, never
   success.
   **Exit status:** a candidate or variant outcome counts only with exit 0. A
   valid failure envelope keeps its fixed phase/code only with exit 1. Every
   other pairing refuses: `exit_status_mismatch`, `container_exit_invalid`
   for unparsable output with exit ∉ {0,1}, otherwise `envelope_invalid`.
7. **Sealing:** two candidates from two fresh containers must be byte-equal on
   objects, FKs, AUTOINCREMENT, counts, seeded tables, cold state, file sets,
   entry points and runtime versions, and match the manifest; then
   `SealedCatalog(complete=True)` is written. Otherwise nothing is written.
8. **Variants:** inject the previously sealed artifact over stdin; the fresh
   baseline must equal it before anything is copied; after a cold check the DB
   is copied within tmpfs, the copy is set to `journal_mode=DELETE` (copy only,
   so a read-only open needs no shared-memory file), one mutation is applied,
   and the reviewed core inspects the copy with `classified_tables` empty and
   production memberships. Implemented mutations: `baseline`, `extra_view`,
   `altered_ddl`, `version_wrong`, `version_extra`, `version_missing`,
   `corrupt_page` (CD-5: the only non-SQL mutation, one bounded byte write at a
   fixed offset in the copy). Only the code is emitted. When the sealed
   artifact has `seeded_tables`, `baseline` still copies and inspects: the host
   requires `secret_configuration_unclassified` or `unsupported_populated_table`.
   Those refusals establish that earlier schema, FK, integrity, version and
   project-auth checks passed, without waiving classification. An empty baseline
   must be `admitted`.

## Manifest data block (source approved; no native acceptance)

Status: the NC-4 guard source is approved (review `4802`). The independent
review of this block (`4f961914`→`65e91a0f`) found MDI-1 to MDI-5 fixed and
returned **REVISE** for one defect, MD-1. Focused recheck `6b240009` approves the correction at `1d80cb85`, resolving MD-1 and the optional MD-3 mutability finding for source, security, specification, tests and the selected standards.

**MD-1 (resolved by focused review at `1d80cb85`).** In CPython 3.12, `TarFile.next()`
treats a zero, empty, truncated or invalid header after offset 0 as the
normal end and stops quietly. The coordinator confirmed four in-memory
counterexamples that were accepted at `65e91a0f`:
- the stream cut at 1024 bytes, with no end marker;
- cut at 1536 bytes, with one zero block;
- the raw stream plus a trailing `X`;
- the first 1024 bytes followed by an invalid 512-byte header.

The fix relies on pinned CPython 3.12 behaviour: after iteration, `archive.offset` points to the first header `next()` did not parse. The unparsed tail starts there.
`BuildTransfer` now refuses with `transfer_entry_unsafe` unless:
- the total length is a multiple of 512;
- the offset is within the data;
- the tail is at least two 512-byte blocks;
- the tail is entirely zero.

Ordinary USTAR with longer zero padding still passes. A concatenated second
archive, a partial second header, and non-zero bytes before or after the
padding all refuse. No manual header parser is added.

**Optional findings:**

| ID | Disposition |
|---|---|
| MD-3 | Done: `InventoryAttribution` keeps a read-only snapshot of the injected schemes, and `WheelArchive.members`/`.scripts` are read-only `MappingProxyType` views. This guards against later caller edits to dicts, not against a trusted caller replacing attributes. |
| MD-2 | Pinned-pip trust for generated bytes stays gate G4/G8. |
| MD-4 | Sealer semantic binding stays a future sealer-review gate. |
| MD-5 | The duplicated wheel-name pattern is deferred. |
| MD-6 | The extra coverage is deferred. |

At checkpoint `1d0fdc66` the coordinator ran
the 105 then-existing unit tests (all passed) and pinned Black. That was code
unit execution on synthetic data only, not real pip, wheel, build or native
acceptance.

The coordinator then found four in-memory counterexamples, MDI-1 to MDI-3,
which were accepted when they should have refused:

| Finding | Counterexample | Authored fix |
|---|---|---|
| MDI-1 | a GNU long-name tar member | refuse any member whose public `TarInfo.offset_data` is not `offset + BLOCKSIZE`, which reveals a consumed GNU or PAX extended header |
| MDI-2 | deep file ancestors such as files `a` and `a/b/c`, in both zip and tar | one shared ancestor check at every depth, for zip and tar entries and for injected base paths together with expected installed paths |
| MDI-3 | `Wheel-Version: 1.bogus` | ASCII `<major>.<minor>` grammar, major 1 only, any decimal minor |

The coordinator checked these fixes and their regression tests at `65e91a0f`: **109 unit tests passed**, with zero skips, using only in-memory synthetic archives and fake boundaries. Pinned Black 26.10.1 and the no-cache formatting check passed on all 12 owned Python files. That run covered the prior revision only. After the MD-1 and MD-3 corrections, the coordinator ran all **112 unit tests**: all passed, with zero skips, in 0.234s. Pinned Black format and no-cache check passed on the 12 owned files. These checks remain synthetic data and fake boundaries; no real artifacts, builds, containers or private integration were exercised. Test fixtures are hand-authored
synthetic data shaped like a qualified builder's output, not observed pip
behaviour. It only parses data passed in as bytes or as
typed objects: it opens no paths, fetches nothing, executes nothing, writes no
files, and has no orchestration, OCI reading or runtime binding. It depends on
the existing `packaging` 24.2 (`packaging.utils.parse_wheel_filename`,
`canonicalize_name`, `packaging.version.Version`); nothing is installed.

Initial unit verification passes 105 tests using synthetic archives, fakes and
owned in-memory SQLite. Coordinator counterexamples exposed unresolved GNU-tar,
deep file-parent collision and wheel-version grammar gaps; these must be fixed
before independent review. This checkpoint is incomplete and is not evidence
that real pip output or native artifacts are accepted.

| Object | Call shape | Outcome |
|---|---|---|
| `models.WheelInput` | strict record: `filename`, `sha256`, `origin` (`lock`/`built`) | the whole-file trust root of one wheel |
| `models.FileAttribution` | strict record: `set_name`, `file: FileDigest`, `source` (`wheel`/`generated`/`base`/`harness`), `origin`; `FileAttribution.file_sets(attributions, names)` | one expected file and its provenance; a deterministic projection to the existing `FileSet` records |
| `models.ManifestReceipt` | strict record: `wheels`, `attributions`, `manifest_sha256`; `.file_sets(names)` | a provenance record for a future sealer (nothing constructs it yet) |
| `manifest.WheelArchive` | `WheelArchive(data: bytes, wheel: WheelInput)` | checks the whole-file SHA **before** parsing, then a bounded zip parse, a single `.dist-info` identity matching the filename, `WHEEL`, `METADATA` and full RECORD closure with streamed member hashes; otherwise `CatalogFailure(binding, code)` |
| `manifest.BuildTransfer` | `BuildTransfer(data: bytes, kind: "wheels" \| "install")`, exposing `.files` and `.report` | bounded in-memory plain tar parse. `wheels` accepts only top-level `*.whl` names. `install` accepts `report.json` and files under `root/usr/local/`, keyed relative to the prefix |
| `manifest.InventoryAttribution` | `InventoryAttribution(schemes, base, harness).attribute(wheels, inventory)` returning `(FileSets, FileAttributions)` | classifies every builder file as W/G, adds the injected base and harness sets, and refuses anything left over |

Boundaries and limits:
- The installed inventory, scheme paths, base sets and harness set are
  **injected data**. This code cannot prove that they came from a
  verified clean builder, a qualified OCI reader or Git; that receipt proof is
  missing and remains gated (G3/G4/G8).
- Class G (installed RECORD/INSTALLER/REQUESTED, console scripts named in
  `entry_points.txt`, and `#!python` first-line rewrites) is trusted to the
  pinned pip. That trust is explicit; it does not establish identity or
  ownership.
- Fixed budgets in `settings.py` are refusal bounds. They are not a claim
  that the full 331-package closure fits.
- Unsupported, and therefore refused: RECORD hash algorithms other than
  sha256, encrypted or non-stored/deflated zip members, PAX/GNU extended tar
  headers (detected through the public `TarInfo` offsets), tar links and
  special files, any file that is also an ancestor of another entry, and paths
  outside the `FileDigest` character set.
- Still open: whether pip actually installs RECORD signature members (G4).

## Base view reader (source approved; no real-image acceptance)

Status: the BASE.md design was approved by recheck `d836b374`
(`995b28`→`495ada6`). That approval covers the design and authoring of this
block only, **not this code**. The coordinator inspected the full new source/test delta and ran 123 unit tests on synthetic in-memory archives and existing fake boundaries: all passed, with zero skips, in 0.265s. Pinned Black 26.10.1 format and no-cache check pass on 13 owned Python files. Initial source review `8a293315` approves `495ada6b..c27bd295` for source/security/spec/tests and selected standards. The coordinator then consolidated the identical path rule under `FileDigest.canonical`, bounded the zero-trailer scan to chunks, and added coverage for non-UTF-8 targets and sparse headers. These refinements pass 124 synthetic unit checks with zero skips (0.263s) and pinned Black on 13 owned files; focused recheck `2a46fe88` approves `c27bd295..e7299f7f` for source/security/spec/tests and selected standards, closing BV-1 to BV-4. No
real archive, image or resource request (R0/R1/R2) exists. B1 and Q4 are
settled, but native field classification is not complete, and no personal
apply is allowed.

| Object | Call shape | Outcome |
|---|---|---|
| `models.RuntimeEntry` | strict frozen record: `path`, `kind` (`regular`/`symlink`/`hardlink`), `sha256`, `link_target` | one root-relative runtime entry. The model owns the kind/field closure: regular has a sha and no target; symlink has a target string and no sha; hardlink has a canonical target and the target's resolved sha. `FileDigest` is unchanged |
| `manifest.BaseView` | `BaseView(data: bytes)`, exposing `.entries` (a sorted unique tuple of `RuntimeEntry`) | bounded in-memory parse of one plain USTAR root-filesystem archive, or `CatalogFailure(binding, code)` |

**`BaseView` rules:**
- **Archive shape:**
  - Plain USTAR only. PAX headers (global or per member) and a consumed GNU/PAX header (detected through the public offsets, as in MDI-1) refuse.
  - The same complete zero end-of-archive rule as `BuildTransfer`. It is shared through `BuildTransfer.complete_end`, so `BuildTransfer` keeps its behaviour and codes.
- **Names:**
  - Root-relative and canonical: no leading `/`, no empty, `.` or `..` segment, no backslash or NUL, and only the `FileDigest` character set. Directory trailing slashes are removed by `tarfile`; a name that is still empty refuses.
  - Duplicates, whiteouts (`.wh.` basename), and any non-directory entry that is an ancestor of another entry, at any depth, all refuse.
- **Entry types:**
  - Directories are recorded, not emitted.
  - Regular files are stream-hashed in bounded chunks; no bytes are retained.
  - Symlinks are recorded with their target string as data. Absolute or relative targets are allowed, are never followed or normalized, and must not be empty or contain NUL.
  - Hardlinks are recorded with a canonical target. The target must be a **regular** file in the same complete archive, and its hash is copied. Chains, cycles, missing targets and non-regular targets refuse (the conservative regular-target-only rule).
  - Devices, FIFOs, sparse and continuation entries refuse.
- **Engine-managed paths:** `.dockerenv`, `etc/hosts`, `etc/hostname` and `etc/resolv.conf` refuse with `base_injected_path_unexplained`, because the reviewed allowlist starts empty. The reader cannot infer other engine injections from tar bytes. Whether an inventory is complete, and where it came from (M6, R1), remain external gates.
- **Codes** (new, base-only):
  - `base_read_too_large`: total, count or member bounds.
  - `base_entry_unsafe`: shape, names, types and links.
  - `base_injected_path_unexplained`.

  `BuildTransfer` keeps `transfer_*`.
- **Not done:** no extraction, path opens, Docker, `FileSet`/`InventoryAttribution` binding, collector extension or orchestration. The bounds in `settings.py` (a 1 GiB total, among others) are proposals, not proven by sizing.

Tests: `tests/test_base_view.py`, synthetic in-memory stdlib tars only, included in the 123 passing unit checks. The coordinator also fixed parser/model exception rendering: refusals suppress diagnostic context in public tracebacks. Python may retain interpreter exception context internally; no raw exception is serialized by the fixed phase/code protocol. These are unit checks, not real image, Docker, native bootstrap or migration acceptance.

## Not implemented (explicit)

- No build or native execution is permitted before independent source review
  and the coordinator's own inspection of these corrections.
- The NC-4 guard source is authored but unreviewed; its unit tests use fakes. Its
  procfs, mountinfo and PID-namespace premises come from documentation, not
  from a run.
- The streamed host bound is exercised only with fake processes/streams; real
  docker CLI pipe behaviour, kill semantics and `--attach` exit propagation
  are unverified.
- **Image provenance:** an existing native base image ID has not been verified
  against Git/lock provenance; it remains a fail-closed input.
- **Manifest preparation:** no tool here builds the trusted `BuildManifest`
  from clean exports, wheels and the build mapping for generated native files.
  No manifest or image exists; the coordinator refuses without one.
- **FK/auth/unsupported-table variants:** they need reviewed, edge-specific
  literal rows for columns not yet known; not authored, not waived.
- **Docker build:** `Dockerfile.catalog` is a definition only; the hash-pinned
  core wheel requirements file and the clean build context are not assembled.
  The native base image installs `hatchling==1.27.0` without a hash; that
  build-only gap must be closed or explicitly accepted in the manifest review.
- Whether production `OPERATIONAL_TABLES`/`IDENTITY_TABLES` import cleanly with
  `--no-deps` inside the native image is unverified; a failure refuses.

## Tests

`tests/test_catalog.py` (unit tests, fakes and owned in-memory SQLite): strict models, binding
missing/extra/hash/traversal, candidate comparison and no-seal, failure
envelopes, exact Docker argv/hardening verification, owned cleanup and no
replay, the start exit-status matrix, streamed bounds (overflow, timeout,
unexited process, broken stdin, missing client) with fake `Popen`/streams,
and fixed-code CLI argument errors. They import the production core package
and must run with it on the path. Hand-written in-memory schemas exercise composite
foreign keys, AUTOINCREMENT, row counts, version refusals and exporter-to-core
classification refusal. Child receipts, exit codes, timeouts, headers and sidecars
use fake processes and filesystem calls. The coordinator ran 70 tests after the
review corrections: all passed, none skipped. The subsequent NC-4 source block
passes 86 unit tests, including namespace/mount parsing, receipt ordering and
deadlines with fake OS/process calls. It has not run in a real container.
These are unit checks, not real
container hardening, native bootstrap or private acceptance. The delegated author
ran no checks; the coordinator implemented and checked the confirmed review
corrections. B1 is decided (in-place, preserving file name and FileId, with
verified backup and recovery); Q4 is decided (preserve known credentials unchanged in the protected store; refuse unknown or unclassified secrets). Exact classification and its evidence remain open. Coverage is fresh Linux only.

MD-7: TarFile.offset is an internal CPython attribute, not a documented public API. The ending check relies on pinned CPython 3.12 behaviour and must be reassessed on a Python upgrade. This source approval does not establish provenance or real-build acceptance.

The next data-only base-view and builder-input proposal is in [BASE.md](BASE.md).
Its corrected design is approved at `495ada6b` by `d836b374`. It grants no executable resource operation or
permission to acquire artifacts, create containers, build or run native code.
Its qualified-engine and archive-format premises remain open gates.

BV-1 was not reproduced: the existing Pydantic string validation already refuses a surrogate-escaped non-UTF-8 symlink target with the fixed base refusal. The regression retains this current invariant. BV-2/BV-3 refinements add no payload/schema changes, new acceptance or resource authority.
