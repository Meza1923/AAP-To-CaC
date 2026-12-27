# Credentials migration (A → B)

Copies the credentials of one AAP (A) to another (B), **with their secret values**, plus the custom
credential types they use. Works with AAP on OpenShift or containerized.

| File | Purpose |
|---|---|
| `export-credentials.yml` | Reads the credentials from A and saves them in one file encrypted with ansible-vault |
| `decrypt_credentials.py` | Run by the export inside A's controller to recover the secret values |
| `import-credentials.yml` | Creates the credentials on B and checks they are there |

You need: an admin API token for A and one for B, an execution environment (EE) with
`ansible.controller` and `oc`, and the organizations already created on B.

---

## 1. Before running (prepare ansible-navigator)

**1.1 Create the folders** on the machine where you run `ansible-navigator`:

| Folder | Holds | Why |
|---|---|---|
| `/secure` | `vault-pass` (the vault password); on OpenShift A, a copy of your kubeconfig | Secrets stay outside the playbook folder; mounted read-only into the EE as `/secrets` |
| this folder (e.g. `~/credentials_v1.0.0`) | the playbooks; the export and the report are written here | Mounted automatically by `ansible-navigator`; run every command from here |

```bash
mkdir -p /secure && chmod 700 /secure
read -rs P; printf '%s\n' "$P" > /secure/vault-pass; unset P; chmod 600 /secure/vault-pass
# OpenShift A only: log in, then copy the login into /secure
oc login https://api.<cluster>:6443 && cp ~/.kube/config /secure/kubeconfig && chmod 600 /secure/kubeconfig
```

**1.2 Create `ansible-navigator.yml` in this folder** (`ansible-navigator` reads it from the
current directory):

```yaml
---
ansible-navigator:
  mode: stdout
  execution-environment:
    enabled: true
    container-engine: podman
    image: <registry>/<your-ee>:<tag>          # the EE with ansible.controller and oc
    pull:
      policy: missing                          # "never" if the image is only local (air-gapped)
    container-options:
      - --network=host
    volume-mounts:
      - {src: /secure, dest: /secrets, options: ro}
    environment-variables:
      set:
        ANSIBLE_VAULT_PASSWORD_FILE: /secrets/vault-pass
        KUBECONFIG: /secrets/kubeconfig        # OpenShift A only; remove otherwise
  playbook-artifact:
    enable: false                              # don't keep run artifacts on disk
  logging:
    file: /tmp/ansible-navigator.log           # keeps navigator's own log out of this folder
```

`ANSIBLE_VAULT_PASSWORD_FILE` gives every command the vault password, so **don't add
`--vault-password-file`** to the commands below: ansible-vault refuses two passwords.

Containerized A only (SSH to A's host): put the SSH key and `known_hosts` in `/secure`, add
`- {src: /secure/known_hosts, dest: /root/.ssh/known_hosts, options: ro}` to `volume-mounts`, and
set `ansible_ssh_private_key_file: /secrets/<key>` in `export-credentials.yml`.

Check it works: `ansible-navigator exec -- "ansible-galaxy collection list | grep controller"`.

**1.3 Encrypt each token** and paste the output into the playbook instead of `source_token: ""`
(`export-credentials.yml`) or `destination_token: ""` (`import-credentials.yml`):

```bash
read -rs T; printf %s "$T" | ansible-navigator exec -- \
  "ansible-vault encrypt_string --stdin-name source_token"; unset T
```
For B, use `--stdin-name destination_token`.

**1.4 Set the variables at the top of each playbook:**
- `export-credentials.yml`: `source_host`, `source_platform`. On OpenShift also `source_oc_namespace`,
  `source_oc_deployment` and `source_oc_container` (`oc get deploy -n <namespace> | grep task`).
- `import-credentials.yml`: `destination_host`.

---

## 2. Running the playbooks

**2.1 Export from A:**
```bash
ansible-navigator run export-credentials.yml
```

**2.2 Copy `credentials-export.json`** into this folder on the machine that runs the import, if
it's another one (it stays encrypted; use the same vault password there).

**2.3 Dry run on B** (reads B only, changes nothing):
```bash
ansible-navigator run import-credentials.yml -e dry_run=true
```

**2.4 Import into B:**
```bash
ansible-navigator run import-credentials.yml
```

---

## 3. After running (check the outcome)

| Step | Expected outcome |
|---|---|
| Export | `failed=0`, the message `Saved N credentials and M custom credential types ... Left out: X`, and `credentials-export.json` starting with `$ANSIBLE_VAULT` |
| Dry run | Lists `credentials_to_create`, `credentials_to_update` and `left_out` with a reason for each |
| Import | `failed=0` and `Imported N credentials ... Missing on B after the import: 0` |
| Report | `credentials-import-report.json`: `imported`, `left_out` (with reasons), `missing_on_b_after_import` and `errors` empty |
| On B | The credentials appear in the UI; their secret fields show as `Encrypted` |

Then:
- **Give the users and teams their roles on the credentials again on B** (not migrated).
- **Delete `credentials-export.json`** when you're done: it holds every secret, encrypted.

## Good to know

- **Re-running is safe.** Credentials already on B are not changed. Add `-e overwrite_existing=true`
  to update them with A's values.
- **Only some organizations:** `-e '{"export_organizations": ["Org1", "Org2"]}'` on the export.
- **If a credential can't be decrypted,** the export stops and saves nothing. Fix it on A, or add
  `-e export_allow_partial=true` to export the others.
- **Not migrated:** personal credentials (no organization), credential lookups (CyberArk, HashiCorp
  Vault input sources), and roles.
