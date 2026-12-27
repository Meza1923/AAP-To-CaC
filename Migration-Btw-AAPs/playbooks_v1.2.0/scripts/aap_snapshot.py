#!/usr/bin/env python3
"""Read-only AAP snapshot and comparison tool for the migration.

  snapshot: aap_snapshot.py snapshot --host https://aap.example --out snap.json
            (token from the AAP_TOKEN environment variable; nothing is written to AAP)
  compare:  aap_snapshot.py compare BEFORE.json AFTER.json [--ignore-jobs]
            -> differences per object type; exit code 0 = identical, 1 = differences
  validate: aap_snapshot.py validate SOURCE.json DEST.json [--types t1,t2] [--exclude-prefix p]
            -> every source object must exist on the destination with equal content

Objects are keyed by stable identifiers (names within organizations, inventories or
parents), references are stored by name, and secret values never appear: the API
returns them as $encrypted$, which is recorded as "<secret set>". Only GET requests
are sent.
"""
import argparse
import json
import os
import sys

import requests
import urllib3

SECRET = "<secret set>"
VOLATILE = {
    "id", "url", "related", "summary_fields", "created", "modified", "status", "local_path",
    "last_job_run", "last_job_failed", "next_job_run", "last_update_failed", "last_updated",
    "scm_revision", "current_job", "last_job", "next_schedule", "next_run", "custom_virtualenv",
    "has_inventory_sources", "total_hosts", "hosts_with_active_failures", "total_groups",
    "groups_with_active_failures", "has_active_failures", "total_inventory_sources",
    "inventory_sources_with_failures", "pending_deletion", "last_job_host_summary",
    "ansible_facts_modified", "dtstart", "dtend", "until", "timezone", "kubernetes",
    "opa_query_path", "resource", "playbook_files", "inventory_files", "last_job_failed",
    "credential_type_id", "has_survey", "survey_enabled_on_launch", "last_poll", "next_poll",
}


class Api:
    def __init__(self, host, token, verify, prefix):
        self.host = host.rstrip("/")
        self.prefix = "/" + prefix.strip("/") + "/"
        self.s = requests.Session()
        self.s.headers["Authorization"] = "Bearer " + token
        self.s.verify = verify

    def get(self, path, **params):
        url = path if path.startswith("http") else self.host + path
        r = self.s.get(url, params=params or None, timeout=60)
        r.raise_for_status()
        return r.json()

    def ctrl(self, path):
        return self.prefix + "v2/" + path.lstrip("/")

    def all(self, path, **params):
        params.setdefault("page_size", 200)
        data = self.get(path, **params)
        out = list(data.get("results", []))
        while data.get("next"):
            nxt = data["next"]
            data = self.get(nxt if nxt.startswith("http") else self.host + nxt)
            out += data.get("results", [])
        return out


def mask(value):
    if value == "$encrypted$":
        return SECRET
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def ref_name(sf):
    if not isinstance(sf, dict):
        return sf
    name = sf.get("name") or sf.get("username") or sf.get("hostname")
    return name


def normalize(rec):
    sf = rec.get("summary_fields") or {}
    out = {}
    for k, v in rec.items():
        if k in VOLATILE:
            continue
        if isinstance(v, int) and not isinstance(v, bool) and isinstance(sf.get(k), dict):
            v = ref_name(sf[k])
        out[k] = mask(v)
    return out


def org_of(rec):
    return ((rec.get("summary_fields") or {}).get("organization") or {}).get("name")


def names(api, path):
    return sorted(ref_name(x) for x in api.all(path))


def snapshot(api):
    snap = {}
    p = api.ctrl

    def put(kind, key, value):
        snap.setdefault(kind, {})[key] = value

    for o in api.all(p("organizations/")):
        d = normalize(o)
        d["galaxy_credentials"] = [x["name"] for x in api.all(p("organizations/%d/galaxy_credentials/" % o["id"]))]
        d["instance_groups"] = names(api, p("organizations/%d/instance_groups/" % o["id"]))
        put("organizations", o["name"], d)
    for t in api.all(p("teams/")):
        put("teams", "%s/%s" % (org_of(t), t["name"]), normalize(t))
    for c in api.all(p("credential_types/"), managed="false"):
        put("credential_types", "%s/%s" % (c["kind"], c["name"]), normalize(c))
    for c in api.all(p("credentials/")):
        ct = (c["summary_fields"].get("credential_type") or {}).get("name")
        put("credentials", "%s/%s/%s" % (org_of(c), ct, c["name"]), normalize(c))
    for e in api.all(p("execution_environments/")):
        put("execution_environments", "%s/%s" % (org_of(e), e["name"]), normalize(e))
    for n in api.all(p("notification_templates/")):
        put("notification_templates", "%s/%s" % (org_of(n), n["name"]), normalize(n))
    for pr in api.all(p("projects/")):
        d = normalize(pr)
        for ev in ("started", "success", "error"):
            d["notification_templates_" + ev] = names(api, p("projects/%d/notification_templates_%s/" % (pr["id"], ev)))
        put("projects", "%s/%s" % (org_of(pr), pr["name"]), d)
    for inv in api.all(p("inventories/")):
        key = "%s/%s" % (org_of(inv), inv["name"])
        d = normalize(inv)
        groups = api.all(p("inventories/%d/groups/" % inv["id"]))
        d["groups"] = {g["name"]: {"variables": g["variables"], "description": g["description"],
                                   "children": names(api, p("groups/%d/children/" % g["id"])),
                                   "hosts": names(api, p("groups/%d/hosts/" % g["id"]))} for g in groups}
        d["hosts"] = {h["name"]: {"variables": h["variables"], "enabled": h["enabled"],
                                  "description": h["description"]}
                      for h in api.all(p("inventories/%d/hosts/" % inv["id"]))}
        put("inventories", key, d)
    for s in api.all(p("inventory_sources/")):
        inv = s["summary_fields"].get("inventory") or {}
        d = normalize(s)
        d["credentials"] = names(api, p("inventory_sources/%d/credentials/" % s["id"]))
        put("inventory_sources", "%s/%s" % (inv.get("name"), s["name"]), d)
    for jt in api.all(p("job_templates/")):
        d = normalize(jt)
        i = jt["id"]
        d["credentials"] = sorted("%s/%s" % ((c.get("kind") or ""), c["name"])
                                  for c in api.all(p("job_templates/%d/credentials/" % i)))
        d["labels"] = names(api, p("job_templates/%d/labels/" % i))
        d["instance_groups"] = names(api, p("job_templates/%d/instance_groups/" % i))
        for ev in ("started", "success", "error"):
            d["notification_templates_" + ev] = names(api, p("job_templates/%d/notification_templates_%s/" % (i, ev)))
        d["survey_spec"] = mask(api.get(p("job_templates/%d/survey_spec/" % i)))
        put("job_templates", "%s/%s" % (org_of(jt), jt["name"]), d)
    for wf in api.all(p("workflow_job_templates/")):
        d = normalize(wf)
        i = wf["id"]
        nodes = api.all(p("workflow_job_templates/%d/workflow_nodes/" % i))
        ident = {n["id"]: n.get("identifier") or str(n["id"]) for n in nodes}
        d["nodes"] = {}
        for n in nodes:
            ujt = n["summary_fields"].get("unified_job_template") or {}
            d["nodes"][ident[n["id"]]] = {
                "unified_job_template": "%s:%s" % (ujt.get("unified_job_type"), ujt.get("name")),
                "approval_timeout": ujt.get("timeout"),
                "success": sorted(ident[x] for x in n["success_nodes"]),
                "failure": sorted(ident[x] for x in n["failure_nodes"]),
                "always": sorted(ident[x] for x in n["always_nodes"]),
                "extra_data": mask(n.get("extra_data")), "all_parents_must_converge": n.get("all_parents_must_converge"),
            }
        d["labels"] = names(api, p("workflow_job_templates/%d/labels/" % i))
        for ev in ("started", "success", "error", "approvals"):
            d["notification_templates_" + ev] = names(api, p("workflow_job_templates/%d/notification_templates_%s/" % (i, ev)))
        d["survey_spec"] = mask(api.get(p("workflow_job_templates/%d/survey_spec/" % i)))
        put("workflow_job_templates", "%s/%s" % (org_of(wf), wf["name"]), d)
    for s in api.all(p("schedules/")):
        ujt = s["summary_fields"].get("unified_job_template") or {}
        put("schedules", "%s:%s/%s" % (ujt.get("unified_job_type"), ujt.get("name"), s["name"]), normalize(s))
    for lb in api.all(p("labels/")):
        put("labels", "%s/%s" % (org_of(lb), lb["name"]), normalize(lb))
    for rd in api.all(p("role_definitions/"), managed="false"):
        put("role_definitions", rd["name"], {"content_type": rd.get("content_type"),
                                             "permissions": sorted(rd.get("permissions", [])),
                                             "description": rd.get("description")})
    for a in api.all(p("role_team_assignments/")):
        sf = a.get("summary_fields") or {}
        team = sf.get("team") or {}
        obj = sf.get("content_object") or {}
        put("team_role_assignments", "%s|%s|%s:%s" % (team.get("name"), (sf.get("role_definition") or {}).get("name"),
                                                     a.get("content_type"), obj.get("name", a.get("object_id"))),
            {"managed": (sf.get("role_definition") or {}).get("managed")})
    settings = api.get(p("settings/all/"))
    # AAP's own bookkeeping settings change by themselves (background jobs), so they are left out.
    snap["settings"] = {"all": {k: mask(v) for k, v in settings.items()
                                if k not in ("INSTALL_UUID", "SUBSCRIPTION_USAGE_MODEL", "AUTOMATION_ANALYTICS_LAST_GATHER",
                                             "AUTOMATION_ANALYTICS_LAST_ENTRIES", "LICENSE", "TOWER_URL_BASE")
                                and not k.endswith(("_LAST_TS", "_LAST_GATHER", "_LAST_RUN"))}}
    jobs = api.get(p("unified_jobs/"), order_by="-id", page_size=1)
    snap["_jobs"] = {"count": jobs.get("count"),
                     "max_id": (jobs.get("results") or [{}])[0].get("id")}
    try:
        snap["_gateway"] = {"organizations": names(api, "/api/gateway/v1/organizations/"),
                            "teams": sorted("%s/%s" % ((t.get("summary_fields") or {}).get("organization", {}).get("name"), t["name"])
                                            for t in api.all("/api/gateway/v1/teams/")),
                            "users": names(api, "/api/gateway/v1/users/")}
    except requests.HTTPError:
        snap["_gateway"] = {}
    return snap


def diff(a, b, kinds=None, exclude_prefix=None, subset=False):
    """subset=True: only check that everything in a exists equally in b."""
    report = {}
    for kind in sorted(set(a) | set(b)):
        if kind.startswith("_") or (kinds and kind not in kinds):
            continue
        ka, kb = a.get(kind, {}), b.get(kind, {})
        keys_a = {k for k in ka if not (exclude_prefix and exclude_prefix in k)}
        keys_b = {k for k in kb if not (exclude_prefix and exclude_prefix in k)}
        missing = sorted(keys_a - keys_b)
        extra = [] if subset else sorted(keys_b - keys_a)
        changed = {}
        for k in sorted(keys_a & keys_b):
            if ka[k] != kb[k]:
                fields = sorted(f for f in set(ka[k]) | set(kb[k]) if ka[k].get(f) != kb[k].get(f)) \
                    if isinstance(ka[k], dict) and isinstance(kb[k], dict) else ["<value>"]
                changed[k] = {f: {"expected": ka[k].get(f) if isinstance(ka[k], dict) else ka[k],
                                  "actual": kb[k].get(f) if isinstance(kb[k], dict) else kb[k]} for f in fields}
        if missing or extra or changed:
            report[kind] = {"missing": missing, "extra": extra, "changed": changed}
    return report


# Deletion order for test cleanup: dependents first. Labels have no delete operation in
# ansible.controller (label module: present/exists only), so they are reported, not deleted.
CLEANUP_ORDER = ["teams", "role_definitions", "schedules", "workflow_job_templates", "job_templates",
                 "inventory_sources", "inventories", "projects", "notification_templates", "execution_environments",
                 "credentials", "credential_types"]


def org_param(value):
    return None if value in (None, "None", "") else value


def cleanup_plan(baseline, after, source):
    """Objects to delete after a test: new on B since the baseline AND present in the source
    export (both are needed to prove the test created them). Everything else that is new on B
    is reported as unexplained and never deleted."""
    plan, unexplained, not_deletable = {}, {}, {}
    inv_org = {}
    for key in after.get("inventories", {}):
        org, _, name = key.partition("/")
        inv_org.setdefault(name, org)
    for kind in sorted(set(after) | set(baseline)):
        if kind.startswith("_") or kind == "settings":
            continue
        new = sorted(set(after.get(kind, {})) - set(baseline.get(kind, {})))
        if not new:
            continue
        if kind == "team_role_assignments":
            teams_new = set(after.get("teams", {})) - set(baseline.get("teams", {}))
            team_names = {t.split("/", 1)[1] for t in teams_new}
            new = [k for k in new if k.split("|", 1)[0] not in team_names]
            if not new:
                continue
        proven = [k for k in new if k in source.get(kind, {})]
        other = [k for k in new if k not in source.get(kind, {})]
        if other:
            unexplained[kind] = other
        if kind not in CLEANUP_ORDER:
            if proven:
                not_deletable[kind] = proven
            continue
        items = []
        for k in proven:
            v = after[kind][k]
            if kind == "credentials":
                org, ctype, name = k.split("/", 2)
                items.append({"name": name, "organization": org_param(org), "credential_type": ctype})
            elif kind == "credential_types":
                kind_, name = k.split("/", 1)
                items.append({"name": name, "kind": kind_})
            elif kind == "inventory_sources":
                inv, name = k.split("/", 1)
                items.append({"name": name, "inventory": inv, "organization": org_param(inv_org.get(inv))})
            elif kind == "role_definitions":
                # ansible.controller.role_definition needs these even for state: absent
                items.append({"name": k, "content_type": v.get("content_type"), "permissions": v.get("permissions")})
            elif kind == "schedules":
                ujt, name = k.split("/", 1)
                items.append({"name": name, "unified_job_template": v.get("unified_job_template") or ujt.split(":", 1)[1]})
            else:
                org, name = k.split("/", 1)
                items.append({"name": name, "organization": org_param(org)})
        plan[kind] = items
    ordered = {k: plan[k] for k in CLEANUP_ORDER if k in plan}
    return {"delete": ordered, "unexplained_new_objects": unexplained, "created_but_not_deletable": not_deletable}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    cp = sub.add_parser("cleanup-plan", help="list the objects a test created on B (read-only)")
    cp.add_argument("--baseline", required=True)
    cp.add_argument("--after", required=True)
    cp.add_argument("--source", required=True)
    cp.add_argument("--out", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--host", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--prefix", default="/api/controller/")
    s.add_argument("--ca", default=os.environ.get("REQUESTS_CA_BUNDLE"),
                   help="CA bundle file; default: REQUESTS_CA_BUNDLE or the system trust store")
    s.add_argument("--insecure", action="store_true", help="disable TLS verification (test only)")
    for name in ("compare", "validate"):
        c = sub.add_parser(name)
        c.add_argument("expected")
        c.add_argument("actual")
        c.add_argument("--types", help="comma-separated object types to check")
        c.add_argument("--exclude-prefix", help="ignore objects whose key contains this text")
        c.add_argument("--ignore-jobs", action="store_true", help="compare: do not report new job records")
        c.add_argument("--report", help="write the full JSON report here")
        c.add_argument("--skip-report", help="validate: import-report.json; objects it lists are not expected on B")
    args = ap.parse_args()

    if args.cmd == "snapshot":
        token = os.environ.get("AAP_TOKEN")
        if not token:
            sys.exit("Set AAP_TOKEN in the environment (not on the command line).")
        if args.insecure:
            urllib3.disable_warnings()
        api = Api(args.host, token, False if args.insecure else (args.ca or True), args.prefix)
        snap = snapshot(api)
        old = os.umask(0o077)
        with open(args.out, "w") as f:
            json.dump(snap, f, indent=1, sort_keys=True, default=str)
        os.umask(old)
        counts = {k: len(v) for k, v in snap.items() if not k.startswith("_") and k != "settings"}
        print(json.dumps({"snapshot": args.out, "counts": counts, "jobs": snap["_jobs"],
                          "gateway": {k: len(v) for k, v in snap.get("_gateway", {}).items()}}, sort_keys=True))
        return 0

    if args.cmd == "cleanup-plan":
        plan = cleanup_plan(*(json.load(open(f)) for f in (args.baseline, args.after, args.source)))
        with open(args.out, "w") as f:
            json.dump(plan, f, indent=1, sort_keys=False)
        print(json.dumps({"delete": {k: len(v) for k, v in plan["delete"].items()},
                          "unexplained_new_objects": plan["unexplained_new_objects"],
                          "created_but_not_deletable": plan["created_but_not_deletable"]}))
        return 0 if not plan["unexplained_new_objects"] else 2

    a, b = json.load(open(args.expected)), json.load(open(args.actual))
    for snap in (a, b):  # older snapshots may still hold AAP's self-changing bookkeeping settings
        allset = snap.get("settings", {}).get("all", {})
        for k in [k for k in allset if k.endswith(("_LAST_TS", "_LAST_GATHER", "_LAST_RUN"))]:
            allset.pop(k)
    kinds = set(args.types.split(",")) if args.types else None
    if args.cmd == "validate" and args.skip_report:
        # Objects the import deliberately left out (import-report.json) are not expected on B.
        rename = {"inventory": "inventories"}
        skipped = json.load(open(args.skip_report)).get("skipped_objects", {})
        for typ, items in skipped.items():
            kind = rename.get(typ, typ)
            for item in items:
                key = item["key"]
                key = "None" + key if key.startswith("/") else key
                if typ == "inventory_sources":
                    key = key.split("/", 1)[1]
                if typ == "job_templates" and key.startswith("None/"):
                    # A job template without a project has no organization in the export.
                    name = key.split("/", 1)[1]
                    for k in [k for k in a.get(kind, {}) if k.split("/", 1)[-1] == name]:
                        a[kind].pop(k, None)
                if typ == "schedules":
                    ujt, _, name = key.rpartition("/")
                    utype, _, rest = ujt.partition(":")
                    unified = {"job_template": "job", "workflow_job_template": "workflow_job", "project": "project_update",
                               "inventory_source": "inventory_update", "system_job_template": "system_job"}
                    key = "%s:%s/%s" % (unified.get(utype, utype), rest.split("/")[-1], name)
                a.get(kind, {}).pop(key, None)
    rep = diff(a, b, kinds, args.exclude_prefix, subset=(args.cmd == "validate"))
    if args.cmd == "compare" and not args.ignore_jobs and a.get("_jobs") != b.get("_jobs"):
        rep["_jobs"] = {"before": a.get("_jobs"), "after": b.get("_jobs")}
    if args.cmd == "compare" and a.get("_gateway") != b.get("_gateway"):
        rep["_gateway"] = diff(a.get("_gateway", {}) and {k: {x: 1 for x in v} for k, v in a["_gateway"].items()},
                               {k: {x: 1 for x in v} for k, v in b.get("_gateway", {}).items()})
    if args.report:
        with open(args.report, "w") as f:
            json.dump(rep, f, indent=1, sort_keys=True, default=str)
    summary = {k: {"missing": len(v.get("missing", [])), "extra": len(v.get("extra", [])),
                   "changed": len(v.get("changed", {}))} if "missing" in v else v for k, v in rep.items()}
    print(json.dumps({"result": "IDENTICAL" if not rep else "DIFFERENCES", "summary": summary}, sort_keys=True, default=str))
    return 0 if not rep else 1


if __name__ == "__main__":
    sys.exit(main())
