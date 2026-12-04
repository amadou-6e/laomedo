# Frozen-copy-v1 synthetic backup-access feasibility protocol (ID-3)

**Status:** precollection design only; fully unreviewed — reviewer pending.
No frozen-copy code, tests or execution exist. The earlier pure content packet
at `337b2603` is approved by 1afc6d7e; that is not approval for this protocol.
Author relied on earlier session reads of `AGENTS.md`,
`inplace-design/README.md` (§3 ID-3), native-relative-io `native.py`,
`fixture_steps.py`, `inplace.py`, `inplace-observations-v1.json`, custody content
models. Coordinator inspected the draft and SQLite's primary documentation:
[backup API](https://www.sqlite.org/backup.html),
[URI parameters](https://www.sqlite.org/uri.html) and
[backup corruption hazards](https://www.sqlite.org/howtocorrupt.html).
Main-file copying with a live transaction, hot journal or WAL is unsafe; this
protocol admits only its own cleanly closed rollback-journal fixture.

## Question

Suppose M is a synthetic SQLite main file, cleanly closed in rollback-journal
(DELETE) mode, and held through the existing exclusive read/write handle. The
question has three parts:
- Can M's bytes be read **through that handle** into a fresh private raw snapshot?
- Can SQLite then back up and verify only copies?
- Do M's ID, name and bytes stay unchanged throughout?

**Would show:** that backup access is feasible in this one controlled clean
rollback case.

**Would not show:**
- WAL/SHM snapshots, hot-journal or required recovery
- exclusion from other processes or the old launcher, memory mappings
- durability, ACLs, the root chain, publication, journals, row migration
- anything about personal data or apply

`migration_ready` is always false.

## Confinement

- One class-only runner, `relative_io/frozen_copy.py` (`FrozenCopyProtocol`).
  It takes no arguments and reads no environment or caller paths. It refuses an
  unsupported runtime before any IO, the same way `ArchiveProtocol.main` does.
- Each case gets a fresh `tempfile.mkdtemp(prefix="laomedo-286-frozen-copy-")`
  root. It is admitted through `open_admitted_fixture` with
  `(store, maintenance)` created and held only after root admission, before
  any file is created; their IDs are distinct and on the root's volume.
- The only allowlist change (in `settings.FIXTURE_NAMES`) adds these fixed names:
  - `flow.db-journal`, `flow.db-shm`: observed for absence only, never created by
    the runner
  - `flow.db.snapshot`, `flow.db.backup`
  - `flow.db.backup-journal`: observed for absence only

  `flow.db-wal` already exists. No other helper bounds change, and
  `MAX_FIXTURE_BYTES` stays at 4096.
  Maintained allowlist tests must admit the new fixed names and use a still
  unlisted name for rejection, without retaining obsolete rejection assertions.
- **Effects SQLite owns (disclosed, bounded):** while it initializes
  `store/flow.db`, SQLite may create and delete `store/flow.db-journal`. While it
  writes the backup target, it may create and delete
  `maintenance/flow.db.backup-journal`. Both happen inside this fresh fixture
  only. The runner itself never unlinks, renames, overwrites or cleans up.
- SQLite is given only fixed paths composed from the admitted root. It never
  receives user or app paths.
- **No new native primitive.** Existing helpers are enough:
  - `create_file` (`FILE_WRITE_DATA | FILE_READ_ATTRIBUTES`, share 0,
    `FILE_CREATE`) can write the snapshot.
  - `FlushFileBuffers` is documented as requiring `GENERIC_WRITE`, so the
    snapshot is **not** flushed. In-process visibility after close is enough
    here, and no durability is claimed.
  - M uses `open_read_write_exclusive` (`GENERIC_READ | GENERIC_WRITE`, share 0,
    no DELETE). Reading only needs `READ`. The existing helper is reused because
    it is the handle the in-place design actually retains; no write is issued
    through it.

## Literal oracle (in source; never read back from M as its own expectation)

- `PRAGMA page_size=512`, `journal_mode=DELETE`, `foreign_keys=ON`.
- `account(id INTEGER PRIMARY KEY, label TEXT NOT NULL)` with rows `(1,'alpha')`
  and `(2,'beta')`.
- `flow(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES
  account(id), name TEXT NOT NULL)` with rows `(10,1,'one')`, `(11,2,'two')` and
  `(12,1,'three')`.
- Expected schema: the two `CREATE TABLE` statements as literal text. Expected
  rows: the literal tuples above, ordered by id.

## Case 1 `held_copy_backup`

1. `store.create_file("flow.db")`, then close it. Record `m_created`.
2. `sqlite3.connect(<root>/store/flow.db URI, mode=rw)` on that empty owned file,
   then:
   - set the pragmas, create the tables and insert the literal rows
   - commit and close; record `source_initialized`
   - no other connection to the original ever follows

   This works only because the `FILE_CREATE` handle was already closed (share 0
   would block SQLite).
3. Look up `flow.db-journal`, `flow.db-wal` and `flow.db-shm` with `locate`,
   each expected `absent`. Any presence stops the case without opening M; it is
   an out-of-protocol sidecar, not proof that a journal is necessarily hot.
4. `m_open` through `store.open_read_write_exclusive("flow.db")`, held in the
   `ExitStack` until step 9 has finished.
   - Record `m_identity_matches_created` and the held end-of-file.
   - If the end-of-file is above 4096, record `m_size_within_limit=false` and
     stop. Nothing is truncated and no bound is raised.
5. `m_read` through `read_all` on the held M. The bytes stay in memory only, and
   `m_read_length` is recorded.
6. Create the snapshot:
   - `maintenance.create_file("flow.db.snapshot")`, then `write_all(bytes)`
   - record `snapshot_identity_distinct` and `snapshot_same_volume`
   - close only that handle (`snapshot_close`)
   - re-read it through a fresh `open_reader`; record `snapshot_bytes_equal`
7. Create the backup target:
   - `maintenance.create_file("flow.db.backup")` (empty), then close it
   - open `src` on the snapshot by URI with **`mode=ro&immutable=1`**. This is
     appropriate only for this controlled, closed synthetic copy. Closing its
     writer does not prevent other actors opening it: no filesystem custody or
     owner-only ACL proof is claimed. `immutable=1` disables SQLite's locking
     and change detection; it must never be used to waive source exclusion.
   - open `dst` on the backup with `mode=rw`
   - use `timeout=0` for SQLite connections; call `src.backup(dst)` (Python
     `Connection.backup`) with bounded page batches and a progress callback
     refusing more than 64 callbacks or 10 seconds. Bounds belong only to this
     experiment, never a normal runner or service. Record `backup` as
     `succeeded`, or record the code
   - close both
   - confirm the backup ID remains the FILE_CREATE object's ID, distinct from
     M and the snapshot and on the same volume
8. Verify the backup through a new connection with `mode=ro&immutable=1`
   (frozen after close):
   - `integrity_ok`: `PRAGMA integrity_check` is exactly `[('ok',)]`
   - `foreign_keys_ok`: `PRAGMA foreign_key_check` is empty
   - `schema_matches`: the `sqlite_schema` table SQL equals the literal schema
   - `account_rows_match` and `flow_rows_match`: exact ordered tuples equal the
     literal oracle, compared internally
   - counts are recorded as nonnegative integers only

   Run the same checks on the snapshot (`snapshot_*` keys) so both copies are
   verified independently. Close all connections. Record whether
   `flow.db.backup-journal` is `absent`.
9. Only after every copy connection has closed:
   - `m_rewind` on the held M, then `m_bytes_unchanged` (re-read equals the
     step-5 bytes)
   - `m_identity_unchanged`, `m_end_of_file_unchanged`, and
     `main_name_label = locate(...)` (expected `M`)
   - then release M through the `ExitStack`

   Every file is kept.

## Case 2 `held_original_sqlite_refused` (negative control, its own fresh root)

1. Repeat steps 1–4 above, so M is held with share 0.
2. Two controls:
   - **Native control:** `api.open_ordinary_reader(<root>/store/flow.db)` is
     expected to give `winerror:32`.
   - **SQLite control:** `sqlite3.connect(URI mode=ro)` without `immutable`,
     then `SELECT count(*) FROM sqlite_schema`.
     - Record `sqlite_connect` and `sqlite_query` separately, each as
       `succeeded`, or as `sqlite:<sqlite_errorcode>` from
       `OperationalError.sqlite_errorcode` (Python 3.11 and later).
     - If either succeeds unexpectedly, close immediately and issue nothing
       further.
3. After the controls, record `m_bytes_unchanged`, `m_identity_unchanged`,
   `main_name_label`, and `flow.db-journal` as `absent`.

**Interpretation limit:** Python exposes no Win32 errno for SQLite. A
`sqlite:14` (CANTOPEN) code therefore shows that SQLite failed, **not** the
reason. The derived label `sqlite_open_refused` is set only when all of these
hold:
- SQLite's failing open/query returns primary code `SQLITE_CANTOPEN` (14);
  retain the actual extended `sqlite_errorcode` too. Other errors are unclassified.
- the native control shows `winerror:32`
- M is unchanged

Even then it is labelled `refused_unattributed`, never "proved by sharing". If
SQLite's own retries on sharing violation (winOpen) delay the failure, that is
expected and not counted as an extra attempt by the runner.

**Why this control:** it is the one that matters for ID-3. The live original
cannot be opened by SQLite while it is held, which is exactly why the copy path
exists. A copy-absence guard would add nothing beyond the existing
`reserved_sidecar` evidence.

## Report

`FrozenCopyCase`/`FrozenCopyReport` (class-only, in `models.py`) use fixed
ordered fact keys per case. Allowed values:
- `succeeded`
- `0x%08X`, `winerror:N`, `sqlite:N`, `error:Type`
- labels `M`/`S`/`B`/`other`/`absent`
- booleans
- `None` when the step was not reached
- nonnegative integers **only** at named length/count keys

Never included: exception messages, paths, IDs, digests or row contents.
Lifecycle errors keep their partial facts and make the status `incomplete`.
There is no fallback or retry.

`source_sha256` covers every package module. Also recorded: Python version,
`sqlite3.sqlite_version`, Windows build.

Derived labels:
- `backup_access_feasible = yes` only when every case-1 step succeeded and every
  check is `True`, with exact counts 2/3.
- `sqlite_open_refused` as described for case 2.
- Otherwise `unclassified`.

`collected` means facts were present, not a pass.

## Order of work

1. Pure tests: imports load no DLL and open no SQLite; argument and runtime
   refusal; fact shapes and integer keys; every required fact set to unknown,
   `None` or false gives `unclassified`; the literal oracle is not derived from
   observed rows.
2. Coordinator checks, then independent source review.
3. Only then a fresh native collection, retained with source binding.

## Uncertainties / challenges

- **Page fit:** 512-byte pages × 3–4 pages should stay at or below 4096. This is
  unverified; if it doesn't fit, the run refuses.
- **Journal deletion inside the held store directory:** the directory is held
  share READ|WRITE, denying DELETE sharing on the directory itself. Deleting a
  child file should not depend on that, but it is unproved. A leftover
  `-journal` stops the case at step 3 rather than being treated as recovery.
- **Creating the source:** SQLite opening a zero-length file that was created
  externally as a new database is expected behaviour but unverified here.
- **`immutable=1`:** it is only used on closed private copies. Its no-locking
  behaviour gives no evidence about M.
- **Out of scope by construction:** a backup that is consistent with WAL, or with
  concurrent writers. This case cannot inform the canonical WAL/SHM or
  required-recovery requirement.
- If reviewers judge that SQLite's self-managed journal create/delete cannot be
  accepted even inside the fresh fixture, the alternative is design-only:
  - prebuild the synthetic DB bytes as a literal fixture in source, written
    through `create_file`
  - drop step 2

  That removes every SQLite effect on `store/`, but literal page bytes edge
  toward the raw-page parsing that is excluded.
