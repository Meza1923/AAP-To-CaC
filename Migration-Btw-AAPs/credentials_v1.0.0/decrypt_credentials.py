"""Recover the secret values of exported credentials, inside A's controller (awx-manage shell).

export-credentials.yml runs this script in A's controller task container:
  OpenShift:     oc exec -i -n <namespace> deploy/<deployment> -c <container> -- awx-manage shell -c ...
  containerized: podman exec -i <container> awx-manage shell -c ...

Input (stdin): {"credentials": [...]} as exported by ansible.controller.export, JSON encoded
as base64. Output (stdout): one line CONTROLLER_EXPORT_JSON=<json> with
{"credentials": [...], "errors": [...]}.
- "credentials" holds only the credentials whose secrets were all recovered, with their secret
  inputs filled in. A credential that could not be recovered is left out, never half filled.
- "errors" holds one line per credential left out: its name, type and organization, and the
  reason. Never a secret value.
Secrets go to stdout only. stderr carries counts and error text, never a secret value.
"""
import base64
import json
import sys
from copy import deepcopy


def describe(exported):
    organization = (exported.get('organization') or {}).get('name', '(no organization)')
    credential_type = (exported.get('credential_type') or {}).get('name', '?')
    return f"{exported.get('name')!r} [type={credential_type!r}, organization={organization!r}]"


def recover(exported_credentials, log):
    from awx.main.models import Credential
    from awx.main.utils import decrypt_field

    recovered_credentials = []
    errors = []
    fields_recovered = 0
    for original in exported_credentials:
        exported = deepcopy(original)
        organization = exported.get('organization')
        # Credential is unique on (organization, name, credential_type); a credential type is
        # unique on (name, kind).
        lookup = {
            'name': exported['name'],
            'credential_type__name': exported['credential_type']['name'],
            'credential_type__kind': exported['credential_type']['kind'],
        }
        if organization is None:
            lookup['organization__isnull'] = True
        else:
            lookup['organization__name'] = organization['name']

        try:
            stored = Credential.objects.select_related('credential_type').get(**lookup)
        except Credential.DoesNotExist:
            errors.append(f'not found on A (deleted or renamed since the export?): {describe(exported)}')
            continue
        except Credential.MultipleObjectsReturned:
            errors.append(f'several credentials on A match: {describe(exported)}')
            continue

        try:
            count = 0
            for field in stored.credential_type.inputs.get('fields', []):
                name = field['id']
                if field.get('secret') and name in stored.inputs:
                    exported.setdefault('inputs', {})[name] = decrypt_field(stored, name)
                    count += 1
        except Exception as exc:  # InvalidToken etc.: report the exception type only, never a value
            errors.append(f'decryption failed ({type(exc).__name__}): {describe(exported)}')
            continue
        fields_recovered += count
        recovered_credentials.append(exported)

    log.write(f'credentials received: {len(exported_credentials)}, recovered: {len(recovered_credentials)}, '
              f'secret fields recovered: {fields_recovered}, errors: {len(errors)}\n')
    for error in errors:
        log.write(f'ERROR: {error}\n')
    log.flush()
    return recovered_credentials, errors


def main(input_file, output_file, log):
    raw = input_file.read().strip()
    # The playbook sends base64, so Ansible can't turn the JSON into a Python repr.
    assets = json.loads(raw if raw.startswith('{') else base64.b64decode(raw))
    credentials, errors = recover(assets.get('credentials', []), log)
    output_file.write('CONTROLLER_EXPORT_JSON=' + json.dumps({'credentials': credentials, 'errors': errors}) + '\n')
    output_file.flush()


if __name__ == '__main__':
    main(sys.stdin, sys.stdout, sys.stderr)
