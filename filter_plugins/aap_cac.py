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
              "awx.instancegroup": "instance_groups",
              "shared.organization": "organizations", "shared.team": "teams"}
RBAC_KINDS = ["role_definitions", "role_team_assignments", "role_user_assignments"]

# Instances: only the execution and hop nodes (VMs registered in AAP); control
# and hybrid nodes belong to the installer or the operator. No "state": the
# instance module has none (a node is removed with node_state: deprovisioning).
INSTANCE_FIELDS = ["node_type", "listener_port", "enabled", "managed_by_policy",
                   "capacity_adjustment", "peers_from_control_nodes"]
IG_FIELDS = ["is_container_group", "credential", "pod_spec_override", "max_concurrent_jobs",
             "max_forks", "policy_instance_minimum", "policy_instance_percentage",
             "policy_instance_list"]
IG_BUILTIN = {"controlplane", "default"}

# Credentials: generated only when none of their secrets is typed into AAP,
# i.e. every secret comes from a lookup (credential input source, e.g.
# CyberArk). The lookup credentials themselves (type kind "external") and the
# credentials with a typed secret stay manual.

# Gateway authenticators (ansible.platform). The built-in local one is not
# generated; maps on it are. CALLBACK_URL is computed by the gateway (host + slug).
AUTH_FIELDS = ["type", "slug", "enabled", "create_objects", "remove_users", "order",
               "auto_migrate_users_to", "configuration"]
MAP_FIELDS = ["authenticator", "map_type", "organization", "team", "role", "revoke",
              "triggers", "order"]
AUTH_BUILTIN = "ansible_base.authentication.authenticator_plugins.local"
ENCRYPTED = "$encrypted$"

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
    _ig_links(assets, data)
    out = _instances(assets)  # deploy order: the nodes and their groups first
    out.update({kind: data[kind] for kind, _, _ in KINDS})
    out.update(_credentials(assets))
    out.update(_rbac(assets, out))
    out.update(_authenticators(assets))
    return out


def _instances(assets):
    """Execution and hop nodes, peers by receptor address, and instance groups."""
    addresses = {a["id"]: a["address"] for a in assets.get("receptor_addresses", [])}
    nodes = []
    for i in assets.get("instances", []):
        if i.get("node_type") not in ("execution", "hop") or i.get("node_state") == "deprovisioning":
            continue
        e = {"hostname": i["hostname"]}
        for f in INSTANCE_FIELDS:
            v = float(i[f]) if f == "capacity_adjustment" and i.get(f) is not None else i.get(f)
            if v not in (None, ""):
                e[f] = v
        e["peers"] = sorted(addresses.get(p, str(p)) for p in i.get("peers") or [])  # [] removes extra peers
        nodes.append(e)
    groups = []
    for g in assets.get("instance_groups", []):
        if g["name"] in IG_BUILTIN:
            continue
        e = {"name": g["name"]}
        for f in IG_FIELDS:
            v = ((g.get("summary_fields") or {}).get("credential") or {}).get("name") if f == "credential" else g.get(f)
            if v not in (None, "", []):
                e[f] = v
        e["state"] = "present"
        groups.append(e)
    return {"instances": sorted(nodes, key=lambda e: e["hostname"]),
            "instance_groups": sorted(groups, key=lambda e: e["name"])}


def _cred_key(c):
    """(name, credential type, organization) of an API credential."""
    sf = c.get("summary_fields") or {}
    return (c["name"], (sf.get("credential_type") or {}).get("name"), (sf.get("organization") or {}).get("name"))


def _credentials(assets):
    """Credentials whose secrets all come from lookups, and those lookups."""
    refs = {c["id"]: _cred_key(c) for c in assets.get("credential_refs", [])}
    sources = [s for s in assets.get("credential_input_sources", [])
               if s.get("target_credential") in refs and s.get("source_credential") in refs]
    looked_up = {}
    for s in sources:
        looked_up.setdefault(refs[s["target_credential"]], set()).add(s["input_field_name"])
    creds, kept = [], set()
    for c in assets.get("credentials", []):
        ctype, org = c.get("credential_type") or {}, c.get("organization") or {}
        key = (c["name"], ctype.get("name"), org.get("name"))
        inputs = c.get("inputs") or {}
        typed = {k for k, v in inputs.items() if v == ENCRYPTED} - looked_up.get(key, set())
        if c["name"] in BUILTIN or not org or ctype.get("kind") == "external" or typed:
            continue  # manual: listed at the end of the run
        e = {"name": c["name"], "organization": org["name"], "credential_type": ctype["name"]}
        if c.get("description"):
            e["description"] = c["description"]
        e["inputs"] = {k: v for k, v in inputs.items() if v != ENCRYPTED}
        e["state"] = "present"
        creds.append(e)
        kept.add(key)
    links = []
    for s in sources:
        target, source = refs[s["target_credential"]], refs[s["source_credential"]]
        if target not in kept:
            continue
        e = {"target_credential": target[0], "target_credential_type": target[1],
             "target_organization": target[2], "input_field_name": s["input_field_name"],
             "source_credential": source[0], "source_credential_type": source[1]}
        if source[2]:
            e["source_organization"] = source[2]
        if s.get("description"):
            e["description"] = s["description"]
        e["metadata"] = s.get("metadata") or {}
        e["state"] = "present"
        links.append(e)
    return {"credentials": sorted(creds, key=lambda e: (e["name"], e["credential_type"], e["organization"])),
            "credential_input_sources": sorted(links, key=lambda e: (e["target_credential"], e["input_field_name"]))}


def aap_cac_manual_credentials(assets, data):
    """Names of the credentials the CaC refers to but does not create."""
    made = {(e["name"], e["credential_type"], e["organization"]) for e in data.get("credentials", [])}
    return sorted({c["name"] for c in assets.get("credentials", [])
                   if (c["name"], (c.get("credential_type") or {}).get("name"),
                       (c.get("organization") or {}).get("name")) not in made})


def _ig_links(assets, data):
    """Adds the instance groups (in order) to the objects that name some."""
    links = assets.get("instance_group_links", {})
    for kind in ("organizations", "inventories", "job_templates", "schedules"):
        by_key = {(o["name"], o.get("unified_job_template") if kind == "schedules" else o.get("organization")):
                  o["instance_groups"] for o in links.get(kind, [])}
        for e in data.get(kind, []):
            key = (e["name"], e.get("unified_job_template") if kind == "schedules" else e.get("organization"))
            if by_key.get(key):
                e["instance_groups"] = by_key[key]


def _secret_ref(name, path):
    """A secret the export hides: a reference to a variable given at deploy time."""
    keys = "".join("['%s']" % k.replace("\\", "\\\\").replace("'", "\\'") for k in [name] + path)
    return "{{ cac_authenticator_secrets%s }}" % keys


def _hide(name, value, path=()):
    if value == ENCRYPTED:
        return _secret_ref(name, list(path))
    if isinstance(value, dict):
        return {k: _hide(name, v, path + (k,)) for k, v in value.items()}
    return value


def _authenticators(assets):
    """Authenticators and their maps, by name. Secrets become references."""
    names = {a["id"]: a["name"] for a in assets.get("authenticators", [])}
    auths = []
    for a in assets.get("authenticators", []):
        if a["type"] == AUTH_BUILTIN:
            continue
        e = {"name": a["name"]}
        for f in AUTH_FIELDS:
            v = a.get(f)
            if f == "auto_migrate_users_to":
                v = names.get(v)
            elif f == "configuration":
                v = _hide(a["name"], {k: x for k, x in (v or {}).items() if k != "CALLBACK_URL"})
            if v not in (None, "", [], {}):
                e[f] = v
        e["state"] = "present"
        auths.append(e)
    maps = []
    for m in assets.get("authenticator_maps", []):
        e = {"name": m["name"]}
        for f in MAP_FIELDS:
            v = m["summary_fields"]["authenticator"]["name"] if f == "authenticator" else m.get(f)
            if v not in (None, ""):
                e[f] = v
        e["state"] = "present"
        maps.append(e)
    return {"authenticators": sorted(auths, key=lambda e: e["name"]),
            "authenticator_maps": sorted(maps, key=lambda e: (e["authenticator"], e.get("order", 0), e["name"]))}


def aap_cac_secrets(assets):
    """{authenticator: [secret keys]}: what the CaC needs in cac_authenticator_secrets."""
    def walk(value, path=()):
        if value == ENCRYPTED:
            yield ".".join(path)
        elif isinstance(value, dict):
            for k, v in value.items():
                yield from walk(v, path + (k,))
    return {a["name"]: list(walk(a.get("configuration") or {}))
            for a in assets.get("authenticators", [])
            if a["type"] != AUTH_BUILTIN and list(walk(a.get("configuration") or {}))}


def _rbac(assets, data):
    """Custom roles and role assignments, by name. An assignment is kept when
    the CaC manages its object (or refers to it by name: credentials,
    notification templates, the Default organization), and, for a team, the team."""
    managed = {(kind, e["name"], e.get("organization")) for kind, es in data.items() for e in es if "name" in e}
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


class _Ref(str):
    """A secret reference made by this transform: Ansible renders it at deploy."""


_Dumper.add_representer(_Ref, lambda dumper, s: dumper.represent_scalar("tag:yaml.org,2002:str", s))


def _refs(name, value, path=()):
    """Marks the strings that are exactly the reference to their own secret,
    so that no exported value can read another secret at deploy time."""
    if isinstance(value, dict):
        return {k: _refs(name, v, path + (k,)) for k, v in value.items()}
    return _Ref(value) if path and value == _secret_ref(name, list(path)) else value


def aap_cac_yaml(data):
    def plain(x):  # Ansible's own string and dict types -> plain Python
        if isinstance(x, dict):
            return {str.__str__(k): plain(v) for k, v in x.items()}
        if isinstance(x, list):
            return [plain(v) for v in x]
        return str.__str__(x) if isinstance(x, str) else x
    data = plain(data)
    for e in data.get("controller_authenticators") or []:
        if "configuration" in e:
            e["configuration"] = _refs(e["name"], e["configuration"])
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10000)


def aap_cac_without_defaults(entries, defaults):
    """Leaves out of each entry the fields equal to the role's defaults/main.yml."""
    def same(f, v):  # False == 0 in Python, but not in AAP
        return f in defaults and v == defaults[f] and isinstance(v, bool) == isinstance(defaults[f], bool)
    return [{f: v for f, v in e.items() if not same(f, v)} for e in entries]


class FilterModule:
    def filters(self):
        return {"aap_export_to_cac": aap_export_to_cac, "aap_cac_yaml": aap_cac_yaml,
                "aap_cac_without_defaults": aap_cac_without_defaults,
                "aap_cac_secrets": aap_cac_secrets, "aap_cac_manual_credentials": aap_cac_manual_credentials}
