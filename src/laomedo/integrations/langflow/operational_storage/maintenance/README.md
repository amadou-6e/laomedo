# Offline preservation journal

This owner records offline maintenance intent and ordered progress. It also owns
the read-only startup refusal used by both maintained launch modes. It does not
copy, replace, delete or restore a database, open a vault, execute a graph, or
approve an operation. There is no maintenance HTTP route or CLI in this block.

## Objects and outcomes (design before implementation)

- `models.py`: `MaintenanceIntent` carries only protocol version and operation
  UUID. `MaintenancePhase` names each ordered checkpoint, including separate WAL
  and shared-memory archival before each main-file publication. `MaintenanceRecord`
  extends intent with one phase; `advance` accepts only its immediate successor.
  Records contain no paths, credentials, profile names, hashes or row contents.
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
