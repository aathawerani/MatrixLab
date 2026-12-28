#!/usr/bin/env python3
"""Check (and optionally configure) a self-managed GitLab against the platform YAML file.

The GitLab structure is normally applied with OpenTofu (gitlab/opentofu). This program
reads the same file and talks to GitLab directly, which makes it an independent check:
after `tofu apply`, `plan` here should report nothing to change. It also reports what
OpenTofu cannot see (members, shares and rules that are in GitLab but not in the file)
and creates customer branches from product tags.

    python3 gitlab/configure.py plan   --config gitlab/platform.example.yml
    python3 gitlab/configure.py apply  --config gitlab/platform.example.yml
    python3 gitlab/configure.py verify --config gitlab/platform.example.yml

plan    shows what would change and changes nothing.
apply   makes the changes. Safe to repeat: a second run changes nothing.
verify  like plan, but exits with status 2 if GitLab differs from the file (drift).

Needs only Python 3 and PyYAML. The administrator token is read from the file named in
the configuration (or the GITLAB_TOKEN environment variable); it is never printed.

Nothing is ever deleted: groups, projects, branches and memberships that are not in
the file are reported as warnings.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ACCESS = {"none": 0, "guest": 10, "reporter": 20, "developer": 30, "maintainer": 40, "owner": 50}
# In the sandbox, whoever may create a project may also fill it: Developers push and merge to
# the default branch of a new project, the first commit included; nobody force-pushes.
SANDBOX_BRANCHES = {"allowed_to_push": [{"access_level": 30}], "allow_force_push": False,
                    "allowed_to_merge": [{"access_level": 30}], "developer_can_initial_push": True}
SANDBOX_BRANCHES_SAY = "developers push to the default branch of new projects (no force push)"
ACCESS_NAME = {v: k for k, v in ACCESS.items()}
RELEASE_STATES = {"active", "upgrading", "retired"}
LOCKED = {"push": "none", "merge": "none"}


class ConfigError(Exception):
    pass


class ApiError(Exception):
    def __init__(self, status: int, method: str, path: str, body: str):
        super().__init__(f"{method} {path} -> HTTP {status}: {body[:300]}")
        self.status = status


def quote(path: str) -> str:
    return urllib.parse.quote(str(path), safe="")


class Api:
    """Minimal GitLab REST v4 client."""

    def __init__(self, url: str, token: str, ca_file: str | None = None):
        self.base = url.rstrip("/") + "/api/v4"
        self.token = token
        self.ctx = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()

    def request(self, method: str, path: str, params: dict | None = None):
        url = self.base + path
        data = None
        if method == "GET" and params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        elif params is not None:
            data = json.dumps(params).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("PRIVATE-TOKEN", self.token)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=60) as resp:
                body = resp.read().decode()
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, method, path, exc.read().decode(errors="replace")) from None
        return json.loads(body) if body.strip() else None

    def get(self, path: str, params: dict | None = None):
        return self.request("GET", path, params)

    def find(self, path: str, params: dict | None = None):
        """GET that returns None for 404."""
        try:
            return self.get(path, params)
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def list(self, path: str, params: dict | None = None) -> list:
        out, page = [], 1
        while True:
            chunk = self.get(path, {**(params or {}), "per_page": 100, "page": page})
            out += chunk
            if len(chunk) < 100:
                return out
            page += 1


# ---------------------------------------------------------------- configuration

# Top-level paths GitLab refuses for groups (from its "reserved names" documentation).
RESERVED_TOP_LEVEL = frozenset("""
- .well-known 404.html 422.html 500.html 502.html 503.html admin api apple-touch-icon.png
assets dashboard deploy.html explore favicon.ico favicon.png files groups health_check help
import jwt login oauth profile projects public robots.txt s search sitemap sitemap.xml
sitemap.xml.gz slash-command-logo.png snippets unsubscribes uploads users v2
""".split())


def gitlab_teams(cfg: dict) -> dict:
    """The teams GitLab knows. A team marked `gitlab: false` (project managers, say) lives
    only in the other tools."""
    return {team: spec for team, spec in (cfg.get("teams") or {}).items() if (spec or {}).get("gitlab", True)}


def outside_gitlab(cfg: dict) -> set[str]:
    """People who are only in teams marked `gitlab: false`: they get nothing in GitLab."""
    inside = {u for spec in gitlab_teams(cfg).values() for u in (spec or {}).get("members") or []}
    everyone = {u for spec in (cfg.get("teams") or {}).values() for u in (spec or {}).get("members") or []}
    return everyone - inside


def load_config(path: Path) -> dict:
    cfg = yaml.safe_load(path.read_text()) or {}
    errors = []
    for key in ("gitlab", "groups", "teams", "access", "products", "branches", "merge"):
        if key not in cfg:
            errors.append(f"missing top-level key: {key}")
    if errors:
        raise ConfigError("\n".join(errors))
    groups = cfg["groups"]
    for key in ("teams", "products", "customers", "sandbox", "admin"):
        if key not in groups:
            errors.append(f"groups.{key} is required")
        elif str(groups[key]).lower() in RESERVED_TOP_LEVEL:
            errors.append(f"groups.{key}: {groups[key]!r} is a name GitLab reserves; choose another")
    teams = cfg["teams"] or {}
    for area, grants in (cfg["access"] or {}).items():
        if area not in ("products", "customers", "sandbox"):
            errors.append(f"access.{area}: unknown area (products, customers, sandbox)")
        for team, level in (grants or {}).items():
            if team not in teams:
                errors.append(f"access.{area}.{team}: no such team")
            elif team not in gitlab_teams(cfg):
                errors.append(f"access.{area}.{team}: this team is marked `gitlab: false`, so it cannot have a role in GitLab")
            if level not in ACCESS or level in ("none", "owner"):
                errors.append(f"access.{area}.{team}: invalid role {level!r}")
    products = cfg["products"] or {}
    for name, product in products.items():
        for rel in (product or {}).get("supported_releases") or []:
            if not isinstance(rel, str) or len(rel.split(".")) != 2:
                errors.append(f"products.{name}.supported_releases: {rel!r} must be a quoted 'MAJOR.MINOR'")
    for cust, entry in (cfg.get("customers") or {}).items():
        default_team = cfg.get("customer_default_team")
        if not (entry or {}).get("isolated") and default_team and default_team not in teams:
            errors.append(f"customer_default_team: no such team {default_team!r}")
        elif not (entry or {}).get("isolated") and default_team and default_team not in gitlab_teams(cfg):
            errors.append(f"customer_default_team: {default_team!r} is marked `gitlab: false`")
        for prod, releases in ((entry or {}).get("products") or {}).items():
            if prod not in products:
                errors.append(f"customers.{cust}.products.{prod}: no such product")
                continue
            for rel, state in (releases or {}).items():
                if state not in RELEASE_STATES:
                    errors.append(f"customers.{cust}.products.{prod}.{rel}: state must be one of "
                                  f"{sorted(RELEASE_STATES)}")
                if not isinstance(rel, str):
                    errors.append(f"customers.{cust}.products.{prod}: release {rel!r} must be quoted")
    for kind in ("product", "customer"):
        for rule in (cfg["branches"].get(kind) or []):
            for side in ("push", "merge"):
                if rule.get(side) not in ("none", "developer", "maintainer"):
                    errors.append(f"branches.{kind} {rule.get('pattern')}: {side} must be none, developer or maintainer")
    for rule in cfg["branches"].get("tags") or []:
        if rule.get("create") not in ("none", "developer", "maintainer"):
            errors.append(f"branches.tags {rule.get('pattern')}: create must be none, developer or maintainer")
    if cfg["merge"].get("method") not in ("merge", "rebase_merge", "ff"):
        errors.append("merge.method must be merge, rebase_merge or ff")
    policy = cfg.get("policy") or {}
    agents = set((teams.get(policy.get("agent_team", "agents")) or {}).get("members") or [])
    known = {m for name in gitlab_teams(cfg) for m in (teams[name] or {}).get("members") or []}
    own = policy.get("own_approval") or []
    if not isinstance(own, list):
        errors.append("policy.own_approval must be a list of {person: ..., paths: [...]}")
        own = []
    for entry in own:
        person, paths = (entry or {}).get("person") if isinstance(entry, dict) else None, \
            (entry or {}).get("paths") if isinstance(entry, dict) else None
        if not isinstance(person, str) or not person:
            errors.append("policy.own_approval: every entry names a person")
            continue
        if person not in known:
            errors.append(f"policy.own_approval: {person!r} is not a member of any team that is in GitLab")
        if person in agents:
            errors.append(f"policy.own_approval: {person!r} is an agent; agents never approve")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p.strip() for p in paths):
            errors.append(f"policy.own_approval {person}: `paths` must list the paths this applies to, "
                          'for example ["docs/specs/**"]')
        elif any(c in p for p in paths for c in "'\\\n"):
            errors.append(f"policy.own_approval {person}: a path may not contain a quote, a backslash or a line break")
    if not isinstance(policy.get("review_record", False), bool):
        errors.append("policy.review_record is true or false")
    model = policy.get("review_model")
    if model is not None:
        if not isinstance(model, dict) or set(model) - {"url", "name", "max_pairs"}:
            errors.append("policy.review_model takes url, name and (optionally) max_pairs")
        else:
            if not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~/\-]*)?", str(model.get("url") or "")):
                errors.append("policy.review_model.url must be the address of the model server, "
                              "for example http://10.250.10.11:11434")
            if not re.fullmatch(r"[a-z0-9][a-z0-9._/\-]*(:[A-Za-z0-9._\-]+)?", str(model.get("name") or "")):
                errors.append("policy.review_model.name must be the model's name on that server, for example qwen3.5:4b")
            pairs = model.get("max_pairs", 40)
            if isinstance(pairs, bool) or not isinstance(pairs, int) or not 1 <= pairs <= 500:
                errors.append("policy.review_model.max_pairs must be a number from 1 to 500")
    for user in cfg.get("users") or []:
        for key in ("username", "name", "email"):
            if not user.get(key):
                errors.append(f"users: every user needs {key}")
    if errors:
        raise ConfigError("\n".join(f"  - {e}" for e in errors))
    return cfg


def read_token(cfg: dict) -> str:
    token = os.environ.get("GITLAB_TOKEN")
    if token:
        return token.strip()
    token_file = cfg["gitlab"].get("token_file")
    if not token_file:
        raise ConfigError("set GITLAB_TOKEN or gitlab.token_file")
    try:
        return Path(token_file).read_text().strip()
    except PermissionError:
        raise ConfigError(f"cannot read {token_file}: run with sudo, or set GITLAB_TOKEN") from None
    except FileNotFoundError:
        raise ConfigError(f"{token_file} does not exist: create the administrator token first") from None


# ---------------------------------------------------------------- engine

class Platform:
    def __init__(self, api, cfg: dict, apply: bool, out=print):
        self.api, self.cfg, self.apply, self.out = api, cfg, apply, out
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self._user_ids: dict[str, int | None] = {}
        self._policy_installed: bool | None = None

    # -- reporting
    def change(self, text: str) -> None:
        self.changes.append(text)
        self.out(("  changed  " if self.apply else "  would    ") + text)

    def warn(self, text: str) -> None:
        self.warnings.append(text)
        self.out("  WARNING  " + text)

    # -- instance
    def instance(self) -> None:
        want_cfg = self.cfg.get("instance") or {}
        want = {}
        if "signup_enabled" in want_cfg:
            want["signup_enabled"] = bool(want_cfg["signup_enabled"])
        if "restrict_public_visibility" in want_cfg:
            want["restricted_visibility_levels"] = ["public"] if want_cfg["restrict_public_visibility"] else []
        if "users_can_create_projects" in want_cfg and not want_cfg["users_can_create_projects"]:
            want["default_projects_limit"] = 0
        if "users_can_create_groups" in want_cfg:
            want["can_create_group"] = bool(want_cfg["users_can_create_groups"])
        if "require_two_factor" in want_cfg:
            want["require_two_factor_authentication"] = bool(want_cfg["require_two_factor"])
            if want_cfg["require_two_factor"]:
                want["two_factor_grace_period"] = int(want_cfg.get("two_factor_grace_hours", 48))
        if not want:
            return
        have = self.api.get("/application/settings")
        diff = {k: v for k, v in want.items() if have.get(k) != v}
        if diff:
            self.change("instance settings: " + ", ".join(f"{k}={v}" for k, v in sorted(diff.items())))
            if self.apply:
                self.api.request("PUT", "/application/settings", diff)

    # -- users (optional; mainly for labs and bot accounts)
    def user_id(self, username: str) -> int | None:
        if username not in self._user_ids:
            found = self.api.get("/users", {"username": username})
            self._user_ids[username] = found[0]["id"] if found else None
        return self._user_ids[username]

    def users(self) -> None:
        outside = outside_gitlab(self.cfg)
        for user in self.cfg.get("users") or []:
            if user["username"] in outside:
                continue
            if self.user_id(user["username"]) is not None:
                continue
            self.change(f"user {user['username']}: create")
            if self.apply:
                created = self.api.request("POST", "/users", {
                    "username": user["username"], "name": user["name"], "email": user["email"],
                    "password": secrets.token_urlsafe(24), "skip_confirmation": True,
                    "projects_limit": 0, "can_create_group": False,
                })
                self._user_ids[user["username"]] = created["id"]

    # -- groups
    @staticmethod
    def differs(have, want) -> bool:
        """Whether a setting differs. Of a setting with several parts, only the parts asked for count."""
        if isinstance(want, dict):
            return not isinstance(have, dict) or any(have.get(k) != v for k, v in want.items())
        return have != want

    def group(self, full_path: str, parent_id: int | None, parent_planned: bool = False, **settings) -> int | None:
        """Ensure a private group exists; return its id (None if it is only planned)."""
        have = None if parent_planned else self.api.find(f"/groups/{quote(full_path)}", {"with_projects": "false"})
        name = full_path.rsplit("/", 1)[-1]
        if have is None:
            self.change(f"group {full_path}: create")
            if not self.apply:
                return None
            body = {"name": name, "path": name, "visibility": "private", **settings}
            if parent_id:
                body["parent_id"] = parent_id
            return self.api.request("POST", "/groups", body)["id"]
        diff = {k: v for k, v in {"visibility": "private", **settings}.items() if self.differs(have.get(k), v)}
        if diff:
            self.change(f"group {full_path}: " + ", ".join(
                f"{k}={SANDBOX_BRANCHES_SAY if v == SANDBOX_BRANCHES else v}" for k, v in sorted(diff.items())))
            if self.apply:
                self.api.request("PUT", f"/groups/{have['id']}", diff)
        return have["id"]

    def share(self, group_path: str, group_id: int | None, grants: dict[str, tuple[int | None, str]]) -> None:
        """Invite team groups into a group. grants: team path -> (team id, role)."""
        have = {}
        if group_id is not None:
            info = self.api.get(f"/groups/{group_id}", {"with_projects": "false"})
            have = {s["group_id"]: s for s in info.get("shared_with_groups") or []}
        wanted_ids = set()
        for team_path, (team_id, role) in sorted(grants.items()):
            level = ACCESS[role]
            current = have.get(team_id) if team_id is not None else None
            if team_id is not None:
                wanted_ids.add(team_id)
            if current and current["group_access_level"] == level:
                continue
            verb = "change role of" if current else "invite"
            self.change(f"group {group_path}: {verb} team {team_path} as {role}")
            if self.apply and group_id is not None and team_id is not None:
                if current:
                    self.api.request("DELETE", f"/groups/{group_id}/share/{team_id}")
                self.api.request("POST", f"/groups/{group_id}/share", {"group_id": team_id, "group_access": level})
        for extra_id, share in have.items():
            if extra_id not in wanted_ids:
                self.warn(f"group {group_path}: also shared with {share.get('group_full_path', extra_id)} "
                          f"({ACCESS_NAME.get(share['group_access_level'], share['group_access_level'])}), not in the file")

    def team_role(self, team: str) -> str:
        """The role members hold inside their team group.

        GitLab gives an invited team's member the LOWER of their role in the team and the role
        the team was invited with, so members hold the highest role the team is invited with.
        """
        granted = [grants.get(team) for grants in (self.cfg["access"] or {}).values() if grants]
        return "maintainer" if "maintainer" in granted else "developer"

    def members(self, team_path: str, team_id: int | None, usernames: list[str], role: str = "developer") -> None:
        have = {}
        if team_id is not None:
            have = {m["username"]: m for m in self.api.list(f"/groups/{team_id}/members")}
        for username in usernames:
            if username in have:
                current = have[username].get("access_level")
                if current not in (ACCESS[role], ACCESS["owner"]):
                    self.change(f"team {team_path}: {username} is {ACCESS_NAME.get(current, current)}, should be {role}")
                    if self.apply:
                        self.api.request("PUT", f"/groups/{team_id}/members/{have[username]['id']}",
                                         {"access_level": ACCESS[role]})
                continue
            uid = self.user_id(username)
            if uid is None and not any(u["username"] == username for u in self.cfg.get("users") or []):
                self.warn(f"team {team_path}: user {username} does not exist in GitLab; skipped")
                continue
            self.change(f"team {team_path}: add {username}")
            if self.apply and team_id is not None and uid is not None:
                self.api.request("POST", f"/groups/{team_id}/members", {"user_id": uid, "access_level": ACCESS[role]})
        for username, member in have.items():
            if username not in usernames and member.get("access_level") != ACCESS["owner"]:
                self.warn(f"team {team_path}: {username} is a member but is not in the file")

    def labels(self, group_path: str, group_id: int | None) -> None:
        wanted = self.cfg.get("labels") or []
        have = set()
        if group_id is not None:
            have = {l["name"] for l in self.api.list(f"/groups/{group_id}/labels")}
        for label in wanted:
            if label["name"] in have:
                continue
            self.change(f"group {group_path}: label {label['name']}")
            if self.apply and group_id is not None:
                self.api.request("POST", f"/groups/{group_id}/labels",
                                 {"name": label["name"], "color": label.get("color", "#6699cc"),
                                  "description": label.get("description", "")})

    # -- projects
    def project_settings(self) -> dict:
        merge = self.cfg["merge"]
        return {
            "visibility": "private",
            "merge_method": merge["method"],
            "only_allow_merge_if_pipeline_succeeds": bool(merge.get("pipelines_must_succeed", True)),
            "only_allow_merge_if_all_discussions_are_resolved": bool(merge.get("threads_must_resolve", True)),
            "remove_source_branch_after_merge": bool(merge.get("delete_source_branch", True)),
        }

    def project(self, full_path: str, namespace_id: int | None, planned_parent: bool = False,
                fork_of: dict | None = None, code: bool = True) -> dict | None:
        """Ensure a project exists. Merge rules apply to code repositories only."""
        have = None if planned_parent else self.api.find(f"/projects/{quote(full_path)}")
        name = full_path.rsplit("/", 1)[-1]
        settings = self.project_settings() if code else {"visibility": "private"}
        if have is None:
            origin = f" as a fork of {fork_of['path_with_namespace']}" if fork_of else ""
            self.change(f"project {full_path}: create{origin}")
            if not self.apply or namespace_id is None:
                return None
            if fork_of:
                have = self.api.request("POST", f"/projects/{fork_of['id']}/fork",
                                        {"namespace_id": namespace_id, "path": name, "name": name,
                                         "visibility": "private"})
                have = self.wait_for_import(have["id"])
            else:
                have = self.api.request("POST", "/projects", {
                    "name": name, "path": name, "namespace_id": namespace_id,
                    "initialize_with_readme": True, "default_branch": "main", **settings})
        diff = {k: v for k, v in settings.items() if have.get(k) != v}
        if diff:
            self.change(f"project {full_path}: " + ", ".join(f"{k}={v}" for k, v in sorted(diff.items())))
            if self.apply:
                have = self.api.request("PUT", f"/projects/{have['id']}", diff)
        if code:
            self.policy_pipeline(full_path, have)
        return have

    def policy_pipeline(self, full_path: str, project: dict) -> None:
        """Report (never change) whether a code repository runs the central policy pipeline.

        The policy pipeline, its token and the repository skeleton are installed by OpenTofu.
        """
        location = f"policy.gitlab-ci.yml@{self.cfg['groups']['admin']}/ci-policy"
        if self._policy_installed is None:
            self._policy_installed = self.api.find(f"/projects/{quote(location.split('@')[1])}") is not None
            if not self._policy_installed:
                self.out("  note     the policy pipeline is not installed yet (it is applied with OpenTofu)")
        if not self._policy_installed:
            return
        if project.get("ci_config_path") != location:
            self.warn(f"project {full_path}: does not use the policy pipeline "
                      f"(CI/CD configuration file is {project.get('ci_config_path') or 'the default'})")
        if self.api.find(f"/projects/{project['id']}/variables/MATRIX_GATE_TOKEN") is None:
            self.warn(f"project {full_path}: the approval gate has no token (variable MATRIX_GATE_TOKEN is missing)")

    def wait_for_import(self, project_id: int, timeout: int = 180) -> dict:
        deadline = time.time() + timeout
        while True:
            project = self.api.get(f"/projects/{project_id}")
            status = project.get("import_status", "finished")
            if status in ("finished", "none"):
                return project
            if status == "failed" or time.time() > deadline:
                raise RuntimeError(f"fork of project {project_id} did not finish (status {status})")
            time.sleep(2)

    def protect_branches(self, path: str, project: dict | None, rules: list[dict]) -> None:
        have = {}
        if project is not None:
            have = {b["name"]: b for b in self.api.list(f"/projects/{project['id']}/protected_branches")}
        for rule in rules:
            pattern = rule["pattern"]
            want_push, want_merge = ACCESS[rule["push"]], ACCESS[rule["merge"]]
            current = have.get(pattern)
            if current:
                push = max((a["access_level"] for a in current.get("push_access_levels") or [{"access_level": 0}]))
                merge = max((a["access_level"] for a in current.get("merge_access_levels") or [{"access_level": 0}]))
                if (push, merge, bool(current.get("allow_force_push"))) == (want_push, want_merge, False):
                    continue
            self.change(f"project {path}: protect {pattern} (push: {rule['push']}, merge: {rule['merge']})")
            if self.apply and project is not None:
                if current:
                    self.api.request("DELETE", f"/projects/{project['id']}/protected_branches/{quote(pattern)}")
                self.api.request("POST", f"/projects/{project['id']}/protected_branches",
                                 {"name": pattern, "push_access_level": want_push,
                                  "merge_access_level": want_merge, "allow_force_push": False})

    def protect_tags(self, path: str, project: dict | None) -> None:
        have = {}
        if project is not None:
            have = {t["name"]: t for t in self.api.list(f"/projects/{project['id']}/protected_tags")}
        for rule in self.cfg["branches"].get("tags") or []:
            want = ACCESS[rule["create"]]
            current = have.get(rule["pattern"])
            if current and max(a["access_level"] for a in current["create_access_levels"]) == want:
                continue
            self.change(f"project {path}: protect tags {rule['pattern']} (create: {rule['create']})")
            if self.apply and project is not None:
                if current:
                    self.api.request("DELETE", f"/projects/{project['id']}/protected_tags/{quote(rule['pattern'])}")
                self.api.request("POST", f"/projects/{project['id']}/protected_tags",
                                 {"name": rule["pattern"], "create_access_level": want})

    def customer_branches(self, path: str, fork: dict | None, releases: dict[str, str]) -> list[dict]:
        """Create customer/<release> from the product tag; return exact-name rules for retired lines."""
        extra_rules = []
        prefix = self.cfg["branches"].get("customer_branch_prefix", "customer/")
        for release, state in sorted(releases.items()):
            branch = f"{prefix}{release}"
            tag = f"v{release}.0"
            if state == "retired":
                extra_rules.append({"pattern": branch, **LOCKED})
            if state == "upgrading":
                continue  # prepared on upgrade/<release>; becomes customer/<release> when it goes live
            if fork is None:
                self.change(f"project {path}: create branch {branch} from tag {tag}")
                continue
            if self.api.find(f"/projects/{fork['id']}/repository/branches/{quote(branch)}"):
                continue
            if state == "retired":
                self.warn(f"project {path}: {branch} is marked retired but does not exist")
                continue
            if not self.api.find(f"/projects/{fork['id']}/repository/tags/{quote(tag)}"):
                self.warn(f"project {path}: cannot create {branch} yet; tag {tag} is not in the fork "
                          f"(release the product, then run gitlab/release.py sync)")
                continue
            self.change(f"project {path}: create branch {branch} from tag {tag}")
            if self.apply:
                self.api.request("POST", f"/projects/{fork['id']}/repository/branches", {"branch": branch, "ref": tag})
        return extra_rules

    # -- everything
    def run(self) -> None:
        cfg, g = self.cfg, self.cfg["groups"]
        self.out("Instance")
        self.instance()
        self.users()

        self.out("Teams")
        teams_id = self.group(g["teams"], None, project_creation_level="noone")
        team_ids: dict[str, int | None] = {}
        team_names = dict(gitlab_teams(cfg))
        outside = outside_gitlab(cfg)
        for cust, entry in (cfg.get("customers") or {}).items():
            if (entry or {}).get("isolated"):
                team_names.setdefault(cust, {"members": [u for u in (entry or {}).get("members") or [] if u not in outside]})
        for team, spec in team_names.items():
            path = f"{g['teams']}/{team}"
            team_ids[team] = self.group(path, teams_id, parent_planned=teams_id is None, project_creation_level="noone")
            self.members(path, team_ids[team], (spec or {}).get("members") or [], self.team_role(team))

        def grants(area: str) -> dict:
            return {f"{g['teams']}/{t}": (team_ids.get(t), role) for t, role in (cfg["access"].get(area) or {}).items()}

        self.out("Sandbox and administration")
        sandbox_id = self.group(g["sandbox"], None, project_creation_level="developer",
                                default_branch_protection_defaults=SANDBOX_BRANCHES)
        self.share(g["sandbox"], sandbox_id, grants("sandbox"))
        admin_id = self.group(g["admin"], None, project_creation_level="maintainer")
        self.share(g["admin"], admin_id, {})
        self.project(f"{g['admin']}/platform-config", admin_id, planned_parent=admin_id is None, code=False)

        self.out("Products")
        products_id = self.group(g["products"], None, project_creation_level="maintainer")
        self.share(g["products"], products_id, grants("products"))
        self.labels(g["products"], products_id)
        product_projects: dict[str, dict | None] = {}
        for product in cfg["products"]:
            path = f"{g['products']}/{product}"
            project = self.project(path, products_id, planned_parent=products_id is None)
            product_projects[product] = project
            self.protect_branches(path, project, cfg["branches"].get("product") or [])
            self.protect_tags(path, project)

        self.out("Customers")
        customers = cfg.get("customers") or {}
        customers_id = self.group(g["customers"], None, project_creation_level="maintainer")
        self.share(g["customers"], customers_id, grants("customers"))
        self.labels(g["customers"], customers_id)
        default_team = cfg.get("customer_default_team")
        for cust, entry in customers.items():
            entry = entry or {}
            cust_path = f"{g['customers']}/{cust}"
            cust_id = self.group(cust_path, customers_id, parent_planned=customers_id is None,
                                 project_creation_level="maintainer")
            team = cust if entry.get("isolated") else default_team
            cust_grants = {f"{g['teams']}/{team}": (team_ids.get(team), "developer")} if team else {}
            self.share(cust_path, cust_id, cust_grants)
            for product, releases in (entry.get("products") or {}).items():
                path = f"{cust_path}/{product}"
                source = product_projects.get(product)
                if source is None:
                    self.change(f"project {path}: create as a fork of {g['products']}/{product}")
                    fork = None
                else:
                    fork = self.project(path, cust_id, planned_parent=cust_id is None, fork_of=source)
                retired = self.customer_branches(path, fork, releases or {})
                self.protect_branches(path, fork, retired + (cfg["branches"].get("customer") or []))
                self.protect_tags(path, fork)
            if (entry or {}).get("deployment"):
                self.project(f"{cust_path}/deployment", cust_id, planned_parent=cust_id is None, code=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply", "verify"])
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        token = read_token(cfg)
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    url = os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"]
    api = Api(url, token, cfg["gitlab"].get("ca_file"))
    platform = Platform(api, cfg, apply=args.command == "apply")
    try:
        platform.run()
    except ApiError as exc:
        print(f"\nGitLab refused a request: {exc}", file=sys.stderr)
        return 1
    done = "changed" if args.command == "apply" else "to change"
    print(f"\n{len(platform.changes)} {done}, {len(platform.warnings)} warning(s).")
    if args.command == "verify" and (platform.changes or platform.warnings):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
