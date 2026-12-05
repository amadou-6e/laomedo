# Q3 design: pinned native catalog artifact and acceptance harness (#286)

**Status:** design only, final correction before independent review. No code,
harness, build or run. Fully unreviewed, reviewer pending. Independent design
approval and a source-inspector review of the harness must both precede any
build or run. B1 and Q4 are unanswered. No production activation, loader,
caller, CLI, helper publicization or journal change.

**Pinned:** native `fec71dca`, production `3e8f26cc`, specs `18209a4c`.

**Read** (catalog-context copies):
- **In full:** `AGENTS.md`, `sources.json`, `canonical-contract.md`, production
  docker `README.md`; native `alembic/env.py`, `database/factory.py`,
  `services/manager.py`, `settings/service.py`; lfx `settings/service.py`,
  `settings/factory.py`, `settings/utils.py`, `config_discovery.py`,
  `utils/version.py`
- **Ranges:** native `database/utils.py` 1–76, `database/service.py` 255–304,
  555–689 and 780–839, `deps.py` 38–62 and 140–179; lfx `manager.py` 120–484,
  `settings/base.py` 60–174, `groups/paths.py` 50–73, `groups/database.py`
  86–157
- **Grep only:** lfx `settings/auth.py`, lfx `deps.py`, both Dockerfiles

**Not read:** native `migration.get_current_alembic_heads`, lfx
`services/database/*`, `lfx.log`, anything original or installed.

## 1. Native bootstrap path (source facts)

- **Getters.** Native `get_db_service()` (`deps.py` 153–155) calls
  `get_service(DATABASE_SERVICE, DatabaseServiceFactory())`.
  The first call registers `ServiceManager.get_factories()` (native re-exports
  lfx's), which imports fixed `lfx.services.<ServiceType>.factory` modules and
  **suppresses import failures**; without an lfx database factory the native
  default registers. lfx `get_db_service()`, used by migration `session_scope`,
  returns a `NoopDatabaseService` when resolution fails.
- **Asserted before `initialize_database()`:** exact type
  `langflow.services.database.service.DatabaseService`; lfx `get_db_service()`
  returns that same object; `database_url` is
  `sqlite+aiosqlite:////run/fc/db/langflow.db`; `config_dir` is `/run/fc/config`.
- **Settings.** `SettingsService.initialize()` (always via its factory, never a
  plugin) runs `Settings()`, then `AuthSettings(CONFIG_DIR=…)`.
  - `Settings` reads only `LANGFLOW_*` environment variables through
    `CustomSource(EnvSettingsSource)`: no dotenv, no secrets dir.
  - `config_dir` comes from `LANGFLOW_CONFIG_DIR`, else platformdirs under
    `HOME`.
  - `database_url` comes from `os.getenv("LANGFLOW_DATABASE_URL")`, else the
    package directory or a **copy of `./langflow.db`**.
  - `lfx.utils.version` is a side-effect-free stub.
  - The default `sqlite_pragmas` set `journal_mode=WAL`.
- **Keys.** `AuthSettings` writes `secret_key` and RSA PEM files into
  `CONFIG_DIR`, with 0600/0644 permissions; chmod failure is only logged. These
  fresh keys exist only in tmpfs and are never read, printed, exported or
  reused. No host or existing credential is present.
- **Plugins.** `discover_plugins` loads `lfx.services` entry points,
  decorator registrations, and `lfx.toml`/`pyproject.toml` from `config_dir`,
  falling back to CWD.
- **Alembic.** `env.py` takes its engine target from `sqlalchemy.url`. With no config file,
  `fileConfig` is skipped. `target_metadata = SQLModel.metadata`, and SQLite
  uses `BEGIN EXCLUSIVE`.
- **`initialize_database()`:** metadata `create` (skipping `OperationalError`),
  `check_schema_health`, `run_migrations` (`ensure_version`, `upgrade head`,
  `check`, possibly another `upgrade`, then a second `check`). Swallow paths:
  "already exists" text; "Can't locate revision" or overlap errors, which drop
  `alembic_version`; logged PRAGMA failures. No `fix`, downgrade or recovery.

## 2. Owned layout (exp only, class-only modules; README first)

`experiments/github-preservation-286/native-catalog/`: `README.md` (first);
`catalog/models.py` (`CatalogCandidate`, `SealedCatalog`, `BindingManifest`);
`catalog/settings.py` (fixed paths, head, budgets, expected entry points);
`catalog/bootstrap.py` (`NativeCatalogBootstrap`), `catalog/variants.py`
(`CatalogVariantDriver`), both in container; `catalog/coordinator.py`
(`CatalogCoordinator`, host); `Dockerfile.catalog`; `tests/` (pure tests).

## 3. Images and bindings (reproducibility, not authentication)

- **Native base.** The production `Dockerfile.native` build from a clean
  `fec71dca` export plus its `--require-hashes` lock export, identified by the
  local image ID. The tag is a label only. Reuse an existing image only if its
  recorded inputs match; otherwise make a scoped clean build.
- **Derived image** (`Dockerfile.catalog`): `FROM` that image ID, adding only
  the tracked `catalog/` source and, for variants, a wheel of the reviewed
  inspection core built from a clean tracked export. The build context is assembled from tracked files with a hash manifest: no
  `.local`, `.env`, host state or live bind mounts.
- **Executed-source binding.** After bootstrap, hash loaded modules by
  package-relative path (no absolute paths exported). `langflow/`, `lfx/`, the
  native sdk (if loaded) and `alembic/versions/*` match the native Git export
  manifest. Third-party packages (alembic, sqlalchemy, sqlmodel, aiosqlite, …)
  match installed `RECORD` hashes, with each distribution/version in the
  hash-pinned requirements. Harness and core files match the derived-image
  manifest. Anything else, or a generated native file without an explicit
  source-bound mapping, refuses.
  Standard-library modules belong to the digest-pinned Python base/runtime,
  not the native Git export or dependency requirements. Unclassified files refuse.
- **Entry points.** The `lfx.services` entry-point list must equal the reviewed
  expected set (expected: empty).

## 4. Container contract

- **Isolation:** `--network none`, `--read-only`, user `65532:65532`,
  `--cap-drop ALL`, `no-new-privileges`; no ports, mounts, socket or shared
  state; one fresh `--tmpfs /run/fc`.
- **Environment:** exactly `LANGFLOW_CONFIG_DIR=/run/fc/config`,
  `LANGFLOW_DATABASE_URL=sqlite:////run/fc/db/langflow.db`,
  `LANGFLOW_ALEMBIC_LOG_TO_STDOUT=false`, `HOME=/run/fc/home`, `PATH`,
  `PYTHONDONTWRITEBYTECODE=1`. Working directory: empty `/run/fc/cwd`. The
  alembic log stays in tmpfs.
- **Output.** Before any native import, `sys.stdout`/`stderr` and logging go to
  bounded tmpfs capture; one bounded JSON document is written to the saved
  original stdout descriptor. Failures report fixed phase codes only (no
  messages, logs, keys, database bytes or rows). Unparseable or oversized output
  means no candidate.
- **Budgets** (exp harness only): wall clock and output bytes. No retry or replay.

## 5. Candidate checks (`NativeCatalogBootstrap`)

1. Environment, plugin and entry-point preconditions, and the §1 identity
   assertions.
2. `initialize_database()` returned. A capture handler installed before service
   construction saw no swallow-path record. **Limit:** this covers only logged
   paths; checks 3–5 are the structural proof.
3. `alembic_version` is exactly `[('386662af02e9',)]`. A second, independent
   `alembic check` shows no diffs.
4. Every `SQLModel.metadata` table exists; others are recorded. Integrity is
   `ok` and the foreign-key check is empty. Internal objects follow the reviewed
   rules: exact autoindex name, parent and SQL `NULL`; `sqlite_sequence` exactly
   when an `AUTOINCREMENT` table exists; any other `sqlite_*` object refuses.
5. After service teardown, record `-wal`/`-shm`/`-journal` presence, sizes and
   header bytes 18/19 (never removing anything), export over one stdlib
   `mode=ro` connection, then record the sidecars again.

**Fields:** `objects` `(type, name, tbl_name, sql)` with SQL outer-stripped
only; ordered `foreign_keys`; `autoincrement_tables`; counts; sidecar
observations; binding hashes; runtime versions; check results.

**Counts.** Migrations may seed non-secret rows. Populated tables other than
`alembic_version` are listed as `seeded_tables` and need an explicit scoped
classification (the Q4 gate). Their rows are never exported. Counts do not show
that secrets are absent. Bootstrap creates no personal user, and its keys stay
in tmpfs.

## 6. Sealing (`CatalogCoordinator`, host)

The coordinator runs two independent fresh containers from one derived image
ID. It accepts a candidate only on exit 0 within budget, valid JSON and every
check passed. It requires byte-equal `objects`, `foreign_keys`,
`autoincrement_tables`, `seeded_tables`, journal-mode header, counts and sidecar
observations, verifies the §3 bindings, and only then seals
`catalog-artifact.json` with `complete: true`.

A missing, partial, timed-out, mismatched or ambiguous result means no artifact,
and no replay.

**Ownership.** A later, separately reviewed production loader merges the artifact
with `OPERATIONAL_TABLES` / `IDENTITY_TABLES`, with `classified_tables` empty
until Q4. `OperationalSchema` stays the sole owner of operations DDL.

## 7. Variants (`CatalogVariantDriver`, fresh container each)

The **previously sealed, reviewed** artifact is injected as bounded stdin JSON;
no database or secret is mounted. Bootstrap as in §5, and require baseline
fields byte-equal to the sealed artifact (drift refuses, never adopted). After a
verified cold teardown, classify sidecars (present or unknown ones stop the run
before SQLite opens the copy), copy the database within tmpfs, mutate it with
literal SQL, run the reviewed core with the sealed-artifact catalog, and emit
only a refusal code or admitted counts.

**Mutations:** extra objects, altered DDL, version-row variants, a corrupted
page, dangling and incoming foreign keys on listed edges, populated
`auth_settings`, a populated unsupported table, populated store tables with
empty classification.

Linux acceptance of populated-store admission stays gated until Q4. Pure
classification tests stay in production. Nothing shows that worker data flows
are safe.

## 8. Limits and remaining specifics

- **Scope:** fresh Linux-image installations only. Windows or native-runtime
  equivalence and older or upgraded histories each need their own reviewed
  evidence. An equal head is not proof of migrated DDL.
- **Remaining agent-owned reads:** `migration.get_current_alembic_heads` and
  `lfx.log` handler setup order. Coordinator checked the pinned Git tree:
  `src/lfx/src/lfx/services/database/factory.py` is absent, so it cannot pre-empt
  the native fallback; the actual service-identity assertion is still required.
- **Not executed:** no build, Docker, native import, SQLite, migration, network
  or credential action; nothing compared.
