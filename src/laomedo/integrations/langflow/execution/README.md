# Isolated native graph execution

This capability runs untrusted native Langflow code outside the credential
broker. It owns two separate runtimes that share only local-Docker control:

- [`providers/`](providers/README.md): one fresh container per admitted saved-account
  job, talking to the broker over a private pipe.
- [`profile/`](profile/README.md): one long-lived, network-free native API
  container per profile for operational graph state.

Neither runtime owns profile identity, GitHub tokens or mediation grants. The
ordinary preview launcher integration remains incomplete. The curated API-only
canvas contract lives in the provider runtime's README.

## Shared layout

```text
execution/
  base.py      BaseDockerRuntime
  settings.py  BaseDockerRuntimeSettings, DOCKER_CONTROL_* bounds
  errors.py    GraphRuntimeError
  utils.py     private_state_path
  providers/   single-job execution and private provider pipe
  worker/      shared framing, job models and deployment contracts
  profile/     per-profile native API (see its README)
```

`base.py` owns `BaseDockerRuntime`, shared local-daemon control. Its control
methods filter the client environment, bound subprocess I/O, verify the local
context and inspect/remove only exact labelled container identities.
`verify_image` uses the same filtered environment and local-context check to
inspect one immutable image ID. It refuses missing, malformed or mismatched
metadata with the existing runtime error. It never pulls an image, creates a
container, registers a lease or submits an Agent. Per-container isolation and
image checks remain mandatory again when an actual job starts.
`_hardening_arguments` is the single definition of the sandbox flags every
container is created with, and `_verify_limits` checks the same values on the
created container; the two must change together. `_start_lease` begins
independent lease registration. Shared control raises the subclass's
`runtime_error`, so callers see `GraphWorkerError` or `NativeProfileError`.
Subclasses keep their own mount and authority policy; shared transport never
chooses an owner or creates a grant.

`settings.py` owns `BaseDockerRuntimeSettings`: image digest, lease state, Docker
context, resource limits and control timeout, accepted only from explicit host
arguments. Each runtime subclasses it with its own defaults and fields.
`errors.py` defines `GraphRuntimeError`, the common parent of both runtimes'
errors. `utils.py` holds `private_state_path`, which refuses relative paths,
symlinks/reparse points and repository-owned state without depending on Python
3.12-only path methods.

`docker/graph-worker/Dockerfile.worker` builds the provider job runtime;
`Dockerfile.runtime` builds the separate profile runtime.
