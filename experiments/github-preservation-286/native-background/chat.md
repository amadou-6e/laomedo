# Native ChatInput → ChatOutput background history

Run `chat.py` in a fresh process with a clean environment and temporary user
data directories. Pass the Laomedo source directory and a path for the disposable
synthetic capture. It builds templates from the two installed native component
classes, creates one private flow, and calls the native background execution
handler in process. Run inputs and stored template text are different synthetic
strings. The probe initializes the pinned Langflow runtime with a temporary
SQLite database, makes no model or GitHub calls, and starts no HTTP server.

The initial run used Laomedo `e33e614d9144d596599a6dd27bfe95883608a4c2`. Twelve
installed Langflow and LFX modules matched source pin
`fec71dca901949c09ed4d63315804337cd2eb13d`. SQLite integrity was successful
on schema `386662af02e9`.

The successful run stored two messages, a job, eight durable events, two builds,
two spans, two transactions and a trace. The messages had the default `User`
and `Machine` senders. `session_metadata.graph_run_id` is the canonical string
form of the same job identifier in the message's native `run_id` column. The
two `add_message` event payloads match the corresponding build messages with
one additional top-level message ID. The display artifacts contain the text,
sender and an empty file list. The runtime override was reflected in the saved
messages and final output.

The previous admission policy accepted the job, but refused the graph, messages,
events, builds, spans and transactions. The experiment establishes source
shapes only. It does not stage a database or enable a production apply path.
