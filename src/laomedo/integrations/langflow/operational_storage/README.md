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
  `_matches_table` preserves exact table headers, ordered columns and suffixes,
  accepting only a multiset of the compiler's exact trailing constraint clauses.
  Native metadata copies can render those clauses in a different process order;
  no column, constraint, index or extra schema object is ignored or rewritten.
  Ambiguous compiler fragments refuse rather than invoking a general SQL parser.
  Operational connections enforce retained foreign keys.
  `detect_existing` refuses identity databases containing operational rows.
- `routing.py` owns `RoutedSession`. `get_bind` checks all tables in a statement,
  refusing mixed/unknown/raw SQL instead of relying on first-mapper selection.
  The native flow-move guard can read its three canonical deployment-attachment
  tables together from the identity database. This lets Langflow check whether a
  flow without a project can move into its owner's default project on save.
  Deployment writes and queries with other table combinations remain refused.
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
- `models.py` owns `ProfileUserCreate`, an internal extension of native
  `UserCreate` with a broker-generated UUID. Its password is excluded from dumps
  and representations. It adapts native registration to pre-provisioned storage;
  it does not replace the public profile request or native User model.
- `OperationalStorage.preflight` inspects existing identity storage read-only,
  before native migrations or cleanup. Missing files stay missing; existing
  operational rows refuse activation without changing their bytes.
- `provision_owner` ensures the canonical default Folder in its own operational
  transaction and verifies its exact owner. Profile registration invokes it
  inside the existing creation lock, after uniqueness and system-actor checks.
  Native `add_user` subsequently finds that Folder and retains ownership of
  password hashing, authorization, audit and the identity commit. A failed or
  uncertain identity creation does not delete the pre-provisioned Folder or
  replay registration.

Registration retains the existing recovery through the unique profile name and
profile picker. A creation error does not return the prepared UUID; this package
does not provide an exact-UUID recovery API. The prepared UUID binds one internal
attempt, and an unconfirmed outcome is never automatically retried or deleted.
Read-only preflight handles live and cleanly closed WAL databases. Unreadable
storage or a journal requiring recovery refuses activation; journal repair and
native migrations are separate maintenance operations, not preflight authority.

The catalog-only broker explicitly composes this storage. The optional
profile provisioner separates the native User and Folder writes; ordinary profile
creation without it is unchanged. Its startup preflights before native migrations,
defers native superuser setup until routing is installed, and closes storage after
native teardown and the outer graph drain. The explicit private CLI composes this
broker; cutover of an existing installation and preservation of co-located data
remain separate maintenance. Native raw
SQL and mixed-store cleanup remain refused. Project mutation and deployment
operations are not admitted; native project authentication settings must not be
persisted in the operational store.
Existing operational history needs an explicit preservation/migration path; it
is detected and refused here rather than silently hidden behind an empty store.
No launcher, preview, profile or existing database is changed by importing this
package. Public deployments retain their existing native database service.

If another installer replaces the owned hooks, `restore` and `close` refuse.
The engine remains retained because the replacement may still reference its
factory; disposing it beneath that owner would conceal the ownership failure.
