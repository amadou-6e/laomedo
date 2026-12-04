# Reconciliation design: expected state per publication step (#286)

**Design only.** There is no code, no execution and no native effect. It is
based on the approved pure custody candidate (`../claude-custody`, `e5dac7f`)
and the production journal at `7b4bebb5`. It changes neither.

**Status:**
- The initial design review (`b96eaa2d → da2bd187`) returned **REVISE**
  (RC-1..RC-7).
- Corrected design independently approved at `fea89fb5`. Projection implementation was approved at `901ea24a`; raw reports/classification and TM-1 attribution correction were approved at `19440243`. Native effects remain unimplemented/unproved.
- Nothing here makes migration or apply ready. Required native exclusion/isolation proofs remain open, so apply stays disabled. Filesystem substitution under custody (P7a) is distinct from arbitrary same-account host compromise (P7b), which is not stated by the canonical contract; no guarantee or owner acceptance of P7b is asserted.

**Current candidate note:** the experimental candidate in `../claude-custody/`
now implements the approved v2 refinement in `../main-archive-design/README.md`:
- `identity_main_archived` is inserted
- L15 `identity-flow.db.archived` retains M
- every publish has `replaced = None`
- record, journal and report types are version 2 only

That pure implementation is independently approved through 44caf5df. Coordinator pure
tests and formatting pass; see the candidate CHECKS.md for exact scope. The v1 replace
semantics, 14 locations and 9 phases below are the historical, reviewed basis
and are kept unchanged as history. Nothing here is a production, journal,
persistence or execution change.

## 0. Scope of the next implementable block (RC-1 decision)

The **only** next pure block is:

- `ExpectedLocation`
- `PublicationRecord` (validation only)
- `PublicationRecord.expected(phase)`

It is tested by an independent literal oracle (§7.1–7.2). It stays pure and
effect-free.

**Deferred**, described in this design but not to be implemented yet:
- raw observation models (§3.2)
- `classify` (§4)
- record persistence (§3.1), which is an unimplemented native prerequisite
- every native effect

## 1. Fixed inputs (verified against the bounded production source)

### Journal

- **Phases:** values and order are exactly production `MaintenancePhase`
  (`models.py`), mirrored by `JournalPhase`:

  `intent → backed_up → staged → operations_wal_archived →
  operations_shm_archived → operations_published → identity_wal_archived →
  identity_shm_archived → identity_published → verified → completed`

- **Record fields:** a production `MaintenanceRecord` carries `version`
  (`Literal[1]`), `operation_id` and `phase`. It has no identities, paths or
  digests.
- **`advance`:** accepts only the immediate successor.
- **`MaintenanceJournal.read(operation_id)`:**
  - checks that the intent marker's UUID equals the requested UUID
  - checks that the journal record's UUID equals it too
  - does both under the cooperative lock
- **How the journal writes:**
  - The intent marker is written by path with `open("xb")` (`journal.py`).
  - Records are published by a path-based temporary file plus `MoveFileEx`.
    That leaves `<uuid4>.tmp` names in `maintenance/<op>/`, and those are never
    auto-deleted.
  - These path-based writes are a known accepted risk (MJ-1). They are **not**
    a precedent for the publication record below.
- **Ceiling:** `MAX_RECORD_BYTES = 4096` (`settings.py`), for journal records
  only.
- **Startup and clearing:** startup refuses while the marker exists. There is no
  marker-clear API.

### Plan

`CustodyManifest.publication_plan(identity_stage, operations_stage, STAGED)`
gives six steps:
- For each sidecar: `archive_sidecar` if present, `confirm_sidecar_absent` if
  absent.
- Then `publish_main` for that store, operations first.

### Identity-main replacement (existing semantics, unchanged)

`identity_published` *replaces* `langflow/flow.db`. The admitted old main's
object M is unlinked by the replacing rename and is **not** archived. Every
original row survives only in the verified backup (`backed_up`), which is the
contract requirement.

- After that step, M is unobservable.
- Archiving M by handle remains an optional technical hardening that would need
  a new journal phase. It is not modelled here, and no new phase or owner gate
  is proposed.
- The native semantics of a *replacing* relative rename are unproved (RC-5,
  §8).

## 2. Locations and expected state

A **location** is a pair: (held directory identity, fixed single-component
name). Its expected content is either one object identity or `absent`.

| # | Directory | Name | Content at `staged` |
|---|---|---|---|
| L1 | identity store | `flow.db` | source main M |
| L2 | identity store | `flow.db-wal` | source W or absent |
| L3 | identity store | `flow.db-shm` | source S or absent |
| L4 | operations store | `flow.db` | absent |
| L5 | operations store | `flow.db-wal` | absent |
| L6 | operations store | `flow.db-shm` | absent |
| L7 | maintenance/<op> | `identity-flow.db.stage` | identity stage Si |
| L8 | maintenance/<op> | `operations-flow.db.stage` | operations stage So |
| L9 | maintenance/<op> | `identity-flow.db-wal.archived` | absent |
| L10 | maintenance/<op> | `identity-flow.db-shm.archived` | absent |
| L11 | maintenance/<op> | `operations-flow.db-wal.archived` | absent |
| L12 | maintenance/<op> | `operations-flow.db-shm.archived` | absent |
| L13 | maintenance/<op> | `publication.json` | publication record object R |
| L14 | maintenance/<op> | `publication.json.pending` | absent |

**Invariant in every expected state:**
- the three directory identities and their three `custody-anchor` identities
- maintenance directory name = operation UUID

L13 and L14 names are fixed. They differ from `journal.json`, the anchor, and
the journal's `<uuid4>.tmp` pattern. The journal's own files are **not**
locations here.

### Projection `E(J)`

`expected(J)` is defined only for J in the publication domain, the **nine**
phases from `staged` to `completed`. For `intent` and `backed_up` it raises
`CustodyRefused`; no state is predicted there.

| J | Effect relative to the predecessor's E |
|---|---|
| `staged` | baseline (table above) |
| `operations_wal_archived` | none: confirm-absent |
| `operations_shm_archived` | none: confirm-absent |
| `operations_published` | So moves L8 → L4 |
| `identity_wal_archived` | if W is present, W moves L2 → L9; otherwise none |
| `identity_shm_archived` | if S is present, S moves L3 → L10; otherwise none |
| `identity_published` | Si moves L7 → L1, replacing M; M leaves all locations |
| `verified`, `completed` | none |

L13 = R and L14 = absent in every E.

**Conservation:** in each E, every recorded identity occupies at most one
location. All except M occupy exactly one. M occupies none from
`identity_published` onward.

## 3. Facts the current models cannot express, and proposals

### 3.1 Publication record (next block: model only; persistence deferred)

`PublicationRecord(CustodyModel)` reuses the canonical models without
duplicating them:

| Field | Type |
|---|---|
| `version` | `Literal[1]` |
| `operation_id` | `UUID` |
| `manifest` | `CustodyManifest` |
| `identity_stage` | `StageObservation` |
| `operations_stage` | `StageObservation` |
| `record_identity` | `FileIdentity` (R) |

**Validation:**
- `manifest.operation_id == operation_id`
- `manifest.publication_plan(identity_stage, operations_stage, STAGED)`
  succeeds. The plan is a derivability check only.
- R is distinct from every manifest and stage identity, and on the same volume.

These fields were admitted facts *when they were recorded*. Re-reading a record
re-validates its shape and those historical admissions. It does **not** prove
that they are true now.

**Binding R without a self-hash.** R is the `FileIdInfo` of the held temporary
file, read through its own handle **before** the content is serialized. That
same object is then renamed, which retains identity, as the narrow `549c97c`
evidence shows for non-replacing moves. No digest of the record's own content
is used, so nothing is circular.

R is self-reported. A same-user writer could produce a valid-looking record
with a matching R and UUID. Detecting substitution affecting admitted custody remains required (P7a). A forged same-account record is an unresolved model limitation, not an accepted security outcome; arbitrary host-compromise classification (P7b) is not established by the canonical contract.

**Size:** propose `MAX_PUBLICATION_RECORD_BYTES = 65536`.
- **Estimate:** around 22 identities at about 100 bytes of JSON each, plus
  fields, is a few KiB, which leaves a wide margin.
- **Over the limit:** a larger serialization refuses before any write.
- **Capacity check:** the pre-preparation capacity check must include 64 KiB for
  this record, in addition to the backup, the stages and the journal. The
  temporary file is the same object renamed, so it is counted once.

**Publication order** (fixed; native mechanism unimplemented, RC-3/RC-4):

1. The journal reaches `staged`, after staging is verified, through the existing
   `advance`.
2. Relative to the **held, anchored maintenance directory handle**, create
   L14 `publication.json.pending` with `FILE_CREATE`, exclusive sharing and
   `FILE_OPEN_REPARSE_POINT`. Read R from that handle.
3. Serialize the record (including R) within the ceiling. Write it and flush it
   (`FlushFileBuffers` on that handle).
4. Rename that same handle, without replacement, to L13 `publication.json`
   under the held maintenance directory.
5. Flush the directory. The mechanism and guarantee for a Windows directory
   flush are **unproved** (P6).
6. Only then perform the first publication effect.

No path-based `xb` write is used.

**Crash windows.** None of them leads to automatic retry or recovery:

| Window | Observable leftover | Result |
|---|---|---|
| before step 2 | journal `staged`, no L13, no L14 | stopped |
| steps 2–4 | L14 present (possibly partial), no L13 | stopped |
| after step 4 | L13 present and L14 absent | the only state from which classification may proceed |

A **missing record at journal ≥ `staged` is always stopped.**
- The window before the first effect can happen. It cannot be told apart from a
  record lost after effects, because without the record the identities needed
  to prove `E(staged)` don't exist.
- No `record_absent_no_effect` claim is adopted, and no state is inferred from
  path names.
- A completed record requires L14 to be absent. If L14 is present, the result
  conservatively stops.

### 3.2 Raw observations: shape versus trust (deferred, RC-1)

Strict admission models refuse divergent facts *before* classification:
- `ArtifactObservation` refuses `links ≠ 1` and non-exclusive objects.
- `DirectoryObservation` refuses a moved path and a misplaced anchor.

So observations given to a future classifier must be **raw reports**, validated
for **shape only**:
- types
- a well-formed `FileIdentity` (malformed identities stay a shape error)
- fixed names in L1–L14 order
- three directory reports

| Proposed model | Fields, as reported |
|---|---|
| `ReportedLocation` | `directory: FileIdentity`, `name`, `identity: FileIdentity \| None`, `regular`, `reparse`, `links`, `exclusive_held` |
| `ReportedDirectory` | `identity`, `name`, `reparse`, `final_path_matches`, `delete_sharing_denied`, `anchor`, `anchor_parent`, `anchor_name`, `anchor_exclusive` |
| `ReportedState` | `version`, `operation_id`, three `ReportedDirectory`, fourteen `ReportedLocation` |

These are a distinct concept: untrusted reports, not admitted custody. Any
future admission projection must be checked against them, not duplicated. Trust
decisions belong to `classify` alone.

## 4. Classification (described; not implemented in the next block)

**Signature:** `PublicationRecord.classify(journal: JournalRecord, observed:
ReportedState) -> RecoveryClass`.

`JournalRecord` is an exp mirror of production `MaintenanceRecord`: `version:
Literal[1]`, `operation_id`, `phase`. On extraction the caller passes the
`MaintenanceRecord` returned by `MaintenanceJournal.read(operation_id)`, which
has already bound the intent UUID. A transport error, a `ValidationError` from
shape, or a missing/invalid/oversized record never reaches `classify`: the
caller maps it to `unobservable`.

The function is pure. It never selects an effect, retries or advances the
journal. The first matching row wins.

| # | Domain / condition | Class |
|---|---|---|
| 1 (boundary, before the typed method) | unsupported version or other malformed shape rejected while parsing journal, record or report | caller returns `unobservable`; `classify` is not called |
| 2 | `journal.operation_id`, `record.operation_id`, `observed.operation_id`, the manifest's maintenance directory name and the observed maintenance directory name are not all equal | `unbound` |
| 3 | `journal.phase` ∈ {`intent`, `backed_up`} (a record exists, which violates the §3.1 ordering) | `record_before_staged` |
| 4 | a directory or anchor identity differs from the record; or any directory reports reparse, a moved final path, delete sharing not denied, a misplaced anchor or an unheld anchor | `custody_changed` |
| 5 | every location matches `E(J)`, and every present object is reported regular, non-reparse, `links == 1` and exclusively held | `at_recorded_phase` |
| 6 | J ∈ `staged`…`identity_shm_archived`, `E(succ J) ≠ E(J)`, and the observation matches `E(succ J)` with the same admission | `effect_ahead_of_record` |
| 7 | J ∈ `operations_wal_archived`…`identity_published`, `E(pred J) ≠ E(J)`, and the observation matches `E(pred J)` with the same admission | `record_ahead_of_effect` |
| 8 | anything else | `divergent` |

### Rule domains (RC-6)

- **Rule 6** excludes `identity_published`, because its successor `verified` has
  no effect. It also excludes `verified`/`completed`, which have no
  publication successor.
- **Rule 7** excludes `staged`, because `E(backed_up)` is undefined, and
  `verified`/`completed`, whose predecessor state is equal.
- **No predicate is evaluated below `staged`.**

### What rule 8 covers

- an unknown identity at any location (collision or substitution)
- a recorded identity missing
- one identity at two locations, or `links ≥ 2`: the reported facts are kept,
  not rejected
- an object not exclusively held, such as a sidecar SQLite still holds, which
  means exclusion was lost
- reparse or non-regular objects
- a sidecar present where absence was recorded (P8)
- M present after `identity_published`
- L14 present

### Non-effect phases

When `E(J) == E(succ J)` (confirm-absent steps, and `identity_published` →
`verified` → `completed`), the observation cannot distinguish the adjacent
phases.

`at_recorded_phase` then means only that the *physical state* matches. It
provides **no authority**:
- not to advance
- not to treat the confirm check as performed
- not to treat verification as done

The journal phase is reported progress, not proof.

### Mutual exclusivity

- Rules 6 and 7 apply only when their state differs from `E(J)`.
- `E(pred J) ≠ E(succ J)` always holds when both differ from `E(J)`, because
  effects are moves that are never undone.
- So rules 5–7 match disjoint observations, and the oracle must assert this.

### Single-rename assumption

Each physical step is one rename, assumed atomic in visibility. Power-loss
durability is unproved (P6). A reverted rename shows up as rule 5 or rule 7, and
is never acted on.

## 5. Terminal outcomes

Every class ends the invocation, leaves the pending marker and all artifacts in
place, and authorizes nothing.

| Class | Terminal meaning | What could ever follow (unbuilt; each needs review and native proofs) |
|---|---|---|
| `unobservable`, `unbound`, `record_before_staged`, `custody_changed`, `record_ahead_of_effect`, `divergent` | stopped, diagnosis required | diagnosis with safe codes; a new scope decision if real data is involved |
| `at_recorded_phase`, J ∈ `staged`…`identity_shm_archived` | stopped, physical state matches | a reviewed publisher continuation after full re-custody |
| `effect_ahead_of_record` | stopped, single physical explanation | a reviewed journal catch-up after fresh re-classification |
| `at_recorded_phase`, J = `identity_published` | stopped, publication state matches | paired SQLite verification (not designed) |
| `at_recorded_phase`, J ∈ {`verified`, `completed`} | stopped, awaiting marker clear | a marker-clear operation (does not exist) |

## 6. Named objects and outcomes

| Object / method | Block | Outcome |
|---|---|---|
| `ExpectedLocation(directory, name, identity \| None)` | **next** | one fixed location's expected content |
| `PublicationRecord` validation | **next** | version 1; UUID bound to the manifest; plan derivable at `staged`; R distinct and on the same volume |
| `PublicationRecord.expected(phase)` | **next** | 14 `ExpectedLocation`s in L1–L14 order for the nine-phase domain; `CustodyRefused` otherwise |
| `JournalRecord`, `ReportedLocation`, `ReportedDirectory`, `ReportedState` | deferred | shape-only reports |
| `PublicationRecord.classify(journal, observed)` / `RecoveryClass` | deferred | per §4 |
| record persistence, transport `report_locations` | deferred, native | per §3.1, unimplemented |

`CustodyManifest.confirm` is unchanged and valid only before the first effect.

## 7. Independent oracle plan

The oracle never calls `expected()` to produce its expectations.

**Next block (§7.1–7.2):**

1. **Literal tables.**
   - Scenarios: (a) W and S present; (b) W present, S absent; (c) both absent.
   - For each of the nine phases, write the 14 contents literally using
     synthetic identities.
   - Assert that `expected()` equals each row.
   - Assert that `intent`/`backed_up` raise `CustodyRefused`.
2. **Properties over the same domain.**
   - Consecutive states differ only at the §2 delta locations: a move changes 2
     locations (plus M leaving at identity), a no-effect step changes 0.
   - Conservation holds.
   - L13 = R and L14 = absent throughout.
   - Record validation refuses: a UUID mismatch, R colliding with any
     identity, R on another volume, and version ≠ 1.

**Deferred (with `classify`):**

3. **Domain and exclusivity.**
   - Rules 6 and 7 are never evaluated outside their domains.
   - For every J and scenario, at most one of rules 5–7 matches.
4. **Matrix.** E(J) → 5; E(succ) → 6 where it differs; E(pred) → 7 where it
   differs; E(J±2) → 8 unless equal.
5. **Raw-fact mutations, each reaching its class rather than a validation
   error:**
   - duplicate identity or `links = 2` → `divergent`
   - non-exclusive sidecar → `divergent`
   - moved final path or misplaced anchor → `custody_changed`
   - UUID mismatches → `unbound`
   - version ≠ 1 is rejected by the typed parsing boundary → caller returns `unobservable`, without invoking `classify`
   - journal at `backed_up` → `record_before_staged`
   - L14 present → `divergent`
   - same names with fresh identities → `divergent`

These tests establish pure behaviour only.

## 8. Remaining prerequisites

**Technical (no owner decision):**
- Next block implementation and independent review (§0).
- `JournalRecord`/raw report models and `classify`, after that review.
- Record persistence (§3.1). Its native prerequisites:
  - relative create, flush and non-replacing rename under the held maintenance
    handle (only narrow P1/P2 fixture evidence exists)
  - the directory flush mechanism (P6)
  - L14 handling
- **RC-5, replace-target semantics at L1.** These are unproved:
  - whether a relative replacing rename succeeds while M is held, which needs
    delete sharing on M's handle
  - whether a held M with delete sharing can be renamed away and replaced by a
    different object before the replace, so that the replace removes something
    other than M
  - that the rename replaces exactly M

  No probe is created here. A future fixture protocol needs its own approval.
  The contract's replace semantics are not weakened.
- Native `report_locations` (P1); relative rename across held directories and
  resistance to ancestor changes (P2, P3).
- Re-custody after a crash.
- Durability (P6).
- P8 sidecar re-creation.
- Paired SQLite verification.
- Marker-clear.
- Reviewed continuation and journal catch-up.
- Optional old-main archive phase (production journal change).
- Root-chain acquisition (P5).

**Known limits (not security acceptance):**
- A same-UUID substitute record, or a forged self-reported R, is undetectable
  without an integrity anchor outside that attacker's control. This records a limitation, not a P7b guarantee or owner scope decision.
- The journal carries no record digest. Adding one would be a production schema
  change for later review.

**Contract prerequisites (unchanged):**
- Proven writer exclusion.
- Canonical contract: writer exclusion, graph-worker isolation and refusal of links/reparse/ambiguous paths. Production maintenance README47-49 additionally identifies filesystem-substitution races as apply proof work (P7a). Apply stays disabled. Arbitrary host compromise (P7b) has no asserted guarantee or owner requirement.

No new owner choice is proposed.

## Finding dispositions (this revision)

| ID | Disposition |
|---|---|
| RC-1 | Accepted. The next block is the projection only. Raw shape-only report models are separated from trust; `classify` maps divergent facts to classes. |
| RC-2 | Accepted. `classify` takes a `JournalRecord` mirror (`version`, `operation_id`, `phase`; the production field is `version`) and binds journal, record, report and both maintenance-directory UUIDs internally. |
| RC-3 | Accepted, with the ordering fixed. The suggested `record_absent_no_effect` was **not** adopted: a missing record is always stopped. |
| RC-4 | Accepted. Relative temp, flush, then non-replacing rename. L13/L14 added; R is bound from the held temp handle without a self-hash. |
| RC-5 | Recorded as an explicit unproved prerequisite. No probe; no weakening. |
| RC-6 | Accepted. Domains and no-authority semantics are explicit, and the oracle asserts exclusivity. |
| RC-7 | Accepted. 64 KiB ceiling proposed with capacity accounting; record integrity remains a model limitation; see the P7a/P7b distinction. |


## TM-1 requirements traceability correction

The canonical contract requires known-writer exclusion, refusal of ambiguous
paths/reparse points, and isolation of untrusted graph code. Production README
identifies filesystem-substitution races as additional apply proof work (P7a).
Earlier experimental wording broadened this into arbitrary same-user host
injection/DACL resistance and labelled it an existing requirement. That attribution
was unsupported. P7b has no asserted guarantee or owner acceptance; its scope is
unresolved. No canonical requirement was relaxed, and all required proofs still
block apply. Decision0009 and a full contract grep add no broader requirement.
