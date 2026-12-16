# Native background workflow persistence

Run `python probe.py` with the Langflow and LFX packages pinned at
`fec71dca901949c09ed4d63315804337cd2eb13d`. The recorded execution checked the
installed workflow API, background service, runner, job service, models, and
Langflow adapter byte-for-byte against that source. It used the real native
background submission, in-process executor, heartbeat, job service, and SQLite
tables. The graph frame source was scripted. Owner and flow IDs and the text
were synthetic. The temporary database has no real user data, and the script
does not submit model tasks or use GitHub.

The completed row retains the redacted request. Its input text and settings
are still present after completion. Empty globals and tweaks do not appear in
the request or as an override envelope. With a heartbeat, `owner` and
`heartbeat_at` remain on the completed row. The terminal text output is in
`job.result`, and the durable frame log contains a separate ordered set of
events. The token chunk and off-wire final output capture are absent from that
log. The successful run produced no checkpoint.

This establishes the persistence boundaries for a simple completed run. The
scripted event bodies do not establish the shapes of events emitted by the
graph build loop. Capture those separately from the native graph before
admitting event payloads. Treat encrypted overrides, graph overrides, files
and checkpoints as separate from terminal text history. An ordinary completed
row is not metadata-free, even when it uses no overrides or checkpoints.
