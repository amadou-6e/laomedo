# Explicit UUID sessions in native background chat

Run `chat.py` with the inspector directory, synthetic capture path, protocol
(`agui` or `langflow`) and an explicit synthetic UUID, such as
`971d0951-b812-4bc7-92b0-5d35bcdb2dc0`. Omit the UUID to keep the default
flow-based session. The probe uses pinned native code and disposable SQLite.
Use a fresh destination outside the checkout for the raw synthetic capture.

At `692fe65adbf321b09f0531c16e1bd2e966dde636`, the AG-UI run completed but
the inspector refused the job, events, spans, transactions and vertex builds.
At `51069b586faa0ee3304e8e8575035fae42e8d328`, fresh native runs were admitted
by the exact installed package. The AG-UI run had thirteen events and the
Langflow run eight. Each stored two messages, a terminal job, two builds,
two transactions, a trace and two spans. No populated table was unclassified.
No model or GitHub call was made. The receipts contain only aggregate counts,
event kinds, key names and admission results. The production preparation test
also checks the AG-UI history alongside the existing native cases.

## Live AG-UI stream

Run `chat-stream.py` with the inspector directory, synthetic capture path and
an explicit synthetic UUID, such as `d7d660f2-4c54-4112-aaf0-ca4e82253d15`.
The baseline completed but the inspector refused its spans and transactions.
The freshly installed `73b094a1aa0fe83348e8db5a0a69d7b0acc2e2f8` inspector
admitted the newly generated history, including its two owner-bound messages.
The native stream stores no vertex builds, durable events or terminal output
in this mode. See `chat-stream-uuid-session-observation.json` for the aggregate
baseline and final receipt.
