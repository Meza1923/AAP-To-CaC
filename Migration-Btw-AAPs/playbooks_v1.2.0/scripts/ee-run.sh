#!/bin/bash
# Runs a command inside the migration execution environment (ee-supported-rhel9, AAP 2.7), with
# this playbook directory as the working directory.
#
#   scripts/ee-run.sh ansible-playbook -i localhost, preflight.yml --vault-password-file /secrets/vault-pass -e @/secrets/migration.yml
#
# Environment variables:
#   EE_IMAGE     image to use (default: localhost/aap-migration-ee:2.7, as loaded from the bundle)
#   WORK_DIR     host directory for exports, snapshots and reports      -> /work   (required)
#   SECRETS_DIR  host directory with the vault files, the vault password
#                and migration.yml (mode 0700)                          -> /secrets (read-only, required)
#   CA_BUNDLE    optional PEM file with the CA(s) of A and B            -> trusted inside the container
#   KUBECONFIG   optional, OpenShift source only (phase two: oc exec)   -> /kube/config (read-only)
#   SSH_AUTH_SOCK optional, containerized source only (phase two: ssh to A's host via your agent)
#   SSH_KNOWN_HOSTS optional known_hosts file for that SSH connection
#   PODMAN_EXTRA optional extra podman options, for example "--cgroups=disabled" on hosts where
#                podman fails with "systemd failed to install eBPF device filter"
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
: "${WORK_DIR:?set WORK_DIR}" "${SECRETS_DIR:?set SECRETS_DIR}"
image=${EE_IMAGE:-localhost/aap-migration-ee:2.7}
args=(--rm -i --network host --security-opt label=disable --user 0
      -v "$here:/runner/pb" -v "$WORK_DIR:/work" -v "$SECRETS_DIR:/secrets:ro"
      -e ANSIBLE_NOCOLOR=1 -e ANSIBLE_HOST_KEY_CHECKING=True -w /runner/pb)
setup=""
if [ -n "${CA_BUNDLE:-}" ]; then
  args+=(-v "$CA_BUNDLE:/tmp/migration-ca.pem:ro")
  # Trust the CA system-wide inside the container (uri, ansible.controller, ansible.platform)
  # and for Python requests (awxkit). Nothing changes on the host.
  setup='cp /tmp/migration-ca.pem /etc/pki/ca-trust/source/anchors/ && update-ca-trust && export REQUESTS_CA_BUNDLE=/etc/pki/tls/certs/ca-bundle.crt && '
fi
[ -n "${KUBECONFIG:-}" ] && args+=(-v "$KUBECONFIG:/kube/config:ro" -e KUBECONFIG=/kube/config)
[ -n "${SSH_AUTH_SOCK:-}" ] && args+=(-v "$SSH_AUTH_SOCK:/ssh-agent" -e SSH_AUTH_SOCK=/ssh-agent)
[ -n "${SSH_KNOWN_HOSTS:-}" ] && args+=(-v "$SSH_KNOWN_HOSTS:/root/.ssh/known_hosts:ro")
# shellcheck disable=SC2086
exec podman run ${PODMAN_EXTRA:-} "${args[@]}" "$image" bash -c "${setup}exec \"\$@\"" ee-run "$@"
