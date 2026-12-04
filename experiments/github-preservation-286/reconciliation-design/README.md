# Reconciliation design: expected state per publication step (#286)

**Design only.** There is no code, no execution and no native effect. It is
based on the approved pure custody candidate (`../claude-custody`, `e5dac7f`)
and the production journal at `7b4bebb5`. It changes neither.

**Status:** unreviewed. It does not make migration or apply ready. P1–P8 stay
open. In particular, hostile same-user resistance (P7) remains an unmet contract
prerequisite, so apply stays disabled.

## 1. Fixed inputs (unchanged)

### Journal phases

The phase values and order are exactly production `MaintenancePhase`, mirrored
by `JournalPhase`:

`intent → backed_up → staged → operations_wal_archived → operations_shm_archived
→ operations_published → identity_wal_archived → identity_shm_archived →
identity_published → verified → completed`

- `MaintenanceRecord.advance` accepts only the immediate successor.
- A record carries only the operation UUID and the phase: no identities, paths
  or digests.
- Startup refuses while the pending marker exists.
- No marker-clear API exists.

### Plan

`CustodyManifest.publication_plan` gives six steps in that order:
- For each sidecar: `archive_sidecar` if present, `confirm_sidecar_absent` if
  absent.
- Then `publish_main` for that store, operations first.

### Identity-main replacement (existing semantics)

`identity_published` *replaces* `langflow/flow.db`. The admitted old main's
object is unlinked by the rename and is **not** moved to an archive. Every
original row survives only in the verified backup (`backed_up`), which is the
contract requirement.

After that step:
- The old main's identity is unobservable.
- Recovery can only check that the main name now holds the identity-stage
  object, and that the stage name is absent.

Archiving the old main by handle stays a technical hardening option. It would
need a new journal phase and is not modelled here.

## 2. Locations and expected state

A **location** is a (held directory identity, fixed single name) pair. Its
expected content is an object identity or `absent`.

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

**Invariant parts of every expected state:**
- the three directory identities
- their three anchors (`custody-anchor`, same identities)
- maintenance directory name = operation UUID

### Projection `E(J)`

Each phase J from `staged` to `completed` is `E(staged)` with these step effects
applied. Operations sidecars are always absent, because the destination must be
wholly absent at admission.

| Journal phase reached | Effect relative to the predecessor's E |
|---|---|
| `staged` | baseline (table above) |
| `operations_wal_archived` | none: confirm-absent (L5 and L11 stay absent) |
| `operations_shm_archived` | none: confirm-absent (L6 and L12 stay absent) |
| `operations_published` | So moves from L8 to L4; L8 becomes absent |
| `identity_wal_archived` | if W is present, W moves L2 → L9; otherwise none (confirm L2/L9 absent) |
| `identity_shm_archived` | if S is present, S moves L3 → L10; otherwise none |
| `identity_published` | Si moves L7 → L1; M leaves every location (backup only); L7 becomes absent |
| `verified`, `completed` | none: same as `identity_published`; these record pure checks only |

**Conservation rule:** in each E, every identity in the record appears in at
most one location. All except M appear in exactly one location. M is absent
from `identity_published` onward.

## 3. Missing facts (current models cannot express them)

| Gap | Why it is safety-critical | Minimal proposal (extends canonical models, no duplicates) |
|---|---|---|
| G1: the manifest and stage identities are not persisted | After a crash, the journal holds only UUID+phase. E cannot be rebuilt, so recovery would have to trust paths. | `PublicationRecord(CustodyModel)`: `operation_id`, `manifest: CustodyManifest`, `identity_stage` and `operations_stage: StageObservation`. It is validated by `manifest.publication_plan(..., STAGED)` at construction. It is written once, exclusively (`xb`), into `maintenance/<op>/publication.json` before the first effect, with a dedicated byte ceiling (4096 is likely too small). A missing, extra or invalid record means stopped. |
| G2: `StageObservation` cannot be absent, and no model observes archive names | It cannot express L7–L12 after their transitions. | `LocationObservation(CustodyModel)`: `directory: FileIdentity`, `name: str` (one of the fixed names for that directory), `artifact: ArtifactObservation`. It reuses the existing role/absent/admission rules: a stage has role `main`, an archive has its sidecar's role. |
| G3: `CustodyManifest` validation (destination absent) is wrong after `operations_published` | It cannot be reused for mid-publication observations. | `ObservedState(CustodyModel)`: `operation_id`, three `DirectoryObservation`s, and exactly twelve `LocationObservation`s in L1–L12 order. It is validated for fixed names, distinct identities and one volume, but not for phase. |
| G4: no expected-state type | — | `ExpectedLocation(CustodyModel)`: `directory`, `name`, `identity: FileIdentity \| None`. `PublicationRecord.expected(phase) -> tuple[ExpectedLocation, ...]` returns E(J) per §2. Its only input is the record; it does no IO. |
| G5: the journal is not bound to the record | A journal and a record from different operations could be paired. | The classifier requires `record.operation_id ==` journal intent UUID `==` maintenance directory name. The journal schema is unchanged; a digest in the journal would be a production schema change for later review. |

## 4. Classification

`PublicationRecord.classify(journal_phase, observed: ObservedState) ->
RecoveryClass` is pure. It compares identities and absences only. It never
selects an effect, never retries and never advances the journal.

**Order of checks:** the first matching row wins.

| # | Condition | Class |
|---|---|---|
| 1 | record missing/invalid, or observation failed/invalid (transport `OSError` or `ValidationError`) | `unobservable` |
| 2 | operation UUIDs differ (journal, record, maintenance directory name) | `unbound` |
| 3 | journal phase is `intent` or `backed_up` while a record exists | `record_before_staged` |
| 4 | any directory or anchor identity differs from the record, or a final path doesn't match | `custody_changed` |
| 5 | observed equals `E(J)` | `at_recorded_phase` |
| 6 | J is `staged`…`identity_shm_archived`, and observed equals `E(successor(J))` ≠ `E(J)` | `effect_ahead_of_record` (crash between effect and journal advance) |
| 7 | observed equals `E(predecessor(J))` ≠ `E(J)` | `record_ahead_of_effect` (protocol violation: records follow effects) |
| 8 | anything else: an unknown identity at any location (collision or substitution), a recorded identity missing or in two places, a present sidecar where absence was recorded (P8), or a changed artifact | `divergent` |

### Equality

Equality means the same identity at each of L1–L12, or the same absence. Each
present object must also be admitted: regular, not a reparse point,
`links == 1`, re-held exclusively at observation time.

A matching *path* or file *name* alone is never a match. Only identity
comparisons through re-acquired held handles count (native obligation P1).

### Absent-sidecar transitions

A confirm-absent step has no physical effect, so `E(J) == E(successor(J))`. In
that case rule 5 applies and rule 6 cannot (the `≠` clause). The journal phase
stays authoritative; the observation can neither confirm nor refute the record.

A sidecar appearing at L2, L3, L5 or L6 after its absence was recorded is
`divergent`. A SQLite-created sidecar is also divergent: it means exclusion was
lost.

### Single rename per effect

Each non-confirm step is one rename, assumed atomic in visibility. So after a
crash exactly E(J) or E(successor(J)) is expected. Anything partial is
`divergent`.

Whether the rename is durable across power loss is not proved (P6). A rename
reverting after power loss would show as `at_recorded_phase`, or as
`record_ahead_of_effect` if the journal write survived. Both are classified,
and neither is acted on.

### Collision examples

- **L4 occupied** by an identity other than So while expecting absent:
  divergent. Publication without replacement would have refused it, and the
  reconciler must not merge it.
- **L1 holds neither M nor Si:** divergent.

## 5. Terminal outcomes

Every classification ends the reconciler invocation. None performs or
authorizes an effect. The pending marker remains in every case.

| Class | Terminal meaning | What could ever follow (all unbuilt, need review + native proofs) |
|---|---|---|
| `unobservable`, `unbound`, `record_before_staged`, `custody_changed`, `record_ahead_of_effect`, `divergent` | **stopped, diagnosis required**: artifacts retained, no rollback/restore/deletion | human diagnosis with safe codes; a new scope decision if real data is involved |
| `at_recorded_phase` with J between `staged` and `identity_shm_archived` | **stopped, exact state known** | a reviewed publisher continuation from J, after full re-custody (P1–P3, P5) |
| `effect_ahead_of_record` | **stopped, exact single explanation** | a reviewed journal catch-up (`advance` to the successor) only after a fresh re-classification; never inferred from a path |
| `at_recorded_phase` with J `identity_published` | **stopped, publication complete** | paired SQLite verification (content, foreign keys, integrity), then `verified`. Not designed here. |
| `at_recorded_phase` with J `verified` or `completed` | **stopped, awaiting marker clear** | a marker-clear operation, which does not exist and is a technical gap |

If the observation matches more than one *different* candidate, the result is
`divergent`. This cannot happen by construction: rules 5–7 exclude each other
when the states differ.

## 6. Named objects and outcomes (proposed)

| Object / method | Outcome |
|---|---|
| `PublicationRecord` validation | plan derivable at `staged`; UUID bound to the manifest |
| `PublicationRecord.expected(phase)` | E(J) as twelve `ExpectedLocation`s; `CustodyRefused` before `staged` |
| `ObservedState` validation | three anchored directories, twelve fixed locations, distinct identities, one volume |
| `PublicationRecord.classify(phase, observed)` | exactly one `RecoveryClass`; pure |
| `RecoveryClass` (str Enum) | the eight classes above |
| Transport extension | `observe_locations(record) -> ObservedState`; protocol only; errors stay `OSError` |

`CustodyManifest.confirm` is unchanged and stays valid only before the first
effect. Classification replaces it after `staged`.

## 7. Independent test oracle plan (pure, for a later implementation)

The oracle must not call `expected()` to compute its own expectations.

1. **Hand-written tables.**
   - Scenarios: (a) W and S present; (b) W present, S absent; (c) both absent.
   - Each row is the literal L1–L12 contents for all nine phases from
     `staged`.
   - Assert that `expected()` equals each row.
2. **Step-delta property.**
   - Consecutive E differ only at the locations named in §2's table: archive
     changes 2, publish changes 2 (plus M leaving at identity), confirm changes
     0.
   - Conservation holds at every phase.
3. **Classification matrix.** For every J and scenario:
   - `classify(E(J)) == at_recorded_phase`
   - `classify(E(succ)) == effect_ahead_of_record` when the states differ
   - `classify(E(pred)) == record_ahead_of_effect` when the states differ
   - `classify(E(J+2))` is `divergent` unless it equals one of those
4. **Mutations**, each expected to be `divergent` or the named class:
   - unknown identity at each empty location
   - removal of each present identity
   - duplication into two locations
   - swapping Si and So
   - a reappearing sidecar after confirm
   - M present after `identity_published`
   - a directory or anchor identity change (`custody_changed`)
   - UUID mismatches (`unbound`)
   - a record with journal at `backed_up` (`record_before_staged`)
   - a failed transport (`unobservable`)
5. **Guards against misreading by name.** Same names with fresh identities are
   always `divergent`. A record with the right paths but different stage
   identities is never `at_recorded_phase`.

These tests would establish only pure classification. Native observation
(P1–P3), durability (P6) and same-user resistance (P7) stay unproved.

## 8. Remaining prerequisites

**Technical (no owner decision is involved):**
- G1–G5 implementation and review.
- Record persistence. A G1 record is written by the same same-user-writable
  mechanism as the journal, so its integrity against hostile same-user code is
  part of P7, not solved here.
- Native `observe_locations` (P1).
- Relative rename across held directories, and resistance to ancestor changes
  (P2, P3).
- Re-acquiring custody after a crash.
- Durability (P6).
- P8 sidecar re-creation.
- Paired SQLite verification before `verified`.
- A marker-clear operation.
- Publisher continuation and journal catch-up, each separately reviewed.
- Optional old-main archive phase (production journal change).

**Contract prerequisites (unchanged, not reopened):**
- Proven writer exclusion.
- Hostile same-user resistance (P7). Apply stays disabled until it is met under
  the existing contract.

No new owner choice is proposed.
