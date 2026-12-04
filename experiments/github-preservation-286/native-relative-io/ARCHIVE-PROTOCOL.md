# Archive-publish fixture protocol (archive-publish-v1)

This implements §7 of `../main-archive-design/README.md`, fixed before
collection.

**Status:** source authored and coordinator inspected. Actual collection at a06a8646 is retained in
archive-observations-v1.json and source binding v1. Fifty supporting pure tests
pass. Independent source/protocol/evidence review is pending; see CHECKS.md. The coordinator reads every executable change before any collection; an
independent review of the exact evidence follows. The author executes nothing.

## Question

Can held relative handles do these two things, each without replacement?
1. Move an exclusively held M across directories into an absent archive name.
2. Publish an exclusively held Si into the now-vacant main name.

And do the non-replacing moves refuse an occupied target while leaving every
object intact?

This is feasibility and collision evidence on synthetic files only. It
deliberately **exposes** the unprotected vacancy of `flow.db` between the two
moves; it does not close that gap. It makes no claim of:
- OS writer exclusion
- old-launcher exclusion
- sidecar protection
- durability or power-loss ordering
- root-chain or ancestor safety
- custody or migration readiness

## Allowed operations (and nothing else)

**Per case:**
- `tempfile.mkdtemp(prefix="laomedo-286-archive-")` creates a fresh, unique
  root. No caller argument or path is accepted.
- The root is opened with no reparse follow, deny-DELETE sharing. It must be a
  non-reparse NTFS directory **before** any child is created.

**Held directories:** `store/` and `maintenance/`, created with `FILE_CREATE`
relative to the root handle (deny DELETE sharing). Root, store and maintenance
must be three distinct identities on one volume, all non-reparse directories.

**Synthetic files:** created with `FILE_CREATE` relative to a held directory,
written with a fixed payload (well under 4096 bytes), and the creation handle is
closed:

| Object | Location | Payload |
|---|---|---|
| M | `store/flow.db` | `nonsecret fixture: identity main\n` |
| Si | `maintenance/identity-flow.db.stage` | `nonsecret fixture: identity stage\n` |
| X | `store/flow.db` (case 2 only) | `nonsecret fixture: vacancy intruder\n` |
| Y | `maintenance/identity-flow.db.archived` (case 3 only) | `nonsecret fixture: archive occupant\n` |

**Handles:**
- **Exclusive opens:** existing `HeldDirectory.open_exclusive`
  (`DELETE | READ_DATA | READ_ATTRIBUTES`, share 0).
- **Observation:** attributes-only `open_attributes`, and shared `open_reader`
  for bytes.
- **Moves:** only the existing `OwnedHandle.move_without_replace`
  (`FileRenameInformation`, `ReplaceIfExists = FALSE`, relative
  `RootDirectory`).

`replace_by_name` is never called. Nothing is deleted, overwritten, cleaned up or
retried, and there is no fallback. Every handle is owned by an `ExitStack`.

All names come from the fixed allowlist: `store`, `maintenance`, `flow.db`,
`identity-flow.db.stage`, `identity-flow.db.archived`.

## Cases

Labels are `M`, `Si`, `X`, `Y`, `other` (an unknown identity) and `absent`
(only for exactly `0xC0000034`). Any other open failure is recorded as its raw
code.

### 1. `archive_then_publish` (positive)

1. Create M and Si.
2. `m_open`: open M exclusively; record `succeeded`, or the failure code. On
   failure, stop.
3. `archive_move`: move M to `maintenance/identity-flow.db.archived`; record the
   raw status. On failure, stop.
4. `vacancy_open` records the actual relative-open failure `0xC0000034`; an
   unexpected successful open is closed, and any other outcome stops this case.
   `store_main_after_archive` (expect `absent`) and `archive_name_after_archive`
   (expect `M`).
5. `stage_open`: open Si exclusively; record the outcome. On failure, stop.
6. `publish`: move Si to `store/flow.db`; record the raw status.
7. `store_main_after_publish` (`Si`), `stage_name_after_publish` (`absent`) and
   `archive_name_after_publish` (`M`).
8. `m_identity_unchanged`, `m_bytes_unchanged`, `si_identity_unchanged`,
   `si_bytes_unchanged`, read through the held handles against the identities
   and payloads recorded at creation.

### 2. `publish_collision` (negative control)

1. Create M and Si, then do the same open and archive as case 1 (`m_open`,
   `archive_move`, `vacancy_open`, `store_main_after_archive`).
2. `x_create`: create X at the vacant `store/flow.db` and close it.
3. `stage_open`, then `publish` (expect `0xC0000035`).
4. Record the labels at the store main name, stage name and archive name; M and
   Si identity and bytes through their handles; and `x_identity_and_bytes_unchanged`, read
   through a fresh shared reader only if the main name is labelled `X`
   (otherwise `false`); the same held reader checks both exact identity and bytes.

### 3. `archive_collision` (archive-name collision)

1. Create M and Si.
2. `y_create`: create Y at `maintenance/identity-flow.db.archived`.
3. `m_open`, then `archive_move` (expect `0xC0000035`).
4. **Stop before publishing.** Si is never opened for DELETE or moved.
5. Record:
   - the labels at the store main name (`M`), archive name (`Y`) and stage name
     (`Si`)
   - M's identity and bytes through its handle
   - `si_identity_and_bytes_unchanged` and `y_identity_and_bytes_unchanged`
     through fresh shared readers,
     only when the label matches (otherwise `false`)

## Report and fact semantics

Fact values are restricted to:
- booleans
- the labels above
- `succeeded`
- `0xXXXXXXXX`, `winerror:N`, `error:Type`
- `null` for not reached

There are no paths, identifiers, contents or raw error text.

**Report fields:** protocol, per-module source SHA-256, Python version, Windows
build, per-case fixture basename, facts, and per-case lifecycle error type or
winerror.

**Status:**
- `collected` means every expected fact is present and there was no lifecycle
  error. It is **not** a safety pass.
- `incomplete` otherwise.

**Derived labels:**

| Label | Values | Condition |
|---|---|---|
| `archive_publish_feasible` | `yes` / `unclassified` | `yes` requires every case 1 code, label and identity/byte fact exactly as listed. |
| `publish_collision` | `refused` | exactly `0xC0000035`, with labels `X`/`Si`/`M` and every identity/byte fact true |
|  | `unexpected_success` | exactly `0x00000000` |
|  | `unclassified` | anything else |
| `archive_collision` | `refused` | exactly `0xC0000035`, with labels `M`/`Y`/`Si` and every identity/byte fact true |
|  | `unexpected_success` | exactly `0x00000000` |
|  | `unclassified` | anything else |

`migration_ready` is always `false`.

**Exit codes:**
- `0` collected
- `1` incomplete
- `2` refused before any IO (arguments given, or an unsupported runtime)

**Retention:** handles close on exit. All fixture files remain; there is no
cleanup.

## Run (coordinator only, after reading the source)

```powershell
cd experiments/github-preservation-286/native-relative-io
C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -E -s -B -m relative_io.archive
```
