# A1 design: read-only inspection and admission of an installation (#286)

**Status:** design only, corrected after coordinator issues on `cc3f58b0`. No
code, tests or execution. Fully unreviewed, reviewer pending, no approval. Useful
under v2 or v3; it does not answer B1 and changes no publication, journal or
contract decision.

**Sources read:**
- `AGENTS.md`, `minimum-completion-roadmap.md`, `CANONICAL-PRESERVATION-EXCERPT.md`
- `production-inspection-context/` (copies of production `84c1e623`):
  - read in full: `storage-schema.py`, `storage-service.py`,
    `storage-settings.py`, `maintenance-models.py`, `maintenance-README.md`,
    `maintenance-errors.py`
  - function list only: `maintenance-utils.py`
  - not read: `storage-errors.py`; its summary below comes from the coordinator
- `native-inspection-context/` (pinned native `fec71dca`, exported by Git):
  - read in full: `source-map.json`, `migration-heads.json`, models `__init__.py`
  - targeted greps only: folder model (`auth_settings`), deployment-provider
    model, SSO model, `alembic/env.py`
  - not opened: variable, MCP-server and `DatabaseService` copies; Q4 relies on
    the coordinator's summary for those

**Not read:** any original or installed file. The migration head is the
coordinator's AST analysis of pinned source, not a stamp seen on a database.

## 1. Scope and gate

A1 serves G3, the concrete report before any personal apply, and the admission
step of a future prepare phase. It is not apply code. It does not modify the
reviewed G1 journal or startup gate.
- Inspection opens **no files and no connections** and issues no DDL. It
  performs read-only SQL **only through a connection the caller has already
  admitted**, to an owned synthetic installation or a verified data-only copy.
- Provenance, custody, exclusion and recovery are outside its scope.
- There is no command, CLI or personal run in this block.

## 2. Owners and nomenclature (production, existing maintenance package)

| File | Object | Responsibility |
|---|---|---|
| `maintenance/inspection.py` (new, class-only) | `InstallationInspection` | `inspect(connection, catalog) -> InspectionReport`: the ordered checks in §5. |
| `maintenance/models.py` | `CatalogObject`, `CatalogForeignKey`, `InstallationCatalog` | Strict trusted expected objects, ordered FK tuples, internal-object rules, native head and default-refuse secret classification. Injected into this core; an artifact loader remains separate. |
| `maintenance/models.py` | `InspectionRefusal` (str Enum), `TableCount`, `InspectionReport` | Strict, frozen, `extra="forbid"`, `hide_input_in_errors`. Native-free, so launcher imports stay independent. |
| `maintenance/errors.py` | **none new by default** | Driver or IO failure raises the existing `MaintenanceError` (`operational_maintenance_refused`). A refusal is a report outcome. A subclass is added only if a caller must distinguish an inspection failure, which is not known today. |
| `maintenance/settings.py` | pinned native revision, count ceiling | Fixed protocol values. |

`OperationalSchema` remains the single owner of **operations** DDL comparison.
- Proposed small production change: make `_matches_table` a documented public
  `matches_table`, with unchanged behaviour, for use on operations tables only.
- It does not own the full identity/native DDL today. `prepare`/`create_all` and
  `build` are never used on a candidate database.
- `detect_existing` and `preflight` stay unchanged.

## 3. Trusted catalog: the remaining real gap

Model metadata is **not** proof of the migrated SQLite DDL. The pinned
`DeploymentProviderAccount` source states that a CHECK constraint is defined by
an Alembic migration, not by class metadata. Comparing `CreateTable(metadata)`
with a real database could therefore refuse valid installations, or recognize
the wrong DDL.

Proposed catalog, which still needs its own design and review:
- **Source:** one reviewed artifact listing every `sqlite_schema` row (type,
  name, tbl_name, normalized SQL) and every FK constraint tuple. It is produced
  separately, from a **fresh bootstrap of the pinned native version run through
  its own migrations to head `386662af02e9`**, in a disposable environment.
- **Retained:** the artifact plus its provenance (pinned revision, method).
  Inspection only reads it; no migration ever runs during inspection.
- **The special `alembic_version` table:** admitted explicitly with exactly one
  row equal to the pinned head, even though model metadata does not list it.
- **Still open (concrete):** who builds the artifact, under what reviewed
  harness, how SQL text is normalized, and how operations-table entries are
  checked against `OperationalSchema` so there are not two owners.

**Native tables outside production membership.** The pinned models `__init__`
exports tables in neither `OPERATIONAL_TABLES` nor `IDENTITY_TABLES`, for
example: `a2a`, `deployment`, `file`, `flow_version`,
`flow_version_deployment_attachment`, `ingestion_run`, `knowledge_base`,
`memory_base*`, `message_ingestion_record`.
Their table names come from the catalog, not from these class names. Such
tables:
- are recognized if their DDL matches the catalog
- are never dropped or reclassified
- remain in the full backup
- if **populated**, refuse with `unsupported_populated_table` until a
  separately selected handling scope exists

Reading registry names does not prove the runtime catalog is complete. Only the
bootstrap artifact can establish that.

## 4. Preconditions owned by the caller (not proved here)

- **Sidecar names before connect.** The caller observes `flow.db-journal`,
  `-wal` and `-shm` by exact name before any SQLite connect.
  - Unknown, unreadable or present: refuse with `sidecar_present_or_unknown`.
  - A permission error is never treated as absence.
  - SQLite never opens a database with an unclassified hot journal or WAL.
- **Connection mode.** `mode=ro`; no `immutable`/`nolock`, ATTACH, extensions or
  `load_extension`. `temp_store=MEMORY` first, as in frozen-copy.
- **Limit:** a read-only SQLite connection can still create or touch sidecars
  and takes locks. Nothing here shows that host writes are impossible; a
  personal run needs the G2 exclusion first.

## 5. Ordered checks (first refusal wins; no partial admission)

1. **`objects`:** read every `sqlite_schema` row before touching any data.
   - Any name or type absent from the catalog (view, trigger, virtual table,
     extra table/index): `extra_objects`.
   - A missing catalog object, or SQL differing from the catalog's normalized
     SQL: `unrecognized_schema`.

   This runs first, so integrity and data reads never process unknown objects.
2. **`integrity`:** `PRAGMA integrity_check` must be exactly `ok`. Otherwise: `corrupt`.
3. **`native_version`:** `alembic_version` holds exactly one row equal to the pinned head. Otherwise: `unrecognized_version`.
4. **`foreign_keys`:** `PRAGMA foreign_key_check` must be empty. Otherwise:
   `foreign_key_violation`. This runs before reference counting, so dangling
   rows are refused first.
5. **`incoming_references`:** for every catalog FK constraint whose child table
   is not operational and whose parent is operational, count child rows where
   **every** column of the composite key is non-NULL. That is exactly when
   SQLite enforces the constraint.
   - Per-column counts are never treated as independent claims.
   - Count above zero: `incoming_operational_reference`.
6. **`project_authentication`:** a `folder` row is empty only if `auth_settings`
   is SQL `NULL`, the valid JSON `null`, or a valid empty JSON object. Pinned
   source declares `Column(JSON, nullable=True)`, default `None`, and the
   SQLAlchemy JSON type stores Python `None` as JSON `null` by default.
   - The predicate uses nested `CASE`, because SQLite does not promise
     `AND`/`OR` evaluation order. JSON functions run only inside the
     `json_valid` branch:

     ```sql
     CASE
       WHEN auth_settings IS NULL THEN 1
       WHEN typeof(auth_settings) <> 'text' THEN 0
       WHEN json_valid(auth_settings) THEN
         CASE WHEN json(auth_settings) IN ('null', '{}') THEN 1 ELSE 0 END
       ELSE 0
     END
     ```

     `json()` minifies valid text, so whitespace variants of `null`/`{}`
     compare equal. Non-text storage, including BLOB/JSONB, is explicitly refused before JSON functions.
   - Any other row: `project_authentication_present`. That covers malformed
     JSON, a list, a scalar or a non-empty object.
   - Only a count is fetched, never the value. No truthiness or coercion.
7. **`secret_configuration`** (Q4, still incomplete):
   - Schema-known secret-bearing identity tables stay preserved: `variable`
     (encrypted value), `apikey`, `deployment_provider_account` (encrypted
     `api_key`), `sso_config` (encrypted client secret), `mcp_server` (config
     JSON).
   - Inspection counts rows only. It never reads values or the vault, and
     decrypts nothing.
   - Counting does **not** classify them. Each populated table or column needs
     an explicit decision (preserved-in-identity vs refuse) from a canonical
     source. Until then, populated **unclassified** secret-bearing tables
     refuse: `secret_configuration_unclassified`.
8. **`unsupported_populated_table`:** see §3.
9. **`counts`:** `COUNT(*)` per catalog table name.

**Never:** populate, DDL, migrations, `create_all`, `VACUUM`, ATTACH,
extensions, or value selection beyond the step-6 emptiness predicate. The
populated project-auth and incoming-reference requirements are never waived.

## 6. Report

`InspectionReport`:
- `version: Literal[1]`
- `status: admitted | refused`
- `refusal: InspectionRefusal | None`
- `native_revision`: the pinned head label, only when recognized
- `tables: tuple[TableCount, ...]`, ordered; each `name` is restricted to the
  catalog and `rows` is an int in `0..2^63-1`
- no apply or migration-readiness field

**Never included:** profile or user IDs, names, hashes, messages, keys,
credential references, paths, SQL text or row values. "Admitted" means
recognized at inspection time only.

## 7. Tests

**(a) Logic tests (pure, fast):** a fake connection and a literal miniature
catalog, with literal expected codes:
- rule order: objects before integrity, dangling FK before incoming references
- the composite-key rule (partially NULL keys excluded)
- report privacy and strictness (no bool counts, no unknown names)
- the `auth_settings` matrix:

  | Value | Expected |
  |---|---|
  | SQL `NULL` | empty |
  | `'null'` | empty |
  | `'{}'` | empty |
  | `'{"x":1}'` | refused |
  | malformed `'{'` | refused, without a `json_type` error |
  | `'[]'` | refused |
  | `'1'` | refused |

**(b) Acceptance tests (required before relying on A1):** a fresh installation
bootstrapped by the **pinned native version and its migrations** into a temp
file. `create_all(metadata)` is explicitly insufficient. Variants are derived
from copies of it:
- extra view/trigger/table
- altered DDL
- wrong or missing `alembic_version`
- a corrupted page
- a dangling FK
- a populated incoming composite reference (only if the catalog has such an
  edge; otherwise this is stated as absent)
- populated `auth_settings`
- a populated unsupported table
- a populated unclassified secret table

Each test asserts unchanged file bytes (test-only digest), disclosed SQLite
sidecar effects, and no private sentinel in the report, `repr` or the error.
Production tests never import `exp`.

## 8. Resolved and remaining questions

- **Q1, resolved as reported analysis:** `alembic_version`; single pinned head
  `386662af02e9` (119 files, no orphans or duplicates). It still needs a
  database-level check against the bootstrap artifact.
- **Q2, resolved:** JSON column, nullable, `None` stored as JSON `null`;
  predicate in §5 step 6.
- **Q3, open:** the full catalog needs the migrated bootstrap artifact (§3).
  Registry names are not proof.
- **Q4, open:** a minimal classification of each secret-bearing identity table
  (preserve vs refuse) from a canonical source. Its exact owner is unknown; the
  coordinator should name the spec or production file that classifies them.
- **Q5, resolved:** reuse `MaintenanceError`; no new exception by default.
- **New:** the catalog artifact's builder, normalization and review (§3).

Global status is unchanged: exclusion, old launcher, mappings, P3–P8, existing
sidecars, durable journal evidence, B1 and adoption remain open. A1 admits
nothing for apply.

Coordinator admission limits: catalog normalization may only remove surrounding
SQL whitespace ONLY. Do not normalize CRLF inside SQL: a quoted default or CHECK literal may contain significant line endings. Do not collapse whitespace inside SQL
or literals, strip quoting, drop constraints or rewrite expressions. Any further
constraint-order tolerance requires the existing owner's exact proven fragment
comparison and explicit artifact checks, never a generic SQL normalizer. The
catalog builder is not implemented or approved by this design. A reviewed
fresh-native bootstrap artifact and explicit secret/config classification remain
prerequisites before relying on an admitted inspection; no missing catalog may
be filled from the candidate database. BLOB/JSONB authentication settings are a
required negative fixture, as are composite-FK tuples with a NULL component.

## Core authoring correction after review 11e5b774 (A1-1..5)

- A1-1: there is no generic `sqlite_*` exemption. Catalog objects include exact
  `(type, name, tbl_name, sql)` tuples. Each `sqlite_autoindex_*` must match its
  exact catalog name and parent and have SQL NULL. No guessed numbering or
  missing/extra autoindex is accepted.
- `sqlite_sequence` is admitted only when the catalog explicitly names at least
  one canonical AUTOINCREMENT table and includes its exact sequence-table DDL.
  It is then required, including before the first insert. SQLite creates the
  TABLE on AUTOINCREMENT-table creation; a sequence ROW is created on first
  write. See [SQLite AUTOINCREMENT](https://www.sqlite.org/autoinc.html).
  Its data is internal preserved state, not an unsupported application table;
  inspection never rewrites it or selects its name/sequence values.
- All `sqlite_stat*` and every other `sqlite_*` object are refused in this core,
  even if a proposed catalog lists them. A catalog builder finding such objects
  must stop rather than omit them. Supporting analyzed schemas is future scope.
- A1-2: recognized means exactly the separately reviewed fresh pinned bootstrap
  artifact. Other history paths require their own reviewed artifact; neither an
  equal head stamp nor a generic SQL normalizer can admit them automatically.
- A1-3/Q4: no preserve-or-refuse classification is inferred. Missing secret
  classification defaults to refusal of populated records. Structured secret
  configuration inside operational `flow.data` must also be classified before
  the data can move to a worker-readable store; the table-only examples above
  do not prove this. The production artifact/classification remains incomplete.
- A1-4: catalog identifiers must match `[A-Za-z_][A-Za-z0-9_]*`; quote each
  admitted identifier uniformly with double quotes. Never interpolate SQL
  fragments from identifiers or the candidate. Strict non-bool counts are bounded.
- A1-5: run integrity after schema inventory and before reading native-version
  data; any driver failure still yields the existing safe MaintenanceError.
- Only the injected-catalog logic core may be authored after focused design
  approval: native-free strict models, inspector and fake/literal tests. No
  artifact builder, production catalog, caller, CLI or personal run is included.
  No helper-publicization or existing journal change is needed for this core.

Core test fidelity: fake connections pin ordering, failure retention and safe
reporting, but do not validate SQL predicates. Add memory-only SQLite checks
using literal miniature tables and `sqlite3.connect(":memory:")`, with memory
temp-store controls and no disk database, extension, ATTACH or migration. They
exercise the actual malformed/empty JSON, BLOB, composite-NULL and data-refusal
queries. These are SQLite behavior checks, not pure-fake tests and not native
Langflow/bootstrap, exclusion or personal-data acceptance. The production
catalog, its builder and all caller/CLI activation stay excluded from this core.
