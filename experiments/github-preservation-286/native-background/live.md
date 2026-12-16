# Native background workflow and SQLite writers

`live.py` opens a temporary Langflow configuration and SQLite database. It
initializes Langflow services and applies native migrations, inserts one
synthetic user and one private TextInput → TextOutput flow using Laomedo's pinned
catalog, and calls the authorized native background execution handler directly.
It uses the default native frame source, graph build loop, telemetry persistence,
and SQLite writers. Run it in a fresh process with a clean environment and temporary
user data directories. Pass the pinned `native_graph_templates.json`, the matching
Laomedo source directory, and a path for a disposable synthetic fixture output.
Only the selected synthetic operational tables are written to that fixture file.
The probe makes no model or GitHub calls and does not start an HTTP server.

The observed production admission policy was `d61f3739221e350199256b4e28684e19c10c63ef`.
Nine installed native entry-point, runner, graph, adapter, and persistence modules
matched the checked-out Langflow pin `fec71dca901949c09ed4d63315804337cd2eb13d`.
SQLite reported integrity OK and native schema revision `386662af02e9`.

The completed job stores final text and an output event, two vertex builds with
rendered display parameters, two transactions, and two spans under one trace.
There are six sequenced durable events and no messages, signals, or checkpoints.
The production inspector refused the database. Per-table checks localized the
refusal to the populated `job`, `job_events`, `span`, `transaction`, and
`vertex_build` tables. The graph and trace summary pass their current policy.
The full group must be covered to admit this normal completed run without dropping
rows. No migration staging or apply was performed here.
