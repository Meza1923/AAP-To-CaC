#!/bin/bash
# Runs a command with AAP_TOKEN taken from a vault file, so the token never appears on a command
# line, in shell history or in output. Use inside the execution environment (scripts/ee-run.sh).
#   scripts/with-token.sh destination python3 scripts/aap_snapshot.py snapshot --host https://B --out /work/b.json
# Reads /secrets/<source|destination>_vault.yml with the password in /secrets/vault-pass
# (override with VAULT_FILE and VAULT_PASSWORD_FILE).
set -euo pipefail
side=${1:?usage: with-token.sh source|destination <command...>}; shift
file=${VAULT_FILE:-/secrets/${side}_vault.yml}
pass=${VAULT_PASSWORD_FILE:-/secrets/vault-pass}
AAP_TOKEN=$(ansible-vault view --vault-password-file "$pass" "$file" \
  | python3 -c "import sys, yaml; print(yaml.safe_load(sys.stdin)['vault_${side}_token'])")
export AAP_TOKEN
exec "$@"
