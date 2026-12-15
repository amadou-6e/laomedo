# Interrupted paired publication with disposable SQLite files

`relative_io.paired_publication.PairedPublication` owns the Windows test.
Each child creates its own fresh NTFS root and seeds an old combined SQLite
database, an opaque backup, and two independent SQLite stage files containing
only literal fixture data. It publishes the operations stage by handle and
rewrites the identity file through its exclusive original handle.

The child deliberately exits without normal cleanup at each case's boundary.
The parent reopens the fixed fixture names using the existing relative
transport. It verifies the original identity file ID, stages and opaque backup,
observes the journal position and classifies bytes as original, complete or
changed. It never writes during observation. The final case checks the two
published SQLite stores with read-only connections. Every case retains the
pending marker. The probe reports booleans and fixed state labels.

The cases cover before operations publication, before the identity write, an
interrupted identity write, identity bytes ahead of the checkpoint, a verified
pair, and an orphaned empty sidecar. The SQLite inputs use rollback mode, have
no pre-existing sidecars, and do not accept arguments pointing at an existing
installation. This test does not model loss of power, prove exclusion of the
old launcher or cover WAL/SHM publication windows.
