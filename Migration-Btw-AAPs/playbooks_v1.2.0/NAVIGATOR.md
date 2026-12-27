# ansible-navigator: configuration notes and problems

[RUNBOOK.md](RUNBOOK.md) runs every step with ansible-navigator: playbooks with `ansible-navigator run`,
helper scripts with `ansible-navigator exec`. The configuration file is in RUNBOOK §1, and what was
verified is in RUNBOOK §12. This page explains the choices in that file and lists the problems seen.

## Why each setting is there

| Setting | Why |
| --- | --- |
| `ansible-navigator.yml` in the playbook directory | Navigator reads its configuration from the current directory, so every command runs from there |
| `image:` as `name:tag` | With `pull: policy: never`, navigator can't use a bare image ID |
| `pull: policy: never` | Otherwise navigator tries a registry and fails in the air gap |
| `--network=host` | The container reaches A and B as the bastion does (DNS, `/etc/hosts`, routes) |
| `/secure` mounted at `/secrets`, read-only | The vault password, token vault files, `migration.yml` and the SSH key are read, never changed. To create a vault file, it is written to `/work` and moved into `/secure` (RUNBOOK §2) |
| `ca-all.pem` with `REQUESTS_CA_BUNDLE` and `SSL_CERT_FILE` | Navigator can't add a CA to the container's trust store, so these replace the trust list: the file must hold the system CAs and yours. `REQUESTS_CA_BUNDLE` covers awxkit (`ansible.controller` export and import) and the Python helpers; `SSL_CERT_FILE` covers `uri` and `ansible.platform` |
| `/secure/known_hosts` mounted at `/root/.ssh/known_hosts` | The container runs as root with `HOME=/home/runner`, and SSH reads `/root/.ssh` (from the user database). Navigator's own mount of your `~/.ssh` goes to `/home/runner/.ssh` and is **not** used |
| `ansible_ssh_private_key_file: /secrets/id_migration` | The key for phase two on a containerized A, from the read-only `/secure` |
| KUBECONFIG mount and variable | Phase two on an OpenShift A (`oc exec` into the controller task pod) |
| `playbook-artifact: enable: false` | Otherwise navigator saves a file with every task's output |
| `logging: file:` | A path on the bastion, not inside the container |

## Problems and fixes

| Message | Cause and fix |
| --- | --- |
| `Pull policy is set to 'never' and execution environment image was not found` | The `image:` line uses an image ID, or a name that `podman images` doesn't show. Use the exact `name:tag` |
| `with-token.sh: ... usage: with-token.sh source\|destination` | The command was wrapped in `bash -c '...'`. Pass it to `exec` as one quoted string |
| `systemd failed to install eBPF device filter` | Add `--cgroups=disabled` under `container-options` |
| `CERTIFICATE_VERIFY_FAILED` | `ca-all.pem` is missing your CA, or doesn't include the system CAs too |
| Phase two: `Host key verification failed` | `/secure/known_hosts` doesn't hold A's host key, or isn't mounted at `/root/.ssh/known_hosts` |
| Phase two: `Permission denied (publickey)` | The key in `ansible_ssh_private_key_file` isn't in `~<source_ssh_user>/.ssh/authorized_keys` on A |
| `Attempting to decrypt but no vault secrets found` | `--vault-password-file /secrets/vault-pass` is missing from the command |
| `FileNotFoundError` from a helper script | The output directory doesn't exist. Write to `/work` (or create the subdirectory first) |
| `Service Unavailable (503)` during the export | A was overloaded. Wait and run the export again |
| Lines starting with escape codes such as `[K...` | Navigator's own output in `mode: stdout`. Cosmetic |

A shell in the same container, for troubleshooting: `ansible-navigator exec -- bash`.
