# Open the local app with Codex recovery configured

Use `laomedo-app` for a prepared native, single-user, loopback installation.
It replaces the hand-written environment/bootstrap block for Codex and binds
the app's recovery manager, Agent token file, registry and new-node runner URL
to the same trusted runner-service configuration. It does not install Langflow,
build the frontend, start Docker or provision provider login. The full first-use
launcher remains tracked in issue #204.

## Prepare the existing installation

Install Laomedo's `runner` extra in the app's Python environment, alongside
Langflow 1.12.3, matching `langflow-base`/`lfx` 1.12.3 and the matching built
Laomedo frontend. Keep the existing Langflow state directory to preserve saved
graphs and signing keys. Use a registry and runner state outside Git.

Docker must be available and the dedicated Codex login volume must already be
configured. Do not infer a valid login from a volume name. Normal runner startup
acquires the [registered Codex ACP image](../../../../docker/codex-acp/README.md):
when its tag is missing, the shared Docker runtime builds the checked-in recipe,
verifies it and records its immutable identity before execution. See
[image acquisition](../../../../docker/README.md) for existing-tag mismatch policy.
Start the existing independent supervisor in its own terminal:

```powershell
python -m laomedo.host.leases.service_cli serve --state C:/LocalRuntime/laomedo/lease
```

The supervisor must outlive the runner. It is not a child of runner recovery.
Keep it running until owned work has ended and cleanup is confirmed.

## Start the app

Create a private host file `C:/LocalRuntime/laomedo/runner-service.json`:

```json
{
  "provider": "codex",
  "state": "C:/LocalRuntime/laomedo/runner",
  "skill_store": "C:/LocalRuntime/laomedo/registry",
  "source": "C:/Work/my-project",
  "lease_service": "C:/LocalRuntime/laomedo/lease",
  "port": 8765
}
```

For an explicitly reviewed local rebuild of the registered ACP recipe, add
`image_id` with its full `sha256:` identity. The selected local tag must resolve
to that exact ID; a missing or mismatched explicit pin fails without a build.
Omitting `image_id` uses normal registered-image acquisition. Neither graph
fields nor browser requests can choose this identity.

From the prepared app environment, run one command (replace installation paths):

```powershell
laomedo-app --runner-config C:/LocalRuntime/laomedo/runner-service.json --frontend C:/LocalRuntime/laomedo/upstream-langflow/src/frontend/build --components C:/Work/laomedo/components --state C:/LocalRuntime/laomedo/langflow
```

The equivalent source entrypoint is
`python -m laomedo.integrations.langflow.launch.cli` with the same arguments.
The app binds to `127.0.0.1:7860`; `--port` changes the app port only. This command
explicitly selects the existing loopback auto-login mode. Do not expose it as a
hosted or multi-user installation.

The activity database defaults to `--state/activity.db`, separate for each app
installation. If the existing installation keeps activity elsewhere, supply
`--activity-db` with that existing private path to retain its history. The app
port must differ from the runner's configured port.

Open the app and graph. New Codex nodes use the configured runner port on
`127.0.0.1`. Existing graphs keep their saved Runner URL; for a graph migrated
from a container app, check it against this installation's local runner address.
The app reads the runner's existing `state/api-token` file; no token is printed,
copied into a graph or required on the command line.

## Recover and verify

If the configured runner is offline and Docker is ready, the connection notice
offers **Start local runner**. Click it once. After the API is online, use
**Refresh models** or the Model dropdown's Refresh control. Starting the API and
loading its model list do not submit an Agent task or run the graph. Only a real
model list establishes successful discovery; a process-start acknowledgement
does not. Startup failures and unknown listeners retain their existing safe
recovery behavior.

PR and Skill service configuration is separate. Successful Codex discovery does
not establish that those nodes can discover resources or execute operations.

Stop the foreground app with Ctrl+C. The managed runner retains its existing
independent lifetime; closing the app does not kill it or active work. This
increment does not provide an automated installation-wide stop command. Preserve
runtime data and shut down only known owned services after work is reconciled.

## Saved accounts and isolated graph execution

Use the explicit private mode for saved GitHub/provider connections. It runs the
catalog broker in a fresh filtered process; graph Python stays in network-free
workers. The ordinary runner-config app cannot host private credentials or embed
a profile runtime. A failed private startup never falls back to that app.

Install the matching Laomedo package and compiled frontend in the selected Python
environment. Private mode currently requires Windows and Python 3.11 or newer.
Set `$workerImage` to the verified immutable `sha256:` ID of the matching installed
graph worker. Keep the existing independent lease service running; startup only
checks readiness and does not create that service or pull/build an image.

```powershell
laomedo-app --private-connections --worker-image $workerImage --worker-lease-state C:/LocalRuntime/laomedo/lease --frontend C:/LocalRuntime/laomedo/upstream-langflow/src/frontend/build --components C:/Work/laomedo/components --state C:/LocalRuntime/laomedo/profiles --port 17867
```

Do not pass `--runner-config` in this mode. `--provider-source` may select a clean
source export admitted for Agents. `--activity-db` retains an explicit separate
activity store; otherwise it is `--state/activity.db`. Tokens are never command
arguments or copied into the launch record. Only the existing configured local
Issue/PR URLs and token-file paths survive environment filtering; their service
grants remain independent of saved-account approvals. Dotenv, ambient provider
keys, proxy settings and native auth overrides are excluded.

Use an explicitly selected empty root for a new installation, or its recognized
existing profile root with the same marker/origin and nonempty signing key. Keep
the port stable. Unknown populated state, a missing/empty existing key, unsafe
path overlap or an occupied port refuses startup. No identity, key or history is
reset. Recognized state also requires its existing nonempty operations database;
a missing/empty file or absent operational schema refuses rather than creating
an empty replacement. A
database that still mixes identity with flow/history rows requires a
separate reviewed preservation/cutover procedure; pointing at an empty replacement
does not preserve that history. Normal startup does not migrate it.

On Windows, run `laomedo-maintenance inspect-legacy --state <absolute-profile-root>`
to check whether an existing stopped installation matches the supported schema
before migration. It reads a rollback-mode database of up to 64 MiB with no
SQLite sidecars and reports catalog table counts or a fixed refusal code. It
leaves the installation files in place.

After shutting down the local app, run
`laomedo-maintenance prepare --state <absolute-profile-root> --operation <new-uuid>`
to make a verified backup and prepare both stores. Preparation creates the
pending maintenance marker, so managed startup stays blocked. Keep the
operation UUID and leave the installed database and private artifacts in place.
If the schema is refused after the backup, the backup and pending marker are
retained for inspection, and managed startup remains blocked. Use
`laomedo-maintenance abandon --state <absolute-profile-root> --operation <operation-uuid>`
to leave a preparation whose original database, marker and signing key still
match and whose cutover has not begun. This archives the pending marker and
keeps the recovery files. Use `inspect-legacy` first to check admission before
creating a pending operation.

Inspect a stopped, pending preservation operation with
`laomedo-maintenance status --state <absolute-profile-root> --operation <operation-uuid>`.
Use `check-release` instead of `status` to verify the recorded release intent,
both databases, and the current SQLite guard placements. The command reports
fixed status and phase values. Inspection takes the broker lock when present and
leaves the pending marker and all files in place.

If the first start stops after creating only `local-profiles.json`, before a
signing key exists, retry refuses that incomplete root. Keep it intact and confirm
the original application process has stopped. If it contains only that marker
and no identity, credential or history state, explicitly choose a new empty
`--state` directory for a fresh installation. Do not delete the marker or use
this procedure for a previously working installation or a root containing other
state; those require reviewed maintenance. Startup does not distinguish an
interrupted first launch from a missing key well enough to repair either safely.
A root with a signing key but no verified operations store also requires reviewed
maintenance; do not remove its key or create a replacement store.

Ctrl+C reaches the foreground parent and broker. The parent waits for its exact
child rather than signaling twice or killing a process tree. If shutdown cannot
be confirmed, it reports that the child is still stopping; it does not claim all
workers are cleaned up. The independent lease service must continue supervising
owned work. Startup and image readiness submit no graph or model task.
An unconfirmed shutdown can leave the broker running. Keep the independent lease
service running and confirm the exact application process has stopped before
restarting; a parent command's exit alone does not establish worker cleanup.
