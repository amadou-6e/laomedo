# Offline maintenance checks

This core collection protects journal/startup safety without native Langflow or
ORM dependencies. `test_journal.py:MaintenanceTests` owns fresh temporary roots
and real private-directory/OS-lock/file operations; individual assertions expose
ordered/stale/terminal transitions, exclusive intent, malformed records, aliases,
controlled write failures and early refusal in both maintained launch modes.
The original native-storage test package intentionally skips without Langflow,
so this separate core collection must remain discoverable by ordinary installed
wheel unittest discovery. Windows journal IO requires the runner extra's pywin32;
POSIX uses its standard-library permission/lock primitives. No tests run models,
access a vault, stop services or modify a personal installation.

`test_inspection.py` protects the injected-catalog inspection core. Literal fake
connections pin check order, safe driver-failure handling and strict models;
memory-only `sqlite3.connect(":memory:")` fixtures with `temp_store=MEMORY` and
hand-written miniature schemas exercise the actual SQL (JSON emptiness, BLOB
refusal, composite FK NULLs, dangling/incoming rows, unknown and internal
objects, version and default-refusing classification). They use no disk
database, extension, ATTACH, migration or native Langflow, and are not native
bootstrap, exclusion or personal-data acceptance. JSON/BLOB assertions report
`sqlite3.sqlite_version`.

`test_backup.py` verifies an opaque file copy and detects damaged readback with
a disposable SQLite database. `test_stage.py` transfers only operational rows
from an attached read-only snapshot and checks rollback when destination type
affinity would change a value. Both use temporary files and synthetic rows.

`data/native_text_builds.json` contains the two successful TextInput and
TextOutput rows rendered from the synthetic graph at native source revision
`fec71dca901949c09ed4d63315804337cd2eb13d`. The admission and preparation tests
bind them to their saved graph, check untrusted edits and compare the staged
bytes. These two build checks require PyYAML 6.0.3 from the pinned native
runtime. The remaining catalog and preparation tests do not require it.

Run `python -m unittest discover -s tests/test_operational_maintenance -t tests -v`
with the installed wheel and `tests` on the module path. For source development
use `PYTHONPATH=src;tests` on Windows (`src:tests` on POSIX). Native catalog launch
entry checks run only on their supported Windows/Python3.11+ runtime; the public
and broker-CLI early gate and the core journal still run on other platforms.
Symlink creation may be unavailable to a regular Windows user and is explicitly
skipped only for that condition. These checks do not prove personal migration,
full filesystem exclusion, abrupt power-loss recovery or live account acceptance.
