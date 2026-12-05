# A1 design: read-only inspection and admission of an installation (#286)

**Status:** design only. No code, tests or execution. Fully unreviewed, reviewer
pending. Useful under v2 or v3: it chooses no publication mechanism, does not
pre-empt owner question B1, and changes no contract or production code.

**Sources read for this design:**
- `AGENTS.md`
- `.local/claude-preservation-output/minimum-completion-roadmap.md`
- `.local/claude-preservation-input/CANONICAL-PRESERVATION-EXCERPT.md`
- all six production copies listed in
  `.local/claude-preservation-input/production-inspection-context/source-map.json`
  (revision `84c1e623`): `storage-schema.py`, `storage-service.py`,
  `storage-settings.py`, `maintenance-models.py` and `maintenance-README.md` in
  full, plus the function list of `maintenance-utils.py`

**Not read:** the original production files, `maintenance/journal.py`,
`maintenance/errors.py`, `maintenance/settings.py`, `operational_storage/errors.py`,
and any Langflow native source. Statements about those are marked as questions.

## 1. Scope and gate

A1 serves G3, the concrete report the owner needs before any personal apply. It
is also the admission step of a future prepare phase. It is **not** apply code
and needs no journal change; it does not modify the existing G1 journal and
startup gate.
- **Inspection does no IO of its own.** It receives an already-admitted
  read-only connection to an owned synthetic installation or verified data-only
  copy, plus the trusted canonical catalog.
- It performs no path handling, file probes, custody or recovery, and makes no
  exclusion claim.
- There is no command, CLI or personal run in this block.

## 2. Owners and nomenclature (production, under the existing maintenance package)

| File | Object | Responsibility |
|---|---|---|
| `maintenance/inspection.py` (new, class-only) | `InstallationInspection` | `inspect(connection, catalog) -> InspectionReport`: the ordered checks in §4. It never writes, creates schema or opens files. |
| `maintenance/inspection.py` | `InstallationCatalog` | `from_native()`: loads the pinned native metadata lazily, inside the inspection call only, never at launcher import. It exposes the canonical table/index DDL, the full FK graph, and the operational/identity membership from `operational_storage.settings`. |
| `maintenance/models.py` | `InspectionRefusal` (str Enum), `TableCount`, `InspectionReport` | Strict, frozen, `extra="forbid"`, `hide_input_in_errors`. Native-free, like the existing journal models. |
| `maintenance/errors.py` | `InspectionError(MaintenanceError)` | Fixed code for programming, IO or driver failure. A refusal is a report outcome, not an exception. |
| `maintenance/settings.py` | refusal codes / count ceiling | Fixed protocol values only. |

**Reuse, no duplication:**
- `OperationalSchema` stays the single owner of DDL rendering and of the
  reviewed constraint-order tolerance.
  - Proposed production change: promote `_matches_table` to a documented public
    `OperationalSchema.matches_table(table, actual, dialect)`, unchanged in
    behaviour.
  - Inspection then calls it instead of copying it.
  - `prepare` and `build` are **not** called: `prepare` may `create_all`, and
    `build` drops cross-store FKs.
- Existing `detect_existing` and `preflight` stay unchanged. They answer a
  narrower startup question.

## 3. Preconditions owned by the caller (not proved here)

- **Sidecar names checked first.** Before any SQLite connect, the IO caller
  observes `flow.db-journal`, `-wal` and `-shm` by exact name and records each
  as absent or present.
  - An unknown or unreadable result refuses with `sidecar_present_or_unknown`.
  - A permission error is never treated as absence.
  - SQLite is never asked to open a database with an unclassified hot journal or
    WAL.
- **Connection mode.** `mode=ro`, with no `immutable` or `nolock`, no ATTACH and
  no extensions. `PRAGMA temp_store=MEMORY` is applied first, as in the reviewed
  frozen-copy helper. `foreign_keys` setting is irrelevant to read-only checks.
- **Limit:** even a read-only SQLite connection can create, read or touch
  sidecars, especially in WAL mode, and takes shared locks. Nothing here shows
  that host writes are impossible. A personal run would need the G2 exclusion
  first.

## 4. Ordered checks (first refusal wins; stop, no partial admission)

1. **`integrity`:** `PRAGMA integrity_check` must be exactly `ok`.
   - Otherwise: `corrupt`.
2. **`schema`:** read every `sqlite_schema` row, of type
   `table/index/view/trigger`, including rows with `sql IS NULL`.
   - **Expected:** all canonical native tables, each matching through
     `matches_table`, plus the exact `CreateIndex` text for canonical indexes.
   - **Any view or trigger, extra table, missing table or mismatching DDL:**
     `unrecognized_schema`, or `extra_objects` for an extra name.
   - **SQLite-internal names** (`sqlite_sequence`, `sqlite_stat1`, autoindexes):
     admitted only when the canonical DDL implies them. Otherwise refused (Q3).
3. **`native_version`:** the migration revision table must hold exactly the
   pinned native head revision.
   - Otherwise: `unrecognized_version`.
   - The location of this table and head is an open question (Q1).
4. **`foreign_keys`:** `PRAGMA foreign_key_check` must be empty.
   - Otherwise: `foreign_key_violation`.
5. **`incoming_references`:** from the **full** canonical FK graph, which must
   come from all native tables, not the cloned operational subset: for every
   column in a non-operational table that references an operational table,
   count rows where the column is non-NULL.
   - Any count above zero: `incoming_operational_reference`.
   - Definitional edges are inventoried. Only **populated** edges refuse.
6. **`project_authentication`:** refuse with `project_authentication_present` if
   any `folder` row has populated `auth_settings`.
   - Production `provision_owner` refuses a truthy `folder.auth_settings`, but
     its canonical empty SQL serialization (`NULL`, `'null'`, `'{}'`?) is not in
     the read sources (Q2).
   - Until Q2 is answered, any non-NULL value refuses. That is conservative and
     may over-refuse.
7. **`secret_configuration`:** refuse unclassified secret-bearing configuration
   (Q4). Inspection never selects value columns; it may count rows only.
8. **`counts`:** a `COUNT(*)` per canonical allowlisted table name.

**Never:** populate, DDL, migrations, `VACUUM`, ATTACH, extensions, or value
selection beyond step 6's emptiness predicate.

**Classification:** inspection does not classify flow, variable or provider
contents. Operational versus identity membership comes only from production
`OPERATIONAL_TABLES` / `IDENTITY_TABLES`. Variables, providers and accounts are
identity rows preserved unchanged by the backup. Their secret semantics are Q4,
not assumed.

## 5. Report (safe output)

`InspectionReport`:
- `version: Literal[1]`
- `status: admitted | refused`
- `refusal: InspectionRefusal | None`
- `native_revision`: the recognized revision label only when it equals the
  pinned head, else None
- `tables: tuple[TableCount, ...]`, ordered by name; each `name` is restricted to
  the catalog allowlist and `rows` is an int in `0..2^63-1`
- `migration_ready` / apply authority: absent

**Never included:** profile or user IDs, names, hashes, messages, keys,
credential references, file paths, SQL text or row values. Refusals name only the
fixed code and, where safe, one allowlisted table name. An admitted report means
"recognized at inspection time", not custody, exclusion or permission.

## 6. Acceptance tests (production concern tests; synthetic temp files only)

Fixtures are built in the test from the canonical catalog (`create_all` into a
fresh temp file), plus literal non-secret rows. Expected outcomes are literal
codes and counts, not computed by the inspector.

| Fixture | Expected |
|---|---|
| clean current schema, literal rows | `admitted`, literal per-table counts |
| extra column on one table | `unrecognized_schema` |
| extra view / trigger / table | `extra_objects` |
| page-corrupted copy | `corrupt` |
| dangling FK row (inserted with FK enforcement off) | `foreign_key_violation` |
| populated incoming reference to `flow` | `incoming_operational_reference` (only if the canonical graph has such an edge; otherwise state that) |
| populated `folder.auth_settings` with a private sentinel | `project_authentication_present` |
| unrecognized or old revision | `unrecognized_version` |
| configuration fixture (after Q4) | `secret_configuration` |

**Each test also asserts:**
- the file bytes are unchanged (a test-only digest), and no file is created
  besides SQLite's own transient sidecars, which are disclosed
- no private sentinel string appears in the report, `repr` or the error text
- report fields are strict: no bool for counts, no unknown table names

Production tests never import `exp`. Any native/Windows harness or evidence
stays on `exp`.

## 7. Blocking unknowns (design incomplete until answered from canonical source)

- **Q1** Native version: which native module and table hold the migration
  revision (expected: Alembic `alembic_version` and the packaged head)? How does
  production pin the native version today?
- **Q2** `folder.auth_settings`: its column type, and the canonical
  serialization of "empty" (Langflow `Folder` model).
- **Q3** Full native table set: does importing the native models used by
  `OperationalSchema.build` register **every** native table in
  `SQLModel.metadata`? If not, which module imports all models? Without that,
  the full FK graph and extra-table refusal are unsound.
- **Q4** Secret-bearing configuration: which identity tables or columns hold
  secrets or credential references, and which are canonically classified
  (`variable`, `mcp_server`, `deployment_provider_account`, `sso_config`,
  `apikey`)? Which existing production or spec file defines the classification?
- **Q5** Does `operational_storage/errors.py` or `maintenance/errors.py` already
  provide a suitable base and code catalogue? Not read here.

Global status is unchanged: exclusion, old launcher, mappings, P3–P8, existing
sidecars, durable journal evidence, B1 and adoption all remain open. A1 admits
nothing for apply.
