# Fixed in-place copy feasibility protocol (#286)

**Protocol:** `inplace-copy-v1`. Design approved at `8c32d43` in focused
review `757b09b1`; IP1-IP4 verified fixed. The runner and supporting code/tests
are now authored; 85 pure tests and the pinned formatter check pass.
Source review is approved through `3208f74c` (c601ea54 plus 0992ed1c).
The scoped native collection has run; see CHECKS.md and
inplace-observations-v1.json. Narrow evidence interpretation is approved through
`f881af7c` (2861961f); no adoption, production extraction or apply approval.
It tests a potential way to avoid the main-name vacancy. It does not replace
the reviewed archive protocol, change production, or enable apply.

## Question and contract

Can an exclusively held synthetic file keep its object identity and name while
its contents are changed through that same handle to match a held stage, with
the exact final length? Do ordinary competing opens and name creation refuse?

The canonical contract requires the same root/account, verified original-row
backup, writer/mapping/sidecar exclusion, operations before identity, and stopped
recovery on uncertainty. It does not explicitly require a new main object ID.
The current experimental rule retaining unchanged M at L15 is an engineering
choice, not an additional owner policy. Any replacement of that plan requires a
separate reviewed protocol/model/specification change. This fixture establishes
none of those broader requirements.

Original M's bytes would change in this candidate. An actual procedure would
require a complete verified backup, raw snapshot, verified stage and durable
pending journal before the first byte; partial writes must remain stopped.
This fixture changes only fixed nonsecret bytes it created moments earlier.

## Confinement and ownership

- Module entry accepts no arguments or paths. No environment configuration.
- Each case creates its own unique `laomedo-286-inplace-` temporary root.
- Admit the root as non-reparse NTFS before creating children. Create and hold
  fixed `store` and `maintenance` children; all three IDs distinct, same volume,
  non-reparse. Reuse the reviewed admission and handle-lifetime helpers.
- Fixed files only: `store/flow.db`, `maintenance/identity-flow.db.stage`, and
  `store/flow.db-wal` for the reservation control. All use `FILE_CREATE`.
- Every payload is a fixed nonsecret byte pattern of at most 128 bytes, within
  the existing 4096-byte fixture limit. Reports never include payloads or IDs.
- Every handle closes through `ExitStack`, including unexpected successful
  control opens. All files remain. No unlink, cleanup, replacing rename,
  reparse creation, ACL change, process control, SQLite, network or real data.

## Minimal proposed primitives (implemented; source review pending)

1. Relative existing-file open with `GENERIC_READ | GENERIC_WRITE`, share zero.
   No file creation or delete access in this open. `_child` adds SYNCHRONIZE
   and FILE_SYNCHRONOUS_IO_NONALERT; the same synchronous NT handle is used for
   Win32 seek/EOF/flush, with signed64-bit distance and64-bit output pointer.
2. `OwnedHandle.rewind()`: `SetFilePointerEx(..., 0, ..., FILE_BEGIN)`.
3. `OwnedHandle.set_length(length)`: require an integer in `[0,4096]`, seek to
   that length, then `SetEndOfFile` through the same handle.
4. `OwnedHandle.flush()`: `FlushFileBuffers` through the same handle.
5. Ordinary `OPEN_EXISTING` writer open solely as an exclusion control; close
   an unexpected success immediately without writing.

All methods refuse a closed handle before calling native APIs. New prototypes
have explicit argument/return types, including 64-bit seek distance/output.
Existing `write_all`/`read_all` bounds remain; short writes are failures.
The existing kernel32 binding uses `use_last_error=True`; wrappers collect
GetLastError immediately and record `winerror:N`. Successful Win32 BOOL wrappers are labelled `succeeded`, never invented NTSTATUS
zero. Native failures retain only Win32/NT machine codes. Unknown results do not
trigger a fallback, retry or broader action.

Primary API references: [SetFilePointerEx](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfilepointerex),
[SetEndOfFile](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setendoffile),
[FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers),
and [CreateFile sharing](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew).
The seek/length/flush access requirements are why this candidate uses explicit
generic read/write access. A successful flush is an observation, not a power-loss
or hardware-durability proof.

## Cases: one fresh root each

### 1. `shrink`

Create M with 96 `A` bytes and Si with 64 `B` bytes. Record their initial IDs.
Open M read/write exclusively and Si with the existing exclusive stage reader.
Read Si, rewind M, write those exact bytes through M, set length to 64 and flush.
Rewind/read M through that same handle. Record each operation's result, M ID
unchanged, M bytes equal Si, M length exactly 64, the original name still labels
M, and Si ID/bytes unchanged (rewind before its final read). Also record actual
`FileStandardInfo.end_of_file` through M and through a separate attributes-only
open: both must independently equal64. No rename occurs.

### 2. `grow`

The same sequence with M containing 64 `A` bytes and Si containing 128 `B` bytes.
Require the exact final128 bytes/length and unchanged identities/name. Actual
FileStandardInfo lengths through M and an independent attributes-only open must
both equal128, independent of read_all byte count.

### 3. `competing_opens`

Create and hold M read/write with share zero. Attempt an ordinary read open,
ordinary write open, and independent relative DELETE open. Expect sharing
refusals (`winerror:32` for ordinary opens, `0xC0000043` for the relative open).
Close any unexpected success immediately. Make no write through those controls.
Also attempt a relative attributes-only open and record its actual result and
identity match if it succeeds. This observation is deliberately excluded from
any blanket assertion that every possible handle is denied. Read M through its
original holder and confirm unchanged ID, name and bytes.

### 4. `existing_reader`

Create M, open a shared reader first, then attempt the exclusive read/write
open. Expect `0xC0000043`. Do not copy, resize or flush in this case. Check M's
ID and bytes through the original reader and confirm its name still labels M.

### 5. `existing_writer`

Create M and hold an ordinary shared writer first (`GENERIC_WRITE`, all sharing).
Attempt the exclusive read/write open and expect `0xC0000043`; close unexpected
success without mutation. Do not copy, resize or flush. Confirm M's ID/name and
bytes through a fresh shared reader while the original writer remains held.

### 6. `reserved_sidecar`

Create a new empty `flow.db-wal` guard with the existing exclusive creation
handle and keep it open. Attempt a second `FILE_CREATE` at that same fixed name
(expect `0xC0000035`) and an ordinary writer open (expect `winerror:32`). Close
unexpected successes without writing. Also attempt an independent relative DELETE open while the guard is held;
expect `0xC0000043`, closing any unexpected success without deleting or renaming.
Confirm guard identity and zero length through the held object and a separate
attributes-only name observation. Only after those held-state observations,
close the original guard handle and attempt a contrasting DELETE-only open:
record success, same ID and unchanged name, then close without acting. This
separates handle-based reservation from mere name existence. No guard is removed;
its later removal and SQLite lifecycle remain unproved.

## Reports and stopping

Fixed ordered case/fact names, bounded safe labels/statuses/booleans and nonnegative
signed64-bit file lengths (only at explicitly named length facts), source
hashes, runtime and fixture basename only. No raw diagnostics, paths, IDs or
contents. Preserve partial facts on setup/teardown failure; missing facts or
lifecycle errors make the collection incomplete. Raw unknown codes remain
unclassified. All mutations stay within files created by this case.

Derived feasibility requires exact results plus every identity/name/byte/length
check. `collected` only means observations are present, never safety approval.
`migration_ready` is always false.

## Explicitly unproved

Other processes, the actual old launcher, existing memory mappings, SQLite
semantics, sidecar guard removal, operations-name reservation, ancestors/root
custody, attributes-only effects, partial-write/crash recovery, persistence,
durability and production integration all remain unproved. No current v2 model,
journal phase or codec is silently reinterpreted. A larger state/digest design
must be reviewed separately if this primitive is useful.
