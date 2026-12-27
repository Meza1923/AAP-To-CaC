"""Fill credential and notification-template secrets in an export, inside A's awx-manage shell.

Reads {"credentials": [...], "notification_templates": [...]} from stdin (JSON, or JSON
encoded as base64) and writes one CONTROLLER_EXPORT_JSON=<json> line to
stdout. Secrets only ever go to stdout. stderr carries credential names and errors,
never secret values, so the playbook can show it when something fails.
"""
import base64
import json
import sys
from copy import deepcopy


def describe(exported):
    organization = (exported.get('organization') or {}).get('name', '(no organization)')
    credential_type = (exported.get('credential_type') or {}).get('name', '?')
    return f"{exported.get('name')!r} [type={credential_type!r}, organization={organization!r}]"


def recover_credentials(exported_credentials, log):
    from awx.main.models import Credential
    from awx.main.utils import decrypt_field

    credentials = deepcopy(exported_credentials)
    errors = []
    recovered = 0
    for exported in credentials:
        organization = exported.get('organization')
        # Matches Credential's unique_together: (organization, name, credential_type),
        # with credential_type identified by its own unique (name, kind).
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
            errors.append(f'not found on A: {describe(exported)}')
            continue
        except Credential.MultipleObjectsReturned:
            # Usually personal (user-owned) credentials sharing a name with no organization.
            errors.append(f'ambiguous on A (several matches): {describe(exported)}')
            continue

        try:
            for field in stored.credential_type.inputs.get('fields', []):
                name = field['id']
                if field.get('secret') and name in stored.inputs:
                    exported.setdefault('inputs', {})[name] = decrypt_field(stored, name)
                    recovered += 1
        except Exception as exc:  # InvalidToken etc.; report the type only, never the value
            errors.append(f'decryption failed ({type(exc).__name__}): {describe(exported)}')

    log.write(f'credentials processed: {len(credentials)}, secret fields recovered: {recovered}\n')
    return credentials, errors


def recover_notification_templates(exported_templates, log):
    """Fill the password-type fields of notification_configuration (SMTP password, webhook
    password, tokens), which the export leaves empty like credential secrets."""
    from awx.main.models import NotificationTemplate
    from awx.main.utils import decrypt_field

    templates = deepcopy(exported_templates)
    errors = []
    recovered = 0
    for exported in templates:
        organization = (exported.get('organization') or {}).get('name')
        label = f"{exported.get('name')!r} [organization={organization!r}]"
        try:
            stored = NotificationTemplate.objects.get(name=exported['name'], organization__name=organization)
        except NotificationTemplate.DoesNotExist:
            errors.append(f'notification template not found on A: {label}')
            continue
        try:
            for field, spec in stored.notification_class.init_parameters.items():
                if spec.get('type') == 'password' and stored.notification_configuration.get(field):
                    exported.setdefault('notification_configuration', {})[field] = decrypt_field(
                        stored, 'notification_configuration', subfield=field)
                    recovered += 1
        except Exception as exc:  # report the type only, never the value
            errors.append(f'notification decryption failed ({type(exc).__name__}): {label}')
    log.write(f'notification templates processed: {len(templates)}, secret fields recovered: {recovered}\n')
    return templates, errors


def update_export(input_file, output_file, log):
    raw = input_file.read().strip()
    # The playbook sends base64 so Ansible can't turn the JSON into a Python repr.
    assets = json.loads(raw if raw.startswith('{') else base64.b64decode(raw))
    credentials, errors = recover_credentials(assets.get('credentials', []), log)
    if 'notification_templates' in assets:
        templates, nt_errors = recover_notification_templates(assets['notification_templates'], log)
        errors += nt_errors
        assets['notification_templates'] = templates
    if errors:
        for error in errors:
            log.write(f'ERROR: {error}\n')
        log.flush()
        # Write nothing to stdout so a partly decrypted file is never saved.
        sys.exit(1)
    assets['credentials'] = credentials
    # Other objects and relationships are returned exactly as exported.
    output_file.write('CONTROLLER_EXPORT_JSON=' + json.dumps(assets) + '\n')
    output_file.flush()


if __name__ == '__main__':
    update_export(sys.stdin, sys.stdout, sys.stderr)
