# Paired staging on a disposable native database

The fixture runs the production preparation helpers from Laomedo
`c8c3ab87dfc0c1a22e5cc92250bcf4b7325e3bdf` over the pinned native Langflow
build. It receives the sealed native catalog on stdin. The inherited image
must match the catalog, and the fixture runtime adds only exact, hash-checked
files from the production revision and this driver.

`catalog_driver.py` is installed as `catalog.paired_stage` in the fixture image.
`PairedStageFixture` checks the fresh schema against the seal, writes synthetic
rows to the disposable database, checks admission against the independent sealed
catalog, and prepares both private stores. Other cases insert native
flow-version, flow share, and project share references and require the
production inspector to refuse each operation. Only case, outcome, and a
fixed phase or safe refusal code cross the container boundary.

The fixture runs in an owned offline container with a read-only filesystem and a
fresh tmpfs. The test-specific classification covers only the known fixture
rows and native seed data. It grants no field classification, installation
admission, publication, reconciliation, or repair authority in production.

The `classified`, `unclassified-flow`, and `unclassified-profile` cases instead
exercise the production packaged catalog and field rules. The admitted case
verifies both stages and the snapshot using recognized synthetic profile
credentials, an empty graph, and plain message and trace history. The two
refusals add a graph payload or profile option shape that the packaged policy
cannot classify. These cases do not use fixture-only table classification.

The `github-graph` case uses the packaged policy and the actual rendered GitHub
nodes to verify that both stages preserve an original nonempty graph with
byte-exact routing and saved selectors. `github-graph-url` and
`github-graph-config` exercise an embedded NUL in a selector and unclassified
inline operation data. They verify that admission refuses with the source
database bytes unchanged. The separate `github-graph-raw-nul` and
`github-graph-json5` cases verify refusals for malformed wire data on the
pinned native SQLite.

The `mixed-graph` case verifies byte-exact staging with shipped Issue, PR,
Codex, Claude, OpenCode, and pinned Local Skill nodes. It carries synthetic
saved-account IDs, a pinned Skill revision and normal task and review
routing. `mixed-connection-literal` and `mixed-bridge-override` verify
that unclassified authority refuses and the source bytes remain unchanged.

`graph_catalog.py` is a separate offline template inventory. It validates the
image-bound shipped GitHub Issue and PR component source bytes, invokes their
native template builder, and compares the resulting template fields with the
production trusted field lists. It reports names, default value types and the
public default templates from the two fixed shipped source files
without running a graph, discovering GitHub resources, or accepting saved
component code. This inventory is input to a future saved-graph field policy.
The separate `agent` inventory renders fixed shipped Codex, Claude, OpenCode,
and local Skill nodes. It only records their public declarations and defaults.

`message_history.py` observes SQLite storage classes and JSON written through
the native message conversion and persistence models for three synthetic
messages. The plain reply, grouped text/reasoning/usage reply, and inert tool
history have separate fixture identities. It runs in a fresh offline container.
The `rich-history` paired-stage case uses the same native writer to check
that display properties and grouped text, reasoning, and usage history
retain their original SQLite values. The `unclassified-tool-history` case
adds an opaque tool payload and verifies refusal with unchanged source bytes.

`preparation_driver.py` exercises the assembled journal, capability-free
inspection and private database preparation against the actual pinned native
schema. It verifies the source stays byte-exact, reads back the private artifact
manifest and checks the staged databases and pending gate. Its separate
refusal case retains the verified backup without producing stages. Container
isolation and native bootstrap quiescence supply custody for these disposable
fixtures. This is separate from Windows installation exclusion and recovery.
