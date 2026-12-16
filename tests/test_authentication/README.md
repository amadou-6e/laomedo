# Authentication and private application checks

These tests protect local profile identity, private session/custody admission and
the catalog-only application boundary. Test state and credentials are synthetic;
no ordinary test signs into a real provider or changes a GitHub repository.

`test_broker_startup.py` and `support/broker_startup.py` exercise real native
identity, leases, routed storage and data-only Flow APIs in fresh child runtimes.
They do not substitute for the maintained launch command. `test_app_launch.py`
owns launcher state/preservation controls and installed-command acceptance;
`support/app_launch.py` owns its temporary installed environment and exact
foreground processes. It must preserve personal profiles, user consoles and
other services. Native output is retained only privately; assertions expose
fixed diagnostic phases rather than tokens, cookies or raw server output.

Installed-command checks require the matching prepared wheel and local worker
image, plus the optional Windows native runtime. The fixture starts its own
temporary environment with the supplied wheel and reuses this test interpreter's
installed optional dependencies; it does not prove a fresh dependency resolution.
It verifies that Laomedo loads from that wheel rather than an editable checkout.
The fixture starts its own
independent lease process and a hidden dedicated console for its temporary app.
Shutdown targets that console only. Synthetic profiles and minimal test frontend
assets verify native APIs and persistence, not rendered fidelity, real Agent
inference or live private GitHub acceptance. Unit checks and explicit missing
artifact skips must not be reported as those integrations.
