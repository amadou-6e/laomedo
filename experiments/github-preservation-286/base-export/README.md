# R1 phase B: bounded rootfs export from one owned, never-started container

The current test profile pins the installed, signature-verified Docker Desktop
29.10.1 client and engine. The export and receipts below describe the earlier
27.3.1 run. The same image and container checks apply to the current profile.
Docker 29 can omit the image's optional `Volumes` key, so the image projections
use a map lookup that treats absence as no declared volumes.

**Status: source reviewed at d1703e74; typed-ID correction recheck pending. The complete export workflow has
NOT been executed.** The author wrote this source only. At initial author handoff nothing was run,
imported, tested or formatted, and no Docker command was issued. Writing or
reviewing this source grants no resource use. The coordinator inspects, tests
and reviews it, and authorizes any invocation separately.

**Scope:** R1B acquisition only. One local workflow over the Docker named pipe:
1. requalify the client, the engine and the image;
2. create **one** owned container that is never started;
3. inspect it;
4. stream `docker export` into one new tar file, with its SHA-256 and size;
5. remove the proven owned ID;
6. write one terminal receipt.

**Out of scope:**
- No pull, start, run, exec, build or network operation beyond the local pipe.
- No archive parsing, extraction or execution; no tar tool or OCI/ELF parser.
- No BaseView invocation; `native-catalog` BaseView is unchanged.
- No M6 allowance, runtime closure, preservation orchestration, collector or
  `ManifestPreparer`.
- No command-line interface and no `__main__`.

**Hold after the first export:** archive and M6 evidence review (PAX/GNU
entries, devices, whiteouts, injected paths) under the existing strict BaseView,
as a separately scoped, read-only stage. An export is evidence for review, not
acceptance.

## Modules (classes only; `settings.py` holds constants only)

| File | Contents |
|---|---|
| `settings.py` | Fixed public facts from R0 and Phase A: the reference, image ID, ordered diff IDs, client hash, pipe endpoint, engine version, store and architecture. Also container flags, timeouts, byte bounds and patterns. Nothing is configurable from the environment. |
| `errors.py` | `BaseExportFailure`: stable `code` `base_export_failed`, one fixed `reason` from a closed set, never transport text. |
| `models.py` | Strict, frozen Pydantic records: `ExportBinding` (trusted injected facts), `EngineFacts`, `ImageFacts`, `ContainerFacts` (fixed-template projections) and `ExportReceipt` (terminal). |
| `export.py` | `OutputPump`, `ArchiveSink` (writes and hashes the same chunks), `DockerClient` and `BaseExport`, below. |
| `tests/test_export.py` | Fake `Popen` and synthetic files in a temporary directory only. No Docker, network or real client. |

## `ExportBinding` (trusted input, validated at construction)

- **The only caller-supplied field:** `client_path`, an absolute path to the
  qualified `docker.exe`. It is trusted operator input, but its hash is fixed.
- **Fields fixed to `settings` values** (`Literal` or an exact-equality
  validator): the client SHA-256, the `npipe:////./pipe/docker_engine` host, the
  reference, the image ID (the root digest, as the containerd-store rule
  requires), the ordered R0 diff IDs, and the pinned server version in settings.
- **No proxy values are accepted from the caller.** The known default proxy sets
  are fixed inside the reviewed Phase A template (CE1).
- No ID or store rule is chosen at run time.

## `DockerClient`

- **`__init__(binding, config_directory, temporary_directory, popen, clock)`:**
  stores its inputs only, with no I/O.
- **`argv(arguments)`:**
  `[client_path, "--config", <owned empty dir>, "--host", <pipe>, *arguments]`.
  It uses a fixed argument vector with no shell. No default config, context or
  `DOCKER_*` variable is used.
- **`environment()`:** a new mapping.
  - On Windows it reads only `SYSTEMROOT` and `WINDIR`, each by name, and
    requires each to match a drive-path pattern. `TEMP` and `TMP` point to the
    owned temporary directory (`TMPDIR` on POSIX).
  - It never enumerates or copies the parent environment, so there is no
    `HOME`, profile, `PATH`, authentication, proxy or context variable.
- **`capture(arguments, timeout, limit) -> (code, bytes)`** and
  **`stream(arguments, timeout, limit, handle) -> (code, size, sha256)`** both
  go through `_execute`:
  - `Popen` runs with `stdin=DEVNULL`, `stdout=PIPE`, `stderr=DEVNULL` (stderr
    is never read), `shell=False`, `close_fds=True`, `cwd=<owned tmp>`, and
    `CREATE_NO_WINDOW` on Windows.
  - An `OutputPump` thread reads 1 MiB chunks and stops at the first byte beyond
    `limit`. It passes each chunk to a consumer: an in-memory buffer, or an
    `ArchiveSink`. The caller waits only with finite deadlines and never joins
    the thread.
  - **Completion requires an explicit end of stream (`eof`)** (CE3).
    - Any exception in the pump marks it `failed`, not only `OSError` or
      `ValueError`. So does a non-`bytes` read result.
    - A pump without `eof` is never treated as complete.
  - **`ArchiveSink` writes all or refuses.** It loops on `handle.write`,
    requiring an integer in `1..remaining`; anything else is a write failure.
    It updates the SHA-256 only **after** the whole chunk is written, so
    unwritten bytes are never hashed.
  - **On timeout, overflow or a read or write failure,** it kills **only** the
    owned CLI process, then waits up to 5 s for that process to exit. It then
    waits up to 5 s more for the pump to finish.
    - If the pump finished, it raises the fixed `docker_timeout`,
      `docker_output_too_large` or `docker_output_failed`.
    - If the pump did not finish, it raises `stream_unconfirmed`, and the
      partial file is never treated as stable or verified.
    - Kill and wait errors are suppressed, so the result is always the fixed
      code.
  - The daemon may keep working after the client is killed. No rollback is
    claimed.

## `BaseExport`

- **`__init__(binding, workspace, popen=…, clock=…, identifier=uuid.uuid4)`:**
  no I/O. It derives the name `base-export-<uuid hex>`.
- **`run() -> ExportReceipt`:** the single, explicit invocation. It never
  retries.

  0. **`_prepare_workspace`.**
     - A relative workspace refuses with `workspace_unsafe` before any
       filesystem call; the current directory is never used implicitly (CE4).
       Child paths are built with `Path(...)` constructors.
     - The workspace must **not** exist. Its parent must be an existing real
       directory, and no component may be a symlink or junction.
     - It creates the workspace exclusively, with `docker-config/` (empty) and
       `tmp/`.
     - It writes the immutable `scope.json` marker exclusively, *before* any
       Docker call.
     - Any failure raises `BaseExportFailure` with **no Docker effect**. An
       existing workspace or marker is never touched.
  1. **`_verify_client`:** rehashes `client_path` in chunks and compares it
     with the binding (`client_unbound`). The executable is launched afterwards
     by path, so a same-user swap between hash and launch is a residual risk,
     not something this guards against.
  2. **`_verify_engine`:** `info --format ENGINE_TEMPLATE`. The template is the
     exact reviewed and executed Phase A `infoTemplate`, held in `settings.py`
     (CE1). It requires all of these, or refuses with `engine_unqualified`:
     - the pinned server version, OS `linux`, architecture `x86_64` and storage
       driver `overlayfs`;
     - `docker_desktop` true;
     - `containerd_snapshotter` true. This is a boolean predicate over
       `DriverStatus`; the raw pairs are never output.
     - `http_proxy_known`, `https_proxy_known` and `no_proxy_known` all true.
       These use the template's fixed sets of known Docker Desktop defaults, or
       empty; no proxy value is ever output.
     - `mirror_present` false.
  3. **`_verify_image`:**
     `image inspect --format IMAGE_TEMPLATE <reference>`. The template is the
     exact Phase A `inspectTemplate`. It requires all of these, or refuses with
     `image_unbound`:
     - the exact `Id`;
     - `linux`/`amd64`;
     - the exact ordered `diff_ids`;
     - `volumes_present` false;
     - `pinned_digest_present` true.

     Membership is true only if a `RepoDigests` entry equals one of the three
     fixed public spellings, `python@…`, `library/python@…` or
     `docker.io/library/python@…`. It is not a digest-only match, and the list
     is never output.
  4. **`_create`:** exactly one create:
     ```
     create --platform linux/amd64 --pull never --network none --read-only
            --user 65532:65532 --cap-drop ALL --security-opt no-new-privileges
            --entrypoint /nonexistent --name <name>
            --label laomedo.base-export=<name> <reference>
     ```
     There are no volumes, tmpfs, mounts, ports, interactive flag or environment
     arguments.
     - The output must be exactly 64 lowercase hex characters plus a newline.
     - Anything else, including a timeout or non-zero exit, gives
       `create_unresolved`. The generated name is kept in the receipt, and
       **nothing is removed, inspected or retried**, since a container may
       exist.
  5. **`_inspect_owned`:** `container inspect --format <fixed template> <returned ID>`.
     - **Ownership:** `Id` equals the returned ID, `Name` equals `/<name>`, and
       the own label equals the name (a template `eq` boolean, so no other label
       is output). If ownership is not proven, the result is `container_unowned`
       and the container is **left as an unresolved candidate**.
     - **Hardening** (`container_unhardened`):
       - image equal to the root ID;
       - state `created`, not running, and a never-started `StartedAt` of
         `0001-01-01T00:00:00Z`;
       - network `none`;
       - mounts, binds, tmpfs, port bindings, devices and `CapAdd` all absent.
         Each is a `{{if X}}true{{else}}false{{end}}` predicate, so a null or
         empty collection is safe (CE5); a `len` is never taken of a possibly
         null value. The own label also uses a guarded `if`.
       - not privileged, a read-only root filesystem and user `65532:65532`;
       - `CapDrop` `["ALL"]`, `SecurityOpt` `["no-new-privileges"]` and entry
         point `["/nonexistent"]`.

       No environment, labels, command or history are output.
  6. **`_export`:** `export <ID>` streams to `rootfs.tar.partial`, created
     exclusively.
     - The bound is 1 GiB within 180 s. This is a ceiling, not acceptance; the
       rootfs size has not been observed.
     - Only exit 0 with a complete stream and a size above 0 counts. The file is
       then flushed, fsynced and renamed to `rootfs.tar`. The name must not
       already exist; Windows `os.rename` refuses an existing target.
     - On any failure the `.partial` file stays as evidence of an incomplete
       export, and the reason is `export_failed` or the transport code.
  7. **`_cleanup`** (always, in `finally`):
     - It runs `rm <ID>` **only** for a proven owned ID: no force, because the
       container never started, with a 30 s limit.
     - Exit 0 with output equal to the ID gives `removed`; anything else gives
       `remove_failed`. Any exception during removal also gives
       `remove_failed`; `_cleanup` never raises.
     - **Run outcome (CE2):** acquisition succeeds only with `removed`.
       - If removal fails and no earlier failure exists, the run is `failed`
         with reason `cleanup_failed`.
       - An earlier failure reason is always kept.
       - A complete archive's hash and size are still recorded accurately,
         independent of cleanup, but the run is not labelled successful.
     - An unproven candidate gives `unresolved_candidate`; nothing created gives
       `not_created`. A cleanup failure never replaces the original failure.
     - It never removes the image or cache, and never enumerates containers.
       Absence after removal is not separately verified.
  8. **`_write_receipt`:** `receipt.json` is written exclusively, last. If the
     write fails, `receipt_write_failed` is raised, so success is never
     reported.

  An exception outside `Exception` (for example `KeyboardInterrupt`) still runs
  cleanup in `finally` and then propagates, with no receipt written.

## `ExportReceipt` (persisted)

It holds:
- the outcome (`exported` or `failed`) with its fixed reason;
- the generated container name, the returned ID if well-formed, and the
  `container_owned` flag;
- `engine_qualified`, `image_bound` and `container_hardened`;
- the archive SHA-256 and size, with `archive_complete`;
- the cleanup outcome;
- the bound client hash, reference and image ID.

It holds **no** host path, environment value, daemon JSON, label, stderr or
container configuration.

**Model rules (impossible shapes refuse):**
- `reason` must be a registered `BaseExportFailure` reason.
- `exported` requires no reason, a qualified engine, a bound image, the
  container ID, ownership, hardening, a complete archive (hash and size) and
  `cleanup: removed`.
- `failed` requires a reason. It may carry a complete archive.
- The archive fields are all-or-none: `archive_complete` if and only if both
  the hash and size are present.
- A complete archive requires a hardened, owned container with an ID.
- Hardened implies owned; owned implies an ID; a bound image implies a
  qualified engine.
- `removed` or `remove_failed` implies owned. `unresolved_candidate` implies
  not owned. `not_created` implies no ID.
- `cleanup_failed` implies `remove_failed` and a complete archive.

## Limits and gaps (not claimed away)

- **Trust roots:** the Docker client, Docker Desktop, the daemon and its proxy
  are trusted host components. Nothing proves whether bytes came from the
  cache or the network.
- **Templates:** the engine and image templates are the exact reviewed and
  executed Phase A templates. The **container** template has been checked only against the fixed engine
  in the differential probe below: its `StartedAt` zero value, `.Image` as the root ID, and
  null-collection behaviour are this author's reading of Docker 27.3.1. Fakes
  do not prove Go template behaviour (CE5). A real mismatch refuses and holds;
  checks are never weakened to pass.
- **Same-user adversary:** the workspace and link checks assume a non-malicious
  same-user host. Nothing is claimed against a malicious same-user process
  (CE4).
- **Unresolved containers:** an ambiguous create or unproven ownership can leave
  an owned candidate for later qualified recovery. That is an explicit gap.
- **Not done here:** no archive content is checked, and M6, G3 and G8 stay open.

Run the tests from this directory with
`python -m unittest discover -s tests -t .`. They are synthetic only and not
acceptance.

## Coordinator checkpoint

The correction batch preserves the exact Phase A engine/image templates, marks
cleanup failures as failed runs without discarding completed archive facts, and
requires explicit EOF and full writes. The coordinator corrected the fake short
writer's final-chunk behavior; production stream checks were preserved.

All 19 fake-only tests pass with no skips (1.160 s). Pinned Black 26.10.1 format
and no-cache check pass on six owned Python files; diff checks pass. These are
supporting checks only. Full source review covers d1703e74; the subsequent typed-ID correction is **recheck pending**. No export, container execution or archive parsing has run.
## Real template qualification and correction

Review `0fe80b8c` approves the complete source/design/security through `d1703e74`,
plus A1/M1/D1/L1/T1. G1/E1/R1 document coverage remains incomplete. The subsequent
container-template correction needs a focused recheck.

The first real workflow refused at container inspection before export. Minimal
fixed checks proved ID, name, label, pinned image and created/not-running state;
the coordinator then removed that candidate. A second bounded, never-started
candidate compared the original `.Id` spelling with `.ID`: the original template
failed, while the typed spelling validated ownership and every hardening predicate.
That candidate was also removed. No predicate was weakened and no container ran.
The maintained container template now uses `.ID`; engine/image templates stay
unchanged. Evidence: `evidence-20261206-template.json`.

Matching Moby v27.3.1 `api/types/types.go` declares the Go field `ID` with JSON
name `Id`. Docker CLI v27.3.1 `cli/command/inspect/inspector.go` first renders the
typed value and, on failure, tries raw JSON with missing-key errors. HostConfig
`Tmpfs` is omitted when empty. These public source observations explain the
failure path; the exact stderr text was not collected. They are not local binary
attestation. The complete export and mandatory M6/archive review remain undone.
### Exception outcome contract (E1 corrections, recheck pending)

`BaseExportFailure` is one acquisition-failure category with a stable machine code
and closed reason, not a rollback promise. `workspace_*` from `BaseExport.run`
precedes all Docker calls, although owned workspace files may exist. A failed
receipt construction/write can follow a completed archive and container cleanup.
Transport failures can leave daemon work unconfirmed; only the terminal receipt
and separately recorded ownership/cleanup facts establish effects. Normal run
failures are returned as receipts; preparation or receipt failures can raise.
Do not infer absence of effects from the exception alone and do not replay a scope.

The transport stop boundary suppresses implicit context in standard tracebacks;
Python may still retain the original exception internally as `__context__`.
Raw exception objects/tracebacks are not the public record. The closed reason is
recorded instead. One exception is retained because callers handle one failed or
unconfirmed acquisition category and use the explicit reason/receipt for outcomes;
there are no distinct subclass-based catch paths. This addresses E1-Q1 without
adding parallel classifications.
Coordinator verification of these E1/R1 corrections: all 20 fake-only tests pass
with no skips (1.160 s), including the timeout context-suppression case. Black
26.10.1 format and no-cache check pass on all six owned Python files. Source
corrections remain recheck pending; no further live invocation has run.

## Completed real export (recorded evidence review pending)

The fresh scope at source `90098020` completed the full R1B acquisition workflow:
engine/image qualification, hardened never-started ownership proof, export and
owned removal all passed. The archive is 125,586,944 bytes with SHA-256
`5a6ec7135ddab8298eca6bcb370b4304d03591415c705afa41872d9ef53ad10e`.
The coordinator independently rehashed and sized the saved regular file; both
match the source receipt. Evidence: `evidence-20261206-export.json`.

Focused review `413e3c9d` approves source through `90098020`, resolving E1-1,
E1-2 and R1-1; E1-Q1 is closed. All eight selected standards are now covered.
That source review does not cover this subsequent actual result. No archive
parsing or extraction has run, and the M6/archive-evidence hold remains in place.
The receipt reports owned removal; absence was not independently checked.
## Read-only archive observations (evidence review pending)

The approved observer (f662ddd5) and exclusive-record caller (36a9e535) ran
once with the bound public archive. The unchanged strict BaseView refused it
with base_injected_path_unexplained; that refusal is retained. The diagnostic
header pass finished: 6,581 entries (5,045 regular files, 706 directories,
828 symlinks and two hardlinks), no other types or sparse members, three members
with extended headers. Only path and linkpath PAX keys were reported, two
occurrences each; no unknown keys were reported. This is not structural acceptance.

Each of the ten predeclared candidate paths matched exactly once. .dockerenv,
dev/console, etc/hosts, etc/hostname and etc/resolv.conf were empty regular
files; dev/pts, dev/shm, proc and sys were directories; etc/mtab was a
symlink whose target matched /proc/mounts. Exact-name occurrence matching does
not prove absence of differently spelled paths. No file contents, PAX values,
unknown names or arbitrary link targets were printed. Evidence:
evidence-20261206-archive-observation.json.

No new allowance, parser change, rootfs/runtime acceptance or native execution
follows. M6 and the PAX/link-interpretation gate remain open for independent
review and a separately proposed source change. Existing records are immutable.
## Public PAX metadata and interpretation

Review 1db30547 approved the first archive observation as recorded. Review
9940adda approved the corrected bounded metadata observer; its actual run found
all twelve fixed candidate/parent paths once. The parents dev and etc were
root-owned directories. Candidate modes were 0755 except the 0777 etc/mtab link;
all numeric owners were zero. These observations are not acceptance predicates.

The three extension members exceeded that observer's ASCII output filter. A
separate read-only coordinator inspection retained only ASCII-escaped public
names/targets, not contents. They are the NetLock Hungarian certificate filename
and its two links; four Unicode letters occur in the name, with no control
characters. This later inspection was not independently pre-reviewed. Safe
combined evidence: evidence-20261206-pax-metadata.json. No parser allowance or
runtime acceptance follows. Existing ASCII-only path and extension refusal remain.

The SHA-bound public image config lacks WorkingDir. Matching Docker CLI source
uses an empty default and projects it into the container config; matching Moby
merge source inherits the image value when empty, and SetupWorkingDirectory
returns immediately for an empty value. Effective empty is a source-based
inference under the qualified engine, not a live container-config observation.
