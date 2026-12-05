# Isolated execution controls

Run this optional-runtime suite with the installed Langflow environment:
`python -m pytest tests/test_langflow/test_execution -q`, with this checkout's
`src` and `tests` on `PYTHONPATH`.

`test_providers` owns the single current job protocol, provider dispatch, native
completion, GitHub custody, cancellation and cleanup. `test_worker` protects
shared framing, deployment confinement and native constructor admission using
that same provider protocol. It does not retain a second GitHub-only executor.
The cold-process tests use synthetic broker replies, never model submissions.

`test_providers/test_feedback.py` exercises host-owned reservation/proposal
binding, current native acknowledgement, stable effect identity, retries and
revocation through the actual gateway with synthetic HTTP. Native/Docker cases
must separately prove that the original Agent's subgraph retains the admitted
job, account and exact Answer output. Neither is live private-GitHub acceptance.

Docker cases require an explicitly built `LAOMEDO_TEST_GRAPH_WORKER_IMAGE` and
otherwise skip explicitly; subprocess checks do not establish container isolation.
Shared setup stays beside its concern. Tests retain their behavioral assertions;
no fixture borrows another TestCase's setup.
Direct container tests use the production runtime's `_hardening_arguments()`
rather than maintaining copied flags. Native contract and output-bound checks
retain their own assertions; the supervisor tests separately cover inspection
and verification of the created container.
`test_profile/test_container.py` also exercises daemon-free cleanup failures and
cancellation: acquire, stop and close retain the cancelled instance until both
container removal and lease release succeed, preventing a replacement from
sharing a still-live operational store. These tests do not claim live Docker
failure injection; native profile integration needs its separately built image.
The shared lease-service fixture waits for the service's ready publication,
which follows both initial heartbeats; a partial heartbeat is not readiness.

Consolidation preserves bounded/duplicate-key framing, reply correlation, one-job
identity, private-read refusal, pinned code and constructor checks, sandbox limits,
revocation before cleanup, retained in-flight effects and host-observed completion.
Equivalent invalid values use named subtests; distinct lifecycle failures keep
their own tests. Fixture and support lines count toward the suite's total size.
