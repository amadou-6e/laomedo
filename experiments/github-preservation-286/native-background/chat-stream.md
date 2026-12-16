# Native live ChatInput → ChatOutput stream

`chat-stream.py` runs the pinned v2 Langflow AG-UI response body in process
and drains the native response background tasks. It builds the same native
chat graph as `chat.py`. Run with Python from a clean environment with temporary
user data directories. Pass the Laomedo inspector's source or installed package
directory and a path for a disposable synthetic capture. The probe creates a
temporary SQLite database and synthetic owner, flow, and input. It makes no
model or GitHub calls and does not start an HTTP server or browser.

The live stream reaches `RUN_FINISHED`, stores two chat messages, a completed
workflow job, a trace with two spans, and two transactions. It stores no
vertex-build rows, durable job events or response in the workflow job. The
pin `fec71dca901949c09ed4d63315804337cd2eb13d` and native schema `386662af02e9`
match the earlier native background probe.

On `83464d5c3e8bdad1ec44a5b458a88d7be4746fc0`, admission refused only the populated
span table because the default native span validator looked for build rows.
The after-change observation shows complete classification of the same kind of
native run after adding the owner-bound stored-message comparison. This result
establishes native persistence and admission, not migration apply or private
GitHub access.
