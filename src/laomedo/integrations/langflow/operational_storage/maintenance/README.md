# Offline preservation journal

`laomedo-maintenance inspect-legacy --state <absolute-profile-root>` gives a
read-only catalog report before an operation exists. Stop the old application
first. `MaintenanceInspection.inspect_legacy()` requires an existing private
root and version-1 profile marker, no pending operation or published operations
database, and a rollback-mode database with no sidecars. It reads a single
bounded snapshot (up to 64 MiB) through an exclusive Windows read handle. SQLite
inspects the snapshot in memory with queries only. An admitted report contains
the pinned migration revision and catalog table counts. A refusal contains a
fixed code. No files are created and database bytes are omitted from the report.
This command verifies catalog admission at inspection time. The later migration
still needs to obtain its own custody and backup.

## Preparation from a held cold source

`laomedo-maintenance prepare --state <absolute-profile-root> --operation <new-uuid>`
starts a stopped Windows preparation explicitly. `MaintenanceInspection.prepare`
claims the broker lock if present, opens the legacy main file exclusively for
reading, and holds the version-1 marker and nonempty signing key against
replacement. It refuses an existing operation, published operations store,
or any SQLite sidecars. It records truncate-and-copy as the intended
rewrite method and leaves the original database and version-1 marker in place.
Before writing the backup, it durably records the original database, marker
and signing-key measurements in the private preparation directory. A refused
schema retains this origin record alongside its backup. None of those
measurements is emitted in a command report.
The pending marker blocks managed startup even if preparation refuses after
backup or is interrupted. Use `inspect-legacy` first to check admission without
creating a pending operation. Successful preparation leaves both databases at
their staged names.

`laomedo-maintenance abandon --state <absolute-profile-root> --operation <operation-uuid>`
releases the startup guard only for `INTENT`, `BACKED_UP` or `STAGED` with
an exact recorded preparation origin, the original version-1 marker, and
no installed operations database, SQLite sidecars or cutover records. The
operator holds the original files while the journal archives the exact pending
marker by its Windows handle to `abandoned-intent.json` without replacement.
If the operation stopped after copying the original marker to its archive, the
command also accepts that exact copy while the installed marker still matches
its original file identity and contents. Recovery artifacts stay in their
private operation directory. `status` can confirm `abandoned` and report the
last checkpoint from the retained receipt when the original command's response
was lost. The report does not authorize startup or any recovery action. An
interrupted preparation that never wrote its
origin record still requires separate review.

`DatabasePreparation` in `preparation.py` couples the existing maintenance
journal, backup, native inspection, and stage verifiers. It accepts a read-only
main-file handle whose caller already proved cold, excluded writers and
accounted for SQLite sidecars. Its caller keeps that custody through
preparation. Qualification for rewriting the installed file is a separate
check. Preparation checks the rollback-mode header before beginning,
verifies an existing owner-only root and available space, and exclusively
creates artifacts in the new journal operation directory. Inspection runs
against the exact verified read-only backup and returns safe aggregate
results. A refused backup is retained under the pending marker.

An admitted backup feeds the canonical operations schema and the opaque
identity copy. Both existing stage verifiers compare complete rows inside
SQLite. The original source is measured before and after preparation. The
owner-only preparation manifest binds the source, backup, and staged files by
file identity, byte count, and SHA-256. It is published before `STAGED`. If
interrupted, a caller can inspect the last journal phase and retained files
without treating a partial copy as a completed pair. The manifest is private
maintenance state and is omitted from the inspection report.

This preparation API is exercised with disposable data. Launcher exclusion
and recovery of the installed pair still require their own verified path.

`WindowsFileAccess` opens existing maintenance files with explicit sharing,
creates new files exclusively, and checks that the opened file is still at
the expected name. Its read-only duplicate lets verifiers read the held file
without permitting another process to open it. The duplicate shares the file
position, so use both handles sequentially. The class can also hold a
directory against rename and truncate a writable file by its held handle.
These are custody primitives for the cutover. The CLI has no apply command.

The journal records offline intent and ordered progress. The startup guard
checks for the marker before starting either managed launch mode. The Windows
local-profile script checks the same marker before preparing directories or
starting services. The journal and startup guard never modify databases or
authorize publication. The preparation API only writes backup and stage files.
The read-only inspection of a pending operation requires the absolute
private state root and exact pending
operation UUID. `status` reports the checkpoint. `check-release` also
requires the two exclusive read-only database handles and reports verified
guard placements. When `broker.lock` exists, both commands lock the same first
byte as the private browser runtime and refuse if the broker holds it.
Reports contain only safe status codes, phase and fixed
sidecar labels. Inspection never applies changes, moves guards or clears
maintenance intent.

## Observation after publication stops

`laomedo-maintenance recover-rewrite --state <absolute-profile-root>
--operation <operation-uuid>` explicitly recovers a rewrite before guard
release began. The operations database, original identity file object,
retained artifacts and guards must all match the same operation. An exact
complete identity stage is accepted without rewriting it. A known original
or a byte-for-byte truncated stage is rewritten from the verified stage.
Unknown contents refuse. Successful recovery verifies and releases the
guards and records `COMPLETED` with startup still blocked.

`MaintenanceInspection.run_cutover` assembles a fresh preparation and cutover
under one broker lock and native Windows file-custody scope. It accepts a
previously admitted cold installation and a new operation ID. It refuses an
already pending operation and never adopts an auxiliary file that appears
after preparation. A successful call records `COMPLETED` with startup still
blocked. A separate recovery path is required for an earlier preparation or
interruption. This entry is exercised on disposable installations and is not
wired to the installed CLI.

`DatabaseCutover` publishes the held operations stage without replacement and
rewrites the held original identity file using the verified truncate-and-copy
method. The caller must keep both database handles and the affected directories
and guard files in custody throughout. Each method records its pending intent
and verifies the exact artifacts and placement before changing a database.
It records completion only after a fresh readback of the held files. A refused
or interrupted operation remains stopped for explicit recovery. The installed
maintenance CLI does not expose these writes.

`DatabaseRecovery.observe` uses caller-held read-only installation handles
under cold exclusion. It binds the pending journal and preparation manifest
to the same operation, verifies the retained backup and both stage identities,
and reports whether the operations stage is still staged or at its installed
name. It requires the original identity file object. Its bytes may match the
original, the complete rewrite, both, a possible interrupted sequential write,
or neither. A possible interrupted write is a byte comparison outcome and
does not identify the cause. Any live sidecar, wrong file, changing checkpoint,
or impossible phase and file placement refuses observation. The report never
grants permission to resume service or clear pending intent.

`laomedo-maintenance check-rewrite --state <absolute-profile-root> --operation <operation-uuid>`
reports identity content and operations placement at the rewrite-pending or
identity-rewritten checkpoint while all six exact guards remain installed.
`MaintenanceInspection.check_rewrite` holds both database files and the guards
exclusively for reading. `DatabaseRecovery.observe_guarded` additionally
requires the operation's published profile marker, original signing key and
matching preparation and sidecar records. It verifies those records around the
same database comparisons as the cold observer. An unknown, changed, or
released guard refuses this report. Use `check-release` for a release already
in progress. The new report contains only phase and fixed state labels.

`laomedo-maintenance check-publication --state <absolute-profile-root>
--operation <operation-uuid>` reports the location of the recognized
operations database at `OPERATIONS_PUBLICATION_PENDING`. The identity file
must still be original. All three operations guards must be live, and the
identity sidecars must still be in the pre-rewrite layout. The command accepts
exactly the measured operations stage at its staged or published name and
refuses any conflicting file. It leaves the checkpoint and startup guard intact.

`laomedo-maintenance record-publication --state <absolute-profile-root>
--operation <operation-uuid>` verifies a completed operations move and records
`OPERATIONS_PUBLISHED` while the databases and guards remain held. If the
operations file is still staged, the command refuses. It changes only the
journal. The identity database and its sidecars remain in their original
layout, and startup remains blocked.

The preparation manifest records the intended identity rewrite method. Older
staged manifests whose method is absent retain the overwrite interpretation.
For explicitly recorded truncate-and-copy, only an empty original file object
or a strict byte-for-byte prefix of the verified identity stage can be reported
as a possible interrupted truncation. For overwrite, the observer checks for a
staged prefix followed by an original suffix. Both interpretations require
matching file identities, verified retained artifacts, and the rewrite-pending
phase. Once the journal records the identity rewrite as complete, the held file
must match the complete stage. These observations describe contents and cannot
prove which process wrote them. Selecting the method grants no rewrite or replay
authority.

## Sidecar custody record

`laomedo-maintenance recover-sidecar --state <absolute-profile-root>
--operation <operation-uuid> --slot <slot>` recovers the selected next sidecar
checkpoint. Each store has three slots with the prefixes `operations-` or
`identity-` and suffixes `wal`, `shm` and `journal`. Recovery verifies the exact
database files, manifests and sidecar order under custody. It records an
already-installed guard or moves the exact staged guard into a vacant slot.
If the slot originally contained a sidecar, its verified archive must already
exist. Other files stay in place and startup remains blocked. Conflicts,
out-of-order slots and repeated requests refuse.

`SidecarCustody.publish_guard` advances one fixed sidecar checkpoint. The
caller holds the installed stores and affected directories for the entire
sequence. The method checks the operation's published profile fence and
bound guard, archives an exact recorded original by its held handle, then
moves the staged empty guard without replacing any destination. An archived
original or occupied unexpected name causes refusal before advancement. A
crash between the moves requires observation and explicit reconciliation.
The installed maintenance command does not expose this operation.

`SidecarCustody.bind` in `sidecars.py` records all six SQLite auxiliary
names while both stores are stopped at `STAGED` and the installed profile
marker matches the version-2 projection for the operation. Each guard is
created first under its fixed private staged name. The record binds the guard
and any empty original by file identity and zero length. It binds a nonempty
original by file identity, length and digest. An absent original is recorded
as absent.
It is published without replacement before changing any installed sidecar
name. The caller holds storage custody throughout. A competing writer,
active WAL or unproven installation must be refused before binding.

`SidecarCustody.observe` verifies the pending operation and the fixed live,
original archive, staged guard, and released guard names. It returns only
which names contain recognized objects and refuses a missing or substituted
object, a populated guard, or an unexpected file at one of the recorded names.
It can recognize guards
left at their installed names after a process exit. The observation does not
move, remove, or adopt any sidecar, and the database observer still refuses
while a guard remains at an installed name.

## Interrupted guard release

`laomedo-maintenance recover-release --state <absolute-profile-root>
--operation <operation-uuid>` resumes an existing guard-release intent. It
holds and verifies the exact database pair and all guard objects. It keeps
already released guards at their receipt names, moves only guards still
installed, and refuses unexpected files or evidence. If the operation reached
`VERIFIED` before it stopped, it reverifies the released pair before recording
`COMPLETED`. Startup stays blocked until a separate `release-startup` succeeds.

`laomedo-maintenance release-startup --state <absolute-profile-root>
--operation <operation-uuid>` is a separate operator action after
`COMPLETED`. With both installed stores protected against writes or
replacement, it revalidates the released guards, exact file measurements,
profile, and SQLite pair. Then it moves the exact pending marker to
`released-intent.json` in the private operation directory without replacing
an existing receipt. Catalog startup requires that receipt to match the
completed operation. This action does not start the broker.

`DatabaseCutover.finish` starts release only from `IDENTITY_REWRITTEN` with
the exact database pair and all six bound, held guards. It records release
intent before any move, uses each guard's held handle to move it to its private
release name without replacement, and verifies the cold pair before recording
`COMPLETED`. Existing intent or a partial release requires a separate recovery
decision. The pending marker still blocks startup after successful completion.

`GuardRelease.record` in `guard_release.py` records release intent without
releasing files. It requires the exact published database pair, retained
backup and identity stage, preserved signing key, catalog marker, and six
recognized installed guards at `IDENTITY_REWRITTEN`. It binds the preparation,
sidecar and preparation-origin records by their private digests.

`GuardRelease.observe` verifies that same intent and pair under cold custody
and reports which recorded guards remain installed or have reached their
private release names. It refuses without intent and on stale manifests,
unrecognized guards, or changed database bytes. Both methods expect held
read-only database handles. Neither moves a file, replays a release, clears
maintenance intent, or establishes custody for its caller.

`MaintenanceJournal.verify_released` is the transition to `VERIFIED`. It
requires all six guards at their recorded release names and keeps the installed
files held against writes and replacement. The verified identity stage and a
byte-verified, streamed copy of the held operations database feed fresh SQLite
integrity, foreign-key and store-ownership checks. The copy lives in a temporary
directory inside the private operation directory. Interruption can leave that
copy behind. SQLite opens these two files read-only without reopening the
installed paths. The journal rechecks the held installed files and release
evidence before recording verification. Verification leaves pending intent in
place.

## Profile launcher fence

`ProfileMarkerTransition` in `profile_marker.py` records the exact original
version-1 profile marker in the private operation directory before publishing
the version-2 marker. It acts only at the `STAGED` checkpoint with a bound
preparation manifest, the exact marker and signing key measured at preparation,
and caller-held offline custody. The new marker preserves
the profile purpose and port. The active database, signing key, and credentials
are outside this method's write scope.

`observe` distinguishes the original marker, an archived original with no
replacement yet, and a published replacement whose bytes match the archived
original's expected projection. Missing, changed, or ambiguous state refuses.
Publication refuses a second attempt after an archive exists. The startup guard
continues to require pending intent until separate database reconciliation.
The journal checks the published marker before recording any publication or
rewrite checkpoint. Sidecar binding and release eligibility use the same
check. An original, missing, or changed marker stops the sequence. Release
eligibility also verifies the signing key against its private binding.
The prior profile launcher refuses version 2. The marker identifies the
maintenance operation, and its operation directory retains the signing key's
private measurement. A marker never establishes writer or mapping exclusion.

`CatalogRestartAdmission` admits a version-2 marker only through the catalog
broker. It requires the startup guard to be clear and the exact operation to
record completion. It checks the original origin, preserved key, installed
database file identities, integrity, and separation of operational rows. File
identities bind later restarts while normal activity can change database bytes.
Cold recovery still verifies the initial published bytes against the stages.
Normal startup does not publish migration records or release the startup guard.

## Objects and outcomes (design before implementation)

- `models.py`: `MaintenanceIntent` carries only protocol version and operation
  UUID. `MaintenancePhase` names each ordered checkpoint, including custody of
  WAL, shared memory, and rollback journals before each main-file effect. The
  caller first records `operations_publication_pending`, then records
  `operations_published` after publication. The identity database is rewritten
  in place. Its `identity_rewrite_pending` phase precedes any in-place write and
  `identity_rewritten` follows a verified rewrite. A pending phase can survive
  an interruption with original, complete new, partial, or unrecognized file
  contents. The phase alone never determines which contents are present.
  `MaintenanceRecord` extends intent with one phase. Its `advance` method accepts
  only the immediate successor.
  Records contain no paths, credentials, profile names, hashes or row contents.
  Protocol version 2 defines these checkpoints. An unsupported protocol leaves
  the startup refusal marker in place.
- `settings.py`: fixed marker/directory/journal names and record byte ceiling.
  These are protocol values, not environment configuration or execution budgets.
- `errors.py`: `MaintenanceError` has a stable safe code and no native diagnostic
  payload. Failure may leave intent or a flushed temporary record; startup remains
  blocked. It never implies rollback or permission to resume service.
- `utils.py`: `assert_startable` checks lexical ancestors and uses `lstat` for the
  marker. Any entry, unreadable state or indirection refuses before effects;
  absence permits startup. It never interprets, creates or clears a marker.
  File admission, bounded record reads, a nonblocking OS ownership lock and a
  flushed same-directory replacement support the journal, without native ORM.
- `journal.py`: `MaintenanceJournal(root, permission_policy)` retains explicit
  inputs without effects. `begin(operation_id)` exclusively writes/flushed intent
  before creating any preparation directory, then uses the existing strict
  private-directory owner for `maintenance/<UUID>` and writes the initial journal.
  An existing marker is never overwritten. `read` validates exact marker/operation
  binding and bounded typed journal under the OS lock. `advance(expected, phase)`
  checks the exact prior record under that lock and durably replaces only its
  immediate successor. Stale, skipped, malformed and terminal transitions refuse.

Startup never removes intent, even if a journal claims completion. This block
deliberately has no marker-clear operation: later explicit reconciliation must
verify both exact installed stores before such an operation can be implemented.
Journals attest progress reported by a trusted caller; they do not prove that the
underlying copy/verification occurred and are never authentication authority.

Windows publication of the small journal uses the existing pywin32 dependency's
same-volume write-through rename after flushing the temporary file. POSIX uses
atomic replace plus directory fsync. This is not a two-database transaction or a
power-loss proof. An unconfirmed write is not replayed automatically. Intent is
retained on every failure, and abandoned temporary files are not auto-deleted.
The root must already exist and be admitted; this journal is not a root installer.
The private directory helper rejects rather than repairs existing broad ACLs.
Hostile same-user filesystem substitution and complete offline exclusion are
separate apply prerequisites; path checks and this cooperative lock do not claim
to solve those races. No database publisher may rely on this block alone.

Imports remain independent of native Langflow, ORM and credential services so
the launchers can refuse pending maintenance before native import/migration,
asset validation, directory creation, worker readiness or process launch.

Concern-owned tests use fresh temporary state, real file/ACL/lock operations and
controlled write failures. They establish journal/gate behavior only, not personal
migration, real-account acceptance, service exclusion or power-loss durability.

## Installation inspection core (injected catalog)

Read-only admission of one SQLite installation against a trusted catalog.
`NativeInstallationInspection` in `native.py` opens the packaged public
`native_catalog.json` metadata and verifies its SHA-256, native revision, and
store ownership. The catalog is the schema-only projection of the two sealed
native Linux bootstrap observations. The underlying sealed catalog SHA-256 is
`6fea906e22240d0c14d9a2ffb541f948e5184e223e294d095d5607dbf77af10f`.
The projection retains schema objects, logical foreign keys, native migration
head, autoincrement tables, and canonical store ownership. It contains no
installation rows.
The native inspector's policy names every field in each classified table and
verifies those names against the already matched schema. SQL returns only
aggregate counts when checking structured configuration. In particular,
passwords, API keys, and provider credentials in known identity fields remain
opaque in the identity database. A table without a policy still refuses when
populated. There is no migration CLI or activation from startup in this block.

The identity policies cover native user opt-ins, API keys, credential and generic
variables, deployment provider accounts, the native role and provider policy
tables, and the SSO policy singleton. The native model declarations at
`NATIVE_SOURCE_REVISION` define these field names and JSON types. Known profile
and provider credentials are retained without decryption or retrieval.
The operational rules currently cover folders with empty authentication,
private workflows with shipped GitHub Issue, PR, Codex, Claude, OpenCode,
pinned Local Skill nodes and the native text and chat components, trace summaries, and native messages with
display properties and grouped text, reasoning or usage history. Finished
workflow jobs can retain native text output captures and trace correlation.
Completed native background jobs can also retain the default Langflow or AG-UI
text request and its native ownership heartbeat. The request names the same flow
and carries no overrides, files, deduplication key or continuation state.
Spans can retain typed text fields and token counts. A successful native text
span can also retain the structured Message when it matches the text build
in the trace's owning flow. A completed native chat stream does not write build
rows. In that case the structured span messages must match the two stored
messages for the same completed owner-bound job and pinned chat graph.
Vertex builds can retain
data-free records and text results without executable parameters or artifacts.
The native text build format also admits a display representation when it
matches the pinned renderer exactly. `NativeTextBuild.accepts` checks the
complete structured text result and each duplicate display field. Both the
direct graph result and the API's native `ResultDataResponse` are supported.
The API wrapper repeats the artifacts under `message` and carries elapsed
time in seconds and the corresponding native display string. The validator takes
bounded values through one SQLite predicate and returns only a match flag.
For default ChatInput and ChatOutput, `NativeTextBuild.accepts_chat` verifies the
stored message and its fixed display artifact against the recorded job, flow,
session and source vertex. The database guard also requires the matching message row
owned by that same job and flow.
The original stored YAML is compared with regenerated display YAML and never
parsed. The pinned native PyYAML renderer must be available for these rows.
Successful text-node transactions retain the plain text output and the pinned
input fields associated with a vertex in the owning flow. The TextInput record
must use a literal input. TextOutput records have an empty transaction input.
`NativeTextEvents.shape` recognizes the six durable events of a completed
TextInput → TextOutput run and the eight durable events of a completed
ChatInput → ChatOutput run using the Langflow protocol. It also recognizes the
thirteen AG-UI events for the default two-node chat run and nine for the
default two-node text run. Both include two snapshots, two exact build-output
deltas and run IDs. Chat additionally carries the stored message IDs.
An explicit canonical UUID session is recognized for a completed background
chat when its request and two owner-bound messages agree. The checked builds,
trace, transaction outputs and AG-UI thread IDs must resolve to that session.
An absent session in the request uses the flow ID.
A live AG-UI stream without saved builds or events takes the explicit UUID
from its stored chat trace and matching owner-bound message pair. The input
or output vertex and its saved text bind each transaction to its message.
When native retention removes a build row from a background chat, the inspector
checks the complete output in the retained AG-UI state delta or Langflow
`end_vertex` frame against the pinned graph, completed job, and owner-bound
message. The same two-node text case verifies both outputs against the completed
job's terminal text result. The Langflow frame includes display YAML, which must
match the pinned renderer. The operational stage preserves the original rows
without recreating pruned builds.
Its predicates link the events to a single job, its stored result, and the
two builds in their owner-bound flow. Chat messages
must match the checked builds and their stored message identifiers. Event files,
warnings, explicitly paused runs and other graph types require their own
classification. This enables offline retention only. No event replay route
is mounted by the private-connection app.
The history rules verify that jobs and builds belong to the owning flow and that
parent spans belong to the same trace. Unknown structured history and resumable
jobs require a separate policy. Known
message history is retained byte-for-byte. Native `graph_run_id` metadata can
be retained when it matches the message's recorded run and the completed job
and message share the same owner and flow. The content policy classifies the
stored structure inside SQLite and returns counts. Tool input/output and
other unclassified blocks still refuse. For graphs,
`native_graph.sql` compares saved nodes with the exact
public defaults in `native_graph_templates.json`. Each node kind has explicit
rules for edited settings. Saved provider connections are UUID references,
imported Skills carry registry names and content digests, and runner URLs or
inline operation data must retain their shipped defaults. For native text nodes
and ChatInput, only the literal text can vary. ChatOutput retains its shipped
defaults. The global-variable controls, executable source
and ports remain pinned. It checks wrapper and edge
shapes, requires unique node and edge IDs, and returns a count without
selecting graph values or constructing a graph. The packaged SQL and
template defaults must match their pinned byte counts and SHA-256 digests.
The defaults come from native template rendering of the six shipped source
files and the two pinned native text components. Unknown nodes, inline operation payloads, graph groups,
and unclassified history or checkpoints still refuse. Retained
declared and semantic incoming references still refuse before field checks.

### Objects (`models.py`)

- `CatalogObject(type, name, table_name, sql)`: one exact expected
  `sqlite_schema` row. Identifiers match `[A-Za-z_][A-Za-z0-9_]*`. SQL has no
  surrounding whitespace; internal whitespace and line endings are significant.
  `sqlite_*` names are refused except two exact internal forms: an
  `sqlite_autoindex_<table>_<n>` index of that table with SQL `None`, and the
  `sqlite_sequence` table. Every `sqlite_stat*` or other reserved name is refused
  even when listed.
- `CatalogForeignKey(child_table, child_columns, parent_table, parent_columns)`:
  one ordered, possibly composite constraint tuple.
- `InstallationCatalog`: the pinned migration head, all objects, all FK tuples,
  and explicit `operational_tables`, `identity_tables`, `classified_tables` and
  `autoincrement_tables`. Validation, before any SQL, refuses duplicate or
  dangling names, overlapping memberships, classification outside the two
  stores, internal tables in a membership, a missing version table or project
  table, and `sqlite_sequence` presence that disagrees with declared
  AUTOINCREMENT tables. There is no default classification: an empty
  `classified_tables` refuses every populated store table.
  Views and their triggers may name recognized views as parents; indexes must
  belong to tables. Views never join store memberships or per-table counts.
- `InspectionRefusal`: fixed safe codes, one per ordered check.
- `TableCount(name, rows)` and `InspectionReport(version, status, refusal,
  native_revision, tables)`: `rows` is a strict non-bool int in `0..2^63-1`.
  `admitted` carries the pinned head and every catalog table's count, including
  internal ones; `refused` carries one code and nothing else. Reports never
  contain IDs, names of people, values, SQL, paths, hashes or messages.

`settings.py` holds the pinned native source revision and migration head, the
version table/column, the project-authentication table/column, the internal
table names and the count ceiling. These are fixed protocol values. The native
source revision records provenance only; it is not checked by this logic core.

### Operation (`inspection.py`)

`InstallationInspection(catalog).inspect(connection) -> InspectionReport`.
The connection is already opened and admitted by a caller (read-only, sidecars
classified before connect). The inspector opens no files or connections, changes
no PRAGMA setting or mode, issues no DDL or DML, uses no native ORM and never
calls `OperationalSchema.prepare`. It quotes only validated catalog identifiers
and never builds SQL from candidate text. First refusal wins:

1. inventory: every `sqlite_schema` row matches a catalog object. SQL is compared
   after surrounding `strip()`. For 29 tables at the pinned native migration
   head, `utils.py` also accepts a different order for the same complete trailing
   constraint block. Both SQL prefixes must match byte for byte and both
   constraint blocks must match the pinned count and SHA-256 after sorting the
   clauses. The pins in `settings.py` come from two independent native Langflow
   bootstraps at `NATIVE_SOURCE_REVISION`. The table's actual FK tuples must still
   match the catalog, including the column order within composite keys
   (`extra_objects` / `unrecognized_schema`);
2. `PRAGMA integrity_check` exactly `ok` (`corrupt`);
3. version table holds exactly the pinned head (`unrecognized_version`);
4. `PRAGMA foreign_key_check` empty (`foreign_key_violation`);
5. rows of a non-operational child whose complete composite key is non-NULL,
   referencing an operational parent (`incoming_operational_reference`). The
   pinned native `authz_share` table also references flows and folders through
   the `flow` and `project` discriminator values even though SQLite declares
   no corresponding FK. Such shares refuse for the operational target type,
   including stale shares. This check does not classify the share table or
   permit other share types;
6. project authentication: only SQL `NULL`, or valid TEXT JSON minifying to
   `null` or `{}`, is empty; non-text (BLOB/JSONB), malformed, scalar, list or
   non-empty values refuse (`project_authentication_present`). A nested `CASE`
   reaches JSON functions only after `typeof` and `json_valid`;
7. per-table `count(*)`; a populated store table outside `classified_tables`
   refuses (`secret_configuration_unclassified`), including operational flow
   data;
8. a populated table outside both stores refuses (`unsupported_populated_table`);
   the version table and `sqlite_sequence` are internal and excluded;
9. otherwise `admitted` with all counts.

A SQLite driver failure or an unexpected result shape raises the existing
`MaintenanceError` without chaining or diagnostics. Read-only SQLite can still
touch sidecars and take locks; this core proves no exclusion, custody, native
bootstrap fidelity or personal-data acceptance.

## Verified cold backup

`backup.py` owns `ColdDatabaseBackup.copy(source, destination)`. The caller
supplies two continuously held, distinct regular files. The source must have
passed cold SQLite admission and consistency checks under exclusion, including
proof that no sidecar or pending recovery contributes data. The destination
must be a new empty read/write file held in the admitted private maintenance
directory. This operation does not accept paths or discover, open, or close
files.

`copy` writes the complete main file as opaque bytes, flushes it, then compares
both streams byte for byte. It checks handle identities, sizes and link counts
before and after copying. It returns only the verified length. Short reads,
short writes, a changed source, or any mismatch raise `MaintenanceError`;
the partial file stays in custody. The caller owns stage and backup identity
binding, directory durability, SQL checks, state transitions and recovery.
The helper does not establish writer exclusion or validate live WAL data.

## Operational stage

`stage.py` owns `OperationalStage.populate(connection, admission)`. It fills
an empty private operations stage created and validated by `OperationalSchema`.
The caller supplies a standard SQLite connection with the already verified
private snapshot attached read-only as `source_snapshot`, foreign keys enabled,
an empty temporary schema, and no open transaction. The caller also supplies inspection of that exact
snapshot with its reviewed field classification. A report alone does not bind
the attachment or replace custody and caller validation.

The method transfers only the canonical operational tables in one transaction
and verifies row IDs, counts, SQLite storage types and values within SQLite.
Text is compared as bytes, so collations or embedded NULs cannot hide a change.
It refuses unsupported hidden columns or row-ID aliases. Integrity and foreign
keys must pass before commit. No row contents leave SQLite. This step does
not make the stage visible to the running application.

`IdentityStage.clear_operations(connection, admission)` operates on a
separate private copy of the exact snapshot, with the original attached under
the same read-only alias. The caller opens the stage with foreign-key actions
disabled. The operation rejects triggers on tables being cleared, checks both
schemas, and deletes only operational rows with secure deletion enabled. It
then checks that every retained row still matches the attached snapshot, and
runs integrity and foreign-key checks before committing. A dangling declared
SQLite foreign key causes rollback. Before calling the stage, the caller must
classify and check references stored in ordinary columns or structured
configuration that SQLite cannot check. The stage directory must provide
private custody for rollback journals as well as both main files.
