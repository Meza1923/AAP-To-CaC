# Is my `ee-supported-rhel9` image enough for the migration?

Use this in the air-gapped environment to check whether the `ee-supported-rhel9` image your AAP
already has can run the migration playbooks instead of the bundled image. It takes a minute and
needs no network.

## 1. Find the image

On a containerized AAP, the image is in the podman storage of the user that installed AAP (not root's).
Run as that user:

```sh
podman images | grep ee-supported
```

Note the image name or ID, for example `registry.redhat.io/ansible-automation-platform-27/ee-supported-rhel9:latest`.

If you will run the migration as another user or on another host (a bastion is safer than the AAP host,
which needs its CPU and memory), copy the image there:

```sh
podman save <image> -o ee-supported.tar          # as the AAP install user
podman load -i ee-supported.tar                  # as the user who runs the migration
```

## 2. Run the check

```sh
IMG=<image name or ID>
podman run --rm --network none "$IMG" bash -c '
ok(){ echo "PASS  $1"; }; ko(){ echo "FAIL  $1"; F=1; }; F=0
v=$(python3 -c "import ansible.release as r; print(r.__version__)" 2>/dev/null)
python3 -c "import sys; from packaging.version import Version as V; sys.exit(V(\"$v\") < V(\"2.16\"))" 2>/dev/null \
  && ok "ansible-core $v (needs 2.16+)" || ko "ansible-core ${v:-missing} (needs 2.16+)"
cols=$(ansible-galaxy collection list 2>/dev/null)
c=$(echo "$cols" | awk "/^ansible\.controller /{print \$2; exit}")
p=$(echo "$cols" | awk "/^ansible\.platform /{print \$2; exit}")
python3 -c "import sys; from packaging.version import Version as V; sys.exit(V(\"${c:-0}\") < V(\"4.8.0\"))" \
  && ok "ansible.controller $c (needs 4.8.0+)" || ko "ansible.controller ${c:-missing} (needs 4.8.0+)"
python3 -c "import sys; from packaging.version import Version as V; sys.exit(V(\"${p:-0}\") < V(\"2.7.0\"))" \
  && ok "ansible.platform $p (needs 2.7.0+)" || ko "ansible.platform ${p:-missing} (needs 2.7.0+)"
a=$(python3 -c "import importlib.metadata as m; from awxkit.api.pages.api import EXPORTABLE_RESOURCES as R; print(m.version(\"awxkit\"), \"applications\" in R)" 2>/dev/null)
[ "${a#* }" = "False" ] && ok "awxkit ${a% *} (no applications in its export list)" \
  || ko "awxkit: ${a:-missing} (must import and must not export applications)"
python3 -c "import requests, yaml" 2>/dev/null && ok "Python requests and PyYAML" || ko "Python requests / PyYAML"
for t in ansible-playbook ansible-vault ssh; do command -v $t >/dev/null && ok "$t" || ko "$t"; done
[ $F = 0 ] && echo "RESULT: this image is enough" || echo "RESULT: NOT enough, use the bundled image"
'
```

## 3. Read the result

The image is enough when **every line says `PASS`** and the last line is `RESULT: this image is enough`:

```
PASS  ansible-core 2.16.19 (needs 2.16+)
PASS  ansible.controller 4.8.4 (needs 4.8.0+)
PASS  ansible.platform 2.7.20260630 (needs 2.7.0+)
PASS  awxkit 4.8.4 (no applications in its export list)
PASS  Python requests and PyYAML
PASS  ansible-playbook
PASS  ansible-vault
PASS  ssh
RESULT: this image is enough
```

(Your version numbers may be newer. Those above are the ones the migration was tested with.)

| Line | Why it matters | If it fails |
| --- | --- | --- |
| ansible-core | `ansible.platform` (teams) needs 2.16 or later | Use the bundled image |
| ansible.controller | `export` / `import` of controller objects, roles and cleanup | Use the bundled image |
| ansible.platform | `teams.yml` creates teams and gives organization and team roles on B's gateway | Use the bundled image |
| awxkit | Engine of `ansible.controller.export/import`. Versions that export `applications` fail with `'NoneType' object is not iterable` | Use the bundled image |
| requests, PyYAML | Read-only checks (`aap_snapshot.py`, `team_perms.py`) and `with-token.sh` | Use the bundled image |
| ansible-playbook, ansible-vault | Running the playbooks; encrypting tokens and exported secrets | Use the bundled image |
| ssh | Phase two: reading credential secrets from A's controller container | Needed only with `phase_two_enabled: true` |

`oc` is not checked: it is only for an OpenShift source, and your source is containerized.

## 4. Use it

Every command in `../RUNBOOK.md` runs through `scripts/ee-run.sh`. Point it at your image:

```sh
export EE_IMAGE=<image name or ID>
```

Then skip RUNBOOK section 1 (loading the bundled image), and start with section 2. RUNBOOK section 3
(`preflight.yml`) checks the same things again, plus both AAPs, before anything is written.

## 5. If the result is NOT enough

Use the bundled image instead. It is the exact build every rehearsal and the test migration ran on.
Follow `INSTALL.md` (or RUNBOOK section 1) and don't set `EE_IMAGE`.
