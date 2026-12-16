# Admission of legacy run history

The read-only native inspector was exercised with the pinned schema and one
ordinary synthetic message at production revision
`5e9335105b838198a7d59f204bc7e097363afd65`. Each case used a separate in-memory
database with `PRAGMA query_only=ON` during inspection. The inspector reported
only aggregate admission or a stable refusal code and left the fixture rows
unchanged.

| Additional legacy data | Observed result |
| --- | --- |
| Trace summary | Admitted |
| Trace summary and one span without inputs, outputs, error or attributes | `secret_configuration_unclassified` |
| One successful vertex build without parameters, data or artifacts | `secret_configuration_unclassified` |
| One completed job with an owner and no metadata, result or error | `secret_configuration_unclassified` |
| The same completed job with a single stored text output event | `secret_configuration_unclassified` |

The current native inspector checks the set of populated tables against
`NativeInstallationInspection._FIELDS` before deciding which fields it must
validate. `span`, `vertex_build` and `job` belong to operational storage but
have no entries in that field policy. The refusal means the table is currently
unclassified. All three empty-payload cases have no secret-bearing configuration
in the added rows. The new history read routes do not change this legacy
admission boundary.

Next, derive explicit field policies from the pinned native writers for
completed jobs, build results and spans. Preserve supported records byte for
byte. Classify data-only text separately from executable graph snapshots,
resumable checkpoints, arbitrary request or provider metadata and opaque tool
arguments. Bind job and build ownership to the admitted flow, trace spans to
their admitted parent and trace, and prevent any new path for secret
configuration to reach operational history. Check an admitted positive
fixture and an unclassified negative fixture for each format before exercising
staging and restart. This experiment supplies inspection evidence only.
