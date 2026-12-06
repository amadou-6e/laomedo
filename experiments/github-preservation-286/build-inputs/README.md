# Public build-input acquisition

This experiment prepares hash-verified public files for the isolated native
database test. The human explicitly deferred independent review until the test
and its results are complete. All code and results here remain unreviewed.

`acquire.ps1` reads an already hash-bound native-lock descriptor plan and public
PyPI metadata. It selects the four required sdists, the locked universal wheels
for packaging, pluggy, setuptools and wheel, and published wheels for hatchling
1.27.0, pathspec 0.12.1 and the observed trove-classifiers release. The latter
published hashes are PyPI TLS metadata roots, not lockfile roots; the receipt
keeps that distinction explicit. No chosen artifact is an installation claim.

The script uses the standard .NET HTTPS client with certificate/hostname
verification, fixed public hosts, no redirects, proxy, cookies or credentials.
It bounds response bytes and time, verifies exact sizes and SHA-256 values,
writes only new owned files, and records the result. It never imports, extracts,
installs or executes package code. No user GitHub or local-profile data is read.

Call with an explicit existing descriptor-plan path and a new output directory
beneath this checkout's ignored `.local`. Existing directories refuse, including
partial runs: inspect the retained state rather than replaying into it. Files
and raw metadata stay ignored; only sanitized results may be committed.

Later isolated builds must still establish backend dependency closure, execute
with no network or credentials, and retain actual results. Acquisition alone
does not establish native-schema, migration, recovery or GitHub safety.
