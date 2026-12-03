> Coordinator update (2026-12-03): this implementation-session report below is
> historical. Corrections were committed and pushed at `8d77abbc`; 42 pure tests
> and formatting passed as recorded in `CHECKS.md`. Standalone test helpers also
> moved into `tests/custody_support/fixtures.py`. The focused review verified
> CU-1..CU-5 and D-A/D-B, and found CU-7 (store-specific replacement shape),
> corrected in the next checkpoint. No native apply readiness is claimed.

# Handoff: Claude custody candidate (#286 / draft PR 287), revision 2

**Reviewer status:**
- The independent review of `67a27715..dd07ee9c` returned **changes requested**.
- This revision addresses CU-1..CU-6 and the D-A/D-B framing.
- It is not reviewed yet: **recheck pending**.
- I cannot approve my own work.

## Revisions

| Item | Revision |
|---|---|
| Reviewed head / this revision's base | `dd07ee9c` to committed `8d77abbc` |
| Production read (bounded copy) | `7b4bebb52721714f504f8cda6f401b6e771482d9` |
| Specs | `18209a4cbf6b77129b6d99b6b01159ff21b45412` (via `node-contract.md` copy) |

## Finding dispositions (each checked against the code before editing)

| Finding | Confirmed | Disposition |
|---|---|---|
| CU-1 step underconstrained | yes | `JournalPhase.publication_target()` binds each phase to one store and role. The step also checks fixed names, action shape, distinct directories, that moved/replaced are distinct from each other and from the directories, and one volume. Standalone-step tests added. |
| CU-2 implicit prerequisites | yes | New `StageObservation` (fixed name, held, regular, `links == 1`, parent). Stages must sit in the maintenance directory. Fixed stage/archive names in `settings.py`; steps carry `maintenance_name`. `CustodyAdmission.plan` requires the bound operation UUID, a `staged` journal, a new equal re-observation, then stage observations. Docs state that equality is not freshness and no flag creates custody. |
| CU-3 anchor/operation binding | yes | `DirectoryObservation` adds `name`, `anchor_parent`, `anchor_name`. The anchor must be a `custody-anchor` child of the same directory. Store directory names are fixed. The maintenance name must equal the operation UUID. All of these are still transport-reported (P1). |
| CU-4 store aliases | yes | `StoreObservation` refuses duplicate identities and mixed volumes within one store. |
| CU-5 partial sanitising | yes | No blanket catch. I defined the transport domain explicitly: `OSError`, including the new argument-free `CustodyTransportError`. Domain errors and `ValidationError` become `CustodyRefused`. Other exceptions are defects and propagate; a test pins this boundary. README states the CLI boundary owns presentation. |
| CU-6 contradictory docs | yes | README "Checks" now cites `CHECKS.md` for the previous revision, states that this revision is unrun, and uses the coordinator's actual command. `CHECKS.md` is listed below as coordinator-authored; I did not edit it. |
| D-B framing | yes | Not an owner decision. The current journal's replace plus the verified backup meets the contract. Archiving the old main is a technical hardening option for future publisher review; it is not adopted. |
| D-A framing | yes | Apply stays disabled under the existing contract. No weaker default and no owner question. Hostile same-user resistance remains an open prerequisite (P7). |

## Changed paths (this revision)

All paths are under `experiments/github-preservation-286/claude-custody/`:

- **Docs:** `README.md` (revised first), `HANDOFF.md`
- **`custody/`:** `settings.py`, `errors.py`, `models.py`, `transport.py`,
  `admission.py`
- **`tests/custody_support/`:** `observations.py`, `fake_transport.py`, `fixtures.py`
- **`tests/test_custody/`:** `test_models.py`, `test_admission.py`
- **Unchanged:** `custody/__init__.py`, the test package `__init__.py` files and
  `CHECKS.md` (coordinator-authored)

Claude made no commits or pushes. The coordinator subsequently committed and pushed this directory; see the update above.

## Completed reads (this revision)

- `.local/claude-preservation-input/independent-review.md`
- `CHECKS.md`
- the current `custody/models.py`

I'd already read the remaining sources earlier in this session.

## Checks

- **Previous revision:** `CHECKS.md` records 24 passing tests and Black.
- **This revision:** coordinator tests and formatting passed; see `CHECKS.md`. Claude's implementation tools could not execute commands.
- **Formatting:** I wrote to Black's style, but the pinned formatter may still
  reflow some lines.
- **No native work:** no native, filesystem, SQLite or probe operation was
  performed or added.

## Next executable verification steps

1. From this directory:
   `C:/CodeWorkspace/laomedo/.venv/Scripts/python.exe -B -m unittest discover -s tests -t . -v`
2. Then the pinned `black .` and `black --check --diff --no-cache .`. Record the
   results in `CHECKS.md`.
3. Independent focused recheck of CU-1..CU-6 and the D-A/D-B wording.
4. Later, a written-before-collection fixture protocol for P2–P4 inside a marked
   temporary root only. It needs its own approval, because it creates reparse
   points.

## Remaining safety questions (technical, not owner gates)

- P1–P8 in the README, all native and unproved.
- Per-step expected-state projection for the publisher and reconciler. `confirm`
  holds only before step one.
- Sidecar re-creation between the absence check and publication (P8).
- ACL verification by handle.

## Where we are

The pure models now bind phases, names, anchors, the operation, stages and the
journal precondition. They refuse inconsistent reports, and the transport error
domain is explicit. Apply remains disabled under the existing contract, and all
native protection is unproved.

## Still open

- Coordinator test and format run
- Independent recheck
- Native proofs P1–P8
- Step projection for the publisher/reconciler

## Next step

The coordinator runs the unittest and Black commands above, then requests the
independent focused recheck.
