# Native text vertex-build display data

The probe builds the native TextInput and TextOutput graph with four synthetic
inputs in an isolated Python process. For each successful vertex, it constructs
the native `VertexBuildBase` and `VertexBuildTable` using the result's data,
artifacts and parameters, as the pinned writer does. The probe does not run a
model, contact GitHub or access an installation database. Its SQLite admission
checks run in separate read-only in-memory fixtures.

The tested production revision was `2612e38f4ff4693bd06a05180a65572468458b2a`.
The installed Langflow and LFX graph runner, vertex display writer, artifact
writer and two text components were checked against the pinned source
`fec71dca901949c09ed4d63315804337cd2eb13d`. The prototype used PyYAML 6.0.3,
the native lock's version.

All eight native build rows were refused by current migration admission.
The `params` field for these successful text builds contains a YAML rendering
of the same text artifact also held in `artifacts` and `data.artifacts`.
`TextOutput` uses user text for both artifact values. `TextInput` uses the user
text for the raw value and a JSON rendering of its structured message for
the display representation.

The prototype regenerated the YAML from the expected text artifact without
parsing supplied YAML. It matched eight of eight artifacts, including plain,
multiline, Unicode and punctuation resembling YAML syntax. Every appended
configuration string was refused. Every unrelated artifact representation
was also refused when the test regenerated the stored YAML to match that
wrong representation.

Before using this approach in production, separately classify the complete
native JSON shape and validate each duplicate representation and embedded
identity. The prototype compares selected fields and is not the full admission
predicate. A production validator can use exact reserialization after validating
the JSON with strict field types and checking that it belongs to the admitted
flow and vertex. The validator must never parse arbitrary YAML or include
historical content in diagnostics. The selected renderer and its version need
to be available to the isolated maintenance package. Continue to refuse
unrecognized artifacts, captured errors and nested configuration. A successful
display comparison does not authorize staging or Windows apply.
