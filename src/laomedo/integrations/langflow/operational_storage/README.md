# Separate operational storage

This capability separates trusted broker persistence of flow definitions and
run history from profile identities. It reuses the installed native ORM models
and SQLModel sessions; it does not define another Flow, User or Job protocol.
Neither database is mounted into a graph worker.

## Objects and outcomes

- `settings.py` owns `OperationalStorageSettings`: two explicit absolute database
  paths, with no environment/dotenv source. `validate_files` refuses aliases,
  hard links, Git-owned state and filesystem indirection. Fixed table allowlists
  classify operational data and identity/policy/custody; unknown tables refuse.
- `schema.py` owns `OperationalSchema`. `build` copies only admitted native
  operational tables, removing cross-store identity foreign keys on the copies.
  Operational foreign keys, columns, constraints and indexes remain. Canonical
  native metadata is never changed. `prepare` creates a new operational schema or
  checks an existing schema; it never creates authentication tables or moves data.
  Operational connections enforce retained foreign keys.
  `detect_existing` refuses identity databases containing operational rows.
- `routing.py` owns `RoutedSession`. `get_bind` checks all tables in a statement,
  refusing mixed/unknown/raw SQL instead of relying on first-mapper selection.
  `flush` and DML dispatch refuse writes to both stores in one transaction,
  including separate flushes. Rollback/commit end that transaction's write scope.
- `service.py` owns `OperationalStorage`. `install` admits paths/identity engine,
  checks existing data, prepares the operations file and replaces only the native
  session factory. `session` rechecks its installed ownership before producing a
  canonical async session. `restore` restores only bindings this instance owns;
  `close` restores bindings and disposes its operational engine. A failed install
  leaves the original factory unchanged. Engine reload is refused while installed,
  so it cannot silently reset routing to the identity database.
- `errors.py` owns fixed storage refusals, existing-data and cross-store-write
  categories. They expose machine codes without SQL, data or private paths.

This is an inactive storage building block. Broker startup, profile creation and
cleanup wiring are unfinished: native profile creation currently writes a User
and default Folder in one transaction, which this boundary deliberately refuses.
Those operations must be separated safely before installation in a running app.
Existing operational history needs an explicit preservation/migration path; it
is detected and refused here rather than silently hidden behind an empty store.
No launcher, preview, profile or existing database is changed by importing this
package. Public deployments retain their existing native database service.
