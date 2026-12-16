# Isolated provider execution checks

`host_fixtures.py` owns fresh authenticated local Issue/PR listeners, real canonical
gateways and durable grants. GitHub replies and credentials are synthetic.
`test_host.py` exercises finite broker calls, target/refusal boundaries, feedback,
possible-effect retention and thread draining; its browser admission is a stub.

`test_native.py` runs actual native components in the networkless Docker worker
using `LAOMEDO_TEST_GRAPH_WORKER_IMAGE`, an explicitly built immutable image ID.
Its shared graph check keeps the original Codex node, one recorded native run and
the independent pinned Skill, covering saved-account or configured-host feedback.
Configured-host feedback uses the existing real local service and grants, never
saved-account approval. The host retains its ticket before the Agent can start;
the actual original Agent record must match the applied proposal. Worker cleanup,
one remote PATCH to the synthetic provider and absence of tickets in results are
asserted. Model replies are synthetic; this is native transport/confinement
acceptance, not real provider inference or live private GitHub acceptance.

Image-dependent skips must be disclosed. Build from clean tracked sources,
excluding `.env`, private state and login data, then run with the actual image ID.
Fixture results, screenshots and old images do not establish final-head behavior.

The arbitrary-Python confinement check uses the production
`BaseDockerRuntime._hardening_arguments()` with explicit `GraphWorkerSettings`,
then independently checks actual in-container effects. It contains no copied
sandbox flags. It checks both source-export paths for `.env` and admits only the
known public image/runtime environment keys (names only). This direct-container
check bypasses graph admission deliberately; the native graph cases separately
exercise the actual supervisor's create/inspect/verify and private-pipe lifecycle.
