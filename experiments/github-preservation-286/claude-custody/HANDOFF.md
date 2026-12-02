# Handoff: Claude custody candidate (#286 / draft PR 287)

**Reviewer status:** fully unreviewed, reviewer pending. I cannot approve my own
work.

## Exact revisions

| Item | Revision |
|---|---|
| exp checkout base | `67a277155dde32809d111c87b4e7eb0454add34f` (uncommitted additions only) |
| Production read (bounded copy) | `7b4bebb52721714f504f8cda6f401b6e771482d9` (feat286) |
| Specs referenced | `18209a4cbf6b77129b6d99b6b01159ff21b45412` (via `node-contract.md` copy) |

## Changed paths (all new)

All paths are under `experiments/github-preservation-286/claude-custody/`:

- `README.md`, `HANDOFF.md`
- `custody/`: `__init__.py`, `settings.py`, `errors.py`, `models.py`,
  `transport.py`, `admission.py`
- `tests/`: `__init__.py`, `custody_support/{__init__,observations,fake_transport}.py`,
  `test_custody/{__init__,test_models,test_admission}.py`

Nothing outside that directory was modified. No commit or push was made.

## Completed reads

**From the experiment:**
- `experiments/github-preservation-286/README.md`
- `probe.py` (in full)
- `v1.8-native-observation.json`, `v1.9-native-observation.json`

**From `.local/claude-preservation-input/`:**
- `TASK.md`, `journal-review.md`, `prior-preservation-plan.md`, `node-contract.md`
- `production/AGENTS.md`
- maintenance `README.md`, `models.py`, `errors.py`, `journal.py`, `settings.py`, `utils.py`
- `host/private_state/utils.py`, `host/private_state/windows.py`

**Not read:**
- `empty-mcp.json`
- v1–v1.7 observation JSONs (I used the README's summary of them)
- `private_state/models.py` and `errors.py` (not in the packet)

## Checks NOT run

No tests, formatter (Black), type check or import check were run. The tools
cannot execute commands. Pydantic behaviour, including strict-mode handling of
nested instances and the validator names, is reasoned about, not observed. No
native, filesystem, SQLite or probe execution took place.

## Remaining safety questions

1. **Hostile same-user resistance is impossible at this layer.** README item 6
   explains why. Apply must stay disabled until the owner picks a boundary.
2. **Main-file replacement destroys the original main file object.**
   Replace-by-rename (current journal) removes it once handles close. Every row
   survives only in the BACKED_UP snapshot/backup.
   - **Safer alternative:** archive the old main by handle into
     `maintenance/<op>/`, then publish without a replace flag. The original
     object would be retained, and a concurrent creation would be detected
     instead of overwritten.
   - **Cost:** this needs a new journal phase in reviewed production code.
3. **The name is only checked once for absence.** After a sidecar is archived or
   confirmed absent, nothing holds its name until the main is published.
   - SQLite cannot create a sidecar while the main is held (v1.3), but a
     non-SQLite same-user process could.
   - **Proposal:** re-enumerate through the held directory handle after
     publication, under exclusion, and refuse if any sidecar appears.
   - Placeholder files were considered and rejected as more complex. A reviewer
     should confirm this.
4. **Per-step expected-state projection for the reconciler is not designed
   yet.** `confirm` covers only the state before the first step.
5. **ACL verification is by path.** `GetNamedSecurityInfo` should become
   handle-based (`GetSecurityInfo`) under custody.

## Owner decisions needed

- **D-A (threat model):** choose one of:
  - (a) Accept "cooperative/accidental concurrency prevented, hostile same-user
    only detected" as the supported claim for the personal apply. This narrows
    the claim, so it needs your explicit approval.
  - (b) Provide a distinct OS principal or service account that owns the state
    root. This is a deployment and ownership change.
  - (c) Keep apply disabled.

  **Recommendation:** (a), with apply executed only in an owner-confirmed
  session where no other of your processes run. Item (b) is the only real
  prevention, if you ever need it.
- **D-B:** whether to add the "archive old main, then publish without replace"
  phase (question 2) to the production journal.

## Next executable verification steps

1. Coordinator runs the unittest command from the README with an interpreter
   that has pydantic v2, then runs Black on the directory.
2. An independent reviewer assesses this design, the code and the threat-model
   claim.
3. After approval, a new bounded fixture protocol (v2.0, written before
   collection) tests P2, P3 and P4 inside a marked temporary root only. The
   `RootDirectory` rename and the junction on a fixture ancestor must be
   created only in owned temp directories. This needs explicit approval
   because it creates reparse points.
4. Only then: native `CustodyTransport`, review, and extraction into production
   with `MaintenancePhase`/`MaintenanceError`.

## Where we are

A pure admission manifest and publication-plan candidate exists, with inert
tests. It narrows the custody claim to handle-relative effects plus
detect-and-refuse. Nothing has been run or reviewed, and there is no native
transport.

## Still open

- Hostile same-user boundary (D-A)
- Main-file archive phase (D-B)
- Native proofs P1–P6
- Reconciler step projection
- Handle-based ACL verification

## Next step

The coordinator runs the inert tests, and an independent reviewer reviews this
candidate. Meanwhile the owner answers D-A and D-B.
