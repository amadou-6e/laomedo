# Separate operational storage checks

Run with installed Langflow and this checkout's `src;tests` on `PYTHONPATH`:
`python -m pytest tests/test_langflow/test_operational_storage -q`.

`fixtures.py` owns fresh temporary SQLite files and canonical model metadata.
Schema tests check real DDL, retained operational constraints and unchanged native
metadata. Routing tests exercise actual ORM queries/flushes, mixed joins, raw SQL
and unsupported tables. Service tests exercise installation/restore/refusal and
the actual native JobService through its existing session helper.

These daemon-free checks neither activate the broker nor validate profile creation,
native service bootstrap, a rendered interface or real private GitHub/model work.
Existing data refusal protects current persistence; no retired schema/migration
states are reconstructed. No personal databases, credentials or model calls are used.
