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
7. **Sealing:** two candidates from two fresh containers must match on
   objects, FKs, AUTOINCREMENT, counts, seeded tables, cold state, file sets,
   entry points and runtime versions, and each must match the manifest. The
   only exception to exact object equality is the order of trailing constraints
   in tables whose exact constraint block was observed and pinned from two
   independent native candidates. The table prefix and every other object
   field must still match. SQLite may also enumerate whole FK constraints
   in a different order. Compare their complete tuples with multiplicity,
   retaining order within each composite key. Then
   `SealedCatalog(complete=True)` is written. Otherwise nothing is written.
8. **Variants:** inject the previously sealed artifact over stdin; the fresh
   baseline must match it under the same rule before anything is copied.
   The production inspector then receives this verified baseline's exact SQL
   so its comparison of the mutated copy stays byte-for-byte. Its foreign-key
   input describes distinct relationships. Native `file.user_id` and
   `trace.flow_id` each declare the same relationship twice, so the adapter
   projects unique relationships only at this interface. The sealed baseline
   still verifies the full inventory with multiplicity, and the inspector's
   exact SQL comparison detects changes to declarations. After a cold check the DB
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

### M6 restricted PAX and engine effects

**Status:** the design was approved for authoring by focused recheck `b6c66dec`,
conditional on M6-4. The source below is **fully unreviewed — reviewer pending**.
The source author reached its subscription limit after leaving the candidate;
the coordinator inspected it and ran the complete 140-test synthetic suite:
all pass, with no skips, on the pinned CPython 3.12.10 host toolchain.
Pinned Black formatting passes on the four owned Python files. Full source
review is still pending. No real public archive has been parsed with this
implementation.

| Object | Call shape | Outcome |
|---|---|---|
| `models.RuntimeEntry` | strict frozen record: `path`, `kind` (`regular`/`symlink`/`hardlink`), `sha256`, `link_target` | one root-relative runtime entry. The model owns the kind/field closure: regular has a sha and no target; symlink has a target string and no sha; hardlink has a canonical target and the target's resolved sha. It validates paths with `RuntimeEntry.canonical_rootfs_path` and symlink targets with `RuntimeEntry.symlink_target`. |
| `models.EngineEffect` | strict frozen record: `path`, `kind` (`regular`/`symlink`), `size`, `link_target`, `mode`, `uid`, `gid` | one expected engine-injected leaf. `EngineEffect.qualified_profile()` returns the six fixed records from `settings.BASE_ENGINE_PROFILE`. |
| `manifest.StrictPaxMap` | `dict` subclass passed as `pax_headers=` | the archive's PAX map. It accepts only `path` and `linkpath`, each at most once; `copy()` keeps the strict type; `update` and `setdefault` route through the same check. |
| `manifest.RootfsTarInfo` | `TarInfo` subclass passed as `tarinfo=` | the stdlib hooks `_proc_member`, `_proc_pax` and `_apply_pax_info` refuse unsupported records **before** dispatch or before applying values. It records `extension_bytes` as parser metadata only. |
| `manifest.BaseView` | `BaseView(data: bytes, engine_effects: tuple[EngineEffect, ...] = ())`, exposing `.entries` and `.engine_effects` | a bounded in-memory parse of one root-filesystem archive, or `CatalogFailure(binding, code)`. |

**`BaseView` rules:**
- **Parser:**
  - It refuses with `base_parser_unqualified` unless the interpreter is CPython 3.12.10 (MD-7).
  - It opens one `tarfile.open(fileobj=…, mode="r:", format=tarfile.PAX_FORMAT, tarinfo=RootfsTarInfo, pax_headers=<new StrictPaxMap>, encoding="utf-8", errors="strict")`. The stdlib alone decodes bytes, framing and PAX records; there is no custom byte parser or copied stdlib code.
  - **M6-4:** immediately after open (the first member is already read inside `tarfile.open`), `archive.pax_headers` must **be** that same `StrictPaxMap` instance and be empty. Otherwise it refuses.
- **Types, checked in `_proc_member` before dispatch:**
  - Accepted: `REGTYPE`/`AREGTYPE`, directory, symlink, hardlink, and a local PAX header (`XHDTYPE`).
  - Refused: global PAX (even empty), GNU long name and link, GNU sparse, Solaris PAX, devices, FIFOs, continuation entries and unknown types.
  - A local PAX header must be 1..64 KiB, and must not be nested; the depth state is reset in `finally`.
  - The hook also refuses if the archive map is not a `StrictPaxMap`. This covers the first member read during open.
- **PAX values, checked in `_apply_pax_info` before `super()` applies them:**
  - `linkpath` only on a symlink or hardlink.
  - A raw `path` must be canonical with no trailing `/`, for every type.
  - A hardlink `linkpath` must be canonical; a symlink `linkpath` must be a valid raw target.
  - Unknown keys (`size`, `hdrcharset`, `uid` and the rest), empty keys and repeats, even of equal values, refuse inside the map.
  - Custom refusals raise `CatalogFailure(binding, base_entry_unsafe)`, never `HeaderError`. Malformed framing that CPython swallows after offset 0 is still caught by the unchanged `complete_end` check.
  - `UnicodeError` (strict UTF-8 in USTAR or PAX) maps to the fixed refusal `from None`.
- **Offsets:**
  - A plain member needs `offset_data == offset + 512`.
  - A member after a local PAX header needs `offset_data == offset + 512 + extension_bytes + 512`, where `extension_bytes` is the padded size of that PAX header. A non-empty map must come with an extension, and an extension must yield a non-empty map.
- **Names:**
  - The structural rule is `WheelArchive.safe`, plus `RuntimeEntry.canonical_rootfs_path`: printable ASCII (space through `~`, excluding backslash) **or** Unicode categories L/M/N, strict UTF-8 of at most 1024 bytes, exact spelling and no normalization.
  - USTAR directory trailing slashes are still stripped by `tarfile`.
  - Duplicates, whiteouts, and a non-directory ancestor all refuse.
  - At this M6 checkpoint, `FileDigest` stayed unchanged and ASCII-only.
    The later installed-package/runtime bridge retains ASCII and admits only
    the additional punctuation described in `BASE.md`.
- **Entry types:** unchanged, except that symlink targets are strict UTF-8, 1..4096 bytes, with no NUL, and are never followed.
- **Engine effects:**
  - The six known leaves are `.dockerenv`, `dev/console`, `etc/hosts`, `etc/hostname`, `etc/resolv.conf` (regular, zero size, mode 0755, owner 0:0) and `etc/mtab` (a symlink to `/proc/mounts`, zero size, 0777, 0:0).
  - With the default `engine_effects=()`, all six refuse with `base_injected_path_unexplained`.
  - Expectations must be **exactly** the six fixed records, or empty. Anything else refuses with `base_engine_effects_invalid`. There is no trust flag and no caller allowlist.
  - Each observed leaf must match its record exactly (kind, size, target, mode, uid, gid). A missing expected effect refuses.
  - Duplicate, shadow and hardlink checks run over the whole archive **before** separation, and a hardlink to any engine leaf refuses.
  - `.engine_effects` reports the six separately; `.entries` excludes them. Structural directories stay ordinary.
  - BaseView is a parser, not a provenance authority. The caller-side binding to the engine profile, image and artifact SHA is not implemented.
- **Codes:**
  - `base_read_too_large`;
  - `base_entry_unsafe`;
  - `base_injected_path_unexplained`;
  - `base_engine_effects_invalid` (new);
  - `base_engine_effect_missing` (new: an expected effect was not observed);
  - `base_parser_unqualified` (new).

  `BuildTransfer` keeps `transfer_*` and its blanket PAX refusal, unchanged.
- **Not done:** no extraction, path opens, Docker, `FileSet`/`InventoryAttribution` binding, collector extension or orchestration. The bounds in `settings.py` (a 1 GiB total, among others) are proposals, not proven by sizing.

Tests: `tests/test_base_view.py`, synthetic in-memory stdlib tars only, included
in the 140 passing concern checks. The M6 tests exercise the real pinned stdlib
hooks, malformed and repeated metadata, Unicode boundaries, default refusal and
exact engine-effect separation. The coordinator also fixed parser/model
exception rendering: refusals suppress diagnostic context in public tracebacks.
Python may retain interpreter exception context internally; no raw exception is
serialized by the fixed phase/code protocol. These are unit checks, not real
image, Docker, native bootstrap or migration acceptance.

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

MD-7: `TarFile.offset` is an internal CPython attribute, not a documented public API. So are `TarInfo.offset_data` (including the PAX extra blocks), the hooks `_proc_member`, `_proc_pax` and `_apply_pax_info`, and the `pax_headers` identity rule. `TarFile.__init__` keeps the passed map only for `PAX_FORMAT`, otherwise substituting a plain `dict` (M6-4). BaseView pins CPython 3.12.10 and refuses on any other version. Every one of these must be reassessed on a Python upgrade. This source approval does not establish provenance or real-build acceptance.

The next data-only base-view and builder-input proposal is in [BASE.md](BASE.md).
Its corrected design is approved at `495ada6b` by `d836b374`. It grants no executable resource operation or
permission to acquire artifacts, create containers, build or run native code.
Its qualified-engine and archive-format premises remain open gates.

BV-1 was not reproduced: the existing Pydantic string validation already refuses a surrogate-escaped non-UTF-8 symlink target with the fixed base refusal. The regression retains this current invariant. BV-2/BV-3 refinements add no payload/schema changes, new acceptance or resource authority.

M6 real-data correction: the first actual parse at `90cc3ef` refused the normal
Debian file `usr/bin/[` because the rootfs validator still reused the package
filename ASCII set. Rootfs names now allow printable ASCII except backslash,
while retaining relative POSIX segments, control/NUL exclusion, strict UTF-8,
byte bounds and exact spelling. Names are data only; no shell or file extraction
uses them. Wheel and `FileDigest` rules remain unchanged. Review is deferred by
explicit human instruction until the isolated tests and results are complete.
The original refusal receipt is retained; no success is claimed for that run.
## Real public rootfs parse

At source `514430e0`, a fresh source/hash-bound read parsed the exact 125,586,944-byte
public archive: 5,869 runtime entries (5,040 regular files, 827 symlinks, two
hardlinks), 706 directories and two Unicode paths. All six expected engine
leaves matched and were reported separately. Inventory SHA-256:
`1c935421d6c1086a0e09919211cb272069297204ff43e974577d298e2d07543e`.
Evidence: `evidence/20261206-m6-parsed.json`. Nothing was extracted or executed.
This establishes this parser observation, not runtime/migration acceptance.
Independent review is deferred until the isolated test/results are complete,
by explicit human instruction. Source remains fully unreviewed.

Install transfer now reuses the pinned restricted RootfsTarInfo reader for local PAX path records. Native locked ElevenLabs/Langwatch filenames exceed USTAR. Only path records are admitted for install members; links, GNU/global/nested headers, unknown keys, duplicate paths and nonzero tails remain refused. Wheel-transfer USTAR grammar is unchanged. Intermediate review is deferred by explicit human instruction until the complete isolated test has results.

The native child now records bounded, sorted mapped-file hashes in its isolated capture directory after bootstrap; no addresses or process contents leave the container. The parent reads the observation after child exit and includes runtime_files in the candidate. RuntimeMappings.verify must compare those paths/hashes with independently bound base and installed files before acceptance. This observer is diagnostic evidence from trusted pinned application code, not attestation against a compromised interpreter. Anonymous mappings are outside this file-origin observation. The mapped-byte/file limits are experiment-only.

The pinned public base pip RECORD retains 411 hashless bytecode references whose cache files were removed. All have verified source files. BaseCacheRecord admits only that exact RECORD SHA and pip namespace, and both preparation and collection omit only missing hashless cache entries with existing regular source. Missing sources, other files, hash-bearing omissions and changed RECORDs refuse. The runtime catalog launcher now proves ID/name/label ownership separately before cleanup and enforces 2 GiB memory, two CPUs and 64 PIDs.
