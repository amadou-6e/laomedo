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

## Text workflows after build retention

Run `live.py` with the catalogue, exact installed Laomedo directory, a disposable fixture output path, `agui` or `langflow`, the number of turns, and the per-vertex build limit. Two turns with a limit of one reproduce pruning; 51 turns with a limit of 50 exercise the normal boundary. Use the pinned Langflow revision `fec71dca901949c09ed4d63315804337cd2eb13d` and native schema `386662af02e9`.

The baseline at `a0edc7a36b8c3097e57427f1b57318a9be807c4a` refused the pruned text history for both protocols. The installed wheel from `344f18ff52f9b94e1ab9c0a6b9a5c1369a0eb446` (SHA-256 `865b05b6ad4acfa59ece35257a80f2286d53924a3d70246acbd91c28c37a51fb`) admitted both accelerated and default-limit runs. The oldest of 51 jobs had no builds in either stream. Each database still contained 100 builds, 102 spans, and 102 transactions. AG-UI retained 459 events; Langflow retained 306. The receipt contains aggregate counts only. The experiment used static synthetic text and a temporary SQLite database.
