# Shared isolated-worker contracts

This package owns bounded frame handling (`GraphWorkerChannel`), native job and
terminal models (`NativeGraphJob`, `GraphWorkerScope`, `GraphWorkerResult`), explicit
deployment settings (`GraphWorkerSettings`) and the stable runtime exception
(`GraphWorkerError`, code `github_graph_runtime_unavailable`).

The sole executable job protocol lives in `../providers/`. Its worker receives no
broker capability, account, token or grant. There is no separate GitHub executor.

`GraphWorkerChannel.install` installs one channel per fresh worker process;
`for_graph` requires the actual job run ID. `read_message` and `write_message`
bound frames and reject duplicate JSON keys without echoing private input.
The provider channel owns correlated calls and exact vertex routes.

The provider native driver validates catalog/source before parsing and again
before constructors, including the final native code parameters. Its supervisor
owns immutable image admission, Docker lifetime, deadlines, revocation and cleanup.
Shared Docker hardening remains in `../base.py`. Transport loss never proves a
possible external effect failed or permits replay.
