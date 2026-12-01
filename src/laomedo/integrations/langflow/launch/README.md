# Maintained local application launch

Both launch modes first call the operational-storage maintenance owner's read-only
`assert_startable`. Any pending-marker entry, malformed state, unreadable marker
or redirected ancestor refuses before validation, directory writes, readiness or
native import. Direct broker entry repeats the gate before environment setup;
`CatalogAppLauncher.run` and `admit_state` also protect direct trusted callers.
Startup never parses or clears maintenance state, including a completed journal.

`cli.py:main` parses explicit operator paths and selects one mode. Legacy
runner-config startup remains in `AppLauncher.environment` and `run`. Private
startup requires `--private-connections`, an immutable `--worker-image` and an
independent `--worker-lease-state`; it refuses a runner config and never falls
back to the unrestricted viewer. No startup submits an Agent, graph or grant.

`settings.py:Settings` is the canonical nonsecret launch record. Its mode
validation rejects conflicting options; `validate_paths` checks the selected
installation/private paths before effects. `to_config` projects absolute paths
for the broker's stdin record without copying credentials. Settings load only
constructor/CLI input, never dotenv, environment credentials or secret files.

`AppLauncher.private_environment` keeps OS/Docker client essentials and the four
existing configured-host Issue/PR endpoint/token-file variables. It derives
native profile settings and the activity path, excludes ambient provider/auth/
proxy/Python overrides and disables dotenv. `run_private` starts the matching
installed package in a fresh `python -I` child outside the checkout. It sends
only the typed launch record and waits for that exact child. The foreground
console delivers interrupts to both processes; the parent does not send a
second signal or kill a process tree. A timed-out shutdown remains unconfirmed.

`broker_cli.py:main` reads one bounded stdin record and reports safe startup
failures without reflecting submitted values. `broker.py:CatalogAppLauncher`
owns private mode: `admit_state` recognizes or initializes only the explicit
empty root, preserves the existing nonempty signing key and refuses other state;
`admit_activity` inspects existing activity storage read-only before any writer.
`run` checks the independent lease and pinned local image, then serves
`create_app` on the selected loopback port with access logging disabled.
`create_app` composes the existing `ProviderBrokerRuntime` and its separate
identity/operational stores. It never mounts native arbitrary-code execution.

The legacy viewer cannot embed a profile runtime. Saved credentials belong only
to the catalog broker, whose graph workers retain the existing isolated protocol.
Unknown/co-located history is refused and preserved; migration is separate
maintenance. Existing origin/marker/keys are never repaired or reassigned.
Recognized installations must retain a nonempty operations database as well as
their signing key. A missing/empty store refuses before native startup instead
of silently creating an empty replacement that hides existing flows/history.
Read-only table inventory also refuses a valid SQLite header with no operational
schema. Full canonical DDL admission still belongs to operational storage.

Configuration and unit checks support these boundaries. Installed-command native
checks use disposable profiles and synthetic credentials, an independent test
lease process and a real installed worker image. They do not establish private
GitHub/model acceptance or rendered frontend fidelity. A real frontend and live
account acceptance remain separate requirements.
