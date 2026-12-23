# AAP-To-CaC

Export a running Ansible Automation Platform with `ansible.controller.export`
and turn the export into Configuration as Code in the layout of the workshop's
Activity 2.

```bash
ansible-playbook aap_to_cac.yml                    # export (~5 min) + transform
ansible-playbook aap_to_cac.yml --tags transform   # transform the last export again
```

Result: `output/aap_config_as_code/`, ready to commit and run like Activity 2.

## Files

| File | What it is |
|---|---|
| `aap_to_cac.yml` | The playbook: export to `export/aap_export.json`, then write the output. |
| `filter_plugins/aap_cac.py` | Turns the export into the data of the vars files. |
| `skeleton/aap_config_as_code/` | Copied as is: `deploy_main.yaml`, `controller_vars.yml`, and one small task file per kind. |
| `tests/` | Round-trip test on a live AAP. |

Only the `roles/deploy_<kind>/vars/main.yml` files are generated. Each entry
holds the options of its module, and the task passes the entry to the module
as is. Kinds, in deploy order: credential types, organizations, teams, labels,
execution environments, projects, inventories, inventory sources, job
templates, workflow job templates (with their nodes), schedules.

## Not generated

- **Credentials and notification templates**: they hold secrets. The CaC refers
  to them by name, so they must exist in AAP first. The playbook lists them at
  the end.
- **Survey password defaults** and **host_config_key**: secrets, set them by hand.
- **Users, hosts and groups**: out of scope.
- **Built-in objects**: `Default` organization, `Demo *` objects, built-in
  execution environments, system job schedules, sources of constructed inventories.

Also check by hand: constructed inventories (export has no input inventories),
inventory labels (the module has no option for them), and any variables that
might hold secrets.

## Running the output

The same way as Activity 2: a job template with an AAP credential, in an
execution environment with `ansible.controller` and `ansible.platform`.
Outside AAP:
`ansible-playbook output/aap_config_as_code/deploy_main.yaml -e aap_hostname=... -e aap_username=... -e aap_password=...`
(or `-e cac_token=...` to use an existing token).

The CaC only creates and updates; it deletes an object only when its entry
says `state: absent`. A workflow with an approval node reports `changed` on
every run (a quirk of the module); all other objects are idempotent.

## Setup

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export CONTROLLER_HOST=https://<aap-url> CONTROLLER_USERNAME=<user> \
       CONTROLLER_PASSWORD=<password> CONTROLLER_VERIFY_SSL=true
```

`ansible.controller` and `ansible.platform` must be installed. `ansible.platform`
is not on public Galaxy: get both from Automation Hub, or copy them from the
AAP execution environment into `collections/` (not committed).

## Test

`tests/roundtrip.sh` uses only objects named `cactest-a2c-*`: it creates them,
exports and transforms them, deletes them, rebuilds them from the generated
CaC, applies again, undoes a manual change, exports again, and checks that
both outputs are identical. Then it deletes the test objects (`KEEP=1` keeps them).
