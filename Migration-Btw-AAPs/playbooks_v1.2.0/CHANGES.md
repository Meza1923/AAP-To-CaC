# Changes to the migration playbooks

Every file created or changed compared with the original playbooks. The complete diff of the
changed files is in [CHANGES.patch](CHANGES.patch); new files are complete in this directory.

## v1.2.0 (2026-11-29)

From the edge-case lab (`../PLAN-v1.2.0.md`): every change below was reproduced on lab A and B first, then
tested again after the fix (export, import twice with `IDENTICAL` snapshots, B's own objects unchanged,
`teams.yml`, `team_perms.py compare`).

| File | Change | Why (lab finding) |
| --- | --- | --- |
| `tasks/import_flow.yml` (new) | The import steps, shared by the four import playbooks, which now only set their variables. Adds: the playbook check after projects; deciding job templates, workflows and schedules again after it, and again without objects B refused; the constructed inventory step; `failures` in the report; the run fails at the end, not at the first refusal | One refused object (a host/group clash, a job template) stopped the run before the restore pass: labels, surveys, credentials of every job template and all workflow nodes were missing on B |
| `import.yml`, `fast-import.yml`, `first-import.yml`, `fast-first-import.yml` | Include `tasks/import_flow.yml`. New settings: `import_before_playbook_check`, `import_playbook_check`, `import_project_sync_timeout`, `import_manual_projects`, `import_title` | – |
| `tasks/project_playbooks.yml` (new) | Read-only: waits for each project's sync on B, reads B's playbook list, leaves out job templates whose playbook isn't there (projects with `allow_override` aren't checked) | B refuses a job template whose playbook isn't in its project's list on B, also while the first sync hasn't finished |
| `tasks/import_resource.yml` | New reasons: playbook check, refused at creation, inventory sources of type `file`, manual projects. A team-owned credential keeps only its organization. Workflows decided in rounds (nested workflows). A job template keeps one credential per type (Vault: one per vault ID); the others go to `removed_references`. A failed create or restore is recorded and the run goes on; error lines of credentials and notification templates keep only the object and HTTP status | Team credential refused ("Only one of user, team or organization"), stopping the run; `file` source refused, stopping the run; nested workflows always skipped; a workflow node created with no job when its job template was refused |
| `tasks/export_extras.yml` (new), `export.yml` | Read-only: writes `extras.json` (input inventories of constructed inventories); manifest has `extras_exported` | The export leaves them out: constructed inventories were empty on B |
| `tasks/import_constructed.yml` (new) | Sets the input inventories of the imported constructed inventories (`ansible.controller.inventory`, named URLs) | Same |
| `scripts/precheck.py` (new) | Read-only pre-check in three modes (export, A, B with the export) | Host/group clashes (your decision D2) and the gaps the export can't carry: instance groups, credential lookups, label prompts on nodes and schedules, webhooks, Hub/EDA roles, organization settings, missing playbooks |
| `scripts/team_perms.py` | Hub (`galaxy.*`) and EDA (`eda.*`) team roles listed under `not_compared` | It crashed with KeyError on any Hub role |
| `RUNBOOK.md` | Step 6b and §5b (pre-check); §6 how a run goes, new reasons, sync capacity; §9 what to re-enter on B. **Every command now runs through ansible-navigator** (`run` for playbooks, `exec` for helper scripts); §1 holds the `ansible-navigator.yml` file (TLS with `ca-all.pem`, SSH key and `known_hosts` for a containerized A, kubeconfig for an OpenShift A); §2 creates the vault files through navigator; §12 lists what was verified | All steps verified through ansible-navigator 24.2.0 in the lab |
| `export.yml` | `ignore` (default `false`): `true` reuses the resource JSON files already in `export_dir` and runs only the later steps (phase two, team roles, extras, manifest); stops if a file is missing | Repeat phase two without exporting everything again (4 minutes → 1 minute in the lab) |
| `tasks/import_flow.yml`, the four import playbooks | Phased import: `import_create` and `import_restore` turn the objects pass and the relationships pass on or off; `import_state_file` (`<import_dir>/import-state.json`) records per export which types were created and which objects B refused; a relationships-only run stops if a type was never created (`import_force_restore` overrides) | Import in several shorter runs (tested: `IDENTICAL` to a single run) |
| `tasks/import_labels.yml` (new) | After the relationships pass, attaches the labels B is missing on the imported job templates, workflows and inventories (by ID; never removes one) | awxkit doesn't attach a label that already exists on B: a label shared by several job templates ended up on the first one only (reproduced in the lab); likely the main cause of the missing labels |
| `NAVIGATOR.md` | Rewritten as notes on the configuration and a problems table; the commands are in RUNBOOK. Corrected: navigator's `~/.ssh` mount is not used by SSH in the container | – |
| `vars/migration.example.yml` | `ansible_ssh_private_key_file: /secrets/id_migration` | Phase two on a containerized A |
| `permissions.md` | Hub/EDA not compared; the controller duplicate roles explained | – |

### v1.2.0 bug review (2026-11-29)

Each was confirmed (by a lab run or a unit test of the expression), fixed, and tested again in the lab.

| File | Bug | Fix |
| --- | --- | --- |
| `tasks/import_resource.yml` | Prompts inside workflow nodes and schedules (also schedules nested under job templates, workflows, projects, inventory sources) weren't checked: a credential prompt that isn't on B made the restore fail, and an inventory or execution environment prompt that isn't on B was **silently emptied** by awxkit | Such references are removed and listed in `removed_references` ("inventory prompt", "credential prompt", "execution environment prompt") |
| `tasks/import_resource.yml` | Objects B refused were recognised by **name only**, so a same-name object of another organization was skipped too, and the state file kept it skipped | The refused objects are looked up on B by their whole key; only the missing ones are recorded |
| `tasks/import_resource.yml` | The names of refused objects were never extracted: inside a Jinja statement the backreference `'\1'` becomes a control character, so the state file stayed empty and a workflow could get a node with no job | Names taken between the quotes, without a regex backreference; the error prefix uses `destination_api_prefix` |
| `tasks/import_flow.yml` | The playbook check ran only when job templates were in `import_order`: a phased run with only workflows (or schedules) could create a workflow node on a job template the check leaves out | The check runs when job templates, workflows or schedules are in the run |
| `teams.yml` | The organization name wasn't escaped in the check for B's pre-existing objects: an organization such as `R&D (prod)` never matched, so roles could be applied to B's own objects | Escaped |
| `cleanup.yml` | Teams were deleted first, with their roles: deleting a team that holds Credential Admin left that credential unreadable (HTTP 500), also for a credential the cleanup keeps | The teams' role assignments are removed first, and teams are deleted last |

Checked and found correct: a project still syncing at `import_project_sync_timeout` is reported, not fatal (Ansible keeps `failed_when` when the retries run out).

## Changed files (v1.1.0 and earlier)

| File | Change | Why |
| --- | --- | --- |
| `export.yml` | `vars_files` takes `source_vault_file`. New settings `source_platform`, `source_oc_namespace/deployment/container`, `migration_vault_password_file`. New step that exports team permissions. Manifest records `team_roles_exported`. | Keeps secrets outside the directory. Adds credential decryption on OpenShift beside the containerized path. The vault password encrypts the recovered secrets. Team permissions aren't exported by `ansible.controller.export`. |
| `import.yml` | `vars_files` takes `destination_vault_file`. New settings: `import_skip_types` (organizations, teams), `import_protect_file`, `import_protect_types`, `import_plan_order`, `import_report_file`. Read-only `ansible.controller.export` of B before the first write. A planning pass decides every object before anything is imported. An import report is written at the end. | Protects everything B had before the migration from being overwritten. Skips objects B can't hold (missing organization, missing dependency, personal credential, B's system schedules) instead of failing or silently clearing references. Decisions don't depend on `import_order`, so partial runs and re-runs behave the same. |
| `tasks/import_resource.yml` | With `import_require_secrets` (set only by `first-import.yml`), also skips credentials and notification templates whose secrets are `$encrypted$`. Selects objects by stable key against the protection record, B's organizations and each object's dependencies. Removes references to objects that aren't on B. Clears `$encrypted$` survey password defaults. Removes the inventory "prompt" the export invents for schedules (inventory sources, projects, and job templates when it equals the template's own inventory). Schedules still imported disabled. | Each item fixed a real failure in the rehearsal: `Job Templates must have a project assigned`, `$encrypted$ is a reserved keyword`, `Field is not allowed on launch`, plus a schedule gaining a prompt it doesn't have on A. |
| `tasks/decrypt_credentials.yml` | Two platforms: `containerized` (SSH + `podman exec`, as before) and `openshift` (`oc exec`). Recovers credential **and notification template** secrets. Saves `credentials.json` and `notification_templates.json` **encrypted with ansible-vault** (the plaintext only exists in memory). The base64 stdin fix stays. | Secrets must never be written in plaintext. Notification passwords were lost before. |
| `scripts/decrypt_credentials.py` | Also fills password fields of notification templates (`decrypt_field(nt, 'notification_configuration', subfield=...)`). Reads base64 or plain JSON from stdin. | Notification secrets. The base64 fix stays. |
| `tasks/export_team_roles.yml` (new file, changed again) | Also reads A's **gateway** team assignments on organizations and teams. Reads every page of each list (the API returns at most 200 entries per page); `team_roles_page_size` (default 200) sets the page size. | The gateway owns roles such as Organization Member and Team Member; A's controller doesn't list them, so they were not exported. |
| `collections/requirements.yml` | Adds `ansible.platform >=2.7.0,<2.8.0` | `teams.yml` creates teams on B's gateway |

## New files (v1.1.0 and earlier)

| File | Purpose |
| --- | --- |
| `preflight.yml` | Read-only checks before migrating. Runtime versions, awxkit (no `applications`), reachability/TLS, versions and superuser tokens on A and B, `OPTIONS`+`POST` on every endpoint the import uses (catches `NoneType is not iterable` before any write), and phase-two reach to A's controller. |
| `teams.yml` | New setting `teams_assign_api` (default `gateway`): every role is given through B's gateway (`ansible.platform.role_team_assignment`), as the 2.7 UI does; `controller` keeps the old path. Teams on teams are looked up within their organization. Final step: creates teams on B's gateway (`ansible.platform.team`), creates missing custom role definitions (`ansible.controller.role_definition`), and assigns built-in and custom roles (`ansible.controller.role_team_assignment`, gateway roles with `ansible.platform.role_team_assignment`). Never changes teams or custom roles B already had, nor objects B had before (unless `teams_assign_on_preexisting=true`). Writes `teams-report.json`. |
| `first-import.yml` | Optional first, partial import from an existing export (also one made by the original `export.yml` or without secret recovery). Same as `import.yml`, with `import_require_secrets: true` and its own report (`first-import-report.json`). |
| `permissions.md` | How to prove that team permissions match between A and B with `scripts/team_perms.py` (snapshot each side, compare offline), how to read the result, and the acceptance criteria. |
| `fast-import.yml`, `fast-first-import.yml` | `import.yml` and `first-import.yml` with `import_skip_destination_export: true`: B is not exported. An existing record is used; otherwise an empty one is written (nothing on B protected). |
| `cleanup.yml` | Deletes only the objects a cleanup plan lists (new on B **and** present in A's snapshot), in dependency order, with `ansible.controller` / `ansible.platform` modules. Refuses objects in the protection record. |
| `tasks/destination_preexisting.yml` | With `import_skip_destination_export` (set only by the fast playbooks), never exports B: uses an existing record or writes an empty one. Records B's objects before the first write (read-only export of B), and reuses the record afterwards. On every run it also reads B's organizations: one created after the record (for example `CaC`) is added to it, together with any objects B already has there, which are then protected too. |
| `tasks/object_keys.yml`, `tasks/object_keys_collect.yml` | Stable keys (names within organization/parent) and dependencies, computed the same way for A and B. `collect_orgs` limits collection to given organizations. |
| `tasks/export_team_roles.yml` | Read-only: A's custom role definitions and team role assignments, by name, into `team-roles.json` |
| `scripts/aap_snapshot.py` | Read-only Python (`GET` only): `snapshot`, `compare`, `validate` (A against B, skipping reported objects) and `cleanup-plan`. Secrets appear only as `<secret set>`. |
| `scripts/team_perms.py` | Read-only: every team permission of an AAP resolved to names (controller and gateway views, custom roles), and `compare` of A against B, ignoring what `teams-report.json` lists as skipped |
| `scripts/ee-run.sh` | Runs any command inside the bundled EE with the directory, work dir, secrets, CA bundle, kubeconfig and SSH agent mounted |
| `scripts/with-token.sh` | Starts a command with `AAP_TOKEN` read from a vault file, so tokens never appear on command lines |
| `vars/migration.example.yml` | All settings with placeholders. No secrets. Paths are the ones inside the execution environment (`/secrets`, `/work`). `import_protect_file` has one fixed path, so a newer export directory still uses the first record of B. |
| `RUNBOOK.md` | Offline procedure: commands, expected results, stop conditions, recovery |
| `NAVIGATOR.md` | The same procedure run through `ansible-navigator` instead of `scripts/ee-run.sh`: configuration file, commands, common problems |
| `offline-package/CHECK-IMAGE.md` | Checks whether an `ee-supported-rhel9` image you already have is enough (PASS/FAIL per requirement), and how to use it with `EE_IMAGE` |
| `offline-package/INSTALL.md`, `offline-package/bundle/*` | Dependency bundle (image, collections, awxkit RPM), manifest, checksums |
| `evidence/` | Results of the rehearsals and the actual migration in this environment (see `evidence/EVIDENCE.md`). Not part of the reusable package. |
| `CHANGES.md`, `CHANGES.patch` | This file and the full diff |
| `.gitignore` | Also ignores secrets, bundle archives and environment-specific outputs |

## Destination-side changes in this environment (final status)

B = `https://aap-bastion.gmezamer.rh-igc.com`. All created by the actual migration and left in place:

| Type | Created |
| --- | --- |
| credential type | `mig-test-api-key` |
| credentials (Default) | `bastion-private-lab`, `github-test` (GitHub token), `openshift`, `mig-test-aws`, `mig-test-machine`, `mig-test-machine-key`, `mig-test-registry`, `mig-test-vault`, `mig-test-api` (all secrets set) |
| execution environment | `mig-test-ee` |
| notification templates | `mig-test-email` (SMTP password set), `mig-test-webhook` |
| project | `mig-test-project` (one initial sync job, successful) |
| inventories (Default) | `mig-test-static` (groups, nested groups, hosts, variables), `mig-test-cloud` (with source `mig-test-ec2`), `nginx-inventory`, `test` |
| job templates | `mig-test-jt-check`, `mig-test-jt-deploy` (3 credentials, 2 labels, survey, notifications) |
| workflow | `mig-test-workflow` (4 nodes incl. approval `mig-test-approval`) |
| schedules (all **disabled**) | `mig-test-project-sync`, `mig-test-ec2-sync`, `mig-test-jt-deploy-nightly`, `mig-test-workflow-weekly` |
| labels | `mig-test`, `deploy` |
| organization `CaC` (created by you), then imported into it | credentials `AAP`, `mig-test-scm` (secrets set); project `Github  - AAP WorkShop` (one sync job); job template `CaC operator` |
| teams (gateway) | `Default/ops` (6 role assignments); teams test: `Default/mig-dev`, `Default/mig-auditors`, `CaC/mig-cac` (18 role assignments) |
| custom role definitions | `Inventory Read Compat`; teams test: `mig JT Launcher`, `mig Org Inventory Viewer`, `mig Project Syncer` |
| credential `mig-test-vault` | deleted and re-imported (new ID) after the teams-test cleanup left it unreadable; B then identical to its baseline |

Pre-existing objects on B: **none changed, none removed**. B's own Demo objects and system
cleanup schedules (still enabled) are untouched.

Changes on A (OpenShift source): the `mig-test-*` test objects and team `ops` created earlier at
your request; for the teams test, teams `mig-dev`, `mig-auditors`, `mig-cac`, `mig-test-team`, 3 custom roles and 21 role assignments. Admin API token id 11, used by the migration (kept, see "Open items" in
`evidence/EVIDENCE.md`).
