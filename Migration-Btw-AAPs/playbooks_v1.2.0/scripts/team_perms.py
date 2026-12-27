#!/usr/bin/env python3
# Read-only (GET only). Team permissions of an AAP 2.7, resolved to names, from the controller and
# from the gateway, plus custom role definitions.
#   AAP_TOKEN=... team_perms.py snapshot https://<host> out.json [--insecure]
#   team_perms.py compare a.json b.json [--skip-report teams-report.json]
# compare exits 1 when the gateway view, the controller view or the custom roles differ.
# Team roles on Hub (galaxy.*) and Event-Driven Ansible (eda.*) objects aren't migrated: snapshot lists
# them under not_compared, and compare shows them without counting them as differences.
import os, sys, json, requests, urllib3


def compare(a_file, b_file, skip_report=None):
    A, B = json.load(open(a_file)), json.load(open(b_file))
    skipped = set()
    if skip_report:
        r = json.load(open(skip_report))
        teams_skipped = {t['team'] for t in r.get('teams_skipped', [])}
        for x in A['gateway'] + A['controller']:
            if x.split(' | ')[0] in teams_skipped: skipped.add(x)
        for x in r.get('assignments_skipped', []):
            team, rest = x['assignment'].split(': ', 1)
            role, obj = rest.split(' on ', 1)
            skipped.add('%s | %s | %s' % (team, role, obj))
    rep, ok = {}, True
    for side in ('gateway', 'controller'):
        a, b = set(A[side]) - skipped, set(B[side])
        rep[side] = {'only_on_a': sorted(a - b), 'only_on_b': sorted(b - a), 'same': len(a & b),
                     'skipped_by_teams_yml': sorted(set(A[side]) & skipped)}
        ok = ok and not (a - b or b - a)
    roles = {n: {'a': A['custom_roles'].get(n), 'b': B['custom_roles'].get(n)}
             for n in set(A['custom_roles']) | set(B['custom_roles']) if A['custom_roles'].get(n) != B['custom_roles'].get(n)}
    rep['custom_roles_different'] = roles
    ok = ok and not roles
    rep['not_compared'] = {'a': A.get('not_compared', []), 'b': B.get('not_compared', [])}
    rep['result'] = 'SAME' if ok else 'DIFFERENCES'
    print(json.dumps(rep, indent=1))
    return 0 if ok else 1


if sys.argv[1] == 'compare':
    sys.exit(compare(sys.argv[2], sys.argv[3], sys.argv[sys.argv.index('--skip-report') + 1] if '--skip-report' in sys.argv else None))
if '--insecure' in sys.argv:
    urllib3.disable_warnings()
H, out = sys.argv[2], sys.argv[3]; s = requests.Session()
s.verify = False if '--insecure' in sys.argv else os.environ.get('REQUESTS_CA_BUNDLE', True)
s.headers['Authorization'] = 'Bearer ' + os.environ['AAP_TOKEN']
CT, GW = H + '/api/controller/v2/', H + '/api/gateway/v1/'
def all_(url):
    res = []
    while url:
        d = s.get(url if url.startswith('http') else H + url).json(); res += d['results']; url = d.get('next')
    return res
cache = {}
def ctl_obj(path):
    if path not in cache: cache[path] = s.get(H + path).json()
    o = cache[path]; return ((o.get('summary_fields') or {}).get('organization') or {}).get('name', ''), o.get('name')
gw_orgs = {o['id']: o['name'] for o in all_(GW + 'organizations/?page_size=200')}
gw_teams = {t['id']: t for t in all_(GW + 'teams/?page_size=200')}
ct_teams = {t['id']: t for t in all_(CT + 'teams/?page_size=200')}
ctl = []
for a in all_(CT + 'role_team_assignments/?page_size=200'):
    t = ct_teams[a['team']]; torg = t['summary_fields']['organization']['name']
    oorg, oname = ctl_obj(a['related']['content_object']) if a['related'].get('content_object') else ('', a['object_id'])
    if a['content_type'] == 'shared.organization': oorg = ''
    ctl.append('%s/%s | %s | %s %s/%s' % (torg, t['name'], a['summary_fields']['role_definition']['name'], a['content_type'], oorg, oname))
gw = []
not_compared = []
for a in all_(GW + 'role_team_assignments/?page_size=200'):
    t = gw_teams[a['team']]; torg = gw_orgs[t['organization']]; ct = a['content_type']; oid = a['object_id']
    if ct == 'shared.organization': oorg, oname = '', gw_orgs[int(oid)]
    elif ct == 'shared.team': o = gw_teams[int(oid)]; oorg, oname = gw_orgs[o['organization']], o['name']
    elif not ct.startswith('awx.'):
        not_compared.append('%s/%s | %s | %s id %s' % (torg, t['name'], a['summary_fields']['role_definition']['name'], ct, oid))
        continue
    else:
        ep = {'awx.jobtemplate': 'job_templates', 'awx.workflowjobtemplate': 'workflow_job_templates', 'awx.project': 'projects',
              'awx.inventory': 'inventories', 'awx.credential': 'credentials', 'awx.notificationtemplate': 'notification_templates',
              'awx.executionenvironment': 'execution_environments', 'awx.instancegroup': 'instance_groups'}[ct]
        oorg, oname = ctl_obj('/api/controller/v2/%s/%s/' % (ep, oid))
    gw.append('%s/%s | %s | %s %s/%s' % (torg, t['name'], a['summary_fields']['role_definition']['name'], ct, oorg, oname))
custom = {}
for side, base in (('controller', CT), ('gateway', GW)):
    for r in all_(base + 'role_definitions/?managed=false&page_size=200'):
        custom.setdefault(r['name'], {})[side] = {'content_type': r['content_type'], 'permissions': sorted(r['permissions'])}
json.dump({'controller': sorted(ctl), 'gateway': sorted(gw), 'custom_roles': custom, 'not_compared': sorted(not_compared)},
          open(out, 'w'), indent=1, sort_keys=True)
print(H, 'controller', len(ctl), 'gateway', len(gw), 'custom roles', len(custom), 'not compared (Hub/EDA)', len(not_compared))
