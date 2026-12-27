# Checking that team permissions match between A and B

Use this after `teams.yml` (RUNBOOK step 8) to prove that every team on B has the same permissions as
on A. The check is read-only: it only sends GET requests and changes nothing on either instance.

The tool is [scripts/team_perms.py](scripts/team_perms.py). It has two commands:

| Command | What it does | Needs network to |
|---|---|---|
| `snapshot` | Reads one instance's team permissions and custom roles, by name, into a JSON file | **One** instance (A or B) |
| `compare` | Compares two snapshot files and prints `SAME` or `DIFFERENCES` | **Nothing**: works offline |

No host needs access to both A and B. Take each snapshot where that instance is reachable, then carry
the two files to one place. The snapshots hold only names (teams, roles, organizations, objects). They
contain no tokens and no secrets.

## What is compared

| View | Content | Why it matters |
|---|---|---|
| `gateway` | Team role assignments as the gateway holds them: organization roles (for example Organization Member or Organization Admin), team roles (Team Member, Team Admin), and roles on controller objects | This is what AAP 2.7 enforces and what the UI shows |
| `controller` | Team role assignments as the controller holds them (job templates, projects, inventories, credentials, ...) | Catches assignments that exist on one side only |
| `custom_roles` | Every custom role definition (`managed=false`): its content type and its permission list, on both the controller and the gateway | A custom role with the same name but different permissions grants different access |

Each assignment is one line, by name:
```
<team organization>/<team> | <role> | <content type> <object organization>/<object>
CaC/mig-cac | Credential Use | awx.credential CaC/AAP
```
IDs are never compared, so A and B can have different IDs for the same objects.

**Not compared:** team roles on Hub (`galaxy.*`) and Event-Driven Ansible (`eda.*`) objects. Hub and EDA
content isn't migrated, so `snapshot` lists those roles under `not_compared` instead (they don't change
`SAME` or `DIFFERENCES`). `compare` shows them, so you can recreate them on B once that content exists.

**Not covered** (because they aren't migrated):
- roles given directly to **users**;
- who is a **member** of a team. Users come from LDAP/SSO on B, and their team memberships come from B's authenticator maps.

Check those separately on B after the first logins.

## Before you start

- You have run `teams.yml` on B, and `<import_dir>/teams-report.json` exists.
- You have A's and B's administrator tokens in `/secrets/source_vault.yml` and `/secrets/destination_vault.yml`, and the vault password in `/secrets/vault-pass`.
  [scripts/with-token.sh](scripts/with-token.sh) reads the token from the vault file, so it never appears on the command line.
- You have the EE (or any Python 3 with `requests`) on a host that can reach the instance.
- While TLS checking is still skipped, add `--insecure`. Once the CA is trusted, drop it and set `REQUESTS_CA_BUNDLE` instead.

## Steps

The commands run through ansible-navigator, from the playbook directory, with the configuration from
RUNBOOK §1 (verified in the lab, RUNBOOK §12).

### 1. Snapshot A (on a host that reaches A)

Take it close to the time of the export. Changes on A after the export show up as differences.
```sh
ansible-navigator exec "scripts/with-token.sh source python3 scripts/team_perms.py snapshot https://<A-host> /work/team-perms-A.json --insecure"
```
Expected: one line, `https://<A-host> controller N gateway M custom roles K`.

### 2. Snapshot B (on a host that reaches B, after `teams.yml`)

```sh
ansible-navigator exec "scripts/with-token.sh destination python3 scripts/team_perms.py snapshot https://<B-host> /work/team-perms-B.json --insecure"
```

### 3. Bring the files together

Copy `team-perms-A.json`, `team-perms-B.json` and `<import_dir>/teams-report.json` into one directory,
for example `/work/perms/`. Any host will do, even one without network access.

### 4. Compare

```sh
ansible-navigator exec "python3 scripts/team_perms.py compare /work/perms/team-perms-A.json /work/perms/team-perms-B.json --skip-report /work/perms/teams-report.json > /work/perms/compare.json; echo exit=\$?"
```
- `exit=0`: `"result": "SAME"`.
- `exit=1`: `"result": "DIFFERENCES"`. Read `compare.json`.

`--skip-report` removes from the comparison what `teams.yml` skipped **on purpose** (listed as
`skipped_by_teams_yml`). Without it, those entries show up as `only_on_a`.

## Reading the result

```sh
jq '{result, gateway: (.gateway | {same, only_on_a, only_on_b}), controller: (.controller | {same, only_on_a, only_on_b}), custom_roles_different}' /work/perms/compare.json
```

| Field | Meaning | What to do |
|---|---|---|
| `same` | Assignments present on both sides | Nothing. This is the count of matching permissions. |
| `only_on_a` | A team on A has this role, B doesn't | See the causes below |
| `only_on_b` | B has a role that A doesn't | Find out who added it on B, or whether it existed before the migration |
| `skipped_by_teams_yml` | Skipped on purpose; the reason is in `teams-report.json` | Accept, or fix the reason and run `teams.yml` again |
| `custom_roles_different` | A custom role whose permissions differ, or that exists on one side only | Fix the role on B, or run `teams.yml` again |

### Common causes of `only_on_a`

| Cause | How to tell | Fix |
|---|---|---|
| The object isn't on B (skipped by the import) | The object is listed in `import-report.json` or `fast-import-report.json` | Fix the import's reason, import again, then run `teams.yml` again |
| A changed after the export | The object or assignment is newer than `manifest.json`'s `created_utc` | Export again, then run the import and `teams.yml` |
| The team isn't on B | `teams-report.json` → `teams_skipped` | Create the missing organization on B, then run `teams.yml` again |
| The export missed gateway roles (an export older than v1.1.0) | Every Organization Member / Team Member line is missing | Export with v1.1.0, then run `teams.yml` again |

### Known difference, not a problem

The `controller` view on B can show extra lines in `only_on_b`. Each is a **custom** role on the same
team and object as a built-in role from A, with **exactly the same permissions** (in the lab: a custom
"view + execute job template" role next to `JobTemplate Execute`, and a custom "view + approve workflow"
role next to `WorkflowJobTemplate Approve`). The controller (seen on 4.8.13) records the assignment under
both. The access is the same, the UI doesn't show it, and it may disappear after the controller's next
reconciliation. This is also what a "role mismatch" on one template usually is.
Accept it if the `gateway` view is `SAME` and the role's permissions equal the built-in role's.

## Acceptance

Permissions match when all of these hold:
1. `gateway`: `only_on_a` and `only_on_b` are empty.
2. `custom_roles_different` is empty.
3. `controller`: `only_on_a` is empty, and `only_on_b` holds only the known difference above.
4. Every entry under `skipped_by_teams_yml` has a reason you accept.

Keep `team-perms-A.json`, `team-perms-B.json` and `compare.json` as evidence of the migration.

## Quick manual spot check (optional)

Pick one team and compare what both instances return for it:
```sh
jq -r '.gateway[] | select(startswith("<org>/<team> |"))' /work/perms/team-perms-A.json > /tmp/a.txt
jq -r '.gateway[] | select(startswith("<org>/<team> |"))' /work/perms/team-perms-B.json > /tmp/b.txt
diff /tmp/a.txt /tmp/b.txt && echo "same for this team"
```
Then open the team on B's UI (Access Management → Teams → Roles) and check that the same roles are listed.

## Warnings

- **Don't delete a migrated team that holds Credential Admin** to undo a run. On B this left the credential unreadable (HTTP 500) until the credential was deleted and imported again.
- If A has a list longer than one page, `team_perms.py` already reads every page. Nothing to change.
