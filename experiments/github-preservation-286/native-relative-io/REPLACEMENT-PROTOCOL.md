# Replacement-target fixture protocol (replace-target-v1)

Fixed before collection. **Status:** coordinator collection completed; source and
interpretation remain independently unreviewed. See replacement-observations-v1.json
and CHECKS.md for actual evidence. The following cases and classifications were
specified before collection. Claude authored source with file tools only and
executed nothing.

It answers RC-5 of `../reconciliation-design/README.md`: **does replacing by
name replace the admitted target identity M under the current held-handle
pattern?** No native call here takes an expected target identity. The rename
replaces whatever holds the name at that instant. This protocol only records
what ordinary Windows file operations do on fresh synthetic files.

It is separate from `relative-io-v1`. That runner, its API defaults
(`ReplaceIfExists = FALSE`) and its retained evidence are unchanged.

## Excluded

These are excluded at every point:
- caller arguments or paths
- real state, databases, credentials
- reparse points or junctions
- ACL or ownership changes
- process manipulation or child processes
- privileges, services, network
- the journal or a publisher
- cleanup or recursive deletion
- retry or fallback

**Disclosure (differs from relative-io-v1):** a successful replacing rename
unlinks the replaced target. Under this protocol that can only be a fresh
synthetic file this run created moments earlier in its own new temp root: M in
case B, or X in case C. No other file can be replaced or deleted. Every other
fixture file is retained, and nothing is cleaned up.

## Setup per case

Each case gets its **own** fresh root:
`tempfile.mkdtemp(prefix="laomedo-286-replace-")`. Inside it:
- The runner opens the root (no reparse follow, delete sharing denied), then requires a non-reparse NTFS directory before any child creation.
- It creates held `source/` and `destination/` directories relative to the root
  handle, exactly as in relative-io-v1.
- Root, source and destination must be distinct, non-reparse directories on one volume before any synthetic files are created.
- It creates synthetic files with `FILE_CREATE` relative to those handles,
  writes their payload, and closes the creation handle.

Only allowlisted names are used:

| Object | Location | Payload |
|---|---|---|
| S (replacement source) | `source/fixture-move.txt` | `nonsecret fixture: move\n` |
| M (admitted target) | `destination/fixture-occupied.txt` | `nonsecret fixture: occupant\n` |
| X (case C only) | `destination/fixture-occupied.txt`, created after M is moved away | `nonsecret fixture: interleaved\n` |
| archived M (case C) | `destination/fixture-moved.txt` | M's bytes |

## Native operations

- **Replacement:** `NtSetInformationFile(FileRenameInformationEx = 65)` with
  flags `FILE_RENAME_REPLACE_IF_EXISTS | FILE_RENAME_POSIX_SEMANTICS` (`0x3`),
  `RootDirectory` = the held destination handle, and a single fixed name. This is explicitly the extended POSIX variant; it does not test legacy class-10 replacing semantics. Only this protocol's runner calls it, through
  `OwnedHandle.replace_by_name`.
- **Source S:** opened exclusively (`DELETE | READ_DATA | READ_ATTRIBUTES`,
  share 0).
- **Target holder for M:** `READ_DATA | READ_ATTRIBUTES`, with share either
  `READ | WRITE` (deny DELETE) or `READ | WRITE | DELETE`.
- **Independent delete handle:** a second, separate relative open of M's name
  with `DELETE | READ_ATTRIBUTES` and share all. The original handle is never
  reused to get around sharing checks.

## Cases and predefined classifications

Native rename results and failed opens record their raw NTSTATUS (`0xXXXXXXXX`) or Win32 code, or a Python exception type name. A successful open returns a handle, so its label is `succeeded`, not an invented raw status. Outcomes are safe labels (`M`, `S`, `X`, `other`,
`absent`) and booleans.

### A. `target_held_denying_delete`

**Steps:**
1. Hold M while denying DELETE sharing.
2. Attempt the independent delete-only open.
3. Attempt to replace S onto M's name.

**Recorded:**
- the open and replace statuses
- whether S's and M's identities and bytes are unchanged through their own
  handles
- the label at the target name

**Predefined:**

| Observation | Classification |
|---|---|
| independent open fails `0xC0000043` | expected refusal |
| independent open fails `0xC0000043`; replace fails `0xC0000043` or `0xC0000022`; identities and bytes unchanged; target name still M | `refused` |
| replace returns `0x00000000` | `replaced` |
| any other code, or any changed identity or bytes | `unclassified` |

The acceptable codes are predictions. An unexpected code is never counted as
passing.

### B. `target_held_sharing_delete`

**Steps:**
1. Hold M allowing DELETE sharing.
2. Attempt to replace S onto M's name.

**Recorded:**
- the replace status
- the label at the target name
- whether S's identity is unchanged through its handle
- whether M's held handle still identifies M and reads M's bytes

**Answer `direct_replace_supported`:**

| Observation | Answer |
|---|---|
| status `0x00000000` and target name = S | `yes` |
| failure status | `no` |
| otherwise | `unknown` |

Either answer says something about **feasibility only**. Controls are never
relaxed to make the replace succeed.

### C. `interleaved_target_substitution`

**Steps:**
1. Observe M's identity.
2. Hold M with the original handle, allowing DELETE sharing.
3. Open a **second independent** handle (`DELETE | READ_ATTRIBUTES`, share all)
   on M's name. Record its status.
4. Move M through that second handle, without replacement, to `fixture-moved.txt`.
   Record the status. Close the second handle.
5. Create X at `fixture-occupied.txt`, write it, and close its creation handle.
6. Open S exclusively and replace S onto `fixture-occupied.txt`. Record the
   status.

**Recorded:**
- the labels at `fixture-occupied.txt` and `fixture-moved.txt`
- whether the archived bytes equal M's
- whether the original holder still identifies M
- whether X is still at any observed name

**Answer `target_binding`:**

| Observation | Answer |
|---|---|
| replace status `0x00000000`, target name = S, archive name = M with M's bytes, X at no observed name | `disproved`: replacing by name replaced X, not the admitted M |
| any refusal or other result | `unknown` |

A refusal does **not** prove that the binding holds.

## Report

The JSON report contains:
- `protocol`
- SHA-256 of each package module
- the Python version and Windows build
- the per-case fixture *basenames*
- per-case safe facts
- per-case lifecycle error type and winerror, if setup or teardown failed
- the derived answers:
  - `delete_denied_replace`: `refused` / `replaced` / `unclassified`
  - `direct_replace_supported`: `yes` / `no` / `unknown`
  - `target_binding`: `disproved` / `unknown`
- `migration_ready`: always `false`

It contains no paths, object IDs or file contents.

**Status:** `collected` when every case ran to its end without a lifecycle
error, otherwise `incomplete`. It is never `passed`. A case failure doesn't
stop the later cases, because each has its own root.

**Exit codes:**
- `0` collected
- `1` incomplete
- `2` refused before any IO (arguments given, or an unsupported runtime)

## Limits

This protocol establishes nothing about:
- custody
- durability or power loss
- ancestor substitution (P3)
- filesystem-substitution protection (P7a) or arbitrary host-compromise resistance (P7b; no guarantee asserted)
- SQLite sidecars (P8)
- production publication

A `disproved` result means the identity publish, as currently designed, cannot
claim it replaces exactly M by name. Any later design change goes through
review, not through this runner. `unknown` answers stay open questions.
`migration_ready` is always false.

**Uncertainties:**
- whether `FileRenameInformationEx` with a relative `RootDirectory` is
  accepted on the pinned build
- which refusal code case A produces
- whether POSIX replacement honours a holder that denies DELETE sharing
- whether a delete-only open coexists with a holder that allows deletion

All of these are recorded, never assumed.

## Run (coordinator only, after reading the source)

```powershell
cd experiments/github-preservation-286/native-relative-io
C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -E -s -B -m relative_io.replacement
```


## Coordinator observation (2026-12-04; not migration acceptance)

Collection on Windows19045/Python3.12.13 found: denying delete sharing refused
both independent DELETE open and POSIX replacement with STATUS_SHARING_VIOLATION.
Allowing delete sharing permitted replacement. In the controlled interleaving,
M moved to the archive through an independent handle; X occupied its previous
name; replacement then affected X, while M remained archived and intact.
Thus this POSIX by-name candidate does not bind replacement to admitted M.
Migration readiness remains false. This does not test legacy class-10 replacing
semantics and does not authorize an alternative publisher without review.


RP-1 correction: the original successful independent open was labelled 0x00000000
by the adapter without retaining NtCreateFile's raw status. It means only that the
open succeeded. The original observation remains as historical evidence with this
qualification; fresh replacement-observations-v2.json uses succeeded explicitly.
No native access/share/rename behaviour changed in this correction.
