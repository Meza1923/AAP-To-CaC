"""Filters for aap_to_cac.yml: turn an ansible.controller.export result into
the data of the CaC vars files (roles/deploy_<kind>/vars/main.yml)."""

import re

import yaml

# Deploy order, export key, and the module options taken from each object.
# A field is read from the object itself, or else from its "related" block.
ASK = ["ask_%s_on_launch" % a for a in (
    "credential", "diff_mode", "execution_environment", "forks", "instance_groups",
    "inventory", "job_slice_count", "job_type", "labels", "limit", "scm_branch",
    "skip_tags", "tags", "timeout", "variables", "verbosity")]
NOTIFY = ["notification_templates_started", "notification_templates_success",
          "notification_templates_error"]
PROMPTS = ["inventory", "credentials", "execution_environment", "extra_data", "job_type",
           "job_tags", "skip_tags", "limit", "diff_mode", "verbosity", "forks",
           "job_slice_count", "timeout", "scm_branch"]

KINDS = [
    ("credential_types", "credential_types", ["description", "kind", "inputs", "injectors"]),
    ("organizations", "organizations", ["description", "max_hosts", "default_environment",
                                        "galaxy_credentials", "notification_templates_approvals"] + NOTIFY),
    ("teams", "teams", ["organization", "description"]),
    ("labels", None, ["organization"]),
    ("execution_environments", "execution_environments",
     ["organization", "description", "image", "pull", "credential"]),
    ("projects", "projects", [
        "organization", "description", "scm_type", "scm_url", "scm_branch", "scm_refspec",
        "scm_clean", "scm_delete_on_update", "scm_track_submodules", "scm_update_on_launch",
        "scm_update_cache_timeout", "allow_override", "timeout", "credential",
        "signature_validation_credential", "default_environment"] + NOTIFY),
    ("inventories", "inventory", ["organization", "description", "kind", "host_filter",
                                  "variables", "prevent_instance_group_fallback"]),
    ("inventory_sources", "inventory_sources", [
        "inventory", "organization", "description", "source", "source_path", "source_project",
        "source_vars", "scm_branch", "credential", "execution_environment", "enabled_var",
        "enabled_value", "host_filter", "overwrite", "overwrite_vars", "update_on_launch",
        "update_cache_timeout", "limit", "timeout", "verbosity"] + NOTIFY),
    ("job_templates", "job_templates", [
        "organization", "description", "job_type", "inventory", "project", "playbook",
        "scm_branch", "execution_environment", "credentials", "labels", "forks", "limit",
        "verbosity", "extra_vars", "job_tags", "skip_tags", "start_at_task", "timeout",
        "use_fact_cache", "become_enabled", "diff_mode", "force_handlers",
        "allow_simultaneous", "job_slice_count", "prevent_instance_group_fallback",
        "webhook_service", "webhook_credential", "survey_enabled", "survey_spec"]
     + ASK + NOTIFY),
    ("workflow_job_templates", "workflow_job_templates", [
        "organization", "description", "inventory", "limit", "scm_branch", "extra_vars",
        "job_tags", "skip_tags", "allow_simultaneous", "labels", "webhook_service",
        "webhook_credential", "survey_enabled", "survey_spec", "workflow_nodes",
        "ask_inventory_on_launch", "ask_labels_on_launch", "ask_limit_on_launch",
        "ask_scm_branch_on_launch", "ask_skip_tags_on_launch", "ask_tags_on_launch",
        "ask_variables_on_launch", "notification_templates_approvals"] + NOTIFY),
    ("schedules", "schedules", ["unified_job_template", "organization", "rrule", "enabled",
                                "description"] + PROMPTS),
]

# Role assignments: object type -> API endpoint (the CaC looks the object up there).
RBAC_TYPES = {"awx.jobtemplate": "job_templates", "awx.workflowjobtemplate": "workflow_job_templates",
              "awx.inventory": "inventories", "awx.project": "projects",
              "awx.credential": "credentials", "awx.notificationtemplate": "notification_templates",
              "awx.executionenvironment": "execution_environments",
              "shared.organization": "organizations", "shared.team": "teams"}
RBAC_KINDS = ["role_definitions", "role_team_assignments", "role_user_assignments"]

# Objects every AAP has: not generated.
BUILTIN = {"Default", "Demo Project", "Demo Inventory", "Demo Job Template", "Demo Credential",
           "Default execution environment", "Minimal execution environment",
           "Control Plane Execution Environment"}
VARS_FIELDS = ("variables", "extra_vars", "source_vars")


def _org(ref):
    """Organization name of a reference, also through its inventory."""
    if not isinstance(ref, dict):
        return None
    if isinstance(ref.get("organization"), dict):
        return ref["organization"]["name"]
    return _org(ref.get("inventory"))


def _name(value):
    """A natural-key reference becomes the plain name the modules take."""
    if isinstance(value, dict) and "name" in value and ("type" in value or "natural_key" in value):
        return value["name"]
    if isinstance(value, list):
        return [_name(v) for v in value]
    return value


def _node(node):
    """Workflow nodes keep the export's nested format, without nulls."""
    rel = node.get("related", {})
    if rel.get("create_approval_template"):  # export keeps approval nodes here
        node = dict(node, unified_job_template=dict(rel["create_approval_template"],
                                                    type="workflow_approval"))
    out = {k: v for k, v in node.items()
           if v not in (None, {}, [], "") and k not in ("natural_key", "workflow_job_template", "related")}
    links = {k: [{"identifier": n["identifier"]} for n in rel.get(k, [])]
             for k in ("success_nodes", "failure_nodes", "always_nodes") if rel.get(k)}
    for k in ("credentials", "labels", "instance_groups"):
        if rel.get(k):
            links[k] = [{"name": c["name"], "organization": {"name": _org(c)}} if _org(c)
                        else {"name": c["name"]} for c in rel[k]]
    if links:
        out["related"] = links
    return out


def _entry(kind, fields, o):
    rel = o.get("related", {})
    ujt = o.get("unified_job_template") or {}
    e = {"name": o["name"], "state": "present"}
    for f in fields:
        v = o[f] if f in o else rel.get(f)
        if f == "organization" and v is None:
            v = _org(o.get("natural_key")) or _org(o.get("inventory")) or _org(ujt)
        elif f in VARS_FIELDS and isinstance(v, str):
            v = yaml.safe_load(v) or None
        elif f == "survey_spec" and v:  # a password default is a secret
            v = dict(v, spec=[{k: x for k, x in q.items()
                               if not (q.get("type") == "password" and k == "default")}
                              for q in v.get("spec", [])])
        elif f == "workflow_nodes":
            v = [_node(n) for n in v or [] if n.get("unified_job_template")
                 or n.get("related", {}).get("create_approval_template")]
            kept = {n["identifier"] for n in v}  # drop links to deleted nodes
            for n in v:
                for k in ("success_nodes", "failure_nodes", "always_nodes"):
                    if k in n.get("related", {}):
                        n["related"][k] = [x for x in n["related"][k] if x["identifier"] in kept]
        elif kind == "schedules" and f in PROMPTS and ujt.get("type") not in (
                "job_template", "workflow_job_template"):
            v = None  # prompts only exist for (workflow) job templates
        if f not in VARS_FIELDS + ("survey_spec", "inputs", "injectors", "extra_data", "workflow_nodes"):
            v = _name(v)  # user data is left as it is
        if v not in (None, "", [], {}):
            e[f] = v
    if kind == "projects" and not o.get("scm_type"):
        e["local_path"] = o.get("local_path")  # manual project
    return e


def _keep(key, o, exclude):
    if o.get("name") in BUILTIN:
        return False
    if exclude and key in ("job_templates", "projects") and re.search(exclude, o.get("name", ""), re.I):
        return False  # the CaC's own job and project: created by hand, never managed by the CaC
    if key == "schedules":
        ujt = o.get("unified_job_template") or {}
        if exclude and ujt.get("type") in ("job_template", "project") and re.search(exclude, ujt.get("name", ""), re.I):
            return False
        return ujt.get("type") not in (None, "system_job_template")
    if key == "inventory_sources":
        return o.get("source") != "constructed"
    return True


def aap_export_to_cac(assets, exclude=""):
    """exclude: regex (case-insensitive); job templates and projects whose name matches are skipped."""
    data = {}
    for kind, key, fields in KINDS:
        if key:
            data[kind] = [_entry(kind, fields, o) for o in assets.get(key, []) if _keep(key, o, exclude)]
    labels = {(lbl["name"], _org(lbl)) for key in ("job_templates", "workflow_job_templates")
              for o in assets.get(key, []) for lbl in o.get("related", {}).get("labels", [])}
    data["labels"] = [{"name": n, "state": "present", "organization": org}
                      for n, org in sorted(labels, key=str)]
    out = {kind: data[kind] for kind, _, _ in KINDS}  # deploy order
    out.update(_rbac(assets, out))
    return out


def _rbac(assets, data):
    """Custom roles and role assignments, by name. An assignment is kept when
    the CaC manages its object (or refers to it by name: credentials,
    notification templates, the Default organization), and, for a team, the team."""
    managed = {(kind, e["name"], e.get("organization")) for kind, es in data.items() for e in es}
    managed |= {(key, o["name"], _org(o)) for key in ("credentials", "notification_templates")
                for o in assets.get(key, []) if o["name"] not in BUILTIN}
    managed.add(("organizations", "Default", None))  # every AAP has it: roles on it are kept
    team_org = {e["name"]: e["organization"] for e in data["teams"]}
    orgs = assets.get("rbac_object_orgs", {})
    out = {"role_definitions": sorted(
        ({"name": r["name"], "description": r["description"], "content_type": r["content_type"],
          "permissions": sorted(r["permissions"]), "state": "present"}
         for r in assets.get("role_definitions", [])), key=lambda e: e["name"])}
    for kind, who in (("role_team_assignments", "team"), ("role_user_assignments", "user")):
        out[kind] = []
        for a in assets.get(kind, []):
            if "content_object" not in a.get("related", {}):
                continue  # a global role (e.g. Platform Auditor): managed in the gateway
            sf = a["summary_fields"]
            otype = RBAC_TYPES.get(a["content_type"])
            oname = sf["content_object"]["name"]
            oorg = orgs.get(a["related"]["content_object"], {}).get("name")
            if (otype, oname, oorg) not in managed:
                continue
            e = {who: sf[who]["name"] if who == "team" else sf[who]["username"]}
            if who == "team":
                if e["team"] not in team_org:
                    continue
                e["team_organization"] = team_org[e["team"]]
            e.update(role_definition=sf["role_definition"]["name"], object_type=otype, object_name=oname)
            if oorg:
                e["object_organization"] = oorg
            e["state"] = "present"
            out[kind].append(e)
        out[kind].sort(key=lambda e: [str(v) for v in e.values()])
    return out


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)  # indent lists like Activity 2


def _str(dumper, s):
    style = "|" if "\n" in s else None
    if re.search(r"{{|{%|{#", s):  # Jinja for AAP or the job: Ansible must not render it
        return dumper.represent_scalar("!unsafe", s, style=style or "'")
    return dumper.represent_scalar("tag:yaml.org,2002:str", s, style=style)


_Dumper.add_representer(str, _str)


def aap_cac_yaml(data):
    def plain(x):  # Ansible's own string and dict types -> plain Python
        if isinstance(x, dict):
            return {str.__str__(k): plain(v) for k, v in x.items()}
        if isinstance(x, list):
            return [plain(v) for v in x]
        return str.__str__(x) if isinstance(x, str) else x
    return yaml.dump(plain(data), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10000)


class FilterModule:
    def filters(self):
        return {"aap_export_to_cac": aap_export_to_cac, "aap_cac_yaml": aap_cac_yaml}
