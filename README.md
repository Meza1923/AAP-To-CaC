# AAP-To-CaC

Export a running Ansible Automation Platform with `ansible.controller.export`
and turn the export into Configuration as Code in the layout of the workshop's
Activity 2.

## How it works

```
AAP ──export──▶ export/aap_export.json ──transform──▶ output/aap_config_as_code/
```

1. **export**: `ansible.controller.export` reads every object (except secrets)
   from the AAP API and saves it as `export/aap_export.json`.
2. **transform**: the Python filters in `filter_plugins/aap_cac.py` turn the
   export into one `vars/main.yml` per kind, and the playbook adds them to a
   copy of `skeleton/aap_config_as_code/`.

Both steps run inside an AAP execution environment through `ansible-navigator`,
so nothing is installed on your machine.

## Setup

Needs `ansible-navigator` and `podman`. Then set the connection:

```bash
export CONTROLLER_HOST=https://<aap-url> CONTROLLER_VERIFY_SSL=true
read -rsp 'AAP token: ' CONTROLLER_OAUTH_TOKEN && export CONTROLLER_OAUTH_TOKEN
```

`ansible-navigator.yml` passes these three variables into the container.

**Token.** In AAP, open your user (top right) and create an API token on its
**Tokens** tab. Scope **Read** is enough for the export; the test and running
the output need **Write**. `read -rs` keeps the token out of files and shell
history. Every export run first checks the token and shows the user it
belongs to; a wrong token, host or certificate setting stops the run with the
reason, before the export starts.

**Execution environment.** `ansible-navigator.yml` uses the local image
`localhost/aap-migration-ee:2.7`. Any EE works if it contains `awxkit`,
`ansible.controller` and `ansible.platform`. To use another, change `image:`
(and set `pull: policy: missing` to download it, after `podman login` for
`registry.redhat.io`). Best: an EE whose `ansible.controller` version
matches your AAP.

## Usage

```bash
ansible-navigator run aap_to_cac.yml                    # export (~5 min) + transform
ansible-navigator run aap_to_cac.yml --tags export      # export only: refresh export/aap_export.json
ansible-navigator run aap_to_cac.yml --tags transform   # transform only: rebuild output/ from the last export
ansible-navigator run aap_to_cac.yml --tags authenticator   # only the gateway authenticators and their maps (~30 s)
ansible-navigator run aap_to_cac.yml --tags instance        # only the instances, instance groups and their links
ansible-navigator run aap_to_cac.yml --tags credentials     # only the credentials and their lookups (e.g. CyberArk)
```

`--tags authenticator` exports the authenticators and their maps, keeps the
rest of the last export, and rebuilds `output/` (a full export must exist).
`--tags instance` does the same for the instances and instance groups, and the
instance groups set on organizations, inventories, job templates and
schedules. `--tags credentials` does the same for the credentials and their
lookups. These tags can go together (`--tags instance,credentials`); with any
other tag the run is a normal full one. `--skip-tags` is
not supported; leave kinds out with `cac_export_kinds` instead.

**Export only some kinds** to save time. The other kinds keep their data from
the last export, so the output is still complete (a full export must exist):

```bash
ansible-navigator run aap_to_cac.yml -e '{"cac_export_kinds": ["role_team_assignments"]}'   # ~30 s
ansible-navigator run aap_to_cac.yml -e '{"cac_export_kinds": ["job_templates", "schedules"]}'
```

Kind names are those of `roles/deploy_<kind>` (`organizations`, `teams`,
`job_templates`, `role_team_assignments`, `instances`, `instance_groups`,
`authenticators`, `authenticator_maps`, `credentials`,
`credential_input_sources`...), plus `notification_templates`. `labels` re-exports the job and workflow templates
they come from. A wrong name stops the run and lists the valid ones.

Result: `output/aap_config_as_code/`, ready to commit and run like Activity 2.
Add `-e cac_output_dir=<folder>` to write elsewhere; the folder must be inside
this project, because `ansible-navigator` mounts only the project folder into
the container.

Job templates and projects whose name matches `cac_exclude_regex` (default
`cac`, any case: `CaC`, `CAC`...) are not generated, nor their schedules: the CaC must
never manage its own job and project (see Activity 2). Give your CaC job and
project such a name, or set another regex, e.g. `-e cac_exclude_regex='^cac-'`;
`-e cac_exclude_regex=` keeps everything.

At the end the playbook lists the manual credentials and the notification
templates the CaC refers to (create them by hand before running the CaC), the users of the
user role assignments, and the authenticator secrets the CaC needs at run time.

## Files

| File | What it is |
|---|---|
| `aap_to_cac.yml` | The playbook: export to `export/aap_export.json`, then write the output. |
| `filter_plugins/aap_cac.py` | Python filters the playbook calls: `aap_export_to_cac` turns the export into the data of the vars files, `aap_cac_without_defaults` leaves out the fields equal to the role's defaults, `aap_cac_yaml` writes it as YAML, `aap_cac_secrets` and `aap_cac_manual_credentials` list what stays manual. |
| `ansible.cfg` | Loads the filters from `filter_plugins/`. |
| `ansible-navigator.yml` | The execution environment and settings for `ansible-navigator run`. |
| `skeleton/aap_config_as_code/` | Copied as is: `deploy_main.yaml`, and one small task file and one defaults file per kind. |
| `tests/` | Round-trip test on a live AAP. |

Only the `roles/deploy_<kind>/vars/main.yml` files are generated. Each entry
holds the options of its module; fields equal to the role's defaults are left
out (see [Defaults](#defaults)). Kinds, in deploy order: instances, credential
types, organizations, teams, labels, credentials, credential lookups, instance
groups, execution environments, projects, inventories,
inventory sources, job templates, workflow job templates (with their nodes),
schedules, custom role definitions, team role assignments, user role
assignments, authenticators, authenticator maps.

### Defaults

`roles/deploy_<kind>/defaults/main.yml` holds the values an entry gets when it
does not set the field itself: `state: present`, and for the simple flags and
numbers the default of AAP (`forks: 0`, `ask_limit_on_launch: false`...). So an
entry lists only what is special about the object:

```yaml
controller_job_templates:
  - name: deploy-web
    organization: CaC
    project: web
    playbook: deploy.yml
    inventory: prod
  - name: old-app
    organization: CaC
    state: absent         # the entry wins over the defaults
```

The defaults are sent to AAP on every run, so a manual change of such a field
is undone too. References to other objects (inventory, project...) and fields
that depend on another one (`scm_*`, `source`...) have no default: they are
always in the entry.

- To change a default, edit it in `skeleton/`, then run the transform again: it
  writes the fields that now differ into the entries, so the existing objects
  keep their values. An edit in `output/` changes every object that leaves
  the field out, and the next transform overwrites it.
- Add only fields that every object of the kind has a value for: an object
  without one would get the default.
- `-e controller_<kind>_defaults=...` replaces the whole dictionary, it does
  not merge: give all its fields.

### Role assignments (RBAC)

`ansible.controller.export` has no role data, so the playbook also reads the
custom role definitions and the team and user role assignments from the API.
An assignment is generated when the CaC manages its object (or refers to it by
name: credentials, notification templates, the `Default` organization) and,
for a team, the team. So assignments on the other built-in objects (`Demo *`)
and on the CaC's own job and project (`cac_exclude_regex`) are not generated.

Git holds names only, e.g.:

```yaml
controller_role_team_assignments:
  - team: ops
    team_organization: CaC
    role_definition: JobTemplate Execute
    object_type: job_templates
    object_name: deploy-web
    object_organization: CaC
```

At run time the CaC looks up the IDs the modules need with the
`ansible.controller.controller_api` lookup. `cac_export_role_definitions`
(default `all`, or a list of names) selects the custom roles to export.
Removing an entry does not revoke the role: set `state: absent`.

### Credentials and lookups (e.g. CyberArk)

A credential is generated when none of its secrets is typed into AAP: every
secret field comes from a lookup (a credential input source: CyberArk Central
Credential Provider or Conjur, HashiCorp Vault...), or it has no secret. Git
then holds its non-secret inputs and the lookup, never a secret:

```yaml
controller_credentials:
  - name: linux-ssh
    organization: Ops
    credential_type: Machine
    inputs:
      username: svc-ansible

controller_credential_input_sources:
  - target_credential: linux-ssh
    target_credential_type: Machine
    target_organization: Ops
    input_field_name: password
    source_credential: cyberark-ccp
    source_credential_type: CyberArk Central Credential Provider Lookup
    source_organization: Default
    metadata:
      object_query: Safe=Linux;Object=svc-ansible
      object_query_format: Exact
```

These stay manual (the run lists them): the lookup credentials themselves
(they hold the lookup's own secret, e.g. the CyberArk client certificate),
credentials with a typed secret (link the secret to CyberArk to move one to
Git), and personal credentials (no organization). Credentials are found by
name, type and organization, as two can share a name.

### Instances and instance groups

For an AAP whose execution and hop nodes are VMs (for example outside the
OpenShift cluster), the playbook reads the instances and the instance groups
from the API; `ansible.controller.export` has neither. The CaC applies them
with `ansible.controller.instance` and `ansible.controller.instance_group`.

- **Instances**: only `execution` and `hop` nodes. Control and hybrid nodes
  belong to the installer or the AAP operator. Peers are listed by receptor
  address (the peer's hostname), so the mesh is rebuilt on any AAP; the CaC
  registers all the nodes first, then sets the peers.
- **Instance groups**: settings, container group pod spec (as is), credential
  (by name, it must exist like other credentials) and the nodes pinned with
  `policy_instance_list`. The built-in `controlplane` and `default` are not
  generated.
- **Links**: the instance groups of organizations, inventories, job templates
  and schedules are kept, in order (AAP tries them in turn).
- `cac_export_instances` (hostnames) and `cac_export_instance_groups` (names)
  select what to export: default `all`.

```yaml
controller_instances:
  - hostname: exec1.dmz.example.com
    node_type: execution
    peers: [hop1.dmz.example.com]
```

Registering a node is half of the job: on a new or rebuilt AAP, download the
node's **install bundle** (Instances > the node > Install bundle) and run it on
the VM; it holds new receptor certificates. The CaC never removes a node (the
API cannot delete one): set `node_state: deprovisioning` in its entry.
Hostnames tie the output to your network: to move to another, edit them.

### Authenticators (gateway)

The playbook reads the gateway's authenticators and authenticator maps, and the
CaC applies them with `ansible.platform.authenticator` and
`ansible.platform.authenticator_map`. `cac_export_authenticators` (default
`all`, or a list of names) selects the authenticators; their maps come with
them. Maps name their authenticator, organization, team and role by name.

The API never returns secrets (LDAP `BIND_PASSWORD`, OIDC/GitHub `SECRET`, SAML
`SP_PRIVATE_KEY`...): it shows `$encrypted$`. Each one becomes a reference to a
variable you give at run time, so Git never holds a secret:

```yaml
controller_authenticators:
  - name: corp-ldap
    type: ansible_base.authentication.authenticator_plugins.ldap
    slug: 3f6c...           # kept: the SSO callback URL contains it
    configuration:
      SERVER_URI: [ldaps://ldap.example.com]
      BIND_DN: cn=aap,ou=svc,dc=example,dc=com
      BIND_PASSWORD: '{{ cac_authenticator_secrets[''corp-ldap''][''BIND_PASSWORD''] }}'
```

`CALLBACK_URL` is left out: the gateway computes it from its own URL and the slug.

## Not generated

- **Notification templates, lookup credentials, credentials with a typed
  secret, personal credentials**: they hold secrets. The CaC refers to them by
  name, so they must exist in AAP first.
- **Survey password defaults** and **host_config_key**: secrets, set them by hand.
- **Users, hosts and groups**: out of scope. User role assignments refer to
  users by name: they must exist in AAP first (the playbook lists them).
- **Built-in objects**: `Default` organization, `Demo *` objects, built-in
  execution environments, system job schedules, sources of constructed
  inventories, the local (database) authenticator, the `controlplane` and
  `default` instance groups, control and hybrid nodes. Maps on the local
  authenticator are generated.
- **Global role assignments** (e.g. `Platform Auditor`): they have no object
  and belong to the gateway.

Also check by hand: constructed inventories (export has no input inventories),
inventory labels (the module has no option for them), and any variables that
might hold secrets.

## Running the output

The same way as Activity 2: a job template with an AAP credential, in an
execution environment with `ansible.controller` and `ansible.platform`.
Outside AAP, from this folder, with a token (scope Write):

```bash
ansible-navigator run output/aap_config_as_code/deploy_main.yaml \
  -e aap_hostname="$CONTROLLER_HOST" -e aap_token="$CONTROLLER_OAUTH_TOKEN" \
  -e aap_validate_certs="$CONTROLLER_VERIFY_SSL"
```

The connection uses the variables of the AAP credential (`aap_hostname`,
`aap_token`, `aap_username`, `aap_password`, `aap_validate_certs`): in AAP the
job template's credential gives them, outside AAP pass them with `-e`.
`deploy_main.yaml` sets them once as `module_defaults` for both collections,
so the roles pass only their entries. With a token, the run uses it; with only
a username and password, it makes a temporary token and deletes it at the end.

If an authenticator has secrets, give them as `cac_authenticator_secrets`,
`{authenticator name: {configuration key: value}}`; the export run lists the
ones needed. In AAP, a custom credential type can inject it as an extra var;
outside AAP, e.g. from an Ansible Vault file: `-e @secrets.vault.yml --ask-vault-pass`.

```yaml
cac_authenticator_secrets:
  corp-ldap:
    BIND_PASSWORD: <the bind password>
```

The CaC only creates and updates; it deletes an object only when its entry
says `state: absent`. A workflow with an approval node reports `changed` on
every run (a quirk of the module), and so does an authenticator with a secret
(the module cannot read the secret back to compare); all other objects are
idempotent.

## Test

`tests/roundtrip.sh` uses only objects named `cactest-a2c-*`: it creates them,
exports and transforms them, deletes them, rebuilds them from the generated
CaC, applies again, undoes manual changes (also of a field left to the defaults), exports again, and checks that
both outputs are identical. Then it deletes the test objects (`KEEP=1` keeps
them). Logs: `tests/work/<step>.log`.

```bash
export CONTROLLER_HOST=https://<aap-url> CONTROLLER_VERIFY_SSL=false
read -rsp 'AAP token: ' CONTROLLER_OAUTH_TOKEN && export CONTROLLER_OAUTH_TOKEN   # scope Write
tests/roundtrip.sh
```

## Troubleshooting

- **`crun: systemd failed to install eBPF device filter`**: podman cannot use
  systemd cgroups on this host. `ansible-navigator.yml` already passes
  `--cgroup-manager=cgroupfs`; remove that line on hosts that don't need it.
- **`ansible-navigator` fails with `undefined symbol: sqlite3_deserialize`**:
  the system `sqlite-libs` is older than Python needs. Run `dnf update sqlite-libs`.
- **Export fails with 404 or `no attribute`**: on AAP 2.5 and later the
  controller API is under `/api/controller/`. The playbook sets this; keep the
  `environment:` lines of the export task if you change it.
