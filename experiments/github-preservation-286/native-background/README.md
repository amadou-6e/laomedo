# Native background workflow persistence

Run `python probe.py` with the Langflow and LFX packages pinned at
`fec71dca901949c09ed4d63315804337cd2eb13d`. The recorded execution checked the
installed workflow API, background service, runner, job service, models, and
Langflow adapter byte-for-byte against that source. It used the real native
background submission, in-process executor, heartbeat, job service, and SQLite
tables. One pass uses scripted frames. The second runs native TextInput and
TextOutput components, applying the native vertex response wrapper, output
metadata extractor, and Langflow adapter to the resulting builds. It supplies
the default serialization limits without loading host settings. Owner and
flow IDs and text were synthetic. The temporary database has no real user
data. The script does not submit model tasks or use GitHub.

The completed row retains the redacted request. Its input text and settings
are still present after completion. Empty globals and tweaks do not appear in
the request or as an override envelope. With a heartbeat, `owner` and
`heartbeat_at` remain on the completed row. The terminal text output is in
`job.result`, and the durable frame log contains a separate ordered set of
events. The token chunk and off-wire final output capture are absent from that
log. The successful run produced no checkpoint.

The second pass produces two durable `end_vertex` events. Each wraps the
serialized build response and separate output metadata. The wrapped result
duplicates the build artifact under `message`; it differs from the direct
graph build serialization. The normalized terminal output has `content`,
`status`, and `display_name` fields in addition to the component ID, type,
and metadata. The adapter's `output` event is durable, while the separate
off-wire copy is consumed by the runner to assemble the terminal result.

This establishes the persistence boundaries for two simple completed runs.
The driver supplies frame sequencing and synthetic vertex adjacency lists;
it does not execute the HTTP build loop, exercise the native vertex-build
database writer, or establish the grammar of other components or protocols.
Treat encrypted overrides, graph overrides, files and checkpoints as separate
from terminal text history. An ordinary completed row is not metadata-free,
even when it uses no overrides or checkpoints.
