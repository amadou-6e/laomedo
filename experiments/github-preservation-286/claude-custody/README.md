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

## Publication-record projection (reconciliation design §0)

The design is in `../reconciliation-design/README.md` (§0, §2, §3.1, §6, §7.1–7.2).
This block contains only two pure models and one method. These are deferred, as
the design says:
- persistence
- IO
- native effects
- raw report types
- `classify`
- journal changes

| Object / method | Outcome |
|---|---|
| `ExpectedLocation(directory, name, identity \| None)` | One fixed location's expected content. `None` means absent. Refuses an identity equal to its own directory. |
| `PublicationRecord(version, operation_id, manifest, identity_stage, operations_stage, record_identity)` | `version` is `Literal[1]`. Refuses a UUID different from the manifest's (`custody_operation_unbound`). The plan must be derivable at `staged`, otherwise `custody_record_plan_refused`: wrong stage role or parent, aliased stages, or a stage colliding with an admitted object. Refuses R equal to any directory, anchor, artifact or stage identity (`custody_identity_collision`), or R on another volume (`custody_volume_mismatch`). Every refusal surfaces as a Pydantic `ValidationError`. |
| `PublicationRecord.expected(phase)` | Exactly 14 `ExpectedLocation`s in L1–L14 order, for the nine phases `staged`…`completed`, built from the §2 invariants and step deltas. `intent`/`backed_up` raise `CustodyRefused`. |

**Fixed names (`settings.py`):** L13 is `publication.json` and L14 is
`publication.json.pending` in the maintenance directory. L14 is always expected
absent.

**What the record is:** a description of admitted facts *as recorded*. It cannot
prove native custody, freshness or record integrity: R is self-reported, and
same-UUID substitution is part of P7. It grants no authority to publish, advance,
continue or clear anything.

The existing identity-main replacement is unchanged. From `identity_published`
onward, the old main M is in no location and survives only in the backup.

**Tests:** `tests/test_custody/test_projection.py` uses independent literal L1–L14
tables for four scenarios: WAL+SHM, WAL only, none, and SHM only, which the
manifest also admits. It does not derive expectations from `expected()`.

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
6. **Hostile same-user code.** A process running with the same token can inject
   into or terminate the maintenance process, rewrite DACLs it owns, and write
   after handles are released. Nothing at this layer is claimed to prevent that.
   This is the existing open apply prerequisite (P7). It keeps apply disabled.
   It is not a reason to narrow the contract.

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

The six steps follow the production journal order. Operations goes first, then
identity. Within each store, WAL, then SHM, then main. Each step is bound by a
fixed phase table to exactly one store and role:

| Action | Meaning |
|---|---|
| `archive_sidecar` | A present sidecar moves to its fixed archive name. |
| `confirm_sidecar_absent` | Records an absent-sidecar transition. |
| `publish_main` | The stage moves from its fixed stage name to `flow.db`. It replaces exactly the admitted main, or requires absence when there is none (operations). |

The current reviewed journal *replaces* the identity main. Every original row
is preserved by the verified backup (contract requirement). An alternative is to
archive the old main by handle before publishing without replacement. That is a
technical hardening option for the reviewers of a future publisher, requiring a
new journal phase. It is not an owner decision and is not adopted here.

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
| `StoreRole` | `directory_name()`, `stage_name()`, `archive_name(role)` | fixed names; archive names only for sidecars |
| `JournalPhase` | `publication_target()` | (store, role) for the six publication phases, otherwise `None` |
| `ArtifactObservation` | validation | absent is explicit; present must be regular, non-reparse, `links == 1`, held exclusively |
| `DirectoryObservation` | validation | refuses reparse, non-local-NTFS, moved final path, delete sharing not denied, unnamed/multi-component name, missing/unheld anchor, anchor not a child named `custody-anchor` of this directory, collision, volume mismatch |
| `StoreObservation` | validation, `artifact`, `identities` | fixed directory name, exact role order, one volume, distinct identities, no orphan sidecar |
| `StageObservation` | validation | fixed stage name, admitted held regular file, parent distinct, same volume |
| `CustodyManifest` | validation | maintenance name equals the operation UUID; source main present; destination wholly absent; all objects distinct; one volume |
| `CustodyManifest` | `confirm(observed)` | exact equality, else `CustodyRefused` |
| `CustodyManifest` | `publication_plan(identity_stage, operations_stage, journal_phase)` | requires `staged`, stages in the maintenance directory and distinct/same volume; six phase-bound steps |
| `PublicationStep` | validation | phase table binding, names, action shape, distinct directories, moved/replaced distinct from each other and from directories, one volume |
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
| P7 | Hostile same-user resistance (existing contract prerequisite). |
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
