# Separate operational storage checks

The separate core `tests/test_operational_maintenance` collection runs without
optional native Langflow. It protects bounded
typed journals, ordered/stale/terminal transitions, exclusive intent, real private
directory admission, write-failure retention, OS ownership locking, and refusal
before both launch modes can validate or mutate state. Every test owns fresh
temporary files; no personal roots, vaults, providers or models are used. A fresh
isolated Python child verifies the early gate has no native ORM import dependency.
These are current safety invariants, not migration compatibility or live-account
acceptance. Journal progress does not prove a future database apply happened.

Run with installed Langflow and this checkout's `src;tests` on `PYTHONPATH`:
`python -m pytest tests/test_langflow/test_operational_storage -q`.

`fixtures.py` owns fresh temporary SQLite files and canonical model metadata.
Schema tests check real DDL, retained operational constraints and unchanged native
metadata. Routing tests exercise actual ORM queries/flushes, mixed joins, raw SQL
and unsupported tables. Service tests exercise installation/restore/refusal and
the actual native JobService through its existing session helper.
Schema restart checks also construct current canonical constraints in a different
order and require byte-preserving acceptance. Changed, missing or duplicated
constraints, reordered columns and extra objects remain refused. The maintained
installed-command test in `test_authentication/test_app_launch.py` independently
restarts the actual application in a fresh process; same-process checks alone
cannot establish that process-dependent metadata ordering is safe.

`native_fixtures.py` owns fresh native DatabaseService, settings, authentication
and authorization objects. `test_profiles.py` calls native registration and
authentication through the optional provisioner and inspects real persisted
identity, audit and Folder rows. It checks duplicate/actor refusals and failures
on both sides of the separate commits. `test_preflight.py` verifies existing
history is refused without changing the source file or creating missing files.
It also checks live, uncheckpointed WAL data and cleanly closed WAL storage,
including byte-preserving refusal of history visible only in the WAL. Preflight
does not gain journal-repair authority.
Temporary configuration and native event listeners are restored after each case.

These daemon-free checks do not activate the broker or establish rendered profile
creation, complete service bootstrap or real private GitHub/model acceptance.
Existing data refusal protects current persistence; no retired schema/migration
states are reconstructed. No personal databases, credentials or model calls are used.
