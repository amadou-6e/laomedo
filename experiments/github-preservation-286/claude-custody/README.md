# Claude custody candidate: handle-anchored admission for #286

Experimental only, on `exp` (starts at `67a2771`). No production module or
test imports this directory. It does not execute the earlier probe and does not
contain any native filesystem code. Status: **fully unreviewed — reviewer pending.**

## Design decision: what custody can and cannot claim

### Assessment

1. **You can't trust paths between checks.** Every check that goes by absolute
   path is a TOCTOU window. The existing `validate_private_path` / `lstat` /
   `is_dir` sequence is lexical and races with same-user changes (MJ-1 records
   this).
2. **Sharing modes alone don't protect a directory.** In v1.8, a
   `FILE_WRITE_ATTRIBUTES` open turned a held directory into a junction despite
   the held handle's sharing mode.
3. **Anchoring blocks one attack only.** v1.9 showed that an owned anchor, held
   without delete sharing, keeps a directory nonempty. NTFS then refused to turn
   it into a junction (error 145). That only covers converting *that* directory
   in place. It says nothing about the ancestor directories, or about an empty
   leaf before its anchor exists.
4. **The fix is to make the effects relative to held handles, not to protect the
   whole parent chain.** Take every archive or publish effect (named rename with
   `RootDirectory` = a held directory handle, single-component name) relative to
   a held, anchored directory. Then renaming or junctioning an ancestor cannot
   redirect the effect: the held handle still refers to the same directory
   object. Once that directory is anchored, it cannot become a reparse point.
   This replaces the proof of "parent-chain confinement" with a narrower
   property that can be checked.
5. **Ancestor substitution is detected, not prevented.** The handles do not
   prevent ancestor substitution, so the user-visible path could later point to
   a different directory. The transport therefore re-resolves each held
   handle's final path (`final_path_matches`). Admission and `confirm` refuse on
   any difference. The startup marker stays pending, so a detected substitution
   ends in a stopped state, not in a redirected launch.
6. **No guarantee is possible against a hostile process running as the same
   user.** Such a process has the same token as the maintenance process. It can
   open the maintenance process for injection or termination, rewrite DACLs it
   owns, and write files after handles are released. No handle, anchor or ACL
   check at this layer can prevent that. **Missing authority:** a distinct OS
   principal that owns the state root, with the interactive user denied write.
   Alternatively, an owner-confirmed session where no other code of that user
   runs. Choosing either changes the deployment and threat model, so it is an
   **owner decision** (see HANDOFF). Until then, apply stays disabled and the
   supported claim is limited to the guarantees below.

### Supported guarantee (once the native transport is proved, not now)

The guarantee covers cooperative and accidental concurrency: the old launcher,
the unrestricted viewer, SQLite clients, and accidental renames or junctions.

- **Concurrent SQLite access:**
  - Each main file is held denying read/write sharing *before* its sidecars are
    inventoried.
  - Later SQLite opens fail and cannot create sidecars (v1.3 evidence).
- **Directory identity:** directories are bound to their 128-bit `FILE_ID_INFO`
  identity and anchored before they are reported.
- **Object identity:** effects name exact object identities. Publication
  replaces exactly the admitted main. When `replaced` is `None`, publication
  requires the name to be absent: no replace flag, so an occupied destination
  fails instead of being overwritten.
- **Ordering:** sidecars are handled in an explicit order before each main
  file. A present sidecar is archived by handle into `maintenance/<op>/`. An
  absent sidecar is recorded as absent. Destination sidecars are never replayed
  over a prepared main.
- **Change detection:** any observed difference refuses. There is no adoption,
  retry, rollback or deletion.

Against a hostile same-user process, the only claims are best-effort detection
and stopping safely.

## Maintained vs experimental boundaries

- **Maintained (production 7b4bebb5, untouched here):**
  - the journal
  - `MaintenancePhase`
  - `MaintenanceError`
  - the startup gate
  - the private-directory helper
- **Experimental (this directory):**
  - observation/manifest models
  - the publication-plan projection
  - the transport protocol
  - the admission object
  - inert tests

  `PublicationPhase` mirrors the six production phase *values* only so these
  tests can run. On extraction it must be replaced by `MaintenancePhase`, and
  `CustodyRefused` must become a documented `MaintenanceError` subclass.
- **Out of scope for this block:**
  - SQLite content admission: incoming-reference tables, project
    `auth_settings`, schema/version, integrity. These remain blockers owned by
    the inspect phase. This block does not open any database.
  - backup, staging, durability
  - the reconciler
  - credentials and vault references, which are never touched

## Objects and method outcomes

| Object (file) | Method | Outcome |
|---|---|---|
| `FileIdentity` (models) | validation | volume + full 128-bit ID; null ID refused |
| `ArtifactRole` / `StoreRole` | `file_name()` / `directory_name()` | fixed single-component names from `settings.py` |
| `ArtifactObservation` | validation | absent is explicit; present must be regular, non-reparse, `links == 1`, held exclusively |
| `DirectoryObservation` | validation | refuses reparse, non-local-NTFS, moved final path, delete sharing not denied, missing/unheld anchor, anchor collision or volume mismatch |
| `StoreObservation` | validation, `artifact(role)`, `identities()` | exact main/WAL/SHM order; one volume; refuses an orphan sidecar |
| `CustodyManifest` | validation | identity main present; operations destination wholly absent (never adopted); all objects distinct; one volume |
| `CustodyManifest` | `confirm(observed)` | exact equality, else `CustodyRefused` |
| `CustodyManifest` | `publication_plan(identity_stage, operations_stage)` | six steps in production journal order; refuses reused, colliding or cross-volume stages |
| `PublicationStep` | validation | archive / confirm-absent / publish shapes are mutually exclusive |
| `CustodyTransport` (transport) | `observe_store`, `observe_maintenance` | **protocol only**; documented native obligations; failure = `OSError` |
| `CustodyAdmission` (admission) | `admit(op)` | observes source, then destination, then maintenance; any `OSError`/`ValidationError` becomes `CustodyRefused` with no cause or diagnostics |
| `CustodyAdmission` | `confirm(manifest)` | fresh re-observation must equal the manifest |
| `CustodyRefused` (errors) | — | fixed code `operational_maintenance_refused`; pickles without arguments |

A plan is a description, not permission. There is no publisher, no
marker-clear and no restore API.

## Missing proofs (each blocks apply)

| ID | Missing proof |
|---|---|
| P1 | Native transport implementation: `NtCreateFile` with `RootDirectory` (documented in `winternl.h`/WDK), `FILE_OPEN_REPARSE_POINT`, `GetFinalPathNameByHandleW`, `FileIdInfo`, `FileAttributeTagInfo`. Each needs an independent review before it is written into production. |
| P2 | Handle-relative rename (`FILE_RENAME_INFO.RootDirectory` with a relative name) across two held directories. Must be verified on the pinned runtime. v1.3 proved only `RootDirectory = NULL` with absolute names. |
| P3 | That a relative create or rename through a held directory handle is unaffected by ancestor rename or junctioning. This is expected from NT object semantics but not observed here. |
| P4 | Empty-leaf bootstrap: create the directory relative to the root handle (`FILE_CREATE` returns its handle), create the anchor relative to it, then check `FileAttributeTagInfo` for no reparse. This is detect-and-refuse; the window before the anchor exists is not prevented. |
| P5 | Whether NTFS refuses renaming an ancestor that has held descendants. This is not relied on, only reported. |
| P6 | Durability, power loss, paired reconciliation, ACL verification by handle (not by name, unlike the current `GetNamedSecurityInfo`), capacity. |
| P7 | The hostile same-user boundary (owner decision above). |

## Tests (inert; not run)

`tests/test_custody/` uses synthetic identities and `FakeTransport`. There is no
filesystem, process, network or native call. Suggested command for the
coordinator:

```powershell
python -I -m unittest discover -s experiments/github-preservation-286/claude-custody/tests -t experiments/github-preservation-286/claude-custody
```

It requires `pydantic` v2 in the interpreter.
