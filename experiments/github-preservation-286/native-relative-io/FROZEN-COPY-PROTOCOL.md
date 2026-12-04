# Frozen-copy-v1 synthetic backup-access feasibility protocol (ID-3)

**Status:** protocol approved for source authoring through `2fe8f650`
(73b2d921, FC-1–FC-7 closed). Source/tests approved through `e9990c02`
(2e987b3e plus acecaa89); the single synthetic collection is now retained in
frozen-copy-observations-v1.json. Narrow interpretation approved through
`7f2007fd` (fd43d901); this is not global preservation or apply approval.
The earlier pure content packet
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
  - `flow.db.snapshot-journal`, `flow.db.snapshot-wal`, `flow.db.snapshot-shm`,
    `flow.db.backup-wal`, `flow.db.backup-shm`: absence observations only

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
- Every SQLite URI uses the admitted absolute local-drive `Path.as_uri()` plus
  `urlencode` for the fixed `mode=ro` or `mode=rw` query. Reject a non-file
  scheme, authority/UNC path, fragment, or decoded path not exactly equal to the
  admitted Path before calling SQLite. Decode the path exactly once (Windows
  `url2pathname`), never double-unquote percent signs. Pure tests include spaces,
  literal `%41` and `#` in the parent path. SQLite opens by path, not relative
  handle: post-operation file-ID checks rebind M, snapshot and backup; ancestor
  custody remains unproved. No `immutable`, `nolock`, `rwc` or custom VFS option.
- For every successfully opened connection, the first statement sets
  `PRAGMA temp_store=MEMORY`; readback must be 2. Check compile options and refuse
  a build reporting `TEMP_STORE=0` or unknown/missing temp-store configuration,
  which could override memory storage. Do not change environment variables,
  global `temp_store_directory`, process settings or other connections.
  Only the fixed DDL, single-row inserts, backup and checks below are used:
  no ATTACH, VACUUM, SAVEPOINT, trigger or arbitrary SQL. Transaction rollback
  journals still use the explicitly disclosed owned paths; memory temp storage
  is not a claim that SQLite never uses journal files. Temporary-file behavior
  outside these conditions is unproved; unsupported configuration stops.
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
  Store both exact CREATE strings as constants, use them to initialize and to
  build the literal expected schema rows:
  `('table','account','account', ACCOUNT_DDL)` and
  `('table','flow','flow', FLOW_DDL)`. Query exactly
  `SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name`;
  any extra row fails (INTEGER PRIMARY KEY creates no autoindex).
  Row queries are `SELECT * FROM account ORDER BY id` and
  `SELECT * FROM flow ORDER BY id`.
  DDL strings have no trailing semicolon, matching SQLite's stored CREATE text.

## Case 1 `held_copy_backup`

1. `store.create_file("flow.db")`, then close it. Record `m_created`.
2. `sqlite3.connect(<root>/store/flow.db URI, mode=rw)` on that empty owned file,
   then:
   - set memory-temp controls first, then page_size=512 before the first CREATE,
     journal_mode=DELETE and foreign_keys=ON; verify the settings
   - create the tables and insert the literal rows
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
   - before any SQLite copy connection, require every snapshot/backup
     `-journal`, `-wal`, `-shm` name absent, recorded by exact absence lookups;
     any present or unknown observation stops without recovery or verification
   - open `src` on the snapshot by URI with **`mode=ro`** only. The copy is
     controlled and synthetic; closing its writer is not custody proof.
   - open `dst` on the backup with `mode=rw`
   - use `timeout=0` for SQLite connections; call `src.backup(dst)` (Python
     `Connection.backup`) with bounded page batches and a progress callback
     raising a fixed `FixtureBudgetExceeded` exception after 64 callbacks or
     10 seconds. A callback return value cannot cancel the operation. Python
     finishes the backup handle and propagates the callback exception; retain
     partial destination and stop without verification. The budget is checked
     between page batches and cannot interrupt a batch or SQLite's internal
     open retries. Bounds belong only to this experiment, never a normal runner
     or service. Record `backup` as
     `succeeded`, or record the code
   - close both
   - confirm the backup ID remains the FILE_CREATE object's ID, distinct from
     M and the snapshot and on the same volume
8. After both backup connections close, require all snapshot/backup sidecars
   absent AGAIN, before opening either verification connection. Any presence,
   unknown code, backup error or callback refusal stops: never recover, delete
   or verify through an unobserved journal. Then verify with `mode=ro` only,
   applying memory-temp controls before other statements:
   - `integrity_ok`: `PRAGMA integrity_check` is exactly `[('ok',)]`
   - `foreign_keys_ok`: `PRAGMA foreign_key_check` is empty
   - `schema_matches`: the `sqlite_schema` table SQL equals the literal schema
   - `account_rows_match` and `flow_rows_match`: exact ordered tuples equal the
     literal oracle, compared internally
   - counts are recorded as nonnegative integers only

   Run the same checks on the snapshot (`snapshot_*` keys) so both copies are
   verified independently. Explicitly close all connections (`with connection`
   alone commits/rolls back but does not close it). Record all sidecars absent
   after verification as well, and snapshot/backup IDs unchanged through fresh
   native attribute opens. The positive label requires every absence/rebinding
   check, not just successful SQL.
   SQLite may itself sync the backup during commit/close; neither that nor the
   unflushed raw snapshot establishes durable ordering or power-loss safety.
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
     - If connect fails, `sqlite_query=None` is explicitly not attempted.
       If it succeeds, establish memory-temp controls, run exactly that one
       SELECT, record its result, then close; no other data query or mutation.
       A setup failure stops and leaves the query unreached/unclassified.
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
If the exception has no `sqlite_errorcode`, record only `error:<Type>` and leave
the label unclassified. Only the known query-not-attempted fact is conditionally
excluded from completeness after a recorded primary CANTOPEN connect failure;
all other missing facts/lifecycle failures still make the report incomplete.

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
  check is `True`, with exact counts 2/3, all required sidecar-absence facts and
  every M/snapshot/backup identity/name/volume/length rebinding check satisfied.
- `sqlite_open_refused` as described for case 2.
- Otherwise `unclassified`.

`collected` means facts were present, not a pass.

## Order of work

Every SQLite connection is explicitly closed in finally/ExitStack on every
path, including initialization, configuration, backup/budget failure and early
sidecar refusal. A connection context manager alone is not a close guarantee.
Pure tests must cover failure-path closing as well as successful closing.

1. Pure tests: imports load no DLL and open no SQLite; argument and runtime
   refusal; fact shapes and integer keys; every required fact set to unknown,
   `None` or false gives `unclassified`; the literal oracle is not derived from
   observed rows.
   Also cover URI roundtrip/refusal before SQLite, leftover sidecars stopping
   before verification, memory-temp configuration refusals, connection closing,
   callback exception/budget handling and the conditional negative-query fact.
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
- **No `immutable=1`:** plain read-only opens retain normal SQLite journal
  behavior; explicit sidecar absence is required before verification.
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
