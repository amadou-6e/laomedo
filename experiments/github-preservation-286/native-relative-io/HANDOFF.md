> Coordinator update 2026-12-04: this is the historical implementation-session report. Source committed at ff4adac; coordinator ran20pure tests and10native cases successfully, then Black passed unchanged. See CHECKS.md for current evidence and later corrections.

# Handoff: native relative-io fixture protocol (relative-io-v1)

**Reviewer status:** fully unreviewed, reviewer pending. **Native run:** not
executed. **Supporting tests and Black:** not run; the author has no execution
tools.

| Item | Value |
|---|---|
| Base | exp `e5dac7f5d71924b8b8fb4e4a60f4a4d174336d12` (uncommitted additions only) |
| Approved custody candidate | `../claude-custody/` unchanged |

## Files (all new)

All paths are under `experiments/github-preservation-286/native-relative-io/`:

| Kind | Files |
|---|---|
| Docs | `README.md` (written first), `HANDOFF.md` |
| `relative_io/` | `__init__.py`, `settings.py`, `errors.py`, `abi.py`, `models.py`, `utils.py`, `native.py`, `runner.py` |
| `tests/` | `__init__.py`, `test_relative_io/__init__.py`, `test_utils.py`, `test_abi.py`, `test_models.py`, `test_inert.py` |

## Reads

- the root `AGENTS.md`
- `../claude-custody/README.md`

There is no `CONTRIBUTING.md` in this checkout. Glob found none.

## Coordinator steps

1. Inspect the source, especially `native.py` access/share/options and
   `runner.py` cases.
2. Run the supporting tests and Black as given in the README. Their passing is
   not native acceptance.
3. Only with explicit approval, run the native command from the README once.
   Retain the exact JSON, including failures, and the source hashes.
4. Independent review of the source and the evidence.

## Uncertainties

- U1–U6 are listed in the README.
- In particular, U3: held-directory write sharing versus the kernel's internal
  rename-target open. A case 6 sharing status would be a real finding, not
  something to work around.
- `GetVolumeInformationByHandleW` and the ordinary `CreateFileW` comparisons
  still use the composed temp path. Those comparisons are a control, not
  custody.
- The fixture root's ancestors are unverified (P5).

## Where we are

The protocol source, the fixed cases and the pure supporting tests are written.
Nothing has been executed or reviewed.

## Still open

- Coordinator test and format run
- Review
- The approved single native run
- Everything in P3–P8

## Next step

The coordinator inspects the source and runs the supporting tests.
