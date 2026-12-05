# Native credential fields and preservation gates (native `fec71dca`)

Status: source-evidence notes only. Initial design review `90fbc3c6` requested
the complete authorization reference inventory. Focused recheck `a6faef86`
approves the corrected inventory of gates, security boundary and specification
consistency. Q4-1, Q4C-1 and Q4C-2 are resolved. It does **not** approve admission
of known fields: most encoding citations have not been independently checked,
and the native schema fingerprint, paired verification and runtime binding are
unfinished. The review read the complete V3-to-V4 diff, the actual preservation
contract and selected native schemas; other source facts were accepted as cited.
No executable classification record, loader or caller exists. Subsequent encoding
review `cf0bc731` requested corrections FE-1/FE-4 and explicit coverage gaps.
Focused recheck `049be0b9` verifies those corrections through `b0086baa` and
approves the accuracy of the stated source facts, security and specification
consistency. Source coverage and known-field admission remain **incomplete**.

Nothing was executed, imported or decrypted. No runtime installation, database,
private input or credential was read. Source writing rules do not prove the
contents of existing rows. No personal inspection, apply or merge is authorized.

**Canonical preservation contract:**
`specs/projects/laomedo/subsystems/issue-integration/contract/langflow-node.md`
(the known-credential clauses, review `027b`). The `agent-execution` path is
not the preservation contract and is not used as proof.

**Owner decisions in force; nothing beyond them is inferred:**
- B1: in-place, preserving the identity filename.
- Q4: known credentials are preserved unchanged on the protected identity side.
- Unknown or unclassified secrets block.

That the owner accepted *known credentials* does **not** admit any other
classified row. A1, A2 and every authz classification below are **proposals,
not admitted**.

## Disposition of review `90fbc3c6` (v3)

| Finding | Disposition |
|---|---|
| Q4-1 (Medium) | **Resolved as an inventory of unclassified gates by `a6faef86`.** Every `authz_*` table and `casbin_rule` is now listed (§1b) with each by-ID pointer, polymorphic reference and free-string policy column. Writers are traced where the public export has them; plugin absence is explicit. All stay unclassified, and refuse while populated, until classified. |
| Q4-2 | **Addressed.** `authz_role.permissions` and the grant provider and group columns are proposed as identity-side authorization state (proposal). |
| Q4-3, Q4-4 | Unchanged; already consistent. |

The reviewer read only part of the encoding citations. §1a facts remain
source citations, not reviewed approvals.

## Inspected sources (pinned public Git exports)

Paths are under `src/backend/base/langflow/` unless marked.

**Prior source reads:** the variable, api_key,
deployment_provider_account, mcp_server, sso, user, folder, flow and
flow_version models and writers; `auth/utils.py`; `auth/service.py`;
`api/v1/api_key.py`; `api/utils/mcp/flow_secrets.py`; `api/v2/mcp.py`;
lfx inputs and `mcp_component.py`; `api/v1/flows_helpers.py` L722–751; core
`fc216` `graph_admission/catalog.py` (grep L16–124).

**This revision:**
- `services/database/models/auth/authz.py` L1–378 (full)
- `api/v1/authz_role_assignments.py` (grep across the file; read L183–232)
- `api/v1/schemas/authz_role_assignments.py` L1–45
- `api/v1/authz_roles.py` (grep across the file)
- `api/v1/schemas/authz_roles.py` (author grep L88–141; coordinator additionally read L1–151, including the permission-slug validators)
- `api/v1/authz_teams.py` (grep hits L159–161, L414–417). The coordinator verified its Git blob and SHA-256 before the focused recheck.
- Export-wide grep for `CasbinRule`/`casbin_rule`.

**Coordinator-read facts used as cited**, not re-read by me:
- `api/v1/authz_shares.py` L1–165 and L260–385
- `api/v1/schemas/authz_shares.py` L1–70
- `services/authorization/audit.py` L1–175 and L485+
- `services/authorization/actions.py` L1–55: `ProjectAction` explicitly identifies the native project as a folder
- core `fc216` `operational_storage/settings.py` L1–51: exact current identity/operational memberships
- `utils/flow_secrets.py` L1–175

**Not read:**
- The authorization **plugin** implementation: no `casbin_rule` writer and no policy model or config exist in the export. The grep finds `CasbinRule` only in models, `__init__` files and the migration `7c8d9e0f1a2b_authz_foundations.py`.
- `services/authorization/public_access.py`; `api/v1/schemas/public_flows.py` (they reference authz models).
- `api/v1/schemas/authz_teams.py`.
- `get_server` beyond L229–247; `ensure_mcp_stdio_access`.
- The lfx registry builder; core `graph_admission/models.py`.
- Runtime-payload models.

## 1a. Credential and configuration field candidates (not admitted)

| Table.column | Side | Encoding (source) | Proposed accepted shape |
|---|---|---|---|
| `apikey.api_key` | identity | Fernet C with the default auth service; legacy P possible; non-`gAAAAA` passes through | exact TEXT |
| `apikey.api_key_hash` | identity | sha256 or NULL; native backfills on login | as stored, no backfill |
| `variable.value`, `type` | identity candidate | Current default writers encrypt only when type is `"Credential"`; other types, including NULL, take the plaintext branch. Relabelled Generic ciphertext is handled by native reads; legacy Credential plaintext is not ruled out. Type is not an encoding check | Preserve exact bytes, never enforce a ciphertext prefix by type. Only Credential/Generic are candidates; NULL or any other type remains explicitly unclassified and refuses (A1) |
| `variable.default_fields`, `is_environment_managed` | identity candidate | Nullable JSON list / nullable boolean in the model (`variable/model.py:21,42,47`) | Explicit field inventory only, not admitted or proven secret-free; preserve unchanged if later classified |
| `deployment_provider_account.api_key` | identity candidate | Current CRUD encrypts a stripped value; legacy stored forms remain unverified | Preserve stored bytes; never strip or normalize during preservation |
| `deployment_provider_account.provider_key`, `name`, `provider_url`, `provider_tenant_id`, timestamps | identity candidate | Provider enum plus plain metadata/settings in the model | Named fields only; free strings are not proven secret-free and remain unadmitted |
| `sso_config.client_secret_encrypted`, `provider_settings` | identity candidate | Default type decorators validate a versioned AES-GCM envelope (not Fernet) / closed provider JSON on normal writes | Proposed structural shapes only, preserved without reserialization. CHECKs are model-declared; their presence and meaning in any database require the G2–G8 schema fingerprint, never inferred from model imports |
| Other `sso_config` fields | identity candidate | `id`, `slug`, `display_name`, `protocol`, `enabled`, `sort_order`, `email_claim`, `username_claim`, `user_id_claim`, timestamps, `created_by`, `updated_by` (`sso.py:264-324`) | Explicit inventory, unadmitted. User audit fields have identity FKs; plain strings are not secret-free proof |
| `sso_user_profile` | identity candidate | `id`, `user_id` FK, `sso_provider`, `sso_user_id`, `email`, names, `picture`, login/creation/update timestamps (`sso.py:228-261`) | `sso_provider` intentionally has no FK: immutable connection slug or legacy provider key. Its semantic reference and legacy target remain unclassified, not silently dropped |
| `sso_settings` | identity candidate | Singleton `id`, `enforce_sso` (`sso.py:723-730`) | Proposed identity settings only. Model singleton CHECK does not prove actual migrated DDL |
| `mcp_server.config` | identity row | `env`/`headers` C or legacy P; other keys P | A2 |
| `user.password`, `user.store_api_key` | identity candidate | Default hash helper / encrypted Store key writer; source also assigns `""` in memory and model permits NULL. Full password-writer closure and persistence of that empty assignment are unverified | Preserve exact stored values; never infer historical row encoding solely from these writers |
| `user.optins`, `profile_image` | identity candidate | Arbitrary nullable JSON / nullable string in the model | Explicit inventory only, not admitted or asserted secret-free |
| `folder.auth_settings` | operational | J | **core rule:** SQL NULL, or TEXT JSON minifying to `null`/`{}`; everything else refuses (project auth) |
| `flow.data`, `flow_version.data`, `flow.a2a_card_overrides` | operational | J | §3 gate; the a2a writer is known (owner checks, `flows_helpers.py:736-740`), its content is unclassified |

All proposed identity preservation is byte-exact: no decrypt, reserialization,
backfill or rotation. Paired digest checks run inside the owner boundary
without logging.

## 1b. Authorization tables: every one in `authz.py` (proposals, unclassified until reviewed)

| Table | Columns with references or policy (`authz.py` line) | Source facts | Proposal / open |
|---|---|---|---|
| `casbin_rule` | `ptype`, `v0`–`v5` free str ≤255 (table L43–56) | **No writer and no policy model in the export**; plugin-populated (module docstring L1) | The policy format is unknown. Values may encode subjects, domains or resource IDs, and string fields prove neither references nor secret absence. **Unclassified; refuses while populated** until the plugin source or format is provided |
| `authz_role` | `permissions` JSON list (L68); `parent_role_id` FK → role (L69–72); `workspace_id` UUID, **no FK** (L73); `created_by` FK → user (L76–79) | Writer `authz_roles.py:202-206` sets name, permissions and parent; no `workspace_id` writer appears in the API grep (plugin or other). `permissions` is a JSON list in the model; the API validates each slug against resource/action vocabulary plus the narrow model-provider form (`schemas/authz_roles.py:39-85,111-114`). That API validation does not prove stored historical rows have that shape | identity-side authorization state (Q4-2). `workspace_id` is a semantic domain reference with an **unknown target**: unclassified, non-NULL refuses |
| `authz_role_assignment` | `domain_type` free str (L134); `domain_id` UUID, **no FK** (L139–142); `user_id`/`assigned_by` FK → user; `role_id` FK → role | API closes `domain_type` to `global`/`org`/`workspace`/`project`, and `domain_id` is required unless global (`schemas/…assignments.py:17-45`). Writer `authz_role_assignments.py:222-229` does **not** check that `domain_id` exists or what it points at | `project` + `domain_id` = a semantic reference into `folder`, an operational table: needs the incoming-reference obligation (refuse, or explicit handling). `org`/`workspace` targets are unknown (no table in this export): unclassified. The closed API set does not prove the existing rows; other values refuse |
| `authz_role_assignment_grant` | `assignment_id` FK; `source_kind` (CHECK `manual`/`idp`, L171–175); `provider_id`, `external_group` free str (L209–210); `administrative_actor` FK → user | IdP group provenance | identity-side authorization state (Q4-2); the provider and group strings are identifiers, not proven secret-free |
| `authz_team` | `team_name`, `adom_name` (unique), `description` (L225–227) | writer `authz_teams.py:159-161` | identity-side; no references |
| `authz_team_member` | `team_id` FK, `user_id` FK, `source` free str (L240–246) | writer `authz_teams.py:414-417` | identity-side |
| `authz_share` | `resource_type` free str + `resource_id` UUID, **no FK** (L310–311); `target_id` UUID, no FK (L313); `scope`/`permission_level` CHECK-closed (L271–278); `created_by` FK | Coordinator-read: owner lookups map `flow`→Flow, `deployment`→Deployment, **`project`→Folder**, `knowledge_base`→KnowledgeBaseRecord (MemoryBase fallback), `variable`→Variable, `file`→UserFile; the API `Literal` closes these six slugs; `target_id` resolves to User or AuthzTeam at serialization; the writer at L340 stores values after owner and plugin checks. Runtime variable sharing uses `"variable"` (`variable/service.py:304-334`) | per slug: `variable` → identity-internal (proposal). `flow` and `project` → semantic references into the currently declared operational `flow` and `folder` tables: incoming-reference obligation. `deployment`, `knowledge_base` (including MemoryBase fallback) and `file` → source-resolved targets, but their table ownership is NOT declared in current core `operational_storage/settings.py` at `fc216`; keep those target tables and their references unclassified rather than silently making them operational. `target_id` → user/team (identity). The closed API set **does not prove** what existing rows contain; any other slug refuses |
| `authz_edit_lock` | `flow_id` **FK → flow** (L328–329); `holder_user_id` FK | | an incoming FK into operational data: the existing refusal applies |
| `authz_audit_log` | `actor_type` str; `actor_id` UUID, **no FK by design** (L369–371, so attribution survives key deletion); `resource_type`/`resource_id` (L373–374), derived by `_split_obj` from an action string (coordinator-read `audit.py`); `details` JSON (L376), arbitrary caller data merged with request-credential metadata | | per-kind: `actor_id` may name a user or an API key and is not automatically an operational reference; resource pairs need the same per-slug classification as shares. `details` is arbitrary JSON, **not proven secret-free**: unclassified, refuses while populated until classified |

**The gap stays explicit:** `PRAGMA foreign_key_list` sees none of the
semantic references above (`workspace_id`, `domain_id`, `resource_id`,
`target_id`, `actor_id`, `casbin_rule` values). The existing FK-based refusal
therefore does **not** cover them. They are classified per kind from writers,
or they refuse.

## 2. Runtime and reference boundaries

- MCP: the native runtime resolves `mcp_server` through `get_server` as the current user, decrypting in-process (`mcp_component.py:494-508`, `api/v2/mcp.py:241-247`). Preserving the identity row grants isolated workers nothing.
- Variable references in flows: dependency proof belongs to the preservation side only. No copy of references, values or decrypted config goes to operational storage, worker inputs or reports. Broker resolution is open (Q-B).

**A1 (Generic variables) and A2 (MCP config):** whole rows identity-side,
byte-exact, classified by owner and location. **Not admitted.**

## 3. Flows: technical gate, no policy chosen

- **State:** no reviewed structured classifier exists, so populated flows are blocked under the current rules. This is not a final blanket refusal and not a declaration that flows are clean.
- **What a classifier could cover:** declared secret slots, from a pinned and provenance-bound component catalogue. Built-in templates carry `code`, so `code` is not proof of custom code. `GitHubGraphCatalog.capture` is a precedent for trusted-registry digests, limited to GitHub classifications.
- **Native scrubbers:** coordinator-read `utils/flow_secrets.py:1-175` states the scrubbers cannot prove absence in arbitrary ordinary fields. `remove_api_keys` is legacy, distinct from the current `strip_flow_secrets`. This is source-behaviour evidence only. **Preservation never scrubs or alters data.**
- **Q-F** (free text and embedded config): a future hold point, asked only when admitting such flows is proposed.

## 4. Unresolved gates

- **Q-R (widened):**
  - classify every semantic reference column in §1b from writers;
  - the `casbin_rule` format and plugin writer, missing from the export;
  - `authz_role.workspace_id` and the `org`/`workspace` domain targets;
  - existing-row value sets beyond the API `Literal`s;
  - per-kind `authz_audit_log` classification, including `details`.
- **Q-B:** broker resolution of variables and MCP config; no worker identity-DB access.
- **Q-F:** future hold point (§3).
- **Component provenance:** a pinned field schema and code digests.
- **Still open:** G2–G8 (exact DDL and runtime binding); paired byte checks; A1/A2 review.
- **Unchanged:** the folder empty rule; incoming FK refusal; refusal of unknown types, tables and populated unclassified rows; ciphertext and legacy-plaintext facts without decryption.

## 5. Remaining public source verification

- `src/backend/base/langflow/api/v1/authz_teams.py` (limited author search; coordinator verified source bytes before the focused recheck)
- `src/backend/base/langflow/api/v1/schemas/authz_teams.py`
- `src/backend/base/langflow/services/authorization/public_access.py`
- `src/backend/base/langflow/alembic/versions/7c8d9e0f1a2b_authz_foundations.py`
- any authorization-plugin package, if it exists in the export (grep found none); otherwise the plugin source is an external missing input
- Additional coverage still needed: `api/v2/mcp.py` L229–247 and `ensure_mcp_stdio_access`, the lfx registry builder, core `graph_admission/models.py`

**Next step after review:** a pure-data classification record mapping table
and column to side, encoding and reference kind, bound to the G2–G8 schema
fingerprint. No flow-content classifier yet.

## Encoding citation map (source facts, independent review incomplete)

Paths below are beneath `src/backend/base/langflow/` in native
`fec71dca901949c09ed4d63315804337cd2eb13d`:

- `services/database/models/api_key/crud.py:58-73,102,261-289` and
  `services/auth/service.py:1613-1657`: current API-key encryption/hash and legacy
  plaintext read behavior. These are provenance facts; preservation never calls
  the decrypt, masking or hash-backfill readers.
- `services/variable/constants.py:1-2` and
  `services/variable/service.py:549-552,598-600,661`: recognized type names and
  conditional encryption by current default writers. `service.py:407-416`
  handles relabelled Generic ciphertext; `612-614` permits arbitrary type updates.
  Neither type nor ciphertext prefix proves existing encoding or secret absence;
  NULL/unknown types remain unclassified. The proposal keeps the identity row protected.
- `services/database/models/deployment_provider_account/crud.py:34-43,186,265`:
  provider account writes.
- `services/database/models/auth/sso.py:54-143,215-225,444-505`: provider schema and secret envelope.
- `services/auth/mcp_encryption.py:96-138`: MCP env/header
  string-value encryption and legacy pass-through; other configuration is not
  proven secret-free.
- `services/auth/service.py:1366-1373` and `api/v1/api_key.py:95-134`:
  password hashing and Store key writes.
- `api/v2/mcp.py:229-247`: current-user MCP row resolution/decryption. Preserving
  the row does not grant isolated workers this native path.

The exact schema/column ownership and actual stored-value checks remain required;
this list is not an executable catalog and must not be used as one.

## Encoding findings and remaining source coverage

- **FE-1 verified-fixed by `049be0b9`:** variable type is a nullable free string;
  encodings above describe current default writers and possible older forms,
  never a prefix-based acceptance predicate. Extra variable fields are inventoried.
- **FE-4 verified-fixed by `049be0b9`:** the table never establishes real database
  CHECKs from model declarations. G2–G8 must bind actual DDL. Other SSO fields,
  profiles, policy settings and the profile's semantic provider reference are now
  explicit unadmitted candidates.
- **FE-2 additional source read:** `api_key/crud.py:38-40` actually computes
  `hashlib.sha256(...).hexdigest()`; `services/auth/utils.py:472-481` delegates
  encrypt/decrypt to the active auth service. This confirms those default-source
  facts, not an installed plugin or historical rows.
- **FE-3:** remaining provider-account model fields were read through its read
  schema. The inventory names the plain columns; legacy encoding and complete
  alternate-writer closure remain unverified.
- **FE-6:** only the default hash helper and selected user API write sites were
  searched; exhaustive password writers and persisted-empty Store-key behavior
  remain unverified. `optins` and `profile_image` are explicit, unadmitted fields.
- Other variable writers, active auth-service/plugin substitution, SSO migration
  constraint fidelity and existing-row shape are still open. No source fact here
  permits interpreting, decrypting, coercing, reserializing or normalizing values.
