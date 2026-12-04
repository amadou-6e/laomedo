# Coordinator verification — 2026-12-04

Source inspected before execution: all relative_io executable modules and tests.
Claude implementation session4e1178e7 wrote code using file tools only and ran
nothing. Coordinator moved standalone test helpers to tests/support.py; no mixed
class/function modules remain.

Actual checks from this directory:

- Python3.12.13 unittest discover -s tests -t . -v:20 tests PASS0.031s, no skips.
- Python3.12.13 -E -s -B -m relative_io.runner: exit0, ten native cases PASS on
  Windows build19045. observations-v1.json contains exact package source hashes
  and safe aggregate results. No credentials, real database or app state accessed.
- Pinned Black26.10.1 format plus check/diff/no-cache:15 files unchanged/pass.
  Because no executable source changed, native run hashes remain current.

Observed: NTSTATUS success for relative nonreplace move; exclusive reader denied
with Win32error32; source lookup returned0xC0000034; collision returned0xC0000035;
object identity and both collision payloads checked internally. Raw paths, IDs and
payloads are not in the report. Synthetic fixture retained; nothing deleted.

This supports only relative opens, handle queries, ordinary sharing exclusion,
relative rename and collision semantics in an uncontended disposable fixture.
It does NOT establish P3-P8, durable publication, root-chain safety, private ACLs,
reconciliation, hostile same-user resistance or personal migration acceptance.
Apply remains disabled; no production extraction. NEWpacket fully unreviewed —
reviewer pending. Prior pure custody approvale5dac7f remains separate.

Historical implementation report HANDOFF.md predates coordinator checks; this
file is authoritative for actual execution. README expected outcomes are a
precollection protocol, not a substitute for observations-v1.json.
