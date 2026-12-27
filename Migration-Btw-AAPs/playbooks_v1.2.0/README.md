> **Start with [RUNBOOK.md](RUNBOOK.md)** for the offline procedure (preflight, export, import,
> teams, validation, recovery), [offline-package/INSTALL.md](offline-package/INSTALL.md) for the
> dependency bundle, and [CHANGES.md](CHANGES.md) for what changed. The sections below describe
> the original design; where they differ, RUNBOOK.md is current.

# Controller migration from A to B through bastions

- **A (source):** containerized all-in-one AAP (gateway, controller, hub and EDA containers on one host).
- **B (destination):** full AAP environment behind a platform gateway.

```
A's bastion                        transfer                 B's bastion
export.yml ──API──> A gateway      export dir ──scp──>       import.yml ──API──> B gateway
     └──SSH──> A host (podman exec, only for decryption)
```

1. On **A's bastion**, `export.yml` writes one JSON file per resource type plus
   `manifest.json`, which marks the export as complete. Users are not exported.
2. Copy the whole directory to **B's bastion**.
3. On **B's bastion**, `import.yml` checks the manifest, then imports each file in
   dependency order. Schedules are imported disabled.

## Bastion setup (both bastions)

```sh
python3 -m pip install --user ansible-core awxkit==<version>   # awxkit must be importable by ansible-playbook's Python
ansible-galaxy collection install -r collections/requirements.yml   # needs an Automation Hub token in ansible.cfg
```

Both playbooks check for awxkit and the API settings before doing anything else.
TLS validation stays on. If a gateway uses an internal CA, add it to the bastion's
trust store (`update-ca-trust`). Use `-e source_validate_certs=false` or
`-e destination_validate_certs=false` only for a test run.

Settings live in the playbooks' `vars:` section; edit them there. Any of them can be
overridden for one run with `-e name=value`. The API tokens are kept in Ansible Vault,
one file per bastion, and never in the playbooks:

```sh
ansible-vault create vars/source_vault.yml        # on A's bastion: vault_source_token: "..."
ansible-vault create vars/destination_vault.yml   # on B's bastion: vault_destination_token: "..."
```

The matching `*.example` files in `vars/` show the expected content. Run each
playbook with `--ask-vault-pass` (or `--vault-password-file`).

## 1. Export on A's bastion

| Setting | Default | Purpose |
| --- | --- | --- |
| `source_host` | set in `export.yml` | A's gateway origin, for example `https://aap-old.example.internal` (no `/api`) |
| `vault_source_token` | `vars/source_vault.yml` (vault) | Administrator API token for A |
| `export_dir` | `./artifacts` | Output directory (created with mode `0700`). Use a fresh one per snapshot. |
| `source_api_prefix` | `/api/controller/` | Controller API path behind A's gateway |
| `phase_two_enabled` | `false` | `true` decrypts credential secrets on A |
| `source_ssh_host` | set in `export.yml` | A's all-in-one host name or IP, reached over SSH (decryption only) |
| `source_ssh_user` | `aap` | Account that installed AAP and owns its rootless Podman containers (decryption only) |
| `source_podman_container` | `automation-controller-task` | Controller task container on A (decryption only) |
| `migration_debug` | `false` | Shows module output for troubleshooting. Can print secrets. |

Without decryption, no SSH is needed:

```sh
ansible-playbook -i localhost, export.yml --ask-vault-pass -e export_dir=/secure/a-to-b-$(date +%F)
```

With decryption, set `source_ssh_host` and `source_ssh_user` in `export.yml`. The
bastion connects with its own SSH key or agent, so check that
`ssh <source_ssh_user>@<source_ssh_host> podman ps` works first and lists
`automation-controller-task`:

```sh
ansible-playbook -i localhost, export.yml --ask-vault-pass \
  -e export_dir=/secure/a-to-b-$(date +%F) -e phase_two_enabled=true
```

After the files are written, the playbook sends `credentials.json` over SSH into
`podman exec -i automation-controller-task awx-manage shell`.
[scripts/decrypt_credentials.py](scripts/decrypt_credentials.py) looks up each
credential by organization, name and credential type (name and kind). It fills the
secret input fields with `decrypt_field`, using A's own key, and returns the file on
stdout. `SECRET_KEY` never leaves A, and nothing is written inside the container.
If any credential is missing, ambiguous (for example personal credentials without
an organization that share a name), or cannot be decrypted, the export fails. It
lists those credentials by name and leaves `credentials.json` unchanged.

Not covered: values taken from external secret backends (credential input sources),
notification-template secrets, and survey password defaults.

`manifest.json` is deleted at the start of each export and written only as the last
step. A directory without it is incomplete and import refuses it.

## 2. Transfer

Copy the directory with an encrypted channel and keep permissions tight:

```sh
scp -rp /secure/a-to-b-2026-11-19 user@new-bastion:/secure/
```

With decryption enabled, `credentials.json` holds plaintext secrets. Keep it out of
source control and delete every copy after validation. Even normal exports can hold
plaintext in ordinary variables (extra_vars, inventory variables).

## 3. Import on B's bastion

| Setting | Default | Purpose |
| --- | --- | --- |
| `destination_host` | set in `import.yml` | B's gateway origin |
| `vault_destination_token` | `vars/destination_vault.yml` (vault) | Administrator gateway token for B |
| `import_dir` | `./artifacts` | The transferred directory |
| `destination_api_prefix` | `/api/controller/` | Controller API path behind B's gateway |
| `import_schedules_enabled` | `false` | `false` imports every schedule disabled; `true` keeps A's enabled state |
| `migration_debug` | `false` | Shows module output. Can print secrets. |

```sh
ansible-playbook -i localhost, import.yml --ask-vault-pass -e import_dir=/secure/a-to-b-2026-11-19
```

Order of operations:

1. Verify `manifest.json`: it exists and all 12 files are present. Nothing on B
   changes if this fails.
2. **Pass 1** creates base objects one type at a time, without `related` data and
   without organizations' `default_environment`. Order: credential types,
   organizations, teams, credentials, execution environments, notifications,
   projects, inventories, inventory sources, job templates, workflows.
3. **Pass 2** writes the full objects again with relationships (credentials on
   templates, survey specs, workflow nodes, hosts and groups, roles, nested
   schedules), then imports schedules.

Pass 2 is needed because awxkit sets a reference to `null`, without an error, when
the referenced object doesn't exist yet.

Things to know:

- **Schedules are imported disabled.** This covers top-level schedules and the ones
  nested under projects, inventory sources and templates, so B doesn't run jobs
  while A is still live. Enable them on B at cutover. Re-running the import
  disables them again unless you pass `-e import_schedules_enabled=true`.
- Organizations and teams are imported through the controller API from their JSON
  files. B's gateway owns these objects, so test this first. If B refuses, the
  import stops at the `organizations` step, before other objects are created.
- Users are not migrated. Create them on B's gateway (or connect the same LDAP/SSO)
  before importing, or role assignments that refer to them are skipped.
- Team memberships and gateway authenticators are not migrated.
- B encrypts the secrets it receives with B's own key. Import is not
  transactional, so a failed task can leave a partial configuration. Fix the cause
  and re-run; existing objects are updated.
- Review projects (first sync), inventories, permissions, workflows and a few
  representative jobs on B afterwards.
- Out of scope: job history, platform settings, Automation Hub content and EDA.
