# Architecture contracts

These controls protect package ownership, installed resources, migration targets,
module cohesion and settings/exception contracts.
They inspect declared application boundaries across concerns. Execution-specific
scenarios belong to the owning Agent/GitHub suites.

`test_packages.py` compares the actual installed artifact with this checkout and
checks executable entrypoints. `test_cohesion.py` checks module structure and
declared migration targets. `test_settings.py` checks configuration and exception
contracts. `test_layout.py` enforces the test-folder naming convention.
The launcher's constructor-only CLI settings retain their own required typed
arguments. They are excluded from environment-field naming heuristics, while
the owning launcher tests prove ambient values cannot configure private mode.
Skill model wire/validation checks belong to `test_skills/test_operations`.
Asset lookup uses the shared `repository_root()` helper, independently of
nesting or working directory.

```powershell
python -m unittest discover -s tests/test_shared/test_architecture -t tests -v
```
