# In-place identity-main preservation: design only (#286)

**Status:** global technical proposal incomplete; only the narrow pure content
block is implemented and approved through `337b2603` (1afc6d7e), with 93 pure
tests passing. No global journal, production or native change.
This is not owner approval or a scope change; apply stays disabled.

**Inputs actually read:** `../native-relative-io/` `INPLACE-PROTOCOL.md`,
`inplace.py`, `models.py`/`native.py` in-place methods,
`inplace-observations-v1.json`; `../main-archive-design/README.md` §0–4
(read in full) and its P-list lines; `../claude-custody/README.md` P-table
(searched, not read in full); location numbering L1–L14 from the custody
`projection_tables.py` oracle. `../reconciliation-design/README.md` and
`custody/models.py`/`settings.py` were **not** read in this task.

**Not read (tool confinement refused the paths):** canonical
`specs/.../contract/langflow-node.md` lines 359–407, and production
`MaintenancePhase`/`MaintenanceRecord`. §1 traces the contract **only through
wording already recorded in the reviewed designs above**. The coordinator or
reviewer must check §1 against the canonical text before this design is relied on
(prerequisite R0).

**Coordinator R0 check:** read the canonical contract at specs revision
`18209a4c`, lines 359–407, and production maintenance/models.py at `84c1e623`.
The contract requires proven exclusion throughout backup/staging/publication,
owner-only staging, unchanged profile/key/credential references, consistent full
backup, operations-first publication and stopped recovery. Those requirements
are adoption prerequisites, not all satisfied by this proposal or fixture.
Production is still version 1
with `identity_published`, no rewrite phases; it is not changed by this proposal.
Canonical replacement/sidecar wording must be resolved before adopting v3.

## 0. Evidence boundary

`inplace-copy-v1` (source approved, evidence approved as narrow) shows, in six
fresh single-process same-user synthetic fixtures:
- M opened relative, `GENERIC_READ|GENERIC_WRITE`, share 0, rewritten from Si
  via rewind/write/set_length/flush: exact bytes, readback length, held and fresh
  EOF (64 and 128), same FileId, same name.
- While M is held: ordinary read/write `winerror:32`, relative DELETE
  `0xC0000043`; attributes-only open **succeeded** (not denied).
- An earlier shared reader or ordinary writer makes the exclusive open fail
  `0xC0000043`.
- A held empty `flow.db-wal` guard: second create `0xC0000035`, writer
  `winerror:32`, DELETE `0xC0000043`; after release a DELETE-only open succeeds.

It does **not** show: other processes, the old launcher, memory mappings,
SQLite, crash/partial writes, power loss, guard removal, custody, or durability.
Adoption and real apply are not permitted by it.

## 1. Contract traceability (coordinator checked; adoption gaps retained)

| Contract element | This design |
|---|---|
| Same root; accounts stay in `langflow/flow.db`; operations go to a separate DB | Unchanged: L1 keeps identity, L4 receives the operations DB. |
| Publication by **same-volume replacement** | Divergence: in-place overwrite keeps M's object and name; nothing is replaced or renamed at L1. Needs a contract wording check/update (not made here). |
| Destination sidecars moved under exclusion; no stale sidecars beside a replaced store | Divergence unresolved: guards remain at sidecar names after release. Proven safe removal and canonical wording alignment are required before adoption; completion is blocked. |
| All original rows in a verified consistent full backup | Every original row stays in the backup; original bytes also stay in private raw snapshot Q. M itself is overwritten; retaining its untouched object is not owner policy. |
| Operations published before identity | Kept: §3 phase order. |
| Typed durable journal **and early launcher refusal** for pending/unknown maintenance independently reviewed **before** apply code exists | Both required; journal durability itself is unproved (P6). The pending gate is never cleared by the pure classifier. |
| Same signing key/references, owner-only staging and no vault operations | Required unchanged; no secret read, copy, decrypt, rotation or export. |

## 2. Conceptual fields and ownership (proposed version 3)

v2/archive schemas and the record codec are **not** reinterpreted. If adopted,
this is a distinct `version: Literal[3]` (`inplace-v3`) for journal, record and
report. Retiring v2/archive would be a separate explicit decision later; no
compatibility shims or retired-version tests.

| Field | Kind | Owner |
|---|---|---|
| `operation_id` (UUID4), fixed dirs `langflow`, `operations`, `maintenance/<op>` | trusted expected | journal intent |
| fixed main/sidecar/stage/record names | trusted expected | settings constant; Si is the identity stage, R is a distinct publication record |
| `m_id`: FileId of M (volume + 128-bit) | trusted expected, admitted at `staged` | journal |
| `m_original`: (length, sha256) of M at admission | trusted expected | journal (private) |
| `si_id`, `si_content`: (length, sha256) of Si after staging | trusted expected | journal (private) |
| `so_id`, `so_content`, directory/anchor IDs and `r_id` | trusted expected | complete admitted manifest; distinct same-volume objects as in the custody contract |
| `observed_*`: id, label, EOF, sha256 read via held handle | raw observed | classifier input only |

Rules:
- Expected values come only from the durable journal; observed values never
  overwrite them.
- Digests live only in the private journal and classifier memory. Safe reports
  carry labels (`original`/`new`/`unknown`/`substituted`), never hashes, contents or profile data.
- A content digest is an integrity check against our own expectation. It is
  **not** authentication, provenance or protected custody: a same-user writer can
  produce matching bytes. P7a substitution controls still apply.
- Original/new length+digest pairs must be distinguishable; equal pairs are
  ambiguous and refused, never resolved by choosing a convenient label.

## 3. Phases and expected locations

Locations as the v2 oracle: L1 `langflow/flow.db`, L2/L3 its WAL/SHM,
L4–L6 `operations/flow.db*`, L7 Si stage, L8 So stage, L9–L12 sidecar archives,
L13 `publication.json`, L14 `publication.json.pending`. No L15 (no main archive in v3).
Additional artifact Q is `maintenance/<operation-id>/identity-flow.db.snapshot`,
a separate object containing M's original bytes. Q, the full SQLite backup and
both stages stay in the owner-only maintenance directory, outside public/Agent
mounts, with capacity and access checks before preparation. These are required
but unproved. Q needs an exact identity/content location in the future global
projection; it is not silently covered by the existing L1–L14 oracle.

| Phase J | L1 object / content | L2, L3 | L4 | Other |
|---|---|---|---|---|
| `staged` | M / original | W,S or absent | absent | L7 Si/new, L8 So |
| `operations_wal/shm_archived` | M / original | unchanged | absent | operations sidecars confirmed absent |
| `operations_published` | M / original | unchanged | So | L8 absent |
| `identity_wal_archived` | M / original | L2 vacant or new guard; L3 not yet handled | So | L9 W if originally present |
| `identity_shm_archived` | M / original | archived names vacant or new guards | So | L10 S if originally present |
| `identity_rewrite_pending` (new) | M / original, **or** torn, **or** new | Gwal/Gshm present, held | So | L7 Si/new |
| `identity_rewritten` (new) | M / new | Gwal/Gshm present, held | So | L7 Si/new |
| `verified` | M / new | Gwal/Gshm present, held | So | paired verification done |
| `completed` (unreachable proposal) | M / new | absent after proven removal | So | removal/exclusion proof missing |

This is a conceptual ordering table, not a complete literal projection: the
sidecar vacant/guard intermediate states need explicit phases and exact object
IDs before any global classifier is implemented. Guard presence is not absence.

Ordering: M's exclusive read/write handle must be acquired at preparation and
retained through backup, staging and publication; access alone writes no bytes.
Journal durably records `identity_rewrite_pending` **before** the first byte
write or EOF change; `identity_rewritten` is recorded only after readback, both
EOFs and the digest match. The two stores are never claimed atomic together:
between `operations_published` and `completed` a crash leaves a mixed,
classifiable state by design.

A consistent full backup containing every original row, a private raw snapshot,
and verified canonical-schema stages must all precede `identity_rewrite_pending`.
Their existence alone is insufficient: counts, exact IDs/values, foreign keys
and integrity must verify. ID-3 remains unresolved: SQLite cannot open M while
the share-zero handle is held. A possible future design would copy through the
held handle and operate SQLite only on the private copy, but coherent WAL/SHM,
required-recovery refusal and backup consistency are not yet specified/proved.
There is no backup or stage engine in this proposal; global v3 work stays blocked.

Content classification of L1 while `m_id` matches:
- `original`: length and digest equal `m_original`.
- `new`: length and digest equal `si_content`.
- `unknown`: anything else, including torn writes, wrong length, or a read
  failure. **Unknown stays stopped.**

## 4. Recovery matrix (observe only; no automatic repair)

Never: auto-restore from backup, retry the rewrite, merge row deletions, or
treat a digest match as journal advancement.

| Observed at restart | Journal J | Class | Action |
|---|---|---|---|
| crash before rewrite: L1 M/original | `identity_rewrite_pending` | effect-not-taken | stop; pending gate retained; a fresh rewrite needs a new explicit operator-run apply, not replay |
| partial copy: L1 M/unknown | `identity_rewrite_pending` | torn | stop; backup-restore is a separate manual procedure |
| after copy: L1 M/new | `identity_rewrite_pending` | effect-ahead | stop; may *report* "content matches new"; advancing needs a fresh verified open, never a blind replay |
| L1 M/new | `identity_shm_archived` or earlier | divergent (digest matches, journal old) | stop: rewrite must not happen without a pending record |
| L1 id ≠ `m_id` (any content) | any | substituted | stop; P7a |
| L1 absent / name label other | any | divergent | stop |
| length matches but digest differs, or vice versa | any | unknown | stop |
| foreign/unknown records or extra files in `maintenance/<op>` | any | foreign | stop; never removed |
| L7 Si id/length/digest changed | ≤ `identity_rewritten` | changed stage | stop; never copy from it |
| orphan guard at L2/L3 (held-by-nobody file, any content) | any | orphan guard | stop; never deleted automatically (§5) |
| L1 M/new, J `verified`/`completed` | same | candidate at-recorded | require the entire exact state, both stores, record and sidecar facts; never clear the gate from L1 alone |

Observable: ids, labels, EOF, digests via fresh relative reads. Never safely
replayable: the rewrite itself, sidecar archive moves, and any guard deletion.

## 5. Sidecar and operations-name custody

Ordering (proposed, fail-closed):
1. Before `identity_wal_archived`: archive W/S as in v2 (moves unchanged).
2. Immediately after each archive move, while L1 sidecar name is vacant, create
   an empty guard at L2/L3 relative to the held `langflow` dir and **hold it**
   for the whole rewrite. Evidence covers only create/collision/hold in one
   process; the window between move and guard create is **unproved (P8)**.
3. Keep the M exclusive read/write handle acquired at preparation (no DELETE),
   without reopening or upgrading it. Existing holders must refuse admission
   before snapshot/staging, not merely before the final write.
4. Operations name L4: after `operations_published`, hold So's name
   by holding an open handle to So; whether that blocks ordinary writers to the
   operations DB is the same proof shape but **untested for L4**.
5. Release-only leaves an empty guard file **on disk**: no evidence or proof here
   supports deleting or renaming it, and SQLite
   behaviour with an empty `-wal`/`-shm` present is unproved. Until proved, the
   design is fail-closed: v3 cannot reach `completed` (apply disabled).

Unproved native preconditions: other-process sharing (P8), old launcher holding
or mapping M (a mapped section can block `SetEndOfFile` or keep stale views),
attributes-only opens bypassing share 0 (observed **success**), durability of
write+flush+journal (P6), ancestor/root binding (P3, P5).

## 6. Next steps

**Pure (next change, separate packet):**
- First bound content fingerprints and a content-only classifier for held M:
  expected original/new vs raw observed length/digest, with exact ID binding.
  No startup, journal advance, publisher or mutation authority.
  Defining module: existing `claude-custody/custody/models.py`, class-only:
  `ContentFingerprint(length, sha256)` requires an exact nonnegative integer
  length less than 2^63 and exactly 64 lowercase hex characters, no coercion;
  `ObservedMainContent(identity, fingerprint | None)` permits unavailable content;
  `ExpectedMainContent(identity, original, new).classify(observed)` returns
  original/new/unknown/substituted, with wrong ID dominating a matching digest.
  Expected original/new fingerprints must differ. Validation hides private inputs;
  reuse existing `FileIdentity`, never a new identity type. Inherit the existing
  strict frozen `CustodyModel` with `hide_input_in_errors=True`; digest fields
  have `repr=False`. Invalid digest values must be absent from str/repr of
  validation errors and from model repr; private model dumps are not reports.
  Existing v2 types are unchanged.
  Classification precedence: mismatched identity -> substituted (even with
  missing content); otherwise missing fingerprint -> unknown; exact original
  -> original; exact new -> new; anything else -> unknown. No journal authority.
- Full `inplace-v3` journal/record/report types and global classifier remain
  deferred until the guard intermediate states and complete literal projection
  are defined. A `ContentState` enum alone cannot make that design complete.
- Independent literal oracle table (hand-written, like `projection_tables.py`)
  for original/new/unknown fingerprint × id-match; not generated from the classifier and
  no copied production implementation.
- Tests for this block: exact original/new matches, wrong length or digest,
  missing content, equal expected fingerprints refused, wrong ID dominating a
  digest match, and private-input-safe validation. The journal/recovery rows in
  §4 are future global tests, not coverage supplied by this content-only block.
- R0 source check completed by coordinator above; canonical wording alignment,
  production journal extension and exact global states remain adoption work.

Independent review 68150251 approves only this narrow pure block, with ID-5–ID-8
clarified above. ID-1/ID-2 trace omissions and ID-4 backup ordering are corrected;
ID-3 backup access and global adoption remain unresolved. Corrections and actual
implementation will receive their own source review; none enables apply.

**Smallest next synthetic native questions (not requested here):**
- N1: second-process ordinary writer/reader vs held M (P8 shape).
- N2: memory-mapped section on M vs `SetEndOfFile` shrink.
- N3: held guard vs a second-process SQLite open of the main DB (does SQLite
  refuse or proceed with an empty, held `-wal`?).
- N4: L4 name hold vs ordinary writer.
- N5: torn-write classification on a synthetic fixture (interrupt between write
  and set_length, single process).

Still open regardless: P3, P5, P6, P7a, P8, old launcher, writers/mappings,
record/journal durability, power loss. P7b is not canonical policy and is not a
gate here.
