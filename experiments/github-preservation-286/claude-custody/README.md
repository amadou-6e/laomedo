# Claude custody candidate: handle-anchored admission for #286

Experimental only, on `exp`. This revision corrects the independent review of
`67a27715..dd07ee9c` (findings CU-1..CU-6). No production module or test imports
this directory. It does not execute the earlier probe and contains no native
filesystem code.

**Status:**
- The admission and plan models (CU-1..CU-7) are approved at `e5dac7f`; the
  evidence is in `CHECKS.md`.
- The publication-record projection block added below implements §0 of the
  approved reconciliation design at `fea89fb5`. Implementation independently approved through `901ea24a`; coordinator tests and formatting passed as recorded in `CHECKS.md`.
- The raw-report/classification block is independently approved through `19440243`; coordinator checks are recorded in `CHECKS.md`.
- **Current candidate, protocol v2 (main archive):** implements the approved
  `../main-archive-design/README.md` on top of the blocks above. Its
  implementation is independently approved through 44caf5df; documentation corrections follow that review. Coordinator checks:
  71 pure tests pass; pinned Black check passes 18 files (see CHECKS.md). The sections below describe v2. The earlier
  approvals above covered the v1 shape, which this candidate replaces; their
  evidence stays in `CHECKS.md` as history.

## Protocol v2: archive M, then publish without replacement

This is an experimental mirror of a *proposed* production v2. Production
`MaintenancePhase`/`MaintenanceRecord` at `7b4bebb5` are **unchanged**: they
still have no archive phase and still use `version: 1`.

- **`JournalPhase` adds `identity_main_archived`**, between
  `identity_shm_archived` and `identity_published` (ten phases from `staged`).
- **`StoreRole.archive_name(MAIN)`** is allowed only for `IDENTITY` and returns
  `identity-flow.db.archived`. `OPERATIONS` with `MAIN` raises `CustodyRefused`.
- **`PublicationAction` adds `ARCHIVE_MAIN`.**
- **`JournalPhase.publication_binding()`** returns the exact (store, role,
  allowed actions) for each publication phase:
  - operations WAL/SHM: `CONFIRM_SIDECAR_ABSENT` only
  - operations main: `PUBLISH_MAIN`
  - identity WAL/SHM: `ARCHIVE_SIDECAR` or `CONFIRM_SIDECAR_ABSENT`
  - `identity_main_archived`: `ARCHIVE_MAIN` only
  - `identity_published`: `PUBLISH_MAIN` only
  - every other phase: `None`

  This replaces `publication_target()`.
- **`PublicationStep`** refuses any phase/store/role/action outside that table
  (`custody_step_phase`), and any `replaced` value (`custody_step_inconsistent`).
  - `ARCHIVE_MAIN` needs a present `moved` and `maintenance_name =
    identity-flow.db.archived`.
  - `PUBLISH_MAIN` needs `moved` and the store's stage name.
  - The existing name, distinct-directory, distinct-object and volume checks are
    unchanged.
- **`CustodyManifest.publication_plan`** returns seven explicitly listed steps,
  with no index arithmetic:
  1. operations WAL confirm
  2. operations SHM confirm
  3. operations publish
  4. identity WAL archive/confirm
  5. identity SHM archive/confirm
  6. archive M
  7. publish Si

  **Every publish has `replaced = None`.**
- **`PublicationRecord`, `JournalRecord`, `ReportedState`** are `version:
  Literal[2]`. Any other version (for example 1 or 99) fails Pydantic parsing.
  There is no v1 shim or mixed-version predicate inside these models.

Nothing here is executed, persisted or applied. The alternative stays disabled
until every native and exclusion proof in the design is accepted.

## Publication-record projection (reconciliation design §0)

The design is in `../reconciliation-design/README.md` (§0, §2, §3.1, §6, §7.1–7.2).
This projection contains only two pure models and one method. Raw reports and
classification are a separate section below. These remain unimplemented:
- persistence
- IO
- native effects
- journal changes

| Object / method | Outcome |
|---|---|
| `ExpectedLocation(directory, name, identity \| None)` | One fixed location's expected content. `None` means absent. Refuses an identity equal to its own directory. |
| `PublicationRecord(version, operation_id, manifest, identity_stage, operations_stage, record_identity)` | `version` is `Literal[2]`. Refuses a UUID different from the manifest's (`custody_operation_unbound`). The plan must be derivable at `staged`, otherwise `custody_record_plan_refused`: wrong stage role or parent, aliased stages, or a stage colliding with an admitted object. Refuses R equal to any directory, anchor, artifact or stage identity (`custody_identity_collision`), or R on another volume (`custody_volume_mismatch`). Every refusal surfaces as a Pydantic `ValidationError`. |
| `PublicationRecord.expected(phase)` | Exactly 15 `ExpectedLocation`s in L1–L15 order, for the ten phases `staged`…`completed`. `intent`/`backed_up` raise `CustodyRefused`. |

**Projection (v2):**
- **`identity_main_archived`:** M moves from L1 to L15
  (`identity-flow.db.archived`), and L1 is vacant.
- **`identity_published`:** Si moves from L7 to L1.
- **From the archive onward:** M stays at L15 through `completed`. Every
  recorded file object occupies exactly one location in every phase.

`ExpectedLocation` is an output of `expected()` only. Its name check now also
admits `identity-flow.db.archived`.

**Fixed names (`settings.py`):** L13 is `publication.json` and L14 is
`publication.json.pending` in the maintenance directory. L14 is always expected
absent.

**What the record is:** a description of admitted facts *as recorded*. It cannot
prove native custody, freshness or record integrity: R is self-reported, and
same-UUID substitution remains a record-integrity limitation, not an asserted host-compromise guarantee. It grants no authority to publish, advance,
continue or clear anything.

**Identity main:** in v2 it is archived, not replaced. M stays retained as an
object at L15, in addition to the separate backup of its rows.

**Tests:** `tests/test_custody/test_projection.py` uses independent literal L1–L15
tables (10 phases) for four scenarios: WAL+SHM, WAL only, none, and SHM only. It
does not derive expectations from `expected()`.

## Publication-record codec (pure; independently reviewed)

**Status:** pure source with83passingtests and pinned formatting19files; see
CHECKS.md. Independent implementation/specification review APPROVE atb17ed551.
Only documentation status wording changed afterward. No file is read, written, flushed or
renamed; the native record fixture is a separate, future packet.

| Method | Outcome |
|---|---|
| `PublicationRecord.to_record_bytes()` | Canonical UTF-8 `model_dump_json()` bytes. Raises `CustodyRefused` if they would exceed `MAX_PUBLICATION_RECORD_BYTES` (65536, a fixed protocol value in `settings.py`, not configurable). |
| `PublicationRecord.parse_record(raw, expected_operation_id, held_identity)` | Returns the validated v2 record, or raises `CustodyRefused` (fixed code, suppressed cause, no input echoed). See the checks below. |

**`parse_record` checks, in order:**
1. `raw` must be exactly `bytes`. A `str`, `bytearray` or `memoryview` is
   refused, never converted.
2. The size is checked **before** any parsing.
3. Strict UTF-8.
4. Structural JSON check: a top-level object and integer version token, no duplicate keys at any depth, no
   `NaN`/`Infinity`, no trailing data.
5. The same bytes go through `model_validate_json`, so all strict model
   validation applies, including `version: Literal[2]`.
6. Two bindings, both required:
   - `operation_id == expected_operation_id` (the journal's UUID)
   - `record_identity == held_identity` (the exact R observed through the held
     handle)

   The UUID and R are separate typed fields; the UUID does not encode R.

Decoder `UnicodeDecodeError`, `json.JSONDecodeError`, `RecursionError` and Pydantic `ValidationError`
are translated. Programming defects propagate. Constructing `PublicationRecord`
directly still raises `ValidationError`; only `parse_record` translates it.

**Limits:**
- There is no self-hash or authentication.
- It cannot detect a rewrite of the same object, and it proves no freshness,
  custody or authenticity (P7a stays open).
- A missing record is the caller's case and is always stopped. A malformed or
  unknown-version record maps to `unobservable` at a future invocation boundary.
- There is no retry, rollback or delete.

**Tests:** `tests/test_custody/test_record_codec.py`.

## Raw reports and classification (reconciliation design §3.2, §4)

**Status:** this block is independently approved through `19440243`; coordinator tests and formatting passed as recorded in `CHECKS.md`.

It is pure. There is no IO, persistence, record reader/writer, transport,
publisher, native effect or production change. **No complete recovery command
exists.** The future, unimplemented invocation boundary would map these cases to
`unobservable`; `classify` never sees them:
- a missing record
- a transport failure
- a Pydantic parsing failure of the record, journal or report (including an
  unsupported `version` or malformed shape)

### Trust boundary

`Reported*` types are **untrusted facts, validated for shape only**. They must be
able to carry divergent facts, so they deliberately do not reuse the admission
validators of `ArtifactObservation`/`DirectoryObservation`. They can represent:
- `links = 2`
- objects not exclusively held
- reparse points or non-regular objects
- a moved final path
- a misplaced or unheld anchor
- one identity at several locations
- an absent location with non-default attributes

Expectations come **only** from `self.expected(phase)`. Raw reports are never
turned into `ExpectedLocation`s, and global name admission never stands in for a
directory-role binding.

### Objects and outcomes

| Object / method | Outcome |
|---|---|
| `JournalRecord(version: Literal[2], operation_id, phase)` | Exp mirror of the *proposed* v2 production `MaintenanceRecord`. On extraction, the caller passes the record returned by a v2 `MaintenanceJournal.read`. |
| `ReportedDirectory` | identity, name, reparse, `local_fixed_ntfs`, `final_path_matches`, `delete_sharing_denied`, anchor, `anchor_parent`, `anchor_name`, `anchor_exclusive`, all as reported. No admission. |
| `ReportedLocation` | directory, name, `identity \| None`, regular, reparse, `links ≥ 0`, `exclusive_held`, all as reported. No admission. |
| `ReportedState(version: Literal[2], operation_id, identity_directory, operations_directory, maintenance_directory, locations)` | Shape only: exactly 15 locations with the fixed L1–L15 names in order. Location directories and identities are not checked here. |
| `RecoveryClass` | `unobservable` (boundary only, never returned by `classify`), `unbound`, `record_before_staged`, `custody_changed`, `at_recorded_phase`, `effect_ahead_of_record`, `record_ahead_of_effect`, `divergent`. |
| `PublicationRecord.classify(journal, observed)` | Pure. The first matching rule wins (see below). |

### Rules in `classify`

1. **`unbound`** unless all five are equal:
   - the journal UUID
   - the record UUID
   - the reported UUID
   - the record's maintenance directory name
   - the reported maintenance directory name

   The names are compared as the canonical `str(UUID)`.
2. **`record_before_staged`** for `intent`/`backed_up`. `expected()` is never
   called below `staged`.
3. **`custody_changed`** if any of the three directories reports a different
   identity, name, anchor or anchor parent, or an anchor name other than
   `custody-anchor`; or reports reparse, not local fixed NTFS, a moved final path,
   delete sharing not denied, or an unheld anchor.
4. **`at_recorded_phase`** if every location matches `expected(J)`, comparing:
   - the exact directory, name and object identity
   - for a present object: regular, not reparse, `links == 1`, exclusively held
   - for an expected-absent location: `regular`, `reparse` and `exclusive_held`
     false and `links == 0`. An absent report with any other attribute is a
     mismatch (RC-8: `divergent`, never silently normalized).
5. **`effect_ahead_of_record`** only for J in `staged`…`identity_main_archived`,
   when `expected(succ)` differs from `expected(J)` and matches the report.
6. **`record_ahead_of_effect`** only for J in
   `operations_wal_archived`…`identity_published`, when `expected(pred)` differs
   from `expected(J)` and matches the report.
7. **`divergent`** otherwise.

**Fixed codes only:** every outcome is a fixed enum value. No raw diagnostics
are exposed.

**At most one physical candidate:** rules 4–6 match only distinct states.

**No-effect phases:** for no-effect phases, `at_recorded_phase` means only that
the physical state matches. It is not proof that a confirm check or verification
happened.

**Scope of observation:** names outside the 15 locations (`journal.json`, the
anchors, the journal's `<uuid4>.tmp` files) are neither enumerated nor claimed
absent. Nothing here claims the directories are pristine.

**Every class is a stopped fact.** It grants no authority to retry, advance,
continue, verify, clear the marker, restore or delete. P1–P8, durable record
publication, the archive-publish native protocol, writer exclusion over the
vacancy window and record integrity remain unproved.

### Tests

`tests/test_custody/test_classification.py` covers:
- **Physical states:** all 4 sidecar scenarios × 10 journal phases × 10 literal
  observed states. Expected classes come from literal no-effect equivalence
  groups, plus a fully literal 10×10 class matrix for the WAL+SHM scenario.
- **Mutations:**
  - duplicate identities, `links = 2`, non-exclusive, reparse, non-regular
  - inconsistent absent reports, unknown objects, an L14 leftover, a wrong
    location directory
  - main-archive occupancy: M still at L1 after archival, M missing from L15,
    unknown X at the vacant L1, Si published while L15 lacks M, L15 occupied
    before archival
  - every directory/anchor drift
  - each UUID binding
  - phase boundaries and rule precedence
- **Shape refusals:** surface as `ValidationError`, including unsupported
  version 99, incorrect location count and incorrect name order.

Step loopholes are covered in `test_models.py`:
- `PUBLISH_MAIN` at `identity_main_archived`
- `ARCHIVE_MAIN` at `identity_published`, or for operations
- `ARCHIVE_SIDECAR` on operations sidecar phases (MA-5/MA-7)
- any publish with `replaced` set

**Checks:** 71 pure tests and pinned formatting pass; see CHECKS.md.

The literal tables now live in the data-only `tests/custody_support/projection_tables.py`.

## Held-main content classification (in-place design §6 block)

**Status:** source approved through `337b2603` (review 1afc6d7e). The author ran
no checks; coordinator checks pass: 93 pure tests, pinned formatter (20 files). Pure helper
only, from `../inplace-design/README.md` §6 (review
68150251 approved this narrow block). Existing v2 types, codec and oracles are
unchanged. There is no v3 journal, phase, expected state, global classifier,
report, `migration_ready` flag or native/apply authority here.

| Object (`custody/models.py`) | Outcome |
|---|---|
| `ContentState` | `original`, `new`, `unknown`, `substituted`: fixed safe labels. |
| `ContentFingerprint(length, sha256)` | Strict: `length` an exact int in `[0, 2^63)` (no bool/float/str); `sha256` exactly 64 lowercase hex, no coercion. `sha256` has `repr=False`; validation errors hide input. |
| `ObservedMainContent(identity, fingerprint)` | Raw observation; `fingerprint=None` means content unavailable. |
| `ExpectedMainContent(identity, original, new)` | Trusted expectation; equal original/new fingerprints refused (`custody_content_ambiguous`). |
| `ExpectedMainContent.classify(observed)` | First match: identity differs → `substituted` (even without content); no fingerprint → `unknown`; equals `original` → `original`; equals `new` → `new`; else `unknown`. Length and digest must both match. |

Limits: the models compute no hashes and read no files. A matching digest is an
integrity check against our own expectation, not authentication, custody or
freshness. `model_dump()` includes the digest; dumps are private, not safe
reports — only `ContentState` labels are report-safe. No label authorizes
advancing a journal, retrying a write or clearing a gate.

**Tests:** `tests/test_custody/test_content.py` (hand-written 8-cell literal
oracle, length/digest mismatches, field bounds, equal-pair refusal,
immutability, repr/error privacy).

Still INCOMPLETE: global v3/journal, guard removal, ID-3 backup access, native
adoption, P3/P5/P6/P7a/P8, live private acceptance and apply.

## Contract position

The agreed contract is unchanged by this candidate:

- Proven OS-level writer exclusion is required; without it, no enabled apply
  path is built (`node-contract.md` "Offline preservation").
- Hostile same-user substitution is listed in the production maintenance README
  as a separate apply prerequisite.

**Apply therefore stays disabled.** This candidate does not propose a weaker
default guarantee and asks the owner for no decision. Everything below is a
pure model of the *prerequisites* a future native transport and publisher must
meet. Every native protection remains unproved.

## Design

### Assessment

1. **You can't trust paths between checks.** Every check that goes by absolute
   path is a TOCTOU window. The existing lexical `validate_private_path` /
   `lstat` / `is_dir` sequence races with same-user changes (MJ-1).
2. **Sharing modes alone don't protect a directory.** In v1.8, a
   `FILE_WRITE_ATTRIBUTES` open set a junction on a held directory despite the
   handle's sharing mode.
3. **Anchoring covers one case only.** v1.9 showed that an owned anchor, held
   without delete sharing, keeps *that* directory nonempty, and NTFS refused to
   convert it (error 145). That says nothing about the ancestor directories, or
   about an empty leaf before its anchor exists.
4. **Proposed narrowing: make the effects relative to held handles.** Every
   archive and publish effect is described as a rename through held, anchored
   directory handles, using fixed single-component names. If P2 and P3 are
   proved, renaming or junctioning an ancestor cannot redirect an effect.
5. **Ancestor substitution is detected, not prevented.** The transport
   re-resolves each held handle's final path. Any difference refuses, and the
   pending startup marker keeps the root stopped.
6. **Threat-source distinction (TM-1).** The canonical node contract requires
   proven OS-level writer/mapping/sidecar exclusion and isolation of untrusted
   graph code. Production maintenance README also identifies filesystem
   substitution races as an apply prerequisite. These are required engineering
   proofs (P7a). Arbitrary hostile host code using the owner's account, including
   process injection or DACL takeover, is a broader threat (P7b): the canonical
   contract does not state it, and our earlier text incorrectly called it an
   existing requirement. No guarantee or owner acceptance of P7b is asserted.
   Its classification remains unresolved; it does not invent an extra gate now.
   All canonical requirements remain, and apply stays disabled pending proofs.

### What the pure models can and cannot establish

- **What they do:** the models validate the facts a transport *reports*:
  - object identities
  - handle sharing
  - anchor placement
  - directory and file names
  - operation binding
  - stage containment
  - journal phase

  They refuse inconsistent or incomplete reports.
- **What they cannot do:** they cannot prove a report is true, fresh, or still
  true after the call. No field, boolean or equality result creates custody,
  exclusion or permission. The plan is a description of required effects, not
  authority to execute them.

### Fixed names (in `settings.py`)

| Location | Fixed names |
|---|---|
| Store directories (below the admitted root) | `langflow/` (identity store), `operations/` (operations store) |
| Store artifacts | `flow.db`, `flow.db-wal`, `flow.db-shm` |
| Inside every held directory | anchor `custody-anchor` |
| `maintenance/<operation-id>/` | stage `<store>-flow.db.stage` |
| `maintenance/<operation-id>/` | archive `<store>-flow.db-wal.archived` and `<store>-flow.db-shm.archived` |

The maintenance directory name must equal the manifest's operation UUID.

### Publication plan prerequisites

The plan is built by `CustodyAdmission.plan(manifest, operation_id,
journal_phase)`. It requires all of the following:

1. The journal is at `staged` for the same operation UUID. The caller passes
   these from the production `MaintenanceRecord` on extraction. The journal
   attests reported progress only.
2. A new transport re-observation is equal to the admitted manifest. The model
   can only check that equality. That the transport actually re-read held
   handles is a native obligation (P1).
3. Both stage observations are admitted: held exclusively, regular, not a
   reparse point, `links == 1`, inside the held maintenance directory under
   their fixed names, distinct from every admitted object, and on one volume.

The seven v2 steps follow the proposed v2 journal order: operations first, then
identity. Within each store come WAL, then SHM, then (identity only) the main
archive, then the main publish. Each step is bound by a fixed phase table to one
store, one role and its allowed actions:

| Action | Meaning |
|---|---|
| `archive_sidecar` | A present identity sidecar moves to its fixed archive name. Not allowed for operations sidecars. |
| `confirm_sidecar_absent` | Records an absent-sidecar transition. |
| `archive_main` | The identity main M moves, without replacement, to `identity-flow.db.archived`. |
| `publish_main` | The stage moves, without replacement, to the vacant `flow.db`. |

**History:** the earlier reviewed v1 plan *replaced* the identity main. The v2
candidate (approved main-archive design) archives it instead. Production at
`7b4bebb5` is unchanged.

`confirm` only succeeds before the first step, because later observations
differ by design. A per-step expected-state projection for the publisher and
reconciler is not designed yet.

### Refusal boundary (CU-5 disposition)

`CustodyAdmission` translates exactly these into `CustodyRefused`, with
suppressed cause and fixed code:

- `OSError` from the transport. Its domain contract: native failures, plus
  `CustodyTransportError` for unsupported or uncertain results.
- `ValidationError`, from invalid observations.

Any other exception is a programming defect, and it propagates unchanged on
purpose: catching it would hide bugs. It is still fail-closed, because the
pending journal blocks startup. Keeping such diagnostics out of user-visible
output belongs to the future maintenance CLI boundary, which does not exist in
this block.

## Maintained vs experimental boundaries

- **Maintained (production `7b4bebb5`, untouched):**
  - the journal
  - `MaintenancePhase`
  - `MaintenanceRecord`
  - `MaintenanceError`
  - the startup gate
  - the private-directory helper
- **Experimental (this directory):** models, transport protocol, admission,
  errors and tests.
  - `JournalPhase` mirrors production `MaintenancePhase` *values* only, so these
    tests can run. On extraction, use `MaintenancePhase`/`MaintenanceRecord`.
  - `CustodyRefused` and `CustodyTransportError` become documented subclasses of
    the production errors.
- **Out of scope:**
  - SQLite content admission. Populated unclassified incoming-reference tables
    and project `auth_settings` stay blockers of the inspect phase. No database
    is opened here.
  - backup, staging, durability
  - the reconciler
  - credentials and vault references, which are never touched

## Objects and method outcomes

| Object | Method | Outcome |
|---|---|---|
| `FileIdentity` | validation | volume + 128-bit ID; null ID refused |
| `ArtifactRole` | `file_name()` | `flow.db`, `flow.db-wal`, `flow.db-shm` |
| `StoreRole` | `directory_name()`, `stage_name()`, `archive_name(role)` | fixed names; archive names for sidecars and identity main |
| `JournalPhase` | `publication_binding()` | (store, role, allowed actions) for the seven v2 publication phases, otherwise `None` |
| `ArtifactObservation` | validation | absent is explicit; present must be regular, non-reparse, `links == 1`, held exclusively |
| `DirectoryObservation` | validation | refuses reparse, non-local-NTFS, moved final path, delete sharing not denied, unnamed/multi-component name, missing/unheld anchor, anchor not a child named `custody-anchor` of this directory, collision, volume mismatch |
| `StoreObservation` | validation, `artifact`, `identities` | fixed directory name, exact role order, one volume, distinct identities, no orphan sidecar |
| `StageObservation` | validation | fixed stage name, admitted held regular file, parent distinct, same volume |
| `CustodyManifest` | validation | maintenance name equals the operation UUID; source main present; destination wholly absent; all objects distinct; one volume |
| `CustodyManifest` | `confirm(observed)` | exact equality, else `CustodyRefused` |
| `CustodyManifest` | `publication_plan(identity_stage, operations_stage, journal_phase)` | requires `staged`, stages in the maintenance directory and distinct/same volume; seven phase-bound v2 steps |
| `PublicationStep` | validation | phase/store/role/action binding, names, action shape, `replaced` always None, distinct directories and objects, one volume |
| `CustodyTransport` | `observe_store`, `observe_maintenance`, `observe_stage` | **protocol only**; failures raise `OSError` |
| `CustodyAdmission` | `admit(op)` | source, then destination, then maintenance; domain failures become `CustodyRefused` |
| `CustodyAdmission` | `confirm(manifest)` | new re-observation must equal the manifest |
| `CustodyAdmission` | `plan(manifest, op, phase)` | operation/phase precondition, `confirm`, stage observation, plan |
| `CustodyRefused`, `CustodyTransportError` | — | fixed code; pickle without arguments |

There is no publisher, no marker-clear API and no restore API.

## Missing proofs (each blocks apply)

| ID | Missing proof |
|---|---|
| P1 | Native transport: relative `NtCreateFile` (`RootDirectory`), `FILE_OPEN_REPARSE_POINT`, `GetFinalPathNameByHandleW`, `FileIdInfo`, `FileAttributeTagInfo`, anchor placement and stage containment by handle, and re-reading held handles for `confirm`. |
| P2 | Handle-relative rename (`FILE_RENAME_INFO.RootDirectory`) across two held directories on the pinned runtime. v1.3 covered only `RootDirectory = NULL` with absolute names. |
| P3 | Relative effects unaffected by ancestor rename or junctioning. |
| P4 | Empty-leaf bootstrap (create relative to the root, anchor, then check the reparse tag). Detect-and-refuse only; the window before the anchor exists is not prevented. |
| P5 | Root-chain acquisition and parent binding of the store/maintenance directories. These are not modeled here. |
| P6 | Durability, power loss, paired reconciliation, ACL verification by handle, capacity. |
| P7a | Filesystem substitution affecting admitted custody: required detection/refusal and exclusion proofs, including path/ancestor/record binding. |
| P7b | Arbitrary same-account host compromise (injection/DACL takeover): not stated in the canonical contract; no guarantee or owner acceptance asserted, classification unresolved. |
| P8 | Sidecar re-creation between the absence check and publication by non-SQLite same-user code. v1.3 covers SQLite clients only. |

## Checks

Pure tests in `tests/test_custody/` use synthetic identities and `FakeTransport`.
They make no filesystem, process, network or native call.

- **Previous revision:** the coordinator recorded its actual checks in
  `CHECKS.md` (24 tests passed, Black passing). They covered only the previous
  revision.
- **This revision:** coordinator tests and formatting passed; see the correction checkpoints in `CHECKS.md`.

The coordinator's command, run from this directory:

```powershell
C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v
```

Then run the pinned `black --check --diff --no-cache .`. Passing tests establish
only pure model/admission behaviour, never native protection.


Coordinator projection validation: `ExpectedLocation` also refuses names outside
the owned protocol names, object/directory identity collisions, and different
volumes. Standalone test helpers remain in function-only support modules.

Native evidence update: the sibling `native-relative-io` packet is independently
approved through `549c97c` and demonstrates relative opens, full object IDs,
non-replacing relative rename and collision refusal on synthetic fixture files.
That is narrow P1/P2 supporting evidence, not the complete custody, replacement,
content-verification, durability or P3-P8 guarantees listed above.


ExpectedLocation scope (PJ-1): it is a value returned by PublicationRecord.expected,
not an admission boundary for caller-supplied locations. Only expected() binds the
file name to the record's directory roles. Future report/classification consumers
must obtain expectations through that method, never construct them from raw input.
Raw observations use distinct Reported* types. A standalone ExpectedLocation does
not establish custody or a directory role.


TM-1 source check: canonical node contract lines169-214 and317-406 requires
writer exclusion and broker/worker isolation; decision0009 is about live GitHub
selection and grants, with no arbitrary-host-compromise requirement. A full grep
of the canonical contract found no injection/DACL/malware requirement. Production
maintenance README47-49 addresses filesystem substitution, not generic host
compromise. This corrects an experimental attribution error, not the requirements.
The model's self-reported R remains no proof of record authenticity; native
record custody and all required exclusion/isolation acceptance remain unproved.

Codec coordinator corrections: structural parsing translates decoder recursion
and integer-digit-limit refusals into the same safe domain refusal, without
catching programming errors in model validation. The raw version must be a JSON
integer before Literal[2] validation; this prevents Literal equality accepting
2.0. Test helpers are methods on their owning TestCase (no mixed class/function
module). Uppercase mutation uses an anchor ID containing A-F and rejects no-op
mutations. These are current input-boundary checks, not compatibility states.
