# Main-archive design: archive M, then publish without replacement (#286)

**Design only.** There is no code, no execution, no journal or production
change, and no native operation.

**Status:**
- The initial review returned REVISE (MA-1/MA-2). The focused recheck approved
  this design as the basis for **pure** v2 model, plan, projection and
  classifier changes only.
- Those pure changes are implemented and independently approved through
  44caf5df in `../claude-custody/`; 71 pure tests and formatting pass. See its
  CHECKS.md for exact coverage and pending native prerequisites.
- No production, journal, native or persistence change exists.

**The alternative stays disabled** until every proof in
§7 is accepted. This is technical preservation hardening of D-B. It is not an
owner policy gate, and it asks no owner decision.

**Inputs read:**
- pure custody/classifier models (`1944024`)
- `../reconciliation-design/README.md`
- production `MaintenancePhase`/`MaintenanceIntent`/`MaintenanceRecord`
  (`7b4bebb5`)
- `node-contract.md` "Offline preservation" (~380–405)
- `../native-relative-io/REPLACEMENT-PROTOCOL.md`, `CHECKS.md`

## 1. Why: replacement evidence (narrow, not generalized)

**replace-target-v1** (POSIX class 65, flags `0x3`, relative `RootDirectory`):

| Case | Setup | Result |
|---|---|---|
| A | M held denying DELETE | the independent delete open and the replace both failed `0xC0000043`; originals intact |
| B | M held sharing DELETE | the replace succeeded |
| C | an independent handle moved M away, and X took the name | the replace replaced X, not M (`target_binding=disproved`) |

**Conclusion, limited to that pattern:** with M's holder sharing DELETE, a
replace by name is not bound to M.

**Not tested:**
- legacy class 10 `ReplaceIfExists`
- other holder or DELETE-sharing combinations
- a holder that denies DELETE while the replacer holds M's own handle

Nothing here claims replacement is impossible in general.

## 2. Proposal

Insert **one** checkpoint, `identity_main_archived`, between
`identity_shm_archived` and `identity_published`:

1. **`identity_main_archived`:** M (held with `DELETE | READ_DATA |
   READ_ATTRIBUTES`, share 0) moves **without replacement**, relative to held
   handles, from `langflow/flow.db` to `maintenance/<op>/identity-flow.db.archived`.
   The target must be absent.
2. **`identity_published`:** Si (held exclusive with DELETE) moves without
   replacement from its stage name to `langflow/flow.db`, which must be vacant.

**Every publish has `replaced = None`.**
- The logical result is unchanged: the same name holds Si.
- Preservation improves: M stays retained as an object, in addition to the
  separate verified backup of its rows.
- Collision refusal (`0xC0000035`) avoids relying on the disproved exact-M
  claim for the tested POSIX candidate; it makes no universal impossibility claim.

## 3. Model extensions (described; not implemented)

| Element | Change |
|---|---|
| `JournalPhase` / production `MaintenancePhase` | add `identity_main_archived`. The order becomes `… identity_shm_archived → identity_main_archived → identity_published → verified → completed`, and `advance` stays immediate-successor only. |
| `StoreRole.archive_name(role)` | allow `MAIN` **only for `IDENTITY`**, giving `identity-flow.db.archived`. Operations-main archival stays refused. |
| `PublicationAction` | add `ARCHIVE_MAIN` |
| Phase table | binds phase → (store, role, allowed actions) |

**Phase table:**

| Phase | Store | Role | Allowed action |
|---|---|---|---|
| `operations_wal_archived` | operations | WAL | `CONFIRM_SIDECAR_ABSENT` only (destination admitted empty) |
| `operations_shm_archived` | operations | SHM | `CONFIRM_SIDECAR_ABSENT` only (destination admitted empty) |
| `operations_published` | operations | main | `PUBLISH_MAIN` only |
| `identity_wal_archived` | identity | WAL | `ARCHIVE_SIDECAR` or `CONFIRM_SIDECAR_ABSENT` |
| `identity_shm_archived` | identity | SHM | `ARCHIVE_SIDECAR` or `CONFIRM_SIDECAR_ABSENT` |
| `identity_main_archived` | identity | main | `ARCHIVE_MAIN` only |
| `identity_published` | identity | main | `PUBLISH_MAIN` only |

With two phases now reaching (identity, main), the step validator must check the
**action** against the phase. Without that, a standalone `PUBLISH_MAIN` at
`identity_main_archived` (or `ARCHIVE_MAIN` at `identity_published`) would be
the same kind of loophole as CU-1/CU-7.

**`PublicationStep` with `ARCHIVE_MAIN` is valid only if:**
- the store is identity and the role is main
- `name == "flow.db"`
- `maintenance_name == "identity-flow.db.archived"`
- `moved` is the admitted M (not None)
- `replaced` is None
- the directories are distinct, and moved differs from both directories
- everything is on one volume

**`PUBLISH_MAIN`** requires `replaced is None` for both stores and `moved` = that
store's stage.

**Plan:** seven steps. M must be present (already required by admission).

**`PublicationRecord`:**
- `version` becomes `Literal[2]`, binding the archive plan.
- The validation is otherwise the same.
- Validation must also show that L15 is distinct from every recorded object
  name.

## 4. Expected state: 15 locations, 10 publication phases

L1–L14 are unchanged. Add **L15**: maintenance/<op> `identity-flow.db.archived`.
It is absent until `identity_main_archived`.

| J | Delta from the predecessor's E |
|---|---|
| `staged` … `identity_shm_archived` | as in reconciliation §2 |
| `identity_main_archived` | M moves L1 → L15; L1 becomes absent |
| `identity_published` | Si moves L7 → L1 (L1 was absent; no replacement) |
| `verified`, `completed` | none |

**Invariants:**
- In every E(J), from `staged` through `completed`, **each recorded file-artifact identity
  (M, present W/S, Si, So and R) occupies exactly one location.** Directory
  and anchor identities remain in the separate invariant directory facts. M is never unaccounted for.
- L13 = R and L14 absent throughout.
- `expected()` refuses `intent`/`backed_up`.

**Version and shape boundary (MA-1):** PublicationRecord, JournalRecord and
ReportedState all accept only Literal[2]; ReportedState requires exactly 15 fixed
locations. Production intent and record will also accept only version 2 in the
separate production packet. Version agreement is enforced by that common parsing
boundary before classify; no unreachable mixed-version predicate is added inside
models that can only contain 2. Unsupported/mixed raw versions fail validation and
the future invocation remains stopped/unobservable. The oracle tests unsupported
versions at parsing, without reconstructing retired v1 states or bypassing typed
validation. No 15-versus-14 strict zip reaches classification.

**Classifier:**
- The successor domain becomes `staged`…`identity_main_archived`.
- The predecessor domain becomes `operations_wal_archived`…`identity_published`.
- `identity_main_archived` is a physical-effect phase, so its neighbours differ.
- Rules 5–7 stay mutually exclusive.
- The UUID, custody and RC-8 rules are unchanged.

**Independent oracle plan (literal, never derived from `expected()`):**
- Tables: 15 columns × 10 phases × 4 sidecar scenarios (WAL+SHM, WAL, none,
  SHM).
- Literal deltas, for example WAL+SHM `0,0,2,2,2,2,2,0,0`.
- Literal state groups, for example WAL+SHM `0,0,0,1,2,3,4,5,5,5`.
- A fully literal 10×10 class matrix for WAL+SHM.
- Conservation: M is present exactly once in all ten phases.
- **Mutations, all `divergent`:**
  - M still at L1 after archival
  - M absent from L15
  - an unknown X at the vacant L1 during `identity_main_archived`
  - Si at L1 while L15 lacks M
  - L15 occupied before archival
- **Step loopholes:** `PUBLISH_MAIN` at `identity_main_archived`, `ARCHIVE_MAIN`
  at `identity_published`, `replaced` set on any publish, `ARCHIVE_MAIN` for
  operations, and (MA-7) `ARCHIVE_SIDECAR` at `operations_wal_archived` or
  `operations_shm_archived`. All must be refused.

## 5. Journal and version compatibility

- **Production change required, not made here.** Production `MaintenancePhase`
  is an ordered enum with immediate-successor `advance`, and `MaintenanceIntent`/
  `MaintenanceRecord` carry `version: Literal[1]`. Inserting a value changes the
  successor of `identity_shm_archived`, so it must be a **new protocol version**
  (`version: 2` on both intent and record). That needs a production change plus
  independent review.
- **Choose v2-only parsing (MA-2 option a).** The new production intent/record
  and experimental journal/record/report types are Literal[2] only. The new
  immediate-successor tuple contains the archival phase and is used only after
  v2 parsing. There is no v1 advance path or version-indexed compatibility table.
  A mismatched raw intent/record pair cannot both parse; read refuses before
  any advance and leaves bytes untouched. Tests use current v2 plus an unsupported
  version value to verify this boundary, not a reconstruction of retired behavior.
- **Never reinterpret (MA-6).** A persisted v1 intent or record, especially one
  at or beyond `identity_shm_archived`, is **unreadable by v2 code**: it fails
  v2 parsing, so it stays stopped behind the unchanged pending-marker startup
  refusal. It is never read as a v2 plan, never advanced through
  `identity_main_archived` and never rewritten. Its v1 replace semantics belong
  only to its own separately scoped recovery.
- **Mixed or unknown versions fail closed.** A v1 intent with a v2 record (or
  the reverse), or any unknown version, is refused at parsing. The startup gate
  is unchanged: any pending marker refuses startup, whatever its version.
- **No assumptions about existing journals.** This design does not assume that
  real v1 journals don't exist, and it mutates none. Recovering an existing v1
  operation has its own scope. No v1 apply path exists today, so no
  compatibility shim or retired-graph test is proposed.
- **No human is asked anything** until a concrete pending v1 operation is
  actually found.

## 6. Safe observation conditions (pure classification and future publisher)

**Before `ARCHIVE_MAIN`:**
- L1 = M, held exclusively, `links == 1`.
- L2/L3 are absent, and their archives match the journal.
- L15 is absent.
- Directories and anchors are unchanged.

**After it:** L1 absent, L15 = M (the same identity through the held handle),
and L2/L3 still absent.

**Before `PUBLISH_MAIN` (identity):**
- L1 is re-observed absent through the held store directory.
- L2/L3 are absent.
- Si is at L7, held exclusive.

**After it:** L1 = Si, L7 absent, L15 = M, and L2/L3 absent.

**Any deviation stops**, with the marker kept and all artifacts retained.
Deviations include an unknown object at L1, a reappearing sidecar, or a wrong
identity. There is no automatic WAL drop, no fallback overwrite or replace, no
restore and no retry.

## 7. Native proof protocol (fixed before any future collection; not written as code)

The protocol is `archive-publish-v1`. Each case uses a fresh
`laomedo-286-archive-` root containing:
- held `store/` and `maintenance/` directories (deny DELETE sharing)
- synthetic M at `store/flow.db`
- Si at `maintenance/identity-flow.db.stage`

No reparse points are created, no ACL or process controls change, and no cleanup
is performed. All moves are non-replacing, so no target is unlinked.

**Case 1 (positive):**
1. Open M with `DELETE | READ_DATA | READ_ATTRIBUTES`, share 0. Record
   `succeeded` for the returned handle (not an invented raw success status),
   or the actual failure code. If it fails, do not move anything.
2. Move it without replacement into the held maintenance directory as
   `identity-flow.db.archived`.
3. Observe `store/flow.db` absent through the held store directory; record
   actual `STATUS_OBJECT_NAME_NOT_FOUND` (`0xC0000034`). Then hold Si exclusive
   with DELETE and record its open outcome.
4. Publish it without replacement to `store/flow.db`.

Record statuses, location labels for every name, identities through the held
handles, and bytes. All originals must be retained.

**Case 2 (negative control):**
1. Same archival as case 1.
2. Create unknown X at the vacant `store/flow.db` and close it.
3. Attempt the Si publish.

Expect `0xC0000035`, with M at the archive, Si at the stage name and X at
`flow.db`, all with intact bytes. Any other code is unclassified; there is no
fallback.

**Case 3 (archive collision):** fresh M and Si, plus unknown Y already at the
archive name. Open M exclusively, attempt its non-replacing archival, expect
0xC0000035 and stop before publishing. M remains at L1, Si at stage and Y at
archive, all with original identities and bytes intact. Unknown codes remain
unclassified; no overwrite, cleanup or fallback is attempted.

**Report:** safe labels, statuses, booleans, source hashes and runtime only.
`migration_ready` is always false.

**What collision refusal does not solve.** The vacancy window between the two
moves leaves the name `flow.db` absent. Refusal only **detects** an occupant
afterwards. It does not prevent any of these:
- the old launcher, or a new SQLite client, creating a fresh database
- a writer creating sidecars beside the vacant name (P8)
- a durability or power-loss reorder (P6)

The contract requires **proven OS-level writer exclusion throughout** snapshot,
staging and publication. This design does not reduce that to detection. A
directory handle's share mode alone does not exclude child creation by others:
v1.7 showed child creation continuing under a held directory, and held
directories keep WRITE sharing (U3).

The exact old-launcher gate and writer-exclusion proof need their own separate
acceptance. Until then the alternative stays disabled.

## 8. Capacity, scope, threats

- **Capacity:** peak usage includes M retained at L15, both stages, the archived
  sidecars, the record and the journal, plus the separate full backup. M's space
  is **not** subtracted. The backup's copy of the original rows remains separate
  from the archived M object.
- **Out of scope:** a root/namespace change, or a dedicated OS principal, would
  be additional design and scope. Neither is recommended nor assumed here.
- **P7a (required, still open):** filesystem-substitution controls. These are
  held relative handles, identity re-checks, non-replacing moves and collision
  refusal. Same-user substitution of record or names remains unproved.
- **P7b:** generic arbitrary host compromise is not canonically stated. This
  design gives no guarantee against it and seeks no owner acceptance of it.

## 9. Technical blockers (no owner decision)

1. Production `MaintenancePhase` v2 plus the intent/record version bump, with
   independent review.
2. A pure model, plan, step-table and classifier extension with the literal
   15×10 oracle.
3. A `archive-publish-v1` native fixture collection and review.
4. Proven writer exclusion over the vacancy window: old launcher, SQLite
   clients, sidecars (P8).
5. Durability of the two moves and the record (P6).
6. Ancestor and root-chain (P3, P5).
7. P7a substitution controls.
8. Only if a concrete real v1 pending operation is encountered: preserve it stopped
   and select its recovery scope. A general v1 reconciler is not an unconditional
   prerequisite for new v2 operations or a reason to retain retired-state tests.

Apply stays disabled. No result here is a proof.

## Contract traceability (MA-3)

The proposed mechanism maps the contract's same-volume replacement outcome to two same-volume
non-replacing moves: preserve original M under maintenance, then put the same
verified Si object/content at the original identity-main name. This changes the
mechanism and adds preservation; it does not weaken the named-state, exact-ID,
backup or writer-exclusion requirements. A canonical specification wording update
will accompany any production protocol change; none is made by this experiment.

MA-1/MA-2 corrections are version 2-only parsing and 15-location reporting. MA-4
adds the exclusive-open observation, explicit vacancy observation and archive-
collision control. MA-5 tightens operations sidecar phases to confirm-absent,
matching current empty-destination admission. No executable code or effect exists.
