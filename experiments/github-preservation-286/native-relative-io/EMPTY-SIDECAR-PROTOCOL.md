# Empty-sidecar-v1 synthetic protocol: fresh zero-byte -wal/-shm beside a rollback main

**Status:** protocol draft only. Fully unreviewed, reviewer pending. No source,
tests or collection exist. Native collection may follow only after the
coordinator has inspected the source and an independent source review has
approved it.

**Sources read for this draft:** `AGENTS.md`; the status of
`FROZEN-COPY-PROTOCOL.md` (head and status grep; the full text was read in an
earlier turn); `relative_io/frozen_copy.py` lines 1–260 (current). From earlier
turns: `inplace-design/README.md` and my ignored `guard-handoff-analysis.md`.
I did not read SQLite source myself. The `os_win.c` (winAccess) and `pager.c`
(pagerOpenWalIfPresent) findings are the coordinator's report for the upstream
3.53.1 tag. They are a prediction, not a property of the installed binary.

## Question

Take a synthetic main M that is cleanly closed in rollback (DELETE) mode. Place
fresh, unheld, zero-byte `flow.db-wal` and `flow.db-shm` objects beside it.
When ordinary SQLite then opens M read/write, reads, inserts one literal row and
closes, does it leave M in rollback mode with exact rows and both sidecar
objects unchanged? Or does it adopt WAL mode, change or remove the sidecars,
or fail?

**Source-based prediction (unproven):** a zero-size file does not count as
present for the WAL-existence check, so the pager stays in rollback mode.

**This cannot show:**
- WAL-mode mains or cold WAL
- P8 (non-SQLite same-user creators or writers)
- the old launcher, mappings, other processes
- durability, the global journal
- contract adoption of retained guards, which remains an owner/canonical question

`migration_ready` is always false.

## Confinement

- Runner: class-only `relative_io/empty_sidecar.py` (`EmptySidecarProtocol`).
  - No arguments, environment or caller paths.
  - Refuses an unsupported runtime before IO, as `FrozenCopyProtocol.main` does.
  - SQLite is imported lazily, only after root admission.
  - It reuses the reviewed `FrozenCopyProtocol` `uri`, `open`, `configure`,
    `connect` and `initialize_source` by composition. The reviewed frozen-copy
    code is not changed.
- One fresh `laomedo-286-empty-sidecar-` root per case.
  - It is admitted (non-reparse NTFS) through `open_admitted_fixture` before any
    child is created.
  - Only `store` and `maintenance` are created and held; `maintenance` stays
    unused.
- Fixed names in `store`: `flow.db`, `flow.db-wal`, `flow.db-shm`,
  `flow.db-journal`. All four are already in `FIXTURE_NAMES`, so no allowlist
  change is needed.
- **Native effects:** the existing `create_file` creates M and both sidecars
  (FILE_CREATE, share 0); each handle closes immediately, unwritten.
  - Observations use relative `open_attributes`, plus one bounded `open_reader`
    of M for the header bytes. Every native handle closes before any SQLite
    connection opens.
  - No guard is ever held while SQLite is open.
- **SQLite effects:** its own transient `flow.db-journal` inside this
  fresh root during a synchronous commit. Unexpected WAL adoption may also cause SQLite to initialize, resize or remove the two synthetic sidecars; record that outcome and stop subsequent mutations. All effects remain at the four fixed owned paths. The runner never unlinks,
  renames, overwrites, truncates or cleans up anything.
- **SQLite settings and URIs:** same as frozen-copy. URIs use the approved
  exact `as_uri` + `urlencode` round trip, `mode=rw` or `mode=ro` only, and
  `timeout=0`.
  - Each connection's first statement sets `temp_store=MEMORY`, then the
    readback and compile-option checks run.
  - Not used: `immutable`, `nolock`, `rwc`, a custom VFS, ATTACH, extensions,
    `temp_store_directory`, or environment changes.
- Every cursor result is fully fetched, and every connection is closed through
  its own `ExitStack` before the next native observation. Windows sharing
  between SQLite handles and attributes opens is therefore never relied upon.
- Bounds: M may be at most 4096 bytes at every observation (the existing limit).
  Over that, the case stops. The literal fixed oracle bounds all queries.

## Literal oracle

This is frozen-copy's schema, DDL constants and rows (2 account, 3 flow), with
a 512-byte page size and journal mode DELETE. The single insert is
`INSERT INTO account(id, label) VALUES (?, ?)` with `(3, 'gamma')`. Expected
rows after the insert: account `(1,'alpha'),(2,'beta'),(3,'gamma')` and the
three unchanged flow rows. Expected values are written into the source and
never read back from the database as their own expectation.

## Observation point (native, all SQLite closed)

`observe(point)` records, for M and for each of the three sidecar names:

- **Label:** `M`/`W`/`H` (known created identity), `other`, `absent` (only for
  NTSTATUS `0xC0000034`), or the raw status/`winerror` code. `path.exists` or a
  boolean probe is never used, because a permission error is not absence.
- **Length:** `FileStandardInfo.end_of_file` through the same attributes handle,
  recorded only when a label is present.
- **M header:** bytes 18 and 19 only, from one bounded read through
  `open_reader`. No other page parsing.

A missing/substituted M, unknown identity (`other`), unexpected code, or M outside 100..4096 bytes stops the
case after that point is recorded. No retry or fallback.

## Case 1 `fresh_empty_sidecars`

1. Create M; run `initialize_source` (DELETE mode, literal rows, commit, close).
2. `observe(clean)`. Expected: journal, wal and shm `absent`; header `1/1`.
3. Create `flow.db-wal` (W) and then `flow.db-shm` (H), each zero bytes, each
   handle closed. `observe(created)`: W and H present with length 0.
4. **C1** (`mode=rw`): configure, read `PRAGMA journal_mode`, read the literal
   rows, close. Then `observe(after_read)`.
5. **C2** (`mode=rw`): configure, `PRAGMA foreign_keys=ON`, the single insert,
   commit, close. Then `observe(after_write)`.
6. **C3** (`mode=ro`): configure, `PRAGMA journal_mode`, read all rows,
   `integrity_check`, `foreign_key_check`, close. Then `observe(final)`.

## Case 2 `no_sidecar_baseline` (own fresh root)

Steps 1, 2, 4, 5 and 6 without step 3. The sidecar names are expected `absent`
at every point. This separates SQLite's normal behaviour from any effect of the
pre-created files.

## Facts and answer

Fixed ordered keys per case:
- step codes: `succeeded`, `0x%08X`, `winerror:N`, `sqlite:N` or `error:Type`
- the labels above, booleans, `journal_mode` labels `delete`/`wal`/`other`
- non-negative ints only at named length and header-byte keys
- `None` for unreached steps

The report records actual Python and SQLite versions and Windows build, plus
`source_sha256` over every package module. It never contains paths, raw file IDs,
private-content digests, row contents or exception messages. Source-module hashes are the explicit non-private exception. Lifecycle errors keep partial
facts and make the report `incomplete`.

Derived `rollback_ignores_empty_sidecars`, with one of these values:
- `ignored`: case 1 header `1/1` and `journal_mode == delete` at every point; W
  and H the same identities and length 0 at every point after creation;
  journal `absent` at clean and final; exact rows and checks; and case 2
  consistent.
- `adopted_wal`: any header `2/2` or `journal_mode == wal`.
- `sidecars_changed`: W or H absent or with non-zero length, without
  WAL adoption.
- `unclassified`: anything else, including stops, codes and incomplete facts.

`collected` means the facts are present, not that anything passed. A single
run answers this fixture question only.

## Required pure tests (before any collection)

All of these use a fake SQLite module and fake native handles only:
- import, argument and runtime inertness, with `sqlite3` blocked
- retain existing helper tests for URI and temp-store refusal; new runner tests ensure connections close on
  its failure paths; do not duplicate unchanged helper tests
- observation ordering: every connection is closed before each `observe`, and
  no SQLite open happens while a native handle is held
- absence (`0xC0000034`) kept distinct from other codes, and `other` or an
  unknown code stopping the case
- the 100..4096 main-length bound stopping the case
- the literal insert and row oracle, not taken from observed rows
- each derived answer from hand-written fact tables, with every required-fact
  mutant giving `unclassified`
- fact-shape and integer-key limits
- `migration_ready` always false

## Uncertainties

- The source prediction concerns upstream 3.53.1. The installed CPython
  `sqlite3` build may differ, which is why actual versions are recorded.
- A sidecar created after the clean close and before C1 is the intended
  condition. Whether SQLite would delete a zero-byte `-wal` in this state (the
  pager's empty-database branch) is unknown and recorded, not assumed.
- Reading two header bytes is the minimum needed to observe the on-disk mode.
  The reviewer should confirm it stays within the "no raw page parsing" bound.
- An `ignored` answer would not decide contract adoption. Canonical "no stale
  sidecars" still needs owner/coordinator interpretation.

Coordinator clarifications: safe header values are integers 0..255, read only
after confirming the minimum main length. Record exactly which points were
reached; early stop never becomes `ignored`. `adopted_wal` and
`sidecars_changed` are adverse observations, not permission to continue writing.
If C1 already reports a non-delete mode or changed sidecar, do not run C2; keep
the partial observation and classify only the known adverse condition. Unknown
identity/code takes precedence and remains `unclassified`; no inferred repair.
The baseline must complete before any positive comparison. The read-only C3
still uses ordinary SQLite semantics and may affect sidecars; this is disclosed,
not treated as proof of read-only filesystem effects.