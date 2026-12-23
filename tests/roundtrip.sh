#!/usr/bin/env bash
# Round trip on a live AAP, cactest-a2c-* objects only: create them, export
# and transform (A), delete them, apply A, apply A again (must change
# nothing), undo a manual change, export and transform again (B), and check
# that A and B are identical. Deletes the test objects at the end (KEEP=1 keeps).
# Runs in the EE of ansible-navigator.yml. Needs CONTROLLER_HOST, CONTROLLER_USERNAME, CONTROLLER_PASSWORD, CONTROLLER_VERIFY_SSL.
set -euo pipefail
cd "$(dirname "$0")/.."
W=tests/work; rm -rf "$W"; mkdir -p "$W"
P=cactest-a2c
ASSETS="{\"cac_export_assets\": {\"organizations\": [\"$P-org\"], \"teams\": [\"$P-team\"],
  \"credential_types\": [\"$P-ctype\"], \"credentials\": [\"$P-machine\"],
  \"notification_templates\": [\"$P-webhook\"], \"execution_environments\": [\"$P-ee\"],
  \"projects\": [\"$P-project\"], \"inventory\": [\"$P-inv\", \"$P-smart\"],
  \"inventory_sources\": [\"$P-src\"], \"job_templates\": [\"$P-jt\"],
  \"workflow_job_templates\": [\"$P-wf\"], \"schedules\": [\"$P-sched\", \"$P-src-sched\"]}}"
# What AAP's credential would inject into the generated playbook.
AUTH='{"aap_hostname": "{{ lookup(\"env\", \"CONTROLLER_HOST\") }}",
  "aap_username": "{{ lookup(\"env\", \"CONTROLLER_USERNAME\") }}",
  "aap_password": "{{ lookup(\"env\", \"CONTROLLER_PASSWORD\") }}",
  "aap_validate_certs": "{{ lookup(\"env\", \"CONTROLLER_VERIFY_SSL\") | default(true, true) | bool }}"}'

N=0
run() {  # run a playbook, keep its log, print the recap (or the error)
  N=$((N+1)); local log="$W/$N.log"
  if ansible-navigator run "$@" 2>&1 | tr -d "\r" >"$log"; then grep 'ok=' "$log" | tail -1
  else grep -E 'fatal|failed:|ERROR' "$log" | cut -c1-800; echo "FAILED: $log"; return 1; fi
}
export_transform() { run aap_to_cac.yml -e "$ASSETS" -e cac_exclude_regex= -e cac_export_file="$PWD/$W/$1.json" -e cac_output_dir="$PWD/$W/$1"; }
apply() { run "$W/a/aap_config_as_code/deploy_main.yaml" -e "$AUTH"; }
cleanup() { [ "${KEEP:-0}" = 1 ] || { echo "== cleanup"; run tests/fixtures.yml -e cac_fixture_state=absent -e cac_fixture_delete_manual=true; }; }
trap cleanup EXIT

echo "== 1. create test objects";       run tests/fixtures.yml
echo "== 2. export + transform (A)";    export_transform a
echo "== 3. delete the managed objects"; run tests/fixtures.yml -e cac_fixture_state=absent
echo "== 4. apply A (recovery)";        apply
echo "== 5. apply A again";             apply
echo "   tasks that changed (expected: token create/delete, workflow with approval node):"
awk '/^TASK/ {t=$0} /changed: \[/ && t {sub(/ \**$/, "", t); print "   " t; t=""}' "$W/$N.log"
echo "== 6. drift: change a description by hand, apply A"
cat >"$W/drift.yml" <<PB
- name: Drift
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Change the job template description
      ansible.controller.job_template: {name: $P-jt, organization: $P-org, description: DRIFT}
PB
run "$W/drift.yml"
apply
echo "== 7. export + transform (B)";    export_transform b
echo "== 8. compare A and B"
diff -r "$W/a/aap_config_as_code/roles" "$W/b/aap_config_as_code/roles" && echo "   identical"
