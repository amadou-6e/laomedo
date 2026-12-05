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

## Review corrections — 2026-12-04

Independent review e5dac7f..ff4adac approved native fixture evidence and code
for experimental use, requested NR-3 documentation correction, noted latent
NR-1 stale-handle and NR-2 lost teardown-report defects, NR-4 hash question.
All addressed: closed source/target guarded before native IO; setup/teardown
failures preserved in safe report fields and force failed status. Four new pure
regression tests cover both guards and lifecycle failures. README path-based
comparison controls explicit; HANDOFF historical status marked at top.

Actual checks after corrections:24 pure tests PASS0.019s/no skips; Black26.10.1
format/check16 files PASS; fresh native run10/10PASS, no lifecycle error,
observations-v2.json has corrected source hashes. source-binding-v1.json proves
all8 recorded original hashes match exact ff4adac Git blobs, and source-binding-v2
checks all8 corrected source files against fresh evidence. Earlier observations
remain retained without rewriting. Native claim remains narrow, P3-P8 unproved.
Executable corrections await focused reviewer recheck, no production extraction.


## Independent review closed — 2026-12-04

Reviewer d7256d4a: e5dac7f..ff4adac initial review, then focused
ff4adac..549c97c. Final verdict APPROVE implementation, protocol/evidence and
documentation; NR-1 through NR-4 closed, no blocking recheck targets. Full native
apply readiness remains INCOMPLETE. Reviewer read complete initial and corrected
diffs and tests; checks/hashes were coordinator execution evidence, not reviewer
execution. Retained exact verdict .tools/review/286-native-io-recheck-result.json.
Later changes only README/status and this evidence metadata: no executable delta,
no repeat native run needed. Optional lifecycle-model strengthening and handling
failures in report source-hashing/runtime metadata remain disclosed limitations;
no transport extraction or production use is approved by this experiment.


## RC-5 POSIX replacement collection — 2026-12-04

Claude file-only implementation4e1178e7 wrote REPLACEMENT-PROTOCOL first and code;
no execution delegated. Coordinator inspected every new/changed executable and
test file, checked official Microsoft FILE_RENAME_INFORMATION / class65 docs,
then tightened precollection guards: fresh root non-reparse NTFS admission,
distinct non-reparse same-volume dirs, closed replacement handles, structured
fact strings, and independent-delete refusal required for negative-control label.
This explicitly tests class65 POSIX flags0x3, not legacy class10 replacement.

Actual checks after final formatting:38 pure tests PASS0.035s/no skips;
Black26.10.1 format+check18files PASS. Native replacement collection exit0/collected:
A independent DELETE open and replacement both0xC0000043, originals intact;
B replacement0x00000000 with held target sharing DELETE;
C independent open/archive move/replacement all0x00000000, archiveM intact,
name holdsS, X no longer observed. target_binding=disproved; migration_ready=false.
replacement-observations-v1.json retains safe facts/runtime and all9 source hashes;
replacement-source-binding-v1.json verifies all9 against actual executed files.

Original nonreplace native runner rechecked after shared-helper additions:
observations-v3.json exit0,10/10PASS, same source hashes. Original evidence retained.
Only newly generated synthetic temp fixtures were used. Replacement intentionally
unlinked fresh synthetic M/X where recorded; no existing user/app files, DB,
credential, reparse/ACL/process/service/network or cleanup effects. Fixtures retained.
This refutes exact-M binding for the tested by-name POSIX candidate. It establishes
no broader exclusion, legacy replacement, durability or migration readiness.
Source/interpretation independently unreviewed — reviewer pending. No production
extraction, personal apply or merge.


## RP-1/RP-2 correction checkpoint — 2026-12-04

Independent review a9d3d8a..d8d7d3b APPROVE source/protocol/negative evidence.
RP-1 Low: successful independent opens returned a handle and adapter had fabricated
0x00000000; it meant only succeeded, not a retained NtCreateFile status. Now labelled
succeeded, while rename results and failed opens retain actual status codes.
A pure regression proves that distinction. Original evidence retained with this
qualification; its target-binding conclusion remains sound per reviewer.
RP-2 stale README author status corrected to point at actual reviewed evidence.

Actual checks after correction:39 pure tests PASS0.026s/no skips; Black26.10.1
format/check18files PASS. Fresh replacement-observations-v2.json: collected,
independent open labelled succeeded, native move/replace statuses unchanged,
target_binding=disproved and migration_ready=false. All9 source hashes match
executed files (replacement-source-binding-v2.json). Only new synthetic temp
fixtures; no private state or previously blocked reparse/ACL operations.
Executable label correction awaits focused recheck. Archive-then-publish remains
an unbuilt alternative with journal/projection/vacancy/sidecar/durability gaps.


## Replacement focused review closed — 2026-12-04

Reviewer d7256d4a APPROVE source/protocol/negative evidence for
d8d7d3b..53378fd. RP-1 and RP-2 verified-fixed; no recheck targets remain for this
packet. Full correction diff, tests and new observations/binding inspected.
Actual coordinator evidence remains39 supporting tests and fresh replacement-v2
collection; the reviewer executes nothing. RP-3 legacy/holder-DELETE variants
remain untested limits. Archive alternative requires its own design/proof packet.
No code changed after reviewed53378fd; later approval wording is documentation only.
Full native apply readiness remains incomplete; no personal/production effect.


## Archive-publish source checkpoint - 2026-12-04

New archive-publish-v1 protocol and runner: three fresh synthetic roots, exclusive
M archive by held handle, nonreplace Si publish, publish and archive collisions.
No new NT primitive or actual-state input. Generic fixture steps extracted into
function-only fixture_steps.py; replacement callers migrated without old wrappers.
Existing observations remain immutable and scoped to their original source hashes.
Coordinator inspected all new executable code and shared-helper delta before any
collection. Added raw vacancy_open status and same-reader identity+bytes checks.
Actual supporting unittest discover -s tests -t .:50testsPASS0.038s/no skips;
Black26.10.1 format/check/diff/no-cache PASS21files; git diff --check PASS.
Native archive collection not yet run. This source is fully unreviewed - reviewer
pending. Claude implementation stopped in exact429 quota refusal; coordinator
completed source/tests locally. Native migration/apply remains disabled.


## Actual archive and affected native collections - 2026-12-04

At source a06a8646, coordinator ran the written archive-publish-v1 protocol on
Windows19045/Python3.12.13 using only fresh unique temp fixtures. Result
archive-observations-v1.json:collected, archive_publish_feasible=yes,
publish_collision=refused, archive_collision=refused, migration_ready=false.
Exclusive M open succeeded; cross-directory nonreplace archive0; vacancy actual
0xC0000034; exclusive Si open succeeded; nonreplace publish0. Original M and Si
identities/bytes intact. With X at main, publish0xC0000035 retained M/Si/X. With Y
at archive, archive0xC0000035 retained M/Si/Y and never attempted stage publication.
Fresh-reader checks bind identity and bytes through that same held reader.
No unknown names removed, replacement/cleanup/reparse/ACL/process/service actions,
caller path arguments, real databases, credentials or private runtime state used.
All synthetic files retained; handles closed without lifecycle error.

Shared helper extraction justified affected native regressions:observations-v4
all10casesPASS and replacement-observations-v3 collected,target_binding=disproved,
matching the previously observed narrow negative result. No historical evidence
rewritten. archive-source-binding-v1.json matches all11 actual module hashes for
all3collections; Git source binding explicitly accounts for CRLF normalization.
No source code changed after a06a8646 collection. Supporting checks50puretestsPASS
and Black21filesPASS. Entire native source/protocol/evidence is fully unreviewed -
reviewer pending, to be queued under the original independent reviewer session.
This is feasibility/collision evidence only. OS-level exclusion over the vacancy,
sidecar safety, power-loss durability, root/ancestor custody, record integrity,
production extraction and any personal apply remain incomplete. Apply disabled.


## Retained native review at e3e0002 - 2026-12-04

Independent queued review5c8a7b6a completed: source APPROVE for inspected lines,
protocol APPROVE, evidence APPROVE as narrow feasibility/collision only. It read
archive.py/shared helper/models/evidence but left settings/tests, replacement tail
and replacement-v3 unread (AN3). AN1 stale README corrected; AN2 exact CRLF-only
normalization method and both normalized digests in archive-normalization-v1.json.
Original raw hashes/observations unchanged. Focused remaining-coverage/recheck
pending. No executable change or new native run, apply remains disabled.


## inplace-copy-v1 partial source - quota stop

The protocol (`INPLACE-PROTOCOL.md`) is independently approved through
`8c32d43` (focused review 757b09b1, IP1-IP4 verified fixed). File-only session
4e1178e7 stopped with `429 usage_limit_reached` before completing the task.
Only narrow native primitives, `StandardFacts.end_of_file`,
`InplaceCase`/`InplaceReport`, settings and documentation were written.
`inplace.py` and new pure tests do not exist yet. Earlier completion wording
was premature author status, corrected here against the actual files.

**Status:**
- **Supporting checks:** existing 50-test suite initially found one stale
  rejection of the newly allowed synthetic `flow.db-wal` name. That assertion
  now uses still-unlisted `flow.db-shm`; the positive test covers every allowed
  name. These tests do not establish coverage of the unfinished in-place code.
- **Native collection:** not performed; source review must precede collection.
- **Source review:** fully unreviewed; reviewer pending.

Prior retained observations are unchanged. Current module source hashes change
with this edit.

Coordinator checkpoint: existing 50 pure tests PASS (0.038s, no skips);
Black 26.10.1 single-worker check/diff/no-cache PASS (21 files);
`git diff --check` PASS. The default parallel formatter stalled after formatting
models.py and was interrupted; the completed single-worker check is the recorded
format validation. No DLL was loaded or synthetic native fixture executed by
these checks. No new in-place tests or source-review approval is claimed.

Next: resume the same delegated author session after its reported 20:20
Europe/Berlin quota reset, finish the six-case runner and supporting tests, then
obtain independent source review before any native collection. The runtime
production branch is unchanged by this incomplete experimental checkpoint.


## inplace-copy-v1 source completed after quota reset - checks UNRUN

Same file-only session 4e1178e7 added `relative_io/inplace.py`
(`InplaceProtocol`, six cases), `tests/test_relative_io/test_inplace.py`,
an `inplace_report` builder in `tests/support.py`, and an `inplace` import plus
refusal check in `test_inert.py`. No other package, protocol, model, native
wrapper or retained observation was changed. The author executed nothing.

**Status:**
- **Supporting tests and Black:** UNRUN on this source.
- **Native collection:** not performed and not authorized before source review.
- **Source review:** fully unreviewed; reviewer pending.

Known limits to review: if the attributes-only open in `competing_opens` is
refused, `attributes_identity_matches` stays `None` and the report status is
`incomplete` even though the derived label excludes that observation. A failed
fresh attributes-only EOF query is a lifecycle error with partial facts.
`FlushFileBuffers` success is an observation, not durability.

## Coordinator source checkpoint after author completion

Inspected the full runner, new report models/native wrappers/settings and test
delta before executing supporting checks. Moved standalone fake-kernel, handle
and error constructors to the function-only tests/support.py; test_inplace.py
is class-only. Added a cleanup-failure regression proving collected facts survive
and the report remains incomplete without exposing the exception message.

Actual checks: Python3.12.13 unittest discover -s tests -t . -q: 85 PASS,
0.082s, no skips. Black26.10.1 --workers1 --check --diff --no-cache .:
23 files unchanged/PASS. Write-mode formatting updated three files then stalled
at shutdown and was interrupted; the completed no-cache check above is the
format validation. No DLL/native fixture execution. Retained observations
unchanged; no new native evidence or migration readiness claimed.

Current source is fully unreviewed — reviewer pending. Independent source
review must precede the already-scoped synthetic native collection. The known
attributes-only/lifecycle limitations above remain explicit review inputs.

## In-place source approval and actual native collection

Independent review c601ea54 plus focused remaining-coverage review 0992ed1c
approved the complete source/test packet at 3208f74c (base 8c32d430).
IC-3 coverage closed; no blocking source findings. IC-1/IC-2 fail-closed
attributes-only limitations are accepted. IC-4 stale README status corrected.
IC-5 is a redundant status assertion, not a false positive: the teardown test
directly pins captured lifecycle error and partial facts, while the separate
complete-facts test independently pins lifecycle-only incomplete status.
No executable change was made after the reviewed revision.

Coordinator then ran Python3.12.13 -E -s -B -m relative_io.inplace on
Windows19045, exit0, status collected, all six fresh synthetic roots retained:

- Shrink96->64 and grow64->128: exact bytes and all three lengths match;
  M identity/name and Si identity/bytes unchanged.
- Competing reader/writer opens: winerror32; independent DELETE open C0000043;
  attributes-only observation succeeded with matching identity.
- Existing shared reader and writer each blocked exclusive read/write admission
  with C0000043; M unchanged.
- Empty guard: create collision C0000035, writer winerror32, held DELETE open
  C0000043; after release DELETE open succeeded with the same identity/name.
  No delete, rename or cleanup action occurred.

inplace-observations-v1.json retains all raw safe facts, runtime and 12 source
hashes. inplace-source-binding-v1.json verifies all executed raw hashes and their
correspondence to reviewed Git3208f74c, using only explicitly recorded CRLF->LF
normalization for Git comparisons. Old observations are unchanged. No lifecycle
error, private state, credentials or application database access occurred.

This supports only fixed in-place byte/EOF updates and the tested single-process,
synthetic, same-user sharing/name controls. It does not establish SQLite, mappings, other processes,
the old launcher, sidecar removal, root custody, journal recovery, record
persistence or power-loss durability. migration_ready remains false. Independent
evidence review 2861961f approves this narrow interpretation at f881af7c; IE-1
status and IE-3 wording corrected here. The reviewer checked internal consistency
without recomputing hashes (IE-2) or inspecting fixture directories (IE-4).
No executable or observation change; no production extraction, personal apply or merge.

## frozen-copy-v1 source authored - checks UNRUN

File-only session 4e1178e7 implemented the approved `FROZEN-COPY-PROTOCOL.md`
(73b2d921): new `relative_io/frozen_copy.py` (`BackupBudget`,
`FrozenCopyProtocol`), `FrozenCopyCase`/`FrozenCopyReport` in `models.py`,
`FixtureBudgetExceeded`/`FixtureUriRefused`/`FixtureSqliteRefused` in
`errors.py`, fixed names/oracle/budget in `settings.py`, and `sqlite:N` in
`fixture_steps.step_code`. Tests: new `test_frozen_copy.py`, `frozen_report` in
`tests/support.py`, an inertness check with `sqlite3` blocked in `test_inert.py`,
and the `test_utils.py` rejection example changed from the now-admitted
`flow.db-shm` to the unlisted `flow.db.snapshot-tmp`. No `native.py` change.

**Status:**
- **Pure tests (existing 85 plus new) and Black:** UNRUN by the author.
- **Native/SQLite collection:** not performed; not authorized before source review.
- **Source review:** fully unreviewed; reviewer pending.

Author-noted limits for review:
- `uri()` uses `nturl2path.url2pathname` (Windows semantics on any host) and
  refuses a lowercase drive letter, because the roundtrip uppercases it.
- `TEMP_STORE` must appear exactly once in `PRAGMA compile_options`; a build
  that omits it is refused (fail-closed).
- The negative case treats a setup failure after an unexpected connect as a
  lifecycle error (query unreached, report incomplete), not a fact key.
- A failed check after any stop leaves M's step-9 recheck unrecorded; the
  case is then incomplete, not feasible.
- The budget is checked only between page batches; it is not a hard timeout.
- The fresh-backup ID is taken at `FILE_CREATE` and rebound after backup and
  verification through attributes-only opens by name; SQLite itself opens by
  path, so ancestor custody stays unproved.

Not global ID-3 resolution. WAL/recovery, mappings, the old launcher, other
processes, P3/P5/P6/P7a/P8, durability, global journal, private acceptance,
adoption and apply all remain INCOMPLETE.

## Frozen-copy coordinator source checkpoint

Coordinator inspected every new/changed executable and test file. Preserved the
shared step_code priority for native NT/Win32 errors before optional SQLite
metadata. Added a zero-length source refusal and final snapshot/backup EOF facts;
positive feasibility requires both copy lengths equal M's admitted/read length.
Updated fake metadata and hand-written report facts, with no mirrored production
assertions or retired-state setup. No native.py primitive changed.

Actual Python3.12.13 supporting checks: unittest discover -s tests -t . -q:
122 PASS, 0.163s, no skips. Pinned Black26.10.1 --no-cache --workers1 .:
three files formatted, then --check --diff --no-cache --workers1 . PASS25files.
git diff --check PASS. Fake SQLite/native APIs only; no SQLite connection,
DLL initialization, native collection or production run is acceptance-tested
by these pure checks. No retained observation JSON was changed.

Source remains fully unreviewed — reviewer pending. Complete source and test
coverage must be obtained independently before any fresh frozen-copy collection.

## Frozen-copy source approval and actual collection

Complete source review 2e987b3e and tests/docs review acecaa89 approve all of
32be4a5c..e9990c02. No substantive unread scope or blocking findings. FS-1 loses
final M observations on an unexpected control setup failure but fails closed;
FS-2 conservatively refuses lowercase drives. FT-1–FT-4 are nonblocking test
precision gaps; FT-5 status refreshed here. No code change after reviewed e999.

Only after complete review and coordinator inspection, ran Python3.12.13
-E -s -B -m relative_io.frozen_copy with SQLite3.53.1 on Windows19045:
exit0, collected, backup_access_feasible=yes, sqlite_open_refused=
refused_unattributed, migration_ready=false. Both new owned fixture roots and
all main/snapshot/backup files retained; no lifecycle error.

Both copies match literal DDL, exact ordered IDs/values, integrity and foreign
keys, with counts2/3. All sidecar-absence, identity/name/volume/EOF and original
unchanged checks hold. The ordinary reader returned winerror32 and SQLite
connect returned primary CANTOPEN14, query not attempted; no attribution of the
SQLite failure's reason is made. SQLite only initialized the fresh synthetic
source and backed up/verified its copies, with memory temp-store controls.
No real profile store, credentials, application database or Agent run was used.

frozen-copy-observations-v1.json retains raw safe facts/runtime and 13 source
hashes. frozen-copy-source-binding-v1.json matches all executed module hashes
and reviewed Git e999 through the documented CRLF->LF-only normalization.
Raw and normalized observation hashes are both recorded; old observations remain
unchanged. This is reproducibility, not authentication or filesystem custody.

Independent evidence review fd43d901 approves the narrow interpretation through
7f2007fd, with no malformed report or false label found. FE-1 status refreshed;
FE-2 coordinator-computed hashes were consistency-checked, not recomputed by the
reviewer. FE-3 records accepted memory controls but not the exact TEMP_STORE
compile option; FE-4 no private-state access follows code paths, not artifact-only
proof. No executable or observation change after review. This
shows only clean rollback-database backup-access feasibility in controlled
single-process synthetic fixtures. It does not resolve global ID-3 for WAL or
required recovery, other processes, mapping/old-launcher exclusion, P3–P8,
durability, global journal, preservation/adoption, live private acceptance or apply.

## Empty-sidecar-v1 source checkpoint (2026-12-04)

Protocol corrections independently approved at `0039b345` by `95ca2a2b`.
Source authoring was interrupted; the coordinator completed inert-test consolidation, docs and local verification preparation.
Source and tests through `c7e16a55` are independently approved by `9acdb3b9`
and `bf624fcf` (approval recorded later). At this source checkpoint, no native collection existed;
no private profile/database, credential, service or existing installation was used.

Actual coordinator checks of this source checkpoint: Python 3.12.13 fake-only
unittest discovery passes **140 tests**, 0.277 s, no skips. This includes the
existing 122 checks, the 18 new concern checks and the consolidated inertness
coverage for both SQLite protocols. Black 26.10.1 no-cache formats three changed
files, then checks **27 files** unchanged; `git diff --check` passes. These are
supporting checks only, no SQLite/Windows collection or integration acceptance.
Coordinator inspected all new runner, model, settings, fake/support and inert-test
changes; no native primitive or reviewed frozen-copy source was changed.
ET-4 removes operational subscription details from tracked documentation; those belong only in the ignored handoff. ET-5 refreshes review status and removes the superseded pending-check statement. ET-1..3 remain disclosed nonblocking coverage suggestions; no executable change.

## Empty-sidecar-v1 actual synthetic collection (2026-12-05)

Only after source/test reviews `9acdb3b9` and `bf624fcf` approved `c7e16a55`, and
coordinator inspection, one invocation of `python -E -s -B -m relative_io.empty_sidecar`
completed with exit 0. Windows build 19045, Python 3.12.13, SQLite 3.53.1;
`status=collected`, `rollback_ignores_empty_sidecars=ignored`,
`migration_ready=false`. Both newly created fixture roots/files are retained.

At every reached point M retained its identity, length 1536 and header bytes
1/1. All four mode queries in each case returned DELETE. In the sidecar case,
W and H retained their created identities and length 0 through read, literal
insert/commit and final verification. The independent baseline kept both names
absent. Journal was absent at every observation in both cases. Literal pre/post
rows, schema, integrity and foreign-key checks passed; no lifecycle error.
This supports only rollback-mode behavior with fresh empty sidecars in these
single-process synthetic fixtures. It does not show WAL-mode behavior, cold WAL,
P3–P8, old-launcher/mapping/writer exclusion, durability, global-journal safety,
contract adoption, real-account acceptance, preservation or apply readiness.

`empty-sidecar-observations-v1.json` is the actual report.
`empty-sidecar-source-binding-v1.json` binds all 14 module hashes to executed
bytes and reviewed Git source `c7e16a55`, with explicit CRLF-to-LF normalization
only and both raw/normalized observation hashes. All comparisons match.
This is source reproducibility, not authentication or custody. No existing app
state, real profile database, credentials, Agent run or GitHub operation was used.
ET-4/ET-5 documentation corrections are included; no executable changed after
review. Independent evidence review `f9386107` approves the narrow interpretation through `ee473541`; ET-4/ET-5 are verified fixed. EV-1 status refreshed; EV-2 hashes were consistency-checked, not independently recomputed; EV-3 private-state exclusion follows approved code paths, not artifact-only proof.
