# R1 phase B: bounded rootfs export from one owned, never-started container

**Status: fully unreviewed source. Review is pending, and the real workflow has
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

- **Caller-supplied fields:** `client_path` (an absolute path to the qualified
  `docker.exe`), plus `http_proxy`, `https_proxy` and `no_proxy`. The proxy
  values are the qualified Docker Desktop internal defaults.
  - They are compared **inside the Go template** with `eq`, so their values are
    never read back.
  - They must be supplied from the Phase A qualification. I did not have the
    Phase A source, and I don't guess them.
- **Fields fixed to `settings` values** (`Literal` or an exact-equality
  validator): the client SHA-256, the `npipe:////./pipe/docker_engine` host, the
  reference, the image ID (the root digest, as the containerd-store rule
  requires), the ordered R0 diff IDs, server version `27.3.1`, engine OS
  `linux`, architecture `x86_64`, driver `overlayfs`, and driver type
  `io.containerd.snapshotter.v1`.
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
  - An `OutputPump` thread reads 1 MiB chunks, stops at the first byte beyond
    `limit`, and passes each chunk to a consumer: an in-memory buffer, or the
    file plus SHA-256. The caller waits only with finite deadlines and never
    joins the thread.
  - On timeout, overflow or a read or write failure, it kills **only** the owned
    CLI process and waits up to 5 s. It then raises the fixed `docker_timeout`,
    `docker_output_too_large` or `docker_output_failed`.
  - The daemon may keep working after the client is killed. No rollback is
    claimed.

## `BaseExport`

- **`__init__(binding, workspace, popen=…, clock=…, identifier=uuid.uuid4)`:**
  no I/O. It derives the name `base-export-<uuid hex>`.
- **`run() -> ExportReceipt`:** the single, explicit invocation. It never
  retries.

  0. **`_prepare_workspace`.**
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
  2. **`_verify_engine`:** `info --format <fixed template>`. It requires all of
     these, or refuses with `engine_unqualified`:
     - the exact version, OS type, architecture and driver;
     - a driver-type entry;
     - all three proxy `eq` checks true;
     - zero mirrors.
  3. **`_verify_image`:** `image inspect --format <fixed template> <reference>`.
     It requires the exact `Id`, `linux`/`amd64`, the exact ordered `RootFS.Layers`,
     zero `Config.Volumes`, and digest membership as a **boolean only** (or
     refuses with `image_unbound`).
     - Membership compares the digest after `@` in each `RepoDigests` entry,
       inside the template, so the list itself is never output. The repository
       part is not compared there; the exact reference is the inspect argument.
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
       - mounts, binds, tmpfs, port bindings and devices all absent; `CapAdd`
         empty;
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
       `remove_failed`. A complete export whose removal then fails stays
       `exported`, with `cleanup: remove_failed`; the owned container then
       needs qualified recovery.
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

## Limits and gaps (not claimed away)

- **Trust roots:** the Docker client, Docker Desktop, the daemon and its proxy
  are trusted host components. Nothing proves whether bytes came from the
  cache or the network.
- **Unverified template details:** the exact inspect fields (`DriverStatus`,
  `x86_64`, `overlayfs`, the `StartedAt` zero value, `.Image` as the root ID)
  are this author's reading of Docker 27.3.1 output. They must be reconciled
  with the reviewed Phase A templates before any run. A mismatch fails closed.
- **Unresolved containers:** an ambiguous create or unproven ownership can leave
  an owned candidate for later qualified recovery. That is an explicit gap.
- **Not done here:** no archive content is checked, and M6, G3 and G8 stay open.

Run the tests from this directory with
`python -m unittest discover -s tests -t .`. They are synthetic only and not
acceptance.

## Coordinator checkpoint

The coordinator ran all 12 fake-only unit tests: PASS, no skips. Black 26.10.1
format and no-cache check pass on six owned Python files. No real Docker
workflow ran. Source remains **fully unreviewed — reviewer pending**.
Before independent source review, the coordinator identified required corrections
to preserve exact Phase A qualification predicates, represent cleanup failure
as a failed run, and harden stream completion/short-write handling. These gaps
remain open in this initial checkpoint; passing fixtures do not settle them.
