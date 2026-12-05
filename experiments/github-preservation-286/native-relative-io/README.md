# Native handle-relative IO fixture protocol (relative-io-v1)

Experimental only, on `exp` (based on `e5dac7f5`). This is ordinary native
Windows IO on **nonsecret, disposable, synthetic fixture files** that a newly
generated temporary directory owns. It covers a narrow subset of custody proofs
P1 and P2 in `../claude-custody/README.md`. It proves no root-chain, ancestor,
bootstrap, durability, ACL, same-user or sidecar property (P3–P8 stay unproved).

**Status:**
- Source and narrow evidence independently approved through `549c97c2`; full apply readiness remains incomplete.
- Coordinator native runs completed; see `CHECKS.md`, `observations-v1.json` and corrected-source `observations-v2.json`.
- The expected values below are precollection predictions, while actual results are in `observations-v1.json`. Predictions remain separate from observations.

Nothing here imports `probe.py`, reuses its rejected operations, or is imported
by the custody candidate or production.

## Fixture protocols in this package

- **`relative-io-v1`** (this README, `runner.py`):
  - non-replacing relative IO
  - approved, and its evidence is retained
  - its API defaults are unchanged: `FileRenameInformation.build` and
    `move_without_replace` never replace
- **`replace-target-v1`** (`REPLACEMENT-PROTOCOL.md`, `replacement.py`):
  - RC-5 replace-target semantics
  - source and negative evidence reviewed at `d8d7d3b`; the RP-1 success-label correction is independently approved through `53378fd`
  - it adds only:
    - `FileRenameInformationEx`
    - `OwnedHandle.replace_by_name` (POSIX replace, called only by
      `ReplacementProtocol`)
    - `HeldDirectory.open_holder` and `open_delete_only`
    - `ReplacementCase`/`ReplacementReport`
  - **Unlike v1, a successful replacing rename unlinks a target.** That can only
    be a fresh synthetic file this run created in its own new root. Nothing else
    is deleted, and there is no cleanup.
  - Its report answers open questions and has no pass verdict.
    `migration_ready` is always false.

- **`archive-publish-v1`** (`ARCHIVE-PROTOCOL.md`, `archive.py`):
  - implements main-archive design §7
  - **collected and partly reviewed**; source/evidence approved for inspected
    scope at e3e0002, remaining settings/tests coverage awaits focused review
  - three fresh roots: a positive archive-then-publish case, a publish collision
    and an archive collision
  - uses only existing handle methods, and only non-replacing moves; it never
    deletes or replaces
  - adds `ArchiveCase`/`ArchiveReport`, fixed names and payloads
  - shared root admission and step helpers now live in the function-only
    `fixture_steps.py`, which `replacement.py` also calls
  - `migration_ready` is always false. The protocol exposes the vacancy of the
    main name between the two moves; it does not solve writer exclusion.

- **`inplace-copy-v1`** (`INPLACE-PROTOCOL.md`, `inplace.py`):
  - the protocol is independently approved through `8c32d43`
  - source approved through `3208f74c`; 85 pure tests pass
  - native results are retained in `inplace-observations-v1.json`; narrow
    evidence interpretation is independently approved through `f881af7c`
  - six cases (`shrink`, `grow`, `competing_opens`, `existing_reader`,
    `existing_writer`, `reserved_sidecar`), each in a fresh
    `laomedo-286-inplace-` root admitted through `fixture_steps`
  - it only writes fixed bytes into files the case created; there is no
    unlink, rename, cleanup or SQLite
  - `migration_ready` is always false
  - it does **not** show other processes, the old launcher, mappings, sidecar
    removal, durability, custody or migration

  **Narrow additions:**
  - `HeldDirectory.open_read_write_exclusive` (`GENERIC_READ | GENERIC_WRITE`,
    share 0, no DELETE)
  - `NativeApi.open_ordinary_writer` (exclusion control and the shared writer
    for `existing_writer`)
  - `OwnedHandle.rewind` / `set_length` / `flush`, each returning `None`
  - `StandardFacts.end_of_file`
  - `InplaceCase`/`InplaceReport`

- **`frozen-copy-v1`** (`FROZEN-COPY-PROTOCOL.md`, `frozen_copy.py`):
  - protocol approved for source authoring through `2fe8f650` (73b2d921)
  - source/tests approved through `e9990c02` (2e987b3e plus acecaa89);
    coordinator 122 pure tests and formatter (25 files) pass
  - actual synthetic SQLite/Win32 collection is retained in
    `frozen-copy-observations-v1.json`; narrow interpretation approved through
    `7f2007fd` (fd43d901)
  - two cases, each in a fresh `laomedo-286-frozen-copy-` root:
    `held_copy_backup` and `held_original_sqlite_refused`
  - SQLite is imported lazily inside an admitted case. It builds the literal
    rollback-journal fixture in the empty owned M, then touches only copies;
    SQLite's own `-journal` create/delete inside the fresh fixture is the only
    deletion effect, disclosed by the protocol
  - not global ID-3 resolution: no WAL/SHM, recovery, mappings, other process,
    old launcher, durability, custody, publication or migration claim;
    `migration_ready` is always false

  **Objects and methods (`frozen_copy.py`, class-only):**
  - `BackupBudget(clock)`: backup progress callback; raises
    `FixtureBudgetExceeded` after 64 callbacks or 10 s, only between page batches
  - `FrozenCopyProtocol.main()` refuses arguments/runtime before IO; `run()` and
    `run_case(case)` follow `ArchiveProtocol`
  - `uri(path, mode)`: exact local-drive `as_uri()` + encoded `mode=ro|rw`,
    single Windows `url2pathname` roundtrip; refuses `FixtureUriRefused` first
  - `open` (connect, `timeout=0`, close registered at once), `configure`
    (memory temp store, compile `TEMP_STORE` 1/2/3, else
    `FixtureSqliteRefused`), `connect` = both
  - `initialize_source`, `backup_copy`, `verify` each close every connection
    through their own `ExitStack`
  - `hold_source` (steps 1-5), `recheck_main` (step 9), `sidecars`,
    `create_empty`, `identity_at`, `sqlite_control`
  - shared changes: `step_code` adds `sqlite:N` from an integer
    `sqlite_errorcode`; fixed names added to `FIXTURE_NAMES`;
    `FrozenCopyCase`/`FrozenCopyReport` in `models.py`; three errors in `errors.py`

The "deletion" exclusion below applies to relative-io-v1 and archive-publish-v1.
Existing native observation JSON files are immutable history. Current module
source hashes change with this edit.

## Excluded

These are excluded at every point:
- reparse-point or junction creation
- ACL or ownership changes
- process manipulation or child processes
- privileges
- credentials or vault access
- SQLite or live database files
- user state paths
- services
- the journal or a publisher
- deletion or recursive cleanup
- network access

The runner accepts **no arguments**. It cannot be pointed at any existing path.

## Protocol (fixed before collection)

### Setup

1. `tempfile.mkdtemp(prefix="laomedo-286-relative-io-")` creates a new,
   uniquely named directory under the system temporary directory. This is the
   only path-based creation.
2. The runner opens that root with `CreateFileW` using:
   - `FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT`
   - sharing `READ | WRITE`, which denies DELETE

   It then requires the root to be a directory, not a reparse point, on NTFS.
   The temp directory's ancestors are **not** verified (P5).
3. Fixture creation and relative-open cases go through `NtCreateFile` relative to a held directory
   handle (`OBJECT_ATTRIBUTES.RootDirectory`); ordinary `CreateFileW` opens remain explicit comparison controls:
   - Names are one fixed component from an allowlist.
   - Opens use `FILE_OPEN_REPARSE_POINT` and `OBJ_CASE_INSENSITIVE`.
   - No path fallback is used.

### Fixture layout

```text
<root>/source/fixture-move.txt          "nonsecret fixture: move\n"
<root>/source/fixture-collide.txt       "nonsecret fixture: collide\n"
<root>/destination/fixture-occupied.txt "nonsecret fixture: occupant\n"
```

`source/` and `destination/` are created with `FILE_CREATE` +
`FILE_DIRECTORY_FILE`. They are held for the whole run with sharing
`READ | WRITE`, which denies DELETE. Write sharing is kept on purpose: the
kernel's internal target-directory open during a rename is expected to request
write access with read/write sharing, so denying write sharing would likely make
every rename fail with a sharing violation. That expectation is unproved (U3).

### Cases, in fixed order

A case stops the run at its first unexpected outcome. Every later case is
reported as `not_reached`.

| # | Case | Predicted outcome |
|---|---|---|
| 1 | `fixture_root_admitted` | root is a directory, not a reparse point; filesystem is `NTFS` |
| 2 | `held_directories_distinct_same_volume` | root, source and destination have three distinct 128-bit `FileIdInfo` identifiers, one volume serial, no reparse |
| 3 | `synthetic_files_created` | three `FILE_CREATE` relative files are written and closed; their identities are recorded |
| 4 | `relative_identity_matches_ordinary` | an exclusive relative open (`DELETE \| READ_DATA \| READ_ATTRIBUTES \| SYNCHRONIZE`, share 0) of `fixture-move.txt` has the same identity as at creation, and as an ordinary attributes-only `CreateFileW` of the composed path; not a directory or reparse point; `NumberOfLinks == 1` |
| 5 | `exclusive_handle_refuses_ordinary_read` | ordinary `GENERIC_READ` open (share 7) fails with Win32 error `32` |
| 6 | `relative_move_without_replace` | `NtSetInformationFile(FileRenameInformation=10)` with `ReplaceIfExists = FALSE`, `RootDirectory` = held destination and name `fixture-moved.txt` returns `STATUS_SUCCESS` |
| 7 | `moved_identity_retained` | the held handle's identity is unchanged |
| 8 | `source_absent_destination_present` | relative open of the source name fails with `0xC0000034` (`STATUS_OBJECT_NAME_NOT_FOUND`); relative and ordinary opens of the destination name show the moved identity |
| 9 | `collision_refused` | an exclusive `fixture-collide.txt` moved without replacement to `destination/fixture-occupied.txt` fails with `0xC0000035` (`STATUS_OBJECT_NAME_COLLISION`) |
| 10 | `collision_left_both_intact` | collide file: identity and bytes unchanged, still at its source name; occupant: identity and bytes unchanged |

Cases 4, 8 and 10 rely on attributes-only opens (`FILE_READ_ATTRIBUTES |
SYNCHRONIZE`) not taking part in sharing checks. That is consistent with
v1.3/v1.6–v1.8, where an access-0 or attributes open coexisted with exclusive
handles.

### Failure semantics and report

- **Native call failures:**
  - A failed native call records only a raw machine code: NTSTATUS as
    `0xXXXXXXXX`, or a Win32 `winerror` integer.
  - An unexpected Python exception records its type name only.
  - The run then stops.
- **No invented passes:** a call that succeeds where failure was expected (or
  the reverse) is recorded as `failed`, with whatever code was observed.
  Unreached cases are `not_reached`, never passed.
- **Report:** JSON on stdout containing:
  - `protocol`
  - SHA-256 of each source module
  - Python version and Windows build
  - fixture directory *basename* only (no user profile path)
  - `status` (`completed` / `failed` / `refused`)
  - the ten observations

  File contents, full paths and identifiers are never printed. Exit codes:
  `0` completed, `1` failed, `2` refused before any IO (any argument, non-Windows
  or non-64-bit runtime).
- **Retention:** handles are closed on exit. The fixture directory and its three
  harmless files remain under the temp directory. Nothing is deleted. Removing
  them is a later explicit, non-recursive coordinator action.

## Module and object names

The package is `relative_io/`. There is one package, and each file holds classes
only or functions only.

| File | Objects | Responsibility |
|---|---|---|
| `settings.py` | constants | protocol id, prefix, fixed names and payloads, documented access/share/disposition/option/status/class values |
| `errors.py` | `NativeStatusError(OSError)`, `FixtureNameRefused(ValueError)`, `UnsupportedRuntime(OSError)` | raw NTSTATUS failure (`status`); a name outside the allowlist or not a single component; runtime is not 64-bit Windows |
| `abi.py` | `UnicodeString`, `ObjectAttributes`, `IoStatusBlock`, `FileIdInfo`, `FileAttributeTagInfo`, `FileStandardInfo`, `FileRenameInformation` | exact x64 SDK/WDK layouts; `FileRenameInformation.build(root, name)` produces the variable-length buffer |
| `models.py` | `FileId`, `AttributeFacts`, `StandardFacts` (links, directory, `end_of_file`), `Observation`, `ProtocolReport`, plus the replacement, archive and in-place case/report types | frozen standard-library dataclasses; `FileId` refuses a non-16-byte or null id; `Observation` refuses codes on `not_reached` |
| `utils.py` | `admit_component`, `nt_status`, `nt_success`, `format_status` | pure name admission and NTSTATUS normalisation |
| `native.py` | `NativeApi`, `OwnedHandle`, `HeldDirectory` | lazily bound kernel32/ntdll prototypes; close-once handle lifetime; relative child open/create; identity/tag/standard queries; read/write; non-replacing relative move |
| `runner.py` | `RelativeIoProtocol` | creates one fresh fixture, runs the fixed cases, prints the report |
| `fixture_steps.py` | `open_admitted_fixture`, `attempt`, `step_code`, `create_synthetic`, `locate` | function-only shared fixture steps: root admitted before child creation, safe step codes, synthetic creation, safe labels |
| `frozen_copy.py` | `BackupBudget`, `FrozenCopyProtocol` | Two-case runner for `FROZEN-COPY-PROTOCOL.md`; no arguments; lazy SQLite import; every connection closed on every path. Source approved through e9990c02; 122 pure tests pass; narrow synthetic evidence approved through 7f2007fd. |
| `inplace.py` | `InplaceProtocol` | Six-case runner for `INPLACE-PROTOCOL.md`; no arguments; fresh admitted root per case; `control` closes unexpected successful opens without writing. Source approved through 3208f74c; 85 pure tests pass; narrow native evidence approved through f881af7c. |
| `archive.py` | `ArchiveProtocol` | archive-publish-v1: one fresh root per case (see `ARCHIVE-PROTOCOL.md`) |
| `replacement.py` | `ReplacementProtocol` | replace-target-v1: one fresh root per case, records safe facts and derived answers (see `REPLACEMENT-PROTOCOL.md`) |

**Inert import:** importing any module only defines classes and constants.
`NativeApi()` loads the DLLs, and `RelativeIoProtocol.run()` creates the fixture.
Neither runs at import time.

## Uncertainties (marked, not assumed)

| ID | Uncertainty |
|---|---|
| U1 | `NtCreateFile`/`NtSetInformationFile` are documented WDK interfaces exported by ntdll. Calling them from user mode through ctypes on the pinned runtime is what this protocol tests. |
| U2 | The `RootDirectory` semantics of `FILE_RENAME_INFORMATION` follow ntifs: when the name is relative, the target directory is that handle. This protocol tests only that, never an ancestor-substitution claim. |
| U3 | Whether held directory sharing (`READ \| WRITE`, deny DELETE) is compatible with the kernel's internal target open. If case 6 fails with a sharing status, that is recorded rather than worked around. |
| U4 | `OBJ_DONT_REPARSE` is deliberately not used. Its interaction with filesystem reparse points is not established here. A single-component relative name plus `FILE_OPEN_REPARSE_POINT` is the only reparse control, and no reparse points exist in the fixture. |
| U5 | No 32-bit layout is implemented. Such a runtime is refused. |
| U6 | No durability or flush property is claimed for the move. |

## Checks

Supporting tests in `tests/test_relative_io/` are **pure**. They cover name
admission, NTSTATUS formatting, model refusals, x64 ABI sizes and offsets, the
rename buffer layout, inert import, and argument refusal. They never open a file
or load a DLL. They are not native acceptance.

From this directory:

```powershell
C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Then run the pinned `black --check --diff --no-cache .`.

Native fixture run (only after the coordinator has inspected the source and
approved it; never run by the author):

```powershell
cd experiments/github-preservation-286/native-relative-io
C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -E -s -B -m relative_io.runner
```

`-E -s` excludes environment and user-site paths. `-m` from this directory
imports only this package. Record the exact output and commit together, keeping
failures as well as passes.

Coordinator correction: reports now include lifecycle_error_type and lifecycle_winerror. Setup or teardown failures stop the run, preserve collected observations, mark remaining cases not_reached and force status failed. No native diagnostics or paths are serialized. See CHECKS.md for actual evidence.


Coordinator replacement update: the new source was inspected and supporting
checks passed; actual observations are in replacement-observations-v1.json.
Its target_binding answer is disproved, not a safety pass. Source binding is
explicit in replacement-source-binding-v1.json. Independent review is pending.
See CHECKS.md; earlier unrun statements are precollection author status only.


Current archive packet: actual archive-publish-v1 collection and affected native
regressions are retained with source a06a8646; see ARCHIVE-PROTOCOL.md and CHECKS.md.
Positive archival/publication and both collision refusals observed with originals
intact. Fifty supporting pure tests and Black21files pass. Source/protocol/narrow evidence approved for inspected scope at e3e0002;
remaining settings/tests review and normalization clarification pending. This does not establish writer exclusion or enable apply.

## Empty-sidecar rollback experiment

`EMPTY-SIDECAR-PROTOCOL.md` is independently approved through `0039b345`
(review `95ca2a2b`, ES-1..6 closed). Source and tests through `c7e16a55` are independently approved by `9acdb3b9` and `bf624fcf`. The single collection is retained in `empty-sidecar-observations-v1.json`; narrow evidence interpretation is approved through `ee473541` by `f9386107`.
It is an isolated experiment, never imported by production or the custody engine.

| Defining module | Object | Methods and outcomes |
| --- | --- | --- |
| `relative_io/empty_sidecar.py` | `EmptySidecarProtocol` | `main` refuses arguments/unsupported runtime before IO; `run` collects two separate roots; `run_case` admits and retains only a fresh fixture; `sequence` stops before another SQLite operation on an unsafe fact. |
| same | same | `attributes` binds identity and length through one handle; `header` binds a bounded read to that main and keeps only bytes 18/19; `observe` records exact labels/lengths and returns whether the next phase may proceed. |
| same | same | `mode` projects the queried journal mode; `read_phase`, `write_phase`, `verify_phase` use the reviewed `FrozenCopyProtocol` connection/configuration methods by composition. Every file handle closes before SQLite, every connection before observation; directory holders remain held. |
| `relative_io/models.py` | `EmptySidecarCase` | `new_facts` initializes reached flags false and other facts unreached; validation admits only fixed safe facts. |
| same | `EmptySidecarReport` | `status` requires every expected point/fact and no lifecycle failure; `expected`/`case_matches` check the literal oracle; `rollback_ignores_empty_sidecars` is positive only if BOTH cases match; `to_json` emits safe facts; `migration_ready` is always false. |
| `relative_io/settings.py` | fixed values only | Prefix, fixed cases, literal insert and header offsets; existing 4096-byte bound and native allowlist are unchanged. |
| `tests/test_relative_io/test_empty_sidecar.py`, `tests/support.py` | fakes and handwritten oracles | Support pure ordering, fail-closed and report checks; no actual SQLite or Windows call. Existing helper refusal tests are reused. |

This asks only whether ordinary SQLite ignores fresh empty sidecars beside a
clean rollback main. It proves no WAL-mode, writer/mapping, old-launcher,
durability, maintenance-journal or personal-data behavior. Retained-guard
contract adoption stays unresolved. Independent source review and coordinator
inspection are required before any synthetic collection.
