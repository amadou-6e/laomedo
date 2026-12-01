# Offline preservation: Windows exclusion proof

Owning implementation issue: https://github.com/amadou-6e/laomedo/issues/286

Permanent branch: `exp`. Production candidate: `feat/286` at `2a81d8457`.
Scope approved 2026-12-01; personal data/application/downtime remain excluded.
This is a disposable mechanism investigation, not native migration acceptance.

## Decision and protocol v1 (before collection)

Can Windows sharing handles exclude SQLite writers/readers and writable mappings
through a consistent backup and same-volume replacement? D-2 in the reviewed
preservation proposal requires evidence before any production apply path.

Earlier native restart/WAL admission checks do not answer file-sharing/publication
questions. No compatible completed proof is reused; no model, GitHub or credentials
are needed. New execution: one bounded standard-library run, fresh temporary
SQLite fixtures, separate local child processes, expected under one minute.
No statistical population or crash/power-loss reliability claim is made.

Factors: existing SQLite writer versus closed file; read-sharing permitted versus
read-and-write sharing denied; clean DELETE versus clean WAL versus committed WAL
left by deliberate child exit; source versus replacement file identities.
Outcomes: Win32/SQLite refusal codes, successful/failed open and replacement,
exact source/sidecar byte preservation and independently expected backup rows.
Control: fresh fixture per concern; the same Windows/Python/SQLite runtime;
child-ready acknowledgement before parent attempts exclusion. Observe each case
once; this proves the encountered mechanism, not a race probability.

The planned simple read-sharing handle may still admit a read-only WAL connection
that changes shared-memory sidecars. Test that possibility rather than asserting
that denying main-file writes blocks all coordination. A stronger candidate denies
both read and write sharing while allowing delete sharing. Since SQLite cannot
open that excluded source by name, test copying the locked main/WAL/SHM bytes through
the already-owned handles into a disposable snapshot, then SQLite's backup API
against that isolated copy. This is a feasibility alternative, not authorization
to change the reviewed production maintenance design silently.

Pass threshold: live writers/mappings prevent exclusion; once exclusive handles
are held, later SQLite readers/writers fail, including after replacement; exact
file identity protection follows the prepared replacement; the backup includes
committed WAL-only rows and leaves original bytes unchanged. Any missing guarantee
blocks promotion/apply and requires diagnosis. Report negative observations and
unsupported cases. New protocol revisions must retain previous results.

## Objects and ownership

`probe.py` is class-only behavior/ABI declarations:

- `FileInformation`: Windows SDK handle-information ABI, not a domain record.
- `NativeFile`: exact Win32 file handle; opens with selected sharing, reads through
  its owned handle, identifies the file and closes it. Never opens credentials.
- `PreservationProof`: creates only its own marked temporary directory, runs
  bounded subprocess controls, checks backup/replacement outcomes and emits JSON.
  Worker actions admit only expected fixture filenames under that marked root.

No caller may supply a personal source root. Main execution creates its own state.
Children use isolated standard-library Python, explicit filtered environment,
owned pipes and fixed actions. Cleanup checks the resolved temporary root and
marker, and never kills a process tree. All state/rows are synthetic. No production
module or test imports this probe; useful accepted assertions must be ported later
to concern-owned tests without an exp dependency.

Run with the supported Windows Python:

```powershell
python -I -S experiments/github-preservation-286/probe.py
```

Record exact source revision/hash, runtime versions, output and limitations before
using findings in the production design. A successful one-file replacement is not
a two-database transaction, journal implementation, ACL proof, owner acceptance,
personal migration or power-failure durability guarantee.

References:

- https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew
- https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw
- https://www.sqlite.org/backup.html
- https://www.sqlite.org/wal.html

## First observation and protocol v1.1

The v1 sandbox run is retained in `v1-observation.json`, source at `82d7cd9`.
It confirmed existing-writer/mapping refusal, read-only creation of clean-WAL
sidecars, and a byte-preserving locked-trio snapshot with committed WAL content.
Replacement failed with Windows error5, but the phase was too coarse to locate
the exact operation. Do not equate that with a proven rename failure yet.

v1.1 changes phase instrumentation only, and records the exact source SHA256.
Run once in the normal authorized native context to distinguish a sandbox effect
from an OS sharing limitation. No new source paths, provider effects or hypothesis
are added. Prior observations remain retained; these are not independent samples
for a reliability estimate. Historical immutable source remains in the v1 commit.

## Protocol v1.2 (before collection)

The v1.1 native run confirms error5 occurs at MoveFileExW itself, not just under
sandbox or in later identity checking. Its committed source at `82f4c09` exactly
matches the recorded ecb5d48d hash. Do not retry the same rename hoping it works.

Add a small sharing matrix (all sharing, read/delete sharing, delete-only sharing)
to isolate which handles prevent MoveFileExW. Test a new candidate that renames
through the already-owned stage handle using SetFileInformationByHandle with
FileRenameInfoEx and REPLACE_IF_EXISTS | POSIX_SEMANTICS. Microsoft's documented
semantics keep existing handles valid and send later opens to the replacement.
The stage handle must explicitly hold DELETE access. No handle is released for
the rename; preserve the existing before/after identity and late-reader/writer
assertions. Unknown/unsupported results fail rather than falling back to an
unprotected replacement. This is a new bounded mechanism treatment, not a
production design approval. Repeated existing controls are supporting checks,
not extra independent reliability samples. No personal state or model calls.

- https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle
- https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info
- https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information
