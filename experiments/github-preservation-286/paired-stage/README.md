# Paired staging on a disposable native database

The fixture runs the production preparation helpers from Laomedo
`c34ff33f0d03ab906a666a8349d2573b202920c6` over the pinned native Langflow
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
