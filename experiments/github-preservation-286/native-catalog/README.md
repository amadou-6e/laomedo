# Native catalog harness (Q3, exp only)

**Status:** in-progress source; fully unreviewed, reviewer pending. Pure fake
tests have run; no Docker, native import, SQLite bootstrap or build has run. Design
approval 8ab636f2 covers authoring only. Building or running requires the
coordinator's own source inspection and an independent source review first.
B1 and Q4 are unanswered. This is not a production loader, caller, CLI, journal
change or preservation authority.

Pinned inputs: native `fec71dca`, reviewed production core `fc216dd7`
(`maintenance/{models,inspection,settings,errors}.py`), design
`catalog-design/README.md`, review 8ab636f2 (CD-1..CD-6).

## Boundary

Collects the exact `sqlite_schema` + FK inventory of a **fresh Linux native
installation** produced by the pinned native `initialize_database()` inside a
fresh hardened container, and seals it only when two independent candidates and
the trusted build manifest agree. It never reads a personal installation, host
credentials or row values. A sealed artifact means "DDL collected", nothing
more: no Windows equivalence, no upgraded-history coverage, no secret absence,
no classification (seeded tables stay a Q4 gate).

## Modules and objects (class-only; `__init__.py` empty)

| File | Objects | Role |
|---|---|---|
| `catalog/settings.py` | constants | fixed paths, URLs, budgets, container flags, child environment |
| `catalog/errors.py` | `CatalogPhase`, `CatalogFailure` | fixed phase/code failure, no diagnostics |
| `catalog/models.py` | `FileDigest`, `FileSet`, `BuildManifest`, `SidecarObservation`, `ColdState`, `NativeReceipt`, `CatalogCandidate`, `CandidateEnvelope`, `SealedCatalog`, `VariantOutcome` | strict frozen records; reuse core `CatalogObject`, `CatalogForeignKey`, `TableCount`, `InspectionRefusal` |
| `catalog/native.py` | `NativeBootstrapChild` | **only** module importing native code; runs as a child process inside the container |
| `catalog/bootstrap.py` | `StdoutGuard`, `FileSetCollector`, `SchemaExporter`, `NativeCatalogBootstrap` | container parent: FD capture, child spawn, cold state, stdlib export, installed-file binding |
| `catalog/variants.py` | `CatalogVariantDriver` | container: sealed artifact on stdin, baseline equality, cold copy, one mutation, reviewed core |
| `catalog/coordinator.py` | `DockerCli`, `OwnedContainer`, `CatalogCoordinator` | host: owned hardened containers, candidate comparison, binding check, sealing |

### Call shapes (implemented)

- Container image entry (fixed): `python -E -s -c <BOOT> catalog.bootstrap` or
  `... catalog.variants <variant>`; `BOOT` inserts `/opt/native-catalog` into
  `sys.path` and runs the module. The parent spawns `... catalog.native` itself
  with an exact environment. Non-Linux or non-65532 execution refuses before any
  native import.
- Host: `python -m catalog.coordinator seal --image sha256:<id> --manifest
  <trusted.json> --output <artifact.json>` and `python -m catalog.coordinator
  variant --image sha256:<id> --manifest <trusted.json> --sealed
  <artifact.json> --variant <name>`. No shell, fixed `docker` argv, bounded
  output and timeouts, no retry or replay.

## Contracts

1. **Output (CD-3):** before any native or third-party import the parent
   `dup`s fd 1 to a saved descriptor and `dup2`s a tmpfs capture file over fds
   1/2. The single JSON envelope (candidate or fixed failure) is written only to
   the saved descriptor. The child's fds 1/2 are capture files; its receipt goes
   over an inherited pipe. Write volume is bounded by the tmpfs size, the
   coordinator's timeout and output limit; logs, keys, DB bytes and messages are
   never exported.
2. **Native child:** exact environment (no inherited variables, image `ENV`
   included) is set by the parent and re-validated by the child before native
   imports; `/run/fc/{db,config,home,cwd,capture}` are created fresh. It imports
   `lfx.log.logger` (which self-configures at CRITICAL on import), then calls the
   public `configure(log_level="DEBUG", log_env="container_json",
   output_file=<capture>, cache=False)` before any service exists. It verifies
   the entry-point set, obtains services through native getters, asserts exact
   `DatabaseService` type, lfx getter returns the same object, exact async URL
   `sqlite+aiosqlite:////run/fc/db/langflow.db` (CD-2: produced by native
   `_sanitize_database_url`; Alembic receives it and `env.py` runs its async
   loop; no sync conversion is invented) and config dir, then awaits native
   `initialize_database()` (metadata creation then migrations; no fix,
   downgrade or recovery). It then checks heads via native
   `get_current_alembic_heads`, an independent `alembic check`, and that every
   `SQLModel.metadata` table exists, scans its own capture for fixed swallow
   markers, and **exits**. Child exit (not best-effort teardown) is the
   cold-handle mechanism inside one fresh container; it proves nothing about
   host writers or personal preservation.
3. **Cold state (CD-4):** after child exit and before any stdlib open, record
   `-wal`/`-shm`/`-journal` presence/size and header bytes 18/19. A non-empty
   or unreadable WAL or any journal refuses; nothing is deleted. Sidecars are
   recorded again after the stdlib `mode=ro` export.
4. **Export:** `sqlite_schema` rows (outer-strip only, validated through core
   `CatalogObject`), ordered FK tuples, `integrity_check` = ok, empty
   `foreign_key_check`, version row exactly `386662af02e9`, AUTOINCREMENT
   tables, per-table counts and `seeded_tables` (populated tables other than
   `alembic_version`). Counts are never a secret-absence proof.
5. **Binding (CD-1):** after the last native/core operation, collect **every
   installed file** of every distribution (full `RECORD`, including resources,
   `alembic/versions`, dist-info and compiled files), every site-packages file
   not owned by a `RECORD` (reported as the `unowned` set), and the harness
   files. Paths are package-relative; symlinks, absolute or `..` paths, and
   files outside the root refuse. The host compares these sets exactly against
   an **independently supplied** `BuildManifest`; missing, extra, unmapped or
   mismatched files refuse. The stdlib is bound only by the digest-pinned base
   image ID that the coordinator verifies on the created container. Loaded
   modules are not used as proof. Provenance is reproducibility, not
   authentication.
6. **Containers:** exact image ID; `docker create` with `--network none
   --read-only --user 65532:65532 --cap-drop ALL --security-opt
   no-new-privileges --tmpfs /run/fc:<bounded>`, no ports, binds, volumes or
   socket, explicit environment; the created container is **inspected and
   verified before start**; only that owned container is removed. An ambiguous
   create/start/wait is reported and never retried.
7. **Sealing:** two candidates from two fresh containers must be byte-equal on
   objects, FKs, AUTOINCREMENT, counts, seeded tables, cold state, file sets,
   entry points and runtime versions, and match the manifest; then
   `SealedCatalog(complete=True)` is written. Otherwise nothing is written.
8. **Variants:** inject the previously sealed artifact over stdin; the fresh
   baseline must equal it before anything is copied; after a cold check the DB
   is copied within tmpfs, the copy is set to `journal_mode=DELETE` (copy only,
   so a read-only open needs no shared-memory file), one mutation is applied,
   and the reviewed core inspects the copy with `classified_tables` empty and
   production memberships. Implemented mutations: `baseline`, `extra_view`,
   `altered_ddl`, `version_wrong`, `version_extra`, `version_missing`,
   `corrupt_page` (CD-5: the only non-SQL mutation, one bounded byte write at a
   fixed offset in the copy). Only the code is emitted. When the sealed
   artifact has `seeded_tables`, `baseline` is reported `blocked_seeded`
   rather than waiving classification.

## Not implemented (explicit)

- Source inspection still requires streaming enforcement of the host output
  bound and refusal of success envelopes from nonzero container exits. No build
  or native execution is permitted before these corrections and source review.
- **Manifest preparation:** no tool here builds the trusted `BuildManifest`
  from clean exports, wheels and the build mapping for generated native files.
  No manifest or image exists; the coordinator refuses without one.
- **FK/auth/unsupported-table variants:** they need reviewed, edge-specific
  literal rows for columns not yet known; not authored, not waived.
- **Docker build:** `Dockerfile.catalog` is a definition only; the hash-pinned
  core wheel requirements file and the clean build context are not assembled.
  The native base image installs `hatchling==1.27.0` without a hash; that
  build-only gap must be closed or explicitly accepted in the manifest review.
- Whether production `OPERATIONAL_TABLES`/`IDENTITY_TABLES` import cleanly with
  `--no-deps` inside the native image is unverified; a failure refuses.

## Tests

`tests/test_catalog.py` (pure, fakes only): strict models, binding
missing/extra/hash/traversal, candidate comparison and no-seal, failure
envelopes, exact Docker argv/hardening verification, owned cleanup and no
replay. They import the production core package and must run with it on the
path. The coordinator's initial run passes 44 tests with no skips; these are
fake-only checks, not container hardening, native bootstrap or private acceptance.
The author ran no checks.
