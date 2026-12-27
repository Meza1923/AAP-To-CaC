# Offline migration runbook

Migrates automation controller objects from AAP A to AAP B with `ansible.controller.export` /
`ansible.controller.import`, then teams and their permissions with `teams.yml`. Everything runs
inside the bundled execution environment (`ee-supported-rhel9`, AAP 2.7), run with `ansible-navigator`:
playbooks with `ansible-navigator run`, helper scripts with `ansible-navigator exec`. The bastion needs
podman and ansible-navigator. Every command below was run through ansible-navigator 24.2.0 in the test
environment (§12). More on the configuration and its problems: [NAVIGATOR.md](NAVIGATOR.md).

Tested end to end: A = AAP 2.7 on OpenShift, B = AAP 2.7 containerized all-in-one. Your run:
A = containerized all-in-one (`source_platform: containerized`). See "Not verified" at the end.

## Steps at a glance

What is and isn't migrated: see [What is migrated](#what-is-migrated). Do the steps in this order. Don't start a step until the previous one meets its definition of done
(DoD). The sections below have the exact commands.

| # | Step (section) | Prerequisites | Expected outcome | Definition of done |
| --- | --- | --- | --- | --- |
| 1 | Gather what you need (§0) | Superuser accounts on A and B; SSH access to A's host as the AAP install user | Two admin tokens, a vault password, the CA certificate(s), working SSH | Tokens created on A's and B's gateway (scope *write*). `ssh <user>@<A host> podman ps` lists `automation-controller-task`. You have the CA PEM of A and B. |
| 2 | Install offline (§1) | Step 1. This directory and `offline-package/bundle/` copied to the bastion; podman and ansible-navigator installed | The execution environment image is available in podman; `ansible-navigator.yml` in this directory | `sha256sum -c SHA256SUMS`: every line `OK`. `podman images` lists `localhost/aap-migration-ee:2.7`. Or, if you use your own image, [CHECK-IMAGE.md](offline-package/CHECK-IMAGE.md) ends with `RESULT: this image is enough`. `ansible-navigator exec -- "ls /secrets /work"` lists both directories. |
| 3 | Prepare the secrets (§2) | Step 2 | `/secure` holds the vault password, two token vault files and `migration.yml` | `/secure` is mode 0700. `vault-pass` is mode 0600. `source_vault.yml` and `destination_vault.yml` start with `$ANSIBLE_VAULT;1.1;AES256`. `migration.yml` is filled in, using `/secrets/...` and `/work/...` paths. No token is in this directory, the shell history or `migration.yml`. |
| 4 | Preflight, read-only (§3) | Step 3. `phase_two_enabled: true` in `migration.yml` | All checks pass; nothing changes on A or B | `Preflight passed`, `failed=0`, `TLS verification: A on, B on`. |
| 5 | Baseline, read-only (§4) | Step 4 passed. Nothing has been imported into B yet. | Snapshots of B before any write, and of A | `/work/b-baseline.json` and `/work/a-source.json` exist and print object counts. Keep both until the migration is accepted. |
| 6 | Export from A (§5) | Steps 4 and 5. A new, empty `export_dir`. | One JSON file per type, `team-roles.json`, `manifest.json`; secrets recovered and encrypted | `Export complete ... (secrets decrypted: True)`, `failed=0`. `credentials.json` and `notification_templates.json` start with `$ANSIBLE_VAULT`. |
| 6b | Pre-check, read-only (§5b) | Step 6 complete | A list of what the import will leave out or change, and of what the export can't carry | `precheck.py` run in its three modes. Every finding fixed on A (then step 6 again) or accepted, and the accepted ones noted for cutover (step 10). |
| 7 | Import into B (§6) | Step 6b done. The organizations you want migrated exist on B's gateway. | Objects created on B; schedules disabled; B's own objects untouched | `failed=0`, or `B refused part of the import` with every entry under `failures` in the report explained (for example a host/group clash accepted in 6b). `import-report.json` read, and each skipped object is either accepted or fixed and imported again. `destination-preexisting.json` (at `import_protect_file`) exists and is kept. |
| 8 | Teams and permissions (§7) | Step 7 `failed=0`. For AD teams, B's authenticator maps produce the same team names. | Teams created on B's gateway, custom roles created, built-in and custom roles assigned | `failed=0`. `teams-report.json` read; every skipped assignment accepted. `team_perms.py compare`: `"result": "SAME"`, or only the known controller duplicate described in §7. |
| 9 | Validate (§8) | Steps 7 and 8 done | B equals A for everything migrated; B's own objects unchanged | `validate`: only the known differences. `compare` against the baseline: only `extra` entries, no `changed` or `missing`. Jobs: only project updates. `import.yml` and `teams.yml` run again, then `compare` with the previous snapshot: `IDENTICAL`. |
| 10 | Cutover (§9) | Step 9 accepted. You've decided when A stops running jobs (its schedules), so nothing runs twice. | B takes over | Needed schedules enabled on B. Values the migration can't carry are re-entered on B (§9: personal credentials, survey password defaults, instance groups, credential lookups, label prompts, organization settings, webhooks). Projects synced. A representative job of each kind ran successfully on B. |
| 11 | Finish (§11) | Step 10 done | No secrets or migration access left behind | Both migration tokens revoked. `/secure` and the export directories deleted, or archived as your policy requires (the exports hold vault-encrypted secrets). |
| R | Failure recovery (§10), only when needed | Any step from 7 on failed or gave an unexpected result; the baseline from step 5 | B back to its state before the migration | `cleanup-plan` has no `unexplained_new_objects`. After `cleanup.yml`, `compare` with the baseline: `"result": "IDENTICAL"`. Only then fix the cause and continue from step 6 or 7. |

## What is migrated

**Yes**: imported as on A. **Partly**: imported, but something listed is not. **No**: not imported;
re-create it on B (§9). `precheck.py` (§5b) lists every "Partly" and "No" case found in your data.

| Object | Migrated | Details, and what to do |
| --- | --- | --- |
| **Organizations** | No | The gateway owns them: create them on B's gateway before the import. Objects in an organization missing on B are left out |
| Organization settings (Galaxy credentials, default EE, max hosts, notifications on the organization) | No | `precheck.py destination` compares them; set them on B. Galaxy credentials matter for project syncs that install collections |
| **Teams** | Yes | `teams.yml`, on B's gateway, in their organization |
| Team roles (built-in and custom), custom role definitions | Yes | `teams.yml`; check with `team_perms.py` (permissions.md). Roles on objects that weren't imported are skipped and reported |
| Team membership, users, roles given to users | No | Users come from LDAP/SSO on B; memberships from B's authenticator maps |
| **Credential types** (custom, with injectors) | Yes | |
| **Credentials** owned by an organization | Yes | Secrets included when phase two runs (§5) |
| Credentials owned by a team | Yes | Imported in the team's organization; the team keeps its access through its role |
| Personal credentials (owned by a user) | No | Give them an organization on A and export again, or re-create them on B |
| Credentials with an external lookup (credential input source) | Partly | The credential is imported, the lookup isn't: the field is empty. Re-create the lookup on B |
| **Execution environments** | Yes | B must be able to pull the image (your registry). AAP's own EEs (for example Control Plane) stay B's |
| **Notification templates** | Yes | Secrets included with phase two. Their attachments to job templates, workflows, projects and inventory sources are imported |
| **Projects** (SCM) | Yes | All SCM settings (branch, commit, refspec, update and clean options, timeouts, credential). B syncs them itself, so it needs access to the Git server |
| Manual projects (local directory) | No, by default | Copy the directory to B's projects directory, then import with `-e import_manual_projects=true` |
| **Inventories** (static) | Yes | Hosts, groups (nested), variables, disabled hosts, labels |
| Hosts with the same name as a group in one inventory | No | B refuses the host; reported under `failures`. Rename one of them on A or in the inventory source |
| Smart inventories | Yes | Host filter; B computes the hosts |
| Constructed inventories | Yes | Including their input inventories (exports made with v1.2.0; older exports: inputs missing) |
| Instance groups of inventories, job templates and organizations | No | Not exported. Set them on B; check that the group exists there, and of which kind |
| **Inventory sources** | Yes | Settings, credential, schedules, notifications |
| Inventory sources of type `file` (from `awx-manage inventory_import`) | No | B can't hold them; the hosts and groups they loaded are imported with the inventory |
| **Job templates** | Yes | All settings, "prompt on launch" options, survey, credentials, labels, notifications, schedules, provisioning callback key, webhook service and credential |
| Job templates whose playbook isn't in their project on B | No | Left out with a reason (the playbook was removed from the branch, or the project didn't sync on B) |
| Several credentials of the same type on one job template | Partly | The first one is kept (Vault credentials: one per vault ID); the others are in `removed_references` |
| Survey password defaults | No | Cleared (the export doesn't carry them); re-enter them on B |
| Webhook keys | No | B makes new keys and URLs; update the Git server at cutover |
| **Workflows** | Yes | Nodes of every kind (job template, project sync, inventory sync, approval, nested workflow), links, convergence, node prompts, survey, labels, notifications (approvals included), schedules |
| Label and instance group prompts on workflow nodes | No | Not exported. Set them on B |
| Workflows with a node on a job template that isn't imported | No | Left out with a reason (removing the node would change what the workflow does) |
| **Schedules** | Yes | Rules (time zone, exceptions, end), prompts (extra variables, inventory, credentials). **Imported disabled**: enable them at cutover (§9) |
| Label prompts on schedules | No | Not exported. Set them on B |
| System job schedules (cleanup jobs) | No | B keeps its own |
| Controller settings (job settings, logging, ...) | No | Not exported or compared. Compare them by hand |
| Instance groups themselves (including container groups and their pod specs) | No | Configure them on B |
| Automation Hub and Event-Driven Ansible content, and team roles on it | No | Out of scope; `precheck.py source` lists the team roles |
| Job history, activity stream | No | Stay on A |

## 0. What you need

| Item | Where it comes from |
| --- | --- |
| This directory | Copy as is |
| `offline-package/bundle/` | Image, collections, awxkit RPM, `SHA256SUMS`, `MANIFEST.json` (see `offline-package/INSTALL.md`) |
| Admin API token for A and for B | Create them yourself (gateway UI: user → Tokens, scope *write*). Superuser required on both. |
| A vault password | You choose it. It encrypts the token files and the exported secrets. |
| CA certificate(s) of A and B | Your PKI. Needed to keep TLS verification on. |
| SSH access to A's host as the AAP install user | Only for credential and notification secrets (phase two) on a containerized A: a key for that user (§1) |
| ansible-navigator | From the AAP RPM repositories (`dnf install ansible-navigator` from your local mirror). Not in the bundle. |

Secrets never go on a command line, in `migration.yml` or in this directory.

## 1. Install offline (once per bastion)

```sh
cd playbooks/offline-package/bundle
sha256sum -c SHA256SUMS                         # every line: OK
gunzip -c ee-supported-rhel9-2.7.oci.tar.gz | podman load
podman images localhost/aap-migration-ee:2.7    # one image listed
```
Stop if a checksum fails or the load fails.

Create `/secure` (secrets, mode 0700) and `/work` (exports, snapshots, reports):
```sh
umask 077
mkdir -p /secure /work
```

Save this as `ansible-navigator.yml` **in this directory** (navigator reads it from the current
directory), and change the lines marked `<-`:
```yaml
---
ansible-navigator:
  mode: stdout
  execution-environment:
    enabled: true
    container-engine: podman
    image: localhost/aap-migration-ee:2.7      # <- or your ee-supported-rhel9 image (name:tag, not an ID)
    pull:
      policy: never                            # air-gapped: never contact a registry
    container-options:
      - --network=host
      # - --cgroups=disabled                   # <- only if podman fails with "eBPF device filter"
    volume-mounts:
      - {src: /work, dest: /work}
      - {src: /secure, dest: /secrets, options: ro}
      - {src: /secure/ca-all.pem, dest: /tmp/ca-all.pem, options: ro}        # <- TLS: see below
      # containerized A (phase two over SSH):
      - {src: /secure/known_hosts, dest: /root/.ssh/known_hosts, options: ro} # <- A's host key
      # OpenShift A (phase two with oc exec): instead of the line above
      # - {src: /root/.kube/config, dest: /kube/config, options: ro}
    environment-variables:
      set:
        ANSIBLE_HOST_KEY_CHECKING: "True"
        REQUESTS_CA_BUNDLE: /tmp/ca-all.pem    # <- TLS: see below
        SSL_CERT_FILE: /tmp/ca-all.pem
        # KUBECONFIG: /kube/config             # <- OpenShift A only
  playbook-artifact:
    enable: false                              # don't keep a file with every task's output
  logging:
    file: /work/ansible-navigator.log          # a path on the bastion
```
- **TLS:** `ca-all.pem` replaces the container's trust list, so it holds the system CAs **and** yours:
  `cat /etc/pki/tls/certs/ca-bundle.crt /path/to/ca-of-A.pem /path/to/ca-of-B.pem > /secure/ca-all.pem`.
  Keep `*_validate_certs: true` in `migration.yml`.
- **Phase two on a containerized A (SSH):** the playbook connects as `source_ssh_user` to `source_ssh_host`
  (A's real host name, not `localhost`). Put a key that this user accepts in `/secure`, and A's host key
  in `/secure/known_hosts` (the container's SSH reads `/root/.ssh/known_hosts`, not your `~/.ssh`):
  ```sh
  ssh-keygen -t ed25519 -N '' -f /secure/id_migration        # then add /secure/id_migration.pub to
                                                             # ~<source_ssh_user>/.ssh/authorized_keys on A
  ssh-keyscan -t ed25519 <A host> > /secure/known_hosts       # check the fingerprint with A's admin
  ```
  and in `migration.yml`: `ansible_ssh_private_key_file: /secrets/id_migration`.

Check the setup (from this directory):
```sh
ansible-navigator exec -- "ls /secrets /work"
```

## 2. Prepare the secrets (once)

Run these from this directory. `/secrets` is read-only in the container, so each vault file is
written to `/work` and then moved into `/secure`. The tokens are typed without echo, go through a
pipe only, and are never written unencrypted:
```sh
umask 077
read -rs VP; printf '%s\n' "$VP" > /secure/vault-pass; unset VP     # vault password, never echoed
read -rs T; printf 'vault_source_token: "%s"\n' "$T" \
  | ansible-navigator exec -- "ansible-vault encrypt --vault-password-file /secrets/vault-pass --output /work/source_vault.yml -"; unset T
read -rs T; printf 'vault_destination_token: "%s"\n' "$T" \
  | ansible-navigator exec -- "ansible-vault encrypt --vault-password-file /secrets/vault-pass --output /work/destination_vault.yml -"; unset T
mv /work/source_vault.yml /work/destination_vault.yml /secure/
cp vars/migration.example.yml /secure/migration.yml                   # then edit it (hosts, export_dir, ...)
```
The file names `source_vault.yml`, `destination_vault.yml` and `vault-pass` in `/secure` are what
`scripts/with-token.sh` expects. Keep `/secure` off shared storage; delete it after the migration.

Run every command below **from this directory** (where `ansible-navigator.yml` is), after:
```sh
VP="--vault-password-file /secrets/vault-pass -e @/secrets/migration.yml"
```
Helper scripts run as `ansible-navigator exec -- "<command>"`: the whole command in **one quoted
string**, not wrapped in `bash -c`. While TLS checking is skipped, add `--insecure` to the helper
scripts (`aap_snapshot.py`, `team_perms.py`, `precheck.py`).

## 3. Preflight (read-only)

```sh
ansible-navigator run preflight.yml -i localhost, $VP
```
Expected, in this order: `ansible-core 2.16.19`; `ansible.controller 4.8.4, ansible.platform
2.7.20260630`; one line per side with gateway/controller versions and `superuser: True`; `All 12
endpoints on B answer OPTIONS with POST allowed.`; `A answers all 12 endpoints.`; `Preflight
passed`, ending with `TLS verification: A on, B on`.

**Stop if:**
- **A token is not a superuser's:** create the token as a superuser.
- **"These endpoints would make ansible.controller.import fail":** the token, the proxy (set `no_proxy` for both hosts) or the URL is wrong. This is the `NoneType is not iterable` error, caught before any write.
- **TLS errors:** fix `/secure/ca-all.pem` (system CAs and yours). Don't switch verification off for the real run.
- **Phase-two check fails:** the key (`ansible_ssh_private_key_file`), `/secure/known_hosts`, `source_ssh_user`, `source_ssh_host` (not `localhost`), or the container name (`podman ps` as that user).

## 4. Baseline of B (read-only, before any write)

```sh
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/aap_snapshot.py snapshot --host https://<B> --out /work/b-baseline.json"
ansible-navigator exec -- "scripts/with-token.sh source python3 scripts/aap_snapshot.py snapshot --host https://<A> --out /work/a-source.json"
```
Each prints the object counts. Keep both files: they're the acceptance reference.

## 5. Export from A (fresh, every time)

```sh
ansible-navigator run export.yml -i localhost, $VP
```
Expected: `Export complete in <export_dir> (secrets decrypted: True)`, `failed=0`.
`credentials.json` and `notification_templates.json` start with `$ANSIBLE_VAULT;1.1;AES256`
(check with `head -c 30`); every other file is plain JSON, mode 0600. `extras.json` holds what
the export itself leaves out and the import restores (the input inventories of constructed inventories).

**Stop if** `Credential decryption failed on A`. The message lists credentials as *not found*,
*ambiguous* (personal credentials sharing a name) or *decryption failed*. Fix those on A or
accept losing them, then export again. Always export again into a **new** directory for a new
snapshot of A.

**Repeat only the later steps** of an export (for example after phase two failed): run it again into
the **same** `export_dir` with `-e ignore=true`. It reuses the JSON files already there (it stops if
one is missing) and runs phase two, team roles, extras and the manifest again. In the test, 1 minute
instead of 4. A's changes since that export are not picked up.
```sh
ansible-navigator run export.yml -i localhost, $VP -e ignore=true
```

**`Service Unavailable (503)`** during the export: A was overloaded (seen on a small test A). Wait a
minute and run the export again (without `ignore`).

## 5b. Pre-check (read-only)

[scripts/precheck.py](scripts/precheck.py) lists, before the import, what the import will leave out or
change and what `ansible.controller.export` can't carry. It only reads (local files and GET requests).
Run it in three modes:
```sh
# offline, on the export (anywhere)
ansible-navigator exec -- "python3 scripts/precheck.py export /work/<export_dir> --vault-password-file /secrets/vault-pass --out /work/precheck-export.json"
# on A's bastion
ansible-navigator exec -- "scripts/with-token.sh source python3 scripts/precheck.py source https://<A> --out /work/precheck-source.json"
# on B's bastion, with the export (best after a first import, when B's projects exist and have synced)
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/precheck.py destination https://<B> /work/<export_dir> --vault-password-file /secrets/vault-pass --out /work/precheck-destination.json"
```
Each finding says what happens and what to do:

| Check | What happens in the import | What to do |
|---|---|---|
| `host-group-clash` | B refuses the host (a host and a group with the same name in one inventory; A got them from a sync). Reported under `failures`; the rest is imported | Rename one of them on A or in the inventory source, or sync the inventory source on B |
| `file-inventory-source` | Left out (a source left by `awx-manage inventory_import`) | Nothing, unless the inventory must be reloaded |
| `manual-project` | Left out, with its job templates | Copy the directory into B's projects directory, then import with `-e import_manual_projects=true` |
| `personal-credential` | Left out; its job templates lose it | Give it an organization on A and export again, or recreate it on B |
| `team-credential` | Imported as an organization credential; the team keeps access through its role | Nothing |
| `same-type-credentials` | The first one of each type is kept; the others are in `removed_references` | Choose the right one on A, or attach it on B |
| `survey-password-default` | The default is cleared | Re-enter it on B if needed |
| `dangling-node` | A workflow node with no job (its target was deleted on A) | Fix or remove the node |
| `constructed-no-extras` | The export predates v1.2.0: no input inventories on B | Export again |
| `instance-groups`, `node-instance-group-prompt` | Not exported | Set them on B by hand (§9) |
| `credential-lookup` | Not exported: the field is empty on B | Recreate the lookup on B (§9) |
| `node-label-prompt`, `schedule-label-prompt` | Not exported | Set them on B by hand (§9) |
| `webhook` | B makes a new webhook key and URL | Update the Git webhook at cutover (§9) |
| `hub-eda-team-role` | Not migrated (Hub and EDA are out of scope) | Recreate it once that content exists on B |
| `playbook-missing`, `project-not-synced` | The job template is left out (the import checks this too, see §6) | Restore the playbook in the repository, or fix the project's sync on B |
| `organization-missing`, `organization-setting` | Organizations aren't imported: objects in a missing one are left out; B keeps its own Galaxy credentials, default EE and max hosts | Create the organization, or set the setting on B (Galaxy credentials matter for syncs that install collections) |

## 6. Import into B

```sh
ansible-navigator run import.yml -i localhost, $VP
```
The first run against a B records B's existing objects in `import_protect_file` (`/work/destination-preexisting.json` in the example settings; without that setting, `<import_dir>/destination-preexisting.json`)
(`B's objects recorded at ... are never overwritten: N objects`). Every later run reuses it.
Never delete that file once anything has been imported.

How a run goes:
1. Every object is decided first (nothing is written).
2. Credential types, credentials, execution environments, notification templates and projects are created.
3. **Playbook check:** the import waits for each project's sync on B (up to `import_project_sync_timeout`,
   600 s), reads B's playbook list, and leaves out job templates whose playbook isn't there. B refuses
   such a job template ("Playbook not found for project"), both when the playbook was removed from the
   branch and while the project's first sync hasn't finished. Workflows and schedules that need a
   left-out job template are left out too.
4. The other types are created, then every relationship is restored (labels, surveys, credentials,
   hosts and groups, workflow nodes, schedules), then the input inventories of constructed inventories.
   Last, the labels are checked: awxkit doesn't attach a label that already exists on B (a label shared
   by several job templates would be on the first one only), so the import attaches the missing ones
   (`Labels: N labelled objects checked, M labels attached ...`).
5. **If B refuses something** (for example a host with the same name as a group), the rest is still
   imported: the run goes on and ends with `B refused part of the import in N step(s)`, and the errors
   are under `failures` in the report. Objects B refused when creating them are left out of what
   depends on them. Fix the cause and run the import again.

Creating many projects at once starts all their syncs at once. Check that B's task capacity can take
them; a project whose sync fails is reported, and its job templates are left out until it syncs.

Expected: `failed=0` (or only `failures` you accepted in step 6b), then `Import finished. Not imported:
types ['organizations', 'teams'], and <N> objects ...`. Read `<import_dir>/import-report.json`. Every
skipped object has a reason:

| Reason | Meaning, and what to do |
| --- | --- |
| existed on B before the migration, not overwritten | B keeps its own version (for example Red Hat's demo objects) |
| organization X does not exist on B | Create organization X on B's gateway, then run `import.yml` again. The run prints `New organizations on B: [X]` and protects anything B already has in X. |
| no organization (personal credential) | Users are not migrated. Recreate the credential by hand. |
| has no project on A / needs ... which is not on B | A dependency was skipped. Fix that first, then run again. |
| system job schedule | B keeps its own cleanup schedules |
| playbook X is not in project P on B (branch b) | The playbook was removed from that branch. Restore it in the repository, or change or remove the job template on A |
| project P did not sync on B / was still syncing | Fix the project's sync on B (SCM access in the air gap, SCM credential), or wait, then run the import again |
| B refused it when it was created | The error is under `failures`. Fix it, then run again |
| inventory source of type "file" | Left by `awx-manage inventory_import`; its hosts and groups are imported with the inventory |
| manual project | Copy the directory to B first (see §5b) |

`removed_references` lists links dropped so the import could succeed: a survey password default
(re-enter it on B), a credential that isn't on B, the second credential of one type on a job template
(B allows one per type, except Vault credentials with different vault IDs), an input inventory of a
constructed inventory that isn't on B, or an inventory, execution environment or credential **prompt** of a
workflow node or schedule that points to an object not on B (set the prompt on B by hand).

**Stop if** the run fails before `Import finished`, or `failures` holds something you didn't expect.
Then go to section 10 (recovery).

### Optional: import in phases

A run has two passes: **objects** (create) and **relationships** (labels, surveys, credentials of job
templates, hosts and groups, workflow nodes, schedules, constructed inventory inputs). `import_create`
and `import_restore` turn each pass on or off, and `import_order` chooses the types. For example, the
objects in three runs, then every relationship in one run:
```sh
D=/work/<export_dir>
ansible-navigator run import.yml -i localhost, $VP -e import_restore=false -e import_report_file=$D/import-report-1.json \
  -e '{"import_order": ["credential_types", "credentials", "execution_environments", "notification_templates", "projects"]}'
ansible-navigator run import.yml -i localhost, $VP -e import_restore=false -e import_report_file=$D/import-report-2.json \
  -e '{"import_order": ["inventory", "inventory_sources"]}'
ansible-navigator run import.yml -i localhost, $VP -e import_restore=false -e import_report_file=$D/import-report-3.json \
  -e '{"import_order": ["job_templates", "workflow_job_templates"]}'
ansible-navigator run import.yml -i localhost, $VP -e import_create=false -e import_report_file=$D/import-report-4.json
```
- **Keep the phases in this order.** Each type needs the ones before it on B (projects before job templates,
  inventories before inventory sources).
- **Between the phases, B isn't usable yet:** inventories have no hosts or groups, and job templates have no
  credentials, survey or labels, until the relationships run. Schedules are imported only in that run.
- Every run still decides **all** objects first, so the phases always agree on what is imported.
- **`<import_dir>/import-state.json`** records, for this export, which types were created and which objects
  B refused. Later runs use it, so nothing is linked to an object that isn't on B (for example, a
  workflow node to a job template B refused in phase 3). It starts again for a new export.
- **A relationships-only run stops** if a type in `import_order` was never created for this export, and
  names it. If those types were imported before the state file existed, add `-e import_force_restore=true`.
- Give each run its own `import_report_file`: the report of a run replaces the previous one of the same name.
- In the test, the four runs took 3.5, 0.5, 1 and 2 minutes, and the result on B was `IDENTICAL` to a single run.

### Optional: a first import from an export you already have

`first-import.yml` imports what an existing export can give without secrets or manual fixes. That
includes exports made by the original `export.yml`, or without secret recovery. It's the same as
`import.yml`, except that it skips credentials and notification templates whose secret values
aren't in the export (`$encrypted$`), and everything that needs them. For example, a skipped
registry credential skips its execution environment, then the projects using that environment,
then their job templates, workflows and schedules.

```sh
ansible-navigator run first-import.yml -i localhost, $VP -e import_dir=/work/<existing export dir>
```
Prerequisites: steps 4 and 5 (preflight, baseline), and `import_protect_file` set to the fixed path
in `migration.yml`, so the later full import uses the same record of B.
Expected: `failed=0`, `First import finished. ...`, and `<import_dir>/first-import-report.json`
lists each object left out, with its reason.
Then do steps 6 and 7 with a fresh export as usual: `import.yml` imports the rest and updates what
`first-import.yml` created. `teams.yml` needs that fresh export, because older exports have no `team-roles.json`.

### Optional: import without exporting B first (`fast-import.yml`, `fast-first-import.yml`)

`fast-import.yml` is `import.yml`, and `fast-first-import.yml` is `first-import.yml`, without the
read-only export of B that builds `destination-preexisting.json`:
- If that file already exists, it is used as usual, so B's recorded objects stay protected.
- If not, an **empty** record is written and **nothing on B is protected**. Objects on B with the same
  name as on A are overwritten with A's version: in the test environment, the default execution
  environments and the Demo objects. Only B's organizations are read.
- Every later import uses that same record, so those objects stay unprotected.

Use them only when overwriting B's same-name objects is acceptable. The commands are the same as for
the other import playbooks; the reports are `fast-import-report.json` and `fast-first-import-report.json`.

## 7. Teams and their permissions

```sh
ansible-navigator run teams.yml -i localhost, $VP
```
Expected: `Teams created: N, skipped: M. Role assignments applied: X, skipped: Y.` Read
`<import_dir>/teams-report.json`. Assignments on objects B had before the migration are skipped
on purpose. Add `-e teams_assign_on_preexisting=true` to apply them too.

AD teams: the team names must equal the names your authenticator maps on B produce.

Check the permissions (read-only; the comparison ignores what `teams-report.json` lists as skipped).
Full procedure and how to read the result: [permissions.md](permissions.md).

```sh
ansible-navigator exec -- "scripts/with-token.sh source python3 scripts/team_perms.py snapshot https://<A> /work/team-perms-A.json"
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/team_perms.py snapshot https://<B> /work/team-perms-B.json"
ansible-navigator exec -- "python3 scripts/team_perms.py compare /work/team-perms-A.json /work/team-perms-B.json --skip-report <import_dir>/teams-report.json"
```
Accept when the `gateway` view and `custom_roles_different` are empty of differences. In the
`controller` view, a custom role on B next to a built-in role with exactly the same permissions on the
same object is a known controller behaviour (seen on controller 4.8.13): same access, not shown in the UI.

**Don't delete migrated teams by hand** to undo a run: deleting a team that holds Credential Admin left
that credential unreadable on B (HTTP 500) until it was deleted and imported again. `cleanup.yml` (§10)
removes a team's role assignments first, then the team.

## 8. Validate (acceptance)

```sh
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/aap_snapshot.py snapshot --host https://<B> --out /work/b-after.json"
ansible-navigator exec -- "python3 scripts/aap_snapshot.py validate /work/a-source.json /work/b-after.json \
   --types credential_types,credentials,execution_environments,notification_templates,projects,inventories,inventory_sources,job_templates,workflow_job_templates,schedules,labels,teams,team_role_assignments,role_definitions \
   --skip-report <import_dir>/import-report.json --report /work/validate.json"
ansible-navigator exec -- "python3 scripts/aap_snapshot.py compare /work/b-baseline.json /work/b-after.json --report /work/compare.json"
```
Accept when:
- **`validate`:** every difference in `/work/validate.json` is one of the known ones:
  - an execution environment AAP manages (for example the Control Plane EE image);
  - an `extra_vars` trailing newline;
  - survey password defaults (listed in `removed_references`);
  - team assignments skipped by `teams.yml`.
- **`compare`:** only `extra` entries (new objects). **No `changed` or `missing` entry for any object that was in the baseline.**
- **`_jobs`:** only project updates (the initial sync of each imported project).

Then run `import.yml` and `teams.yml` once more and snapshot again. The `compare` with the
previous snapshot must be `IDENTICAL`, which proves there are no duplicates and no unexpected changes.

## 9. Cutover

Re-enter on B what the migration can't carry (listed by the pre-check, §5b, and in the report):
- personal credentials, and survey password defaults (`removed_references`);
- instance groups of job templates, inventories and workflow nodes (check the group exists on B, and its kind:
  a container group on OpenShift A can share its name with a normal group on B);
- credential lookups (external secret management): recreate the input source on the credential;
- label prompts of workflow nodes and schedules;
- organization settings (Galaxy credentials, default execution environment, max hosts);
- webhooks: B has new webhook keys and URLs; update the Git server;
- Hub and EDA team roles, once that content exists on B.

Imported schedules are disabled. Enable the ones you need on B, or re-run `import.yml` with
`-e import_schedules_enabled=true`.

## 10. Failure recovery (keeps everything B had before)

```sh
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/aap_snapshot.py snapshot --host https://<B> --out /work/b-failed.json"
ansible-navigator exec -- "python3 scripts/aap_snapshot.py cleanup-plan --baseline /work/b-baseline.json --after /work/b-failed.json \
   --source /work/a-source.json --out /work/cleanup-plan.json; echo exit=\$?"
```
The plan lists only objects that are new on B **and** exist in A's snapshot. That proves the
migration created them.

**Stop and investigate if** it prints `exit=2` (`unexplained_new_objects`): something
else created objects on B. Never delete those blindly.

```sh
ansible-navigator run cleanup.yml -i localhost, $VP -e cleanup_plan_file=/work/cleanup-plan.json
ansible-navigator exec -- "scripts/with-token.sh destination python3 scripts/aap_snapshot.py snapshot --host https://<B> --out /work/b-cleaned.json"
ansible-navigator exec -- "python3 scripts/aap_snapshot.py compare /work/b-baseline.json /work/b-cleaned.json"
```
Expected: `"result": "IDENTICAL"`. `cleanup.yml` refuses any object listed in
`destination-preexisting.json`.

**Stop all further runs if the result is not `IDENTICAL`.** Fix the reported difference first.
Job records and activity-stream entries persist and are not part of the comparison. Labels are
removed by AAP once nothing uses them (`ansible.controller.label` cannot delete).

## 11. Finish

```sh
# revoke the two migration tokens in A's and B's gateway UI (user -> Tokens)
rm -rf /secure            # vault password, token vault files, migration.yml
# the export directories in /work hold vault-encrypted secrets: delete them, or archive as your policy requires
```

## 12. What was verified with ansible-navigator (2026-11-29)

Every command in this runbook was run as written, through ansible-navigator 24.2.0, with the
configuration from §1 (the test's own paths for `/work` and `/secure`), against the test A (AAP 2.7
on OpenShift) and B (AAP 2.7 containerized all-in-one):

| Step | Result |
|---|---|
| §2 vault files | A value piped into `ansible-navigator exec -- "ansible-vault encrypt ... -"`: file encrypted, mode 0600, content correct |
| §3 preflight | `Preflight passed` (phase two on, OpenShift path) |
| §4 snapshots of A and B | Object counts printed |
| §5 export | `failed=0`, secrets recovered and encrypted (4 minutes). With `-e ignore=true` into the same directory: resource files reused unchanged, phase two run again, `failed=0` (1 minute). With `ignore=true` and an empty directory: stops with the list of missing files |
| §5b pre-check, three modes | Every case planted in the test data found |
| §6 `import.yml`; `first-import.yml`, `fast-import.yml`, `fast-first-import.yml` (planning) | Whole run through; ends only on the planted host/group clash. The others `failed=0` |
| §7 `teams.yml` and `team_perms.py` | `failed=0`; compare `SAME` |
| §8 snapshot, `validate`, `compare` | Ran; compare with the baseline `IDENTICAL` after a repeated import |
| §10 `cleanup-plan` and `cleanup.yml` | With a plan cut down to one job template and its project: exactly those two removed, nothing else; `import.yml` then brought B back (objects identical) |
| TLS on, with `ca-all.pem` | For A: preflight `TLS verification: A on`, a snapshot without `--insecure` and a full export passed; without the CA file, preflight fails. Not for B (its CA wasn't available in the test) |
| SSH inside the container | `/root/.ssh/known_hosts` from the mount is used, and the mounted key is offered |
| Phased import (§6) | B cleared of the test objects, then three object runs and one relationships run: the result compared with A as after a single run; B refused a job template in run 3, and run 4 kept its workflow out (from `import-state.json`). A relationships-only run before the objects stops and names the missing types. A phased run and a single run give `IDENTICAL` snapshots |
| Labels | A label shared by three job templates: before the label step only the first had it on B; after it all three, and an inventory label too. A second run attaches nothing |
| Navigator log | No tokens |

Not verified, check on your first run:
- **Phase two with `source_platform: containerized`** end to end (SSH to A's host, then `podman exec`): the
  test A runs on OpenShift. The SSH plumbing in the container was checked (above). Run `preflight.yml`
  with `phase_two_enabled: true` first: it tests this path before anything is written.
- **TLS verification for B** with your CA in `ca-all.pem` (verified for A only).
- **Teams created by AD authenticator maps.** The test team was local.
- **Running without the EE** (collections from the tarballs, awxkit from the RPM, your own ansible-core 2.16+).
