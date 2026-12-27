#!/usr/bin/env python3
# Read-only pre-check for the migration (GET requests and local files only; nothing is changed).
# It lists what the import leaves out or changes, and what ansible.controller.export can't carry,
# so each case can be fixed or accepted before the import.
#
#   precheck.py export <export_dir> [--vault-password-file F] [--out report.json]
#       Offline, on the export directory (A's data as exported).
#   AAP_TOKEN=... precheck.py source https://<A> [--insecure] [--out report.json]
#       On A's API: what the export can't carry.
#   AAP_TOKEN=... precheck.py destination https://<B> <export_dir> [--vault-password-file F] [--insecure] [--out report.json]
#       On B's API, with the export: job templates whose playbook isn't in their project on B, and
#       organization settings that differ (organizations aren't imported).
#
# Each finding has a check id, the object, what happens in the import, and what to do.
# Exit code: 0 (it is a report). Run it with the token from the vault: scripts/with-token.sh.
import json, os, subprocess, sys


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


findings = []


def add(check, obj, effect, action):
    findings.append({'check': check, 'object': obj, 'effect': effect, 'action': action})


def org(o):
    return ((o or {}).get('organization') or {}).get('name', '')


def load(d, name):
    path = os.path.join(d, name + '.json')
    if not os.path.exists(path):
        return []
    with open(path, 'rb') as f:
        head = f.read(14)
    if head.startswith(b'$ANSIBLE_VAULT'):
        pw = arg('--vault-password-file')
        if not pw:
            return None
        out = subprocess.run(['ansible-vault', 'view', '--vault-password-file', pw, path], check=True, capture_output=True).stdout
        return json.loads(out)[name]
    return json.load(open(path))[name]


def check_export(d):
    inventories = load(d, 'inventory') or []
    for i in inventories:
        r = i.get('related', {})
        hosts = {h['name'] for h in r.get('hosts', [])}
        groups = {g['name'] for g in r.get('groups', [])}
        for name in sorted(hosts & groups):
            add('host-group-clash', '%s/%s: %s' % (org(i), i['name'], name),
                'B refuses the host ("A Group with that name already exists"); the import reports it and goes on',
                'Rename the host or the group on A (or in the inventory source), or sync the inventory source on B')
        if i.get('kind') == 'constructed' and not os.path.exists(os.path.join(d, 'extras.json')):
            add('constructed-no-extras', '%s/%s' % (org(i), i['name']),
                'The export has no extras.json (made before v1.2.0): the constructed inventory has no input inventories on B',
                'Export again with v1.2.0, or add the input inventories on B by hand')
    for s in load(d, 'inventory_sources') or []:
        if s.get('source') == 'file':
            inv = s.get('inventory') or {}
            add('file-inventory-source', '%s/%s: %r' % (org(inv), inv.get('name'), s['name']),
                'Left out (B cannot hold "file" sources, left by awx-manage inventory_import); its hosts and groups are imported with the inventory',
                'None, unless the inventory must be reloaded: then use an SCM inventory source')
    for p in load(d, 'projects') or []:
        if p.get('scm_type', '') == '':
            add('manual-project', '%s/%s (local path %s)' % (org(p), p['name'], p.get('local_path')),
                'Left out, with its job templates', 'Copy the directory into B\'s projects directory, then import with -e import_manual_projects=true')
    creds = load(d, 'credentials')
    vault_ids = {}
    if creds is None:
        add('credentials-not-read', 'credentials.json', 'Encrypted: credential checks skipped', 'Pass --vault-password-file')
    else:
        for c in creds:
            key = '%s/%s/%s' % (org(c), c['credential_type']['name'], c['name'])
            if c['credential_type']['kind'] == 'vault':
                vault_ids[key] = (c.get('inputs') or {}).get('vault_id', '')
            if not c.get('organization'):
                add('personal-credential', key, 'Left out (users are not migrated); job templates using it lose it',
                    'Give it an organization on A and export again, or recreate it on B under its user')
            elif c.get('team'):
                add('team-credential', '%s (team %s)' % (key, c['team'].get('name')),
                    'Imported as an organization credential; the team keeps its access through its role (teams.yml)', 'None')
    for t in load(d, 'job_templates') or []:
        torg = org(t) or org(t.get('project'))
        slots = {}
        for c in (t.get('related') or {}).get('credentials', []):
            key = '%s/%s/%s' % (org(c), c['credential_type']['name'], c['name'])
            slot = ('vault', vault_ids.get(key, '?')) if c['credential_type']['kind'] == 'vault' else ('type', c['credential_type']['name'])
            slots.setdefault(slot, []).append(c['name'])
        for slot, names in slots.items():
            if len(names) > 1:
                add('same-type-credentials', '%s/%s: %s %s' % (torg, t['name'], slot[1] or '(no vault id)', names),
                    'Only the first one is kept on B (%s); the others are in removed_references' % names[0],
                    'Choose the right one on A, or attach it by hand on B')
        survey = (t.get('related') or {}).get('survey_spec') or {}
        for q in survey.get('spec', []):
            if q.get('type') == 'password' and q.get('default') == '$encrypted$':
                add('survey-password-default', '%s/%s: %s' % (torg, t['name'], q.get('variable')),
                    'The default is cleared on B (the export doesn\'t carry it)', 'Set the default on B if it is needed')
    for w in load(d, 'workflow_job_templates') or []:
        for n in (w.get('related') or {}).get('workflow_nodes', []):
            if not n.get('unified_job_template') and 'create_approval_template' not in (n.get('related') or {}):
                add('dangling-node', '%s/%s: node %s' % (org(w), w['name'], n.get('identifier')),
                    'The node has no job (its target was deleted on A); it is imported as such', 'Fix or remove the node')


def api(host):
    import requests, urllib3
    s = requests.Session()
    if '--insecure' in sys.argv:
        urllib3.disable_warnings(); s.verify = False
    else:
        s.verify = os.environ.get('REQUESTS_CA_BUNDLE', True)
    s.headers['Authorization'] = 'Bearer ' + os.environ['AAP_TOKEN']

    def all_(path):
        url, res = host + path + ('&' if '?' in path else '?') + 'page_size=200', []
        while url:
            r = s.get(url if url.startswith('http') else host + url); r.raise_for_status(); d = r.json()
            res += d['results']; url = d.get('next')
        return res
    return s, all_


def check_source(host):
    s, all_ = api(host)
    ct = '/api/controller/v2/'
    for kind, ep in (('job template', 'job_templates'), ('inventory', 'inventories'), ('organization', 'organizations')):
        for o in all_(ct + ep + '/'):
            igs = [g['name'] for g in all_(o['related']['instance_groups'])] if o['related'].get('instance_groups') else []
            if igs and not (kind == 'organization' and igs == ['default']):
                add('instance-groups', '%s %s/%s: %s' % (kind, org(o.get('summary_fields')), o['name'], igs),
                    'Not exported: no instance group on B', 'Set them on B by hand (check that groups of that name exist on B, and of which kind)')
            if kind == 'job template' and o.get('webhook_service'):
                add('webhook', 'job template %s' % o['name'], 'B makes a new webhook key and URL', 'Update the webhook in the Git server at cutover')
    for w in all_(ct + 'workflow_job_templates/'):
        if w.get('webhook_service'):
            add('webhook', 'workflow %s' % w['name'], 'B makes a new webhook key and URL', 'Update the webhook in the Git server at cutover')
        for n in all_(w['related']['workflow_nodes']):
            if n['related'].get('labels') and all_(n['related']['labels']):
                add('node-label-prompt', '%s: node %s' % (w['name'], n.get('identifier')), 'Not exported: the node has no label prompt on B', 'Set it on B by hand')
            if n['related'].get('instance_groups') and all_(n['related']['instance_groups']):
                add('node-instance-group-prompt', '%s: node %s' % (w['name'], n.get('identifier')), 'Not exported', 'Set it on B by hand')
    for sc in all_(ct + 'schedules/'):
        if sc['related'].get('labels') and all_(sc['related']['labels']):
            add('schedule-label-prompt', sc['name'], 'Not exported: the schedule has no label prompt on B', 'Set it on B by hand')
    for src in all_(ct + 'credential_input_sources/'):
        tgt = src['summary_fields'].get('target_credential', {})
        add('credential-lookup', '%s: field %s from %s' % (tgt.get('name'), src['input_field_name'], src['summary_fields'].get('source_credential', {}).get('name')),
            'Not exported: the field is empty on B', 'Recreate the lookup on B (the external credential is imported)')
    gw = '/api/gateway/v1/'
    teams = {t['id']: t['name'] for t in all_(gw + 'teams/')}
    for a in all_(gw + 'role_team_assignments/'):
        if a['content_type'].split('.')[0] in ('galaxy', 'eda'):
            add('hub-eda-team-role', '%s: %s on %s %s' % (teams.get(a['team'], a['team']), a['summary_fields']['role_definition']['name'], a['content_type'], a['object_id']),
                'Not migrated (Hub and EDA content are out of scope)', 'Recreate it on B once that content exists there')


def check_destination(host, d):
    s, all_ = api(host)
    ct = '/api/controller/v2/'
    projects = {}
    for p in all_(ct + 'projects/'):
        projects['%s/%s' % (org(p.get('summary_fields')), p['name'])] = p
    for t in load(d, 'job_templates') or []:
        if not t.get('project'):
            continue
        pk = '%s/%s' % (org(t['project']), t['project']['name'])
        p = projects.get(pk)
        if not p or p.get('allow_override'):
            continue
        if p['status'] not in ('successful', 'ok'):
            add('project-not-synced', '%s (job template %s)' % (pk, t['name']), 'The job template is left out until the project syncs on B',
                'Fix the project\'s sync on B (SCM access, credential)')
        elif t.get('playbook') not in s.get(host + ct + 'projects/%s/playbooks/' % p['id']).json():
            add('playbook-missing', '%s: %s (project %s, branch %s)' % (org(t['project']), t['name'], pk, p.get('scm_branch') or 'default'),
                'Left out (B refuses it: "Playbook not found for project")', 'Restore the playbook in the repository, or change or remove the job template on A')
    borgs = {o['name']: o for o in all_(ct + 'organizations/')}
    for o in load(d, 'organizations') or []:
        b = borgs.get(o['name'])
        if not b:
            add('organization-missing', o['name'], 'Everything in it is left out', 'Create it on B\'s gateway')
            continue
        r = o.get('related', {})
        want = {'galaxy_credentials': [c['name'] for c in r.get('galaxy_credentials', [])],
                'default_environment': (o.get('default_environment') or {}).get('name'),
                'max_hosts': o.get('max_hosts')}
        have = {'galaxy_credentials': [c['name'] for c in all_(b['related']['galaxy_credentials'])],
                'default_environment': (b['summary_fields'].get('default_environment') or {}).get('name'),
                'max_hosts': b.get('max_hosts')}
        for k in want:
            if want[k] != have[k]:
                add('organization-setting', '%s: %s A=%s B=%s' % (o['name'], k, want[k], have[k]),
                    'Organizations are not imported: B keeps its own value',
                    'Set it on B (Galaxy credentials matter for project syncs that install collections)')


mode = sys.argv[1] if len(sys.argv) > 1 else ''
if mode == 'export':
    check_export(sys.argv[2])
elif mode == 'source':
    check_source(sys.argv[2])
elif mode == 'destination':
    check_destination(sys.argv[2], sys.argv[3])
else:
    sys.exit(__doc__ or 'usage: precheck.py export|source|destination ...')

summary = {}
for f in findings:
    summary[f['check']] = summary.get(f['check'], 0) + 1
report = {'mode': mode, 'summary': summary, 'findings': findings}
if arg('--out'):
    with open(arg('--out'), 'w') as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
for f in findings:
    print('%-26s %s\n%28s%s\n%28sTo do: %s' % (f['check'], f['object'], '', f['effect'], '', f['action']))
print('summary:', json.dumps(summary, ensure_ascii=False) if summary else 'nothing found')
