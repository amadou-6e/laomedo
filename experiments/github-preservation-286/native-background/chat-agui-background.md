# Native AG-UI background history

Run the companion `chat.py` probe with the optional final argument `agui`
after the script path, inspector directory and synthetic capture destination.
It uses the same clean temporary environment, synthetic owner and pinned
two-node chat flow as the `langflow` run described in `chat.md`.

On the installed `ecadae1c5d38c569abfdda93b00f75554fe9be0b` inspector, a completed
native AG-UI background run saved two messages, a job with final text, two
builds, two spans, two transactions, a trace and thirteen durable events. The
populated table audit rejected only `job` and `job_events`. The other stored
representations matched existing policy. Unlike the native live stream, these
AG-UI events are durable. Unlike the native `langflow` background mode, they
contain state snapshots and per-vertex deltas, lifecycle IDs and message IDs.

The two `STATE_DELTA` values each have one `add` operation and their `output`
matched the corresponding native build's stored structured result exactly.
The two message events and terminal timing event appear inside `langflow.event`
custom frames. All data was synthetic, with no GitHub or model calls. This
observation does not admit or stage the AG-UI background records.

## Admission and preservation

At Laomedo `692fe65adbf321b09f0531c16e1bd2e966dde636`, the default
pinned native chat and text background runs are both admitted. The aggregate
observations record 13 and 9 events respectively. Both used synthetic local
input, with no model or GitHub calls. The text variant uses `live.py` with the
same optional final `agui` argument as `chat.py`. The production package's
focused Windows preparation test preserves the original rows for both runs in
the operational stage. The original source storage and verified backup stay
byte-identical. This verifies preparation on a disposable directory.
