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

## Protocol v1.3 coverage completion (before collection)

v1.2 completed on Windows10 build19045/Python3.12.13/SQLite3.53.1, retained at
`e28aa92`. All tested MoveFileExW open-handle variants failed5; the handle-based
POSIX replacement passed exact file-identity/old-bytes/late-reader-writer checks.
This establishes a candidate, not broader filesystem/version or crash durability.

Add two missing controls: an already-open read-only WAL connection must prevent
exclusive admission, and a clean WAL database with no sidecars must not acquire
new sidecars when later read/write attempts are blocked by its main-file handle.
Keep all v1.2 assertions. This is coverage completion, no new rename treatment or
relaxation; one fresh bounded local run, zero model/provider/GitHub calls.

## v1.3 result and interpretation

`v1.3-native-observation.json` completed on the recorded local Windows/Python/SQLite
runtime. Its source SHA256 is checked before publication. Existing DELETE/WAL
writers, a writable mapping after closing its original file object, and an
already-open read-only WAL connection all prevented exclusive admission (error32).
With read and write sharing denied, later SQLite read/write opens failed14; no
new clean-WAL sidecars appeared. For existing WAL/SHM, copying through all three
locked handles and then SQLite backup on the isolated copy retained the WAL-only
row and left every source file byte-identical.

All five MoveFileExW open-handle matrix cells failed5 with source/stage bytes
unchanged. SetFileInformationByHandle(FileRenameInfoEx, flags3) succeeded without
releasing exclusion: old bytes remained readable through the original handle,
the target name identified the prepared file, and later SQLite reads/writes were
still refused. This supports a replacement *candidate*, not a production apply.

Limitations: one local filesystem and runtime; controlled single reader/writer
processes, not a population reliability estimate; no abrupt power-loss durability,
two-database journal/reconciliation, parent-directory substitution defense, ACL
or low-disk proof; no native Langflow schema split, vault or real personal state.
The probe's parent owns all child Popen objects, signals no user console and
cleans only its marked temporary root. No production test imports this branch.

Review PX-1/PX-2 follow-up: v1.4 adds matching read/write-success controls after
exclusion is released, a main-only copy that demonstrably lacks the WAL-only row,
and a WAL destination replacement. The latter archives both sidecars by held
handle before replacing the main file and verifies prepared-only rows afterward.
It deliberately does not claim that interruption between those steps is safe
without the separately required journal and startup gate.

Next: independent review of this evidence and the changed candidate design, then
production journal/early-startup gate before any apply implementation. Port useful
current invariants into concern-owned regression tests without exp imports.

## Next fixture-only investigation: parent directories

Before production publication code, v1.5 will check local fixed NTFS admission,
128-bit FILE_ID_INFO stability, directory handles denying write/delete sharing,
rename and reparse attempts with matching released controls, and whether owned
child-file creation still works while the parent is held. A junction is created
only inside the marked temporary fixture, to another owned fixture directory,
then removed with rmdir; no system/user directory or external target is used.
Results remain mechanism observations; power-loss durability, a full manifest,
native schema split, paired reconciliation and actual-user apply remain unproved.

Initial v1.5 failed an assertion inside parent_directory_controls after volume
admission succeeded. Its exact source/report are retained before instrumentation;
this is not accepted directory-protection evidence.

Instrumented v1.6 fails specifically at parent_held_rename before any caught
native error is recorded: the READ_ATTRIBUTES-only handle did not prevent the
rename. It is not a suitable directory-exclusion mechanism. Retain the source
and result before testing GENERIC_READ directory access with the same sharing.

v1.7 completes on the same recorded local NTFS/Windows runtime. The explicit
READ_ATTRIBUTES negative control still permits rename. With GENERIC_READ and
READ sharing only, parent rename and a second writer open fail with error32;
a metadata-only handle cannot set a junction (error5). Owned child-file creation
continues to work. After release the same directory can be renamed, its full
128-bit FILE_ID_INFO stays identical, and a writer successfully creates the
fixture junction. Exact rmdir removes that junction while leaving the target
sentinel intact. This is positive/negative controlled mechanism evidence only;
it is not full parent-chain confinement, abrupt-power-loss or apply acceptance.

The production prerequisite journal/startup gate is separately implemented at
7b4bebb52721714f504f8cda6f401b6e771482d9 and has scoped Claude security approval.
No production code imports these experiments. Next work needs an exact artifact
manifest and a production filesystem owner with concern-owned tests/review before
any database publication or personal installation operation.

v1.8 extends the held-directory reparse control to individual write-attribute,
write-EA, combined metadata-write, READ_CONTROL, WRITE_DAC, DELETE, write-data
and append-data access masks. This checks that the broad GENERIC_WRITE denial
is not hiding a narrower handle that can still set a reparse point.

v1.8 disproves that stronger claim: FILE_WRITE_ATTRIBUTES (0x100) can open the
held directory and successfully set its junction. The metadata-only access0
control failed5 as expected, but that did not cover write attributes. Keep the
exact failure/source; do NOT port sharing-only parent protection to production.
Next investigate directory-handle-relative native opens/rename plus exact handle
identity/reparse checks, or another documented confinement mechanism. All targets
in the failed check were inside the same disposable owned root.

Next v1.9 will treat that sharing-only bypass as an expected negative observation,
then test a nonempty leaf containing a nonsecret anchor held without delete
sharing. Check whether NTFS refuses reparse of that nonempty directory, and
whether the same attributes-only reparse succeeds once the anchor is released
and explicitly removed. This is a new hypothesis, not an accepted safeguard.

v1.9 completes: it explicitly records the attributes-only bypass as rejection
of sharing-only protection. A nonempty leaf with its anchor held without delete
sharing refuses anchor deletion (32) and refuses attributes-only junction setup
(145, directory not empty); after release/removing the anchor, the same attribute
handle successfully creates the fixture junction. This supports an anchored-leaf
candidate, not root-chain acquisition or arbitrary same-user attack resistance.
