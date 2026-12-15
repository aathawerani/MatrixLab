#!/usr/bin/env python3
"""Set up the planning structure in OpenProject from the platform file.

    sudo python3 openproject/configure.py plan  --config gitlab/platform.example.yml
    sudo python3 openproject/configure.py apply --config gitlab/platform.example.yml
    sudo python3 openproject/configure.py account --config <file>   # only the tools' own account

It reads the same file as the GitLab, Nextcloud and Mattermost tools, so a team, a product or
a customer has one name everywhere. From the `planning` section and the teams, products and
customers it makes:

  - the server settings the platform relies on (nobody registers by themselves, the GitLab
    tab is on in every new project, two-factor authentication is required if the file says so);
  - one group per team, with the team's members;
  - a project `Products` with one project per product inside it: its versions are the roadmap;
  - a project `Customers` with one project per customer inside it. Project managers create the
    engagement projects (an implementation, an upgrade, a migration) inside their customer by
    hand; the tool then gives each of them the same people as the customer itself;
  - who has which role where, following the same rule as everywhere else: an isolated customer
    is open only to the people listed under it and to the teams that see every customer.

Run it on the machine where OpenProject runs. The first run creates an administrator account
for the tools from inside the server (`planning.run`) and keeps its access token in a root-only
file; after that it works through OpenProject's API, plus one look at the server's settings
per run, which takes about a minute. It never deletes or archives a project, a group or an
account and never removes anybody: what is in OpenProject but not in the file is reported as a
warning.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402

DEFAULT_RUN = ["docker", "exec", "-i", "openproject-web-1"]
# What ties a work package to the roadmap. OpenProject cannot make a parent compulsory, and it
# cannot limit a type to a role; it can make a field compulsory on chosen types. So a task or a
# bug cannot be saved without the number of the user story it belongs to, and an epic, feature
# or user story cannot be saved without its roadmap ID. openproject/roadmap.py reads both.
BELONGS_TO, ROADMAP_ID = "Belongs to", "Roadmap ID"
ROADMAP_ID_PATTERN = r"^[A-Z][A-Z0-9]*-(EP|F|US)-[0-9]+([.][0-9]+)*$"

# ------------------------------------------------------------------ roles the tool keeps
# OpenProject's own roles (Reader, Member, Project admin) let everybody who may work also change
# the roadmap. These are roles by responsibility. A role named in the platform file that is
# defined here is created and kept as defined: what it may do, and which status it may give
# which type of work package. OpenProject has no permission "edit only your own", so the line
# is drawn at `edit_work_packages`: without it a person creates work and moves it through its
# statuses, and cannot rewrite anybody's work package, the roadmap's included.
_READ = ["add_messages", "add_work_package_comments", "browse_repository", "comment_news", "delete_own_messages",
         "edit_own_messages", "edit_own_work_package_comments", "read_files", "save_queries", "search_project",
         "share_calendars", "show_board_views", "show_github_content", "show_gitlab_content", "view_calendar",
         "view_changesets", "view_commit_author_statistics", "view_documents", "view_file_links", "view_meetings",
         "view_members", "view_messages", "view_news", "view_project", "view_project_activity", "view_project_attributes",
         "view_project_phases", "view_shared_work_packages", "view_sprints", "view_team_planner",
         "view_wiki_pages", "view_work_package_watchers", "view_work_packages"]
_WORK = _READ + ["add_internal_comments", "add_work_package_attachments", "add_work_package_watchers", "add_work_packages",
                 "change_work_package_status", "create_files", "create_meetings", "edit_meetings", "edit_own_internal_comments",
                 "edit_own_time_entries", "edit_wiki_pages", "export_work_packages", "log_own_time", "manage_agendas",
                 "manage_file_links", "view_internal_comments", "view_own_time_entries", "view_wiki_edits",
                 "work_package_assigned", "write_files"]
_ARRANGE = _WORK + ["assign_versions", "copy_work_packages", "create_sprints", "delete_work_package_watchers",
                    "edit_work_packages", "manage_board_views", "manage_public_queries", "manage_sprint_items",
                    "manage_subtasks", "manage_team_planner", "manage_work_package_relations", "move_work_packages",
                    "start_complete_sprint"]
# The statuses each type of work package goes through.
TYPE_STATUSES = {
    "Epic": ["New", "In specification", "Specified", "Confirmed", "Scheduled", "In progress", "Closed", "On hold", "Rejected"],
    "Feature": ["New", "In specification", "Specified", "Confirmed", "Scheduled", "In progress", "Closed", "On hold", "Rejected"],
    "User story": ["New", "Specified", "Confirmed", "Scheduled", "In progress", "Developed", "In testing", "Tested",
                   "Test failed", "Closed", "On hold", "Rejected"],
    "Task": ["New", "In progress", "Developed", "Closed", "On hold", "Rejected"],
    "Bug": ["New", "Confirmed", "In progress", "Developed", "In testing", "Tested", "Test failed", "Closed", "On hold", "Rejected"],
}
_ROADMAP = ("Epic", "Feature")
# Role: what it may do, and per type the statuses it may give. Nobody defined here may delete.
ROLES = {
    "Product owner": {
        "permissions": _ARRANGE + ["manage_categories", "manage_versions"],
        "may_set": {**{t: TYPE_STATUSES[t] for t in _ROADMAP},
                    "User story": ["New", "Specified", "Confirmed", "Closed", "On hold", "Rejected"],
                    "Bug": ["Confirmed", "Closed", "On hold", "Rejected"], "Task": ["On hold", "Rejected"]}},
    "Scrum master": {
        "permissions": _ARRANGE,
        "may_set": {**{t: ["Scheduled", "In progress", "On hold"] for t in _ROADMAP},
                    "User story": ["Scheduled", "In progress", "On hold"],
                    "Task": ["New", "In progress", "Developed", "Closed", "On hold"], "Bug": ["Confirmed", "On hold"]}},
    "Developer": {
        "permissions": _WORK,
        "may_set": {"User story": ["In progress", "Developed"], "Task": ["In progress", "Developed", "On hold"],
                    "Bug": ["In progress", "Developed"]}},
    "Tester": {
        "permissions": _WORK,
        "may_set": {"User story": ["In testing", "Tested", "Test failed"], "Bug": ["In testing", "Tested", "Test failed"]}},
    "Reviewer": {
        "permissions": _READ + ["add_internal_comments", "change_work_package_status", "edit_own_internal_comments",
                                "export_work_packages", "view_internal_comments", "work_package_assigned"],
        "may_set": {**{t: ["In specification", "Specified"] for t in _ROADMAP}, "User story": ["Specified"]}},
    "Release manager": {
        "permissions": _WORK + ["assign_versions", "manage_versions", "manage_work_package_relations"],
        "may_set": {**{t: ["Closed"] for t in _ROADMAP}, "User story": ["Closed"], "Bug": ["Closed"], "Task": ["Closed"]}},
}
DEFAULT_ADMIN = {"login": "matrix-tools", "email": "matrix-tools@localhost.invalid",
                 "token_file": "/etc/matrix-platform/openproject-tools-token"}
# The account the support desk creates work packages with: in customers' projects only.
DEFAULT_DESK_LINK = {"user": "zammad-link", "email": "zammad-link@localhost.invalid", "role": "Member",
                     "token_file": "/etc/matrix-platform/openproject-zammad-token"}
DEFAULT_LINK = {"user": "gitlab-link", "email": "gitlab-link@localhost.invalid", "role": "Reader",
                "token_file": "/etc/matrix-platform/openproject-gitlab-token"}
DEFAULT_ROLES = {"products": {}, "customers": {}, "customer_team": "Member"}
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,99}$")
MARK = "MATRIX-RESULT "

# Runs inside OpenProject. It receives what to do as JSON and answers with one line of JSON.
# Settings, access tokens, which work package types a project uses and its compulsory fields
# are what OpenProject's API does not offer.
SERVER_SIDE = r'''
require "json"
require "securerandom"
input = JSON.parse("%s".unpack1("m"))
out = { "errors" => [], "changed" => [], "tokens" => {} }
begin
  two = Setting.plugin_openproject_two_factor_authentication || {}
  out["settings"] = {
    "self_registration" => Setting.self_registration.to_i,
    "default_projects_modules" => Setting.default_projects_modules.map(&:to_s),
    "two_factor_enforced" => (two["enforced"] || two[:enforced]) ? true : false,
    "gitlab_tab_roles" => Role.all.select { |r| r.permissions.include?(:show_gitlab_content) }.map(&:name)
  }
  (input["set"] || {}).each do |key, value|
    begin
      case key
      when "self_registration" then Setting.self_registration = value
      when "default_projects_modules" then Setting.default_projects_modules = value
      when "two_factor_enforced"
        Setting.plugin_openproject_two_factor_authentication = two.to_h.merge("enforced" => value)
      when "gitlab_tab_roles"
        Role.where(name: value).each { |r| r.add_permission!(:show_gitlab_content) }
      end
      out["changed"] << key
    rescue StandardError => e
      out["errors"] << "setting #{key}: #{e.message[0, 200]}"
    end
  end
  (input["accounts"] || []).each do |a|
    begin
      u = User.find_by(login: a["login"])
      if u.nil? && a["create"]
        u = User.new
        u.login = a["login"]
        u.firstname = a["firstname"]
        u.lastname = a["lastname"]
        u.mail = a["mail"]
        u.status = :active
        password = SecureRandom.urlsafe_base64(24) + "aA1!"
        u.password = password
        u.password_confirmation = password
        u.admin = a["admin"] ? true : false
        u.save!
      end
      if u.nil?
        out["errors"] << "account #{a["login"]}: does not exist"
        next
      end
      if a["admin"] && !u.admin?
        u.admin = true
        u.save!
      end
      t = Token::API.create!(user: u, data: { "token_name" => a["token_name"] || "matrix" })
      out["tokens"][a["login"]] = { "id" => t.id, "value" => t.plain_value }
    rescue StandardError => e
      out["errors"] << "account #{a["login"]}: #{e.message[0, 200]}"
    end
  end
  Token::API.where(id: input["revoke"]).destroy_all if input["revoke"]
  if (roles = input["roles"])
    out["roles"] = {}
    known = (OpenProject::AccessControl.permissions.map { |p| p.name.to_s } rescue nil)
    roles.each do |r|
      begin
        role = ProjectRole.find_by(name: r["name"])
        wanted = known ? (r["permissions"] & known) : r["permissions"]
        table, lost = [], []
        r["workflow"].each do |type_name, rule|
          type = Type.find_by(name: type_name)
          variant = type && (type.variants.find_by(is_default_variant: true) || type.variants.find_by(project_id: nil))
          if variant.nil?
            lost << type_name
            next
          end
          from, to = [rule["from"], rule["to"]].map { |names| Status.where(name: names).pluck(:id) }
          lost += (rule["from"] | rule["to"]) - Status.where(name: rule["from"] | rule["to"]).pluck(:name)
          from.product(to).each { |old, new| table << [variant.id, old, new] if old != new }
        end
        if input["set_roles"]
          role ||= ProjectRole.new(name: r["name"])
          role.permissions = wanted.map(&:to_sym)
          role.save!
          have = Workflow.where(role_id: role.id).pluck(:type_variant_id, :old_status_id, :new_status_id)
          (table - have).each { |v, old, new| Workflow.create!(role_id: role.id, type_variant_id: v, old_status_id: old, new_status_id: new) }
          (have - table).each { |v, old, new| Workflow.where(role_id: role.id, type_variant_id: v, old_status_id: old, new_status_id: new).delete_all }
          role.reload
        end
        if role.nil?
          out["roles"][r["name"]] = nil
        else
          has = role.role_permissions.map { |p| p.permission.to_s }
          have = Workflow.where(role_id: role.id).pluck(:type_variant_id, :old_status_id, :new_status_id)
          out["roles"][r["name"]] = {
            "permissions_missing" => (wanted - has).sort, "permissions_extra" => (has - wanted).sort,
            "rules_missing" => (table - have).size, "rules_extra" => (have - table).size,
            "unknown_permissions" => (r["permissions"] - wanted).sort, "unknown" => lost.uniq.sort
          }
        end
      rescue StandardError => e
        out["errors"] << "role #{r["name"]}: #{e.message[0, 200]}"
      end
    end
  end
  if (fields = input["fields"])
    out["fields"] = {}
    field_key = ->(cf) { "custom_field_#{cf.id}" }
    listed = ->(group) { group.respond_to?(:attributes) && group.attributes.is_a?(Array) }
    fields.each do |f|
      begin
        cf = WorkPackageCustomField.find_by(name: f["name"])
        if input["set_fields"]
          variants = Type.where(name: f["types"]).map { |t| t.variants.find_by(is_default_variant: true) || t.variants.find_by(project_id: nil) }.compact
          projects = Project.where(identifier: f["projects"]).to_a
          cf ||= WorkPackageCustomField.new(name: f["name"], field_format: f["format"])
          cf.assign_attributes(is_required: true, is_for_all: false, is_filter: true, editable: true, regexp: f["regexp"].to_s)
          cf.save!
          (variants - cf.type_variants.to_a).each { |v| cf.type_variants << v }
          (projects - cf.projects.to_a).each { |pr| cf.projects << pr }
          cf.touch
          # A compulsory field nobody can find stops all work. OpenProject shows a field only
          # where the type's form places it. On a form left as it came, it puts a new field in
          # the section "Other" by itself; a form that was arranged by hand (Epic and User story
          # are, from the start) gets no new field at all. So the field is put in "Other" there
          # too, in the form as it is stored: the same place on every form, and nothing else moves.
          variants.each do |stale|
            v = TypeVariant.find(stale.id)
            raw = v.read_attribute(:attribute_groups)
            raw = v.attribute_groups.select { |g| listed.call(g) }.map { |g| [g.key, g.attributes] } if raw.blank?
            # A section is a list of attributes, or a table of other work packages (the "Tasks" of a
            # user story). Tables are passed through untouched.
            plain = ->(members) { members.is_a?(Array) && members.none? { |m| m.to_s.start_with?("query_") } }
            raw = raw.map { |name, members| [name, members.is_a?(Array) ? members.dup : members] }
            target = raw.find { |name, members| name.to_s == "other" && plain.call(members) } ||
                     raw.find { |name, members| name.to_s == "details" && plain.call(members) } ||
                     raw.find { |_, members| plain.call(members) }
            raise "the form of #{Type.find(v.type_id).name} has no section to put the field in" if target.nil?
            next if target[1].map(&:to_s).include?(field_key.call(cf))
            raw.each { |_, members| members.reject! { |m| m.to_s == field_key.call(cf) } if plain.call(members) }
            target[1].push(field_key.call(cf))
            v.write_attribute(:attribute_groups, raw)
            v.save!
          end
        end
        shown = cf.nil? ? [] : cf.type_variants.select { |v|
          groups = TypeVariant.find(v.id).attribute_groups.select { |g| listed.call(g) }
          home = groups.find { |g| g.key.to_s == "other" } || groups.find { |g| g.key.to_s == "details" } || groups.first
          home && home.attributes.map(&:to_s).include?(field_key.call(cf))
        }.map(&:type_id)
        out["fields"][f["name"]] = cf.nil? ? nil : {
          "id" => cf.id, "format" => cf.field_format, "required" => cf.is_required ? true : false, "regexp" => cf.regexp.to_s,
          "types" => Type.where(id: cf.type_variants.map(&:type_id)).pluck(:name).sort,
          "on_form" => Type.where(id: shown).pluck(:name).sort,
          "projects" => cf.projects.map(&:identifier).sort
        }
      rescue StandardError => e
        out["errors"] << "field #{f["name"]}: #{e.message[0, 200]}"
      end
    end
  end
  if (wanted = input["project_types"])
    begin
      # OpenProject 17 keeps, per project, which types it uses and in which variant of each.
      # A type is switched on in its default variant, as OpenProject does for a new project.
      project = Project.find_by!(identifier: wanted["project"])
      Type.where(name: wanted["types"]).each do |type|
        next if ProjectType.exists?(project_id: project.id, type_id: type.id)
        variant = type.variants.find_by(is_default_variant: true) || type.variants.find_by(project_id: nil)
        raise "#{type.name} has no default variant" if variant.nil?
        ProjectType.create!(project_id: project.id, type_id: type.id, variant_id: variant.id)
      end
      out["project_types"] = Type.joins(:project_types).where(project_types: { project_id: project.id }).pluck(:name)
    rescue StandardError => e
      out["errors"] << "work package types of #{wanted["project"]}: #{e.message[0, 200]}"
    end
  end
rescue StandardError => e
  out["errors"] << "#{e.class}: #{e.message[0, 200]}"
end
puts "MATRIX-RESULT " + JSON.generate(out)
'''


class PlanningError(Exception):
    pass


class ApiError(PlanningError):
    def __init__(self, status: int, method: str, path: str, body: str):
        self.status = status
        try:
            body = json.loads(body).get("message") or body
        except (ValueError, AttributeError):
            pass
        super().__init__(f"{method} {path.split('?')[0]}: HTTP {status} {str(body)[:300]}")


class Api:
    """OpenProject's REST API (v3). The token is an access token; it is sent as OpenProject asks:
    as the password of the user `apikey`."""

    def __init__(self, url: str, token: str | None = None):
        self.url, self.token = url.rstrip("/") + "/api/v3", token

    def request(self, method: str, path: str, body=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"apikey:{self.token}".encode()).decode())
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode()
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, method, path, exc.read().decode(errors="replace")) from None
        except urllib.error.URLError as exc:
            raise PlanningError(f"OpenProject does not answer at {self.url}: {exc.reason}") from None
        return json.loads(text) if text else {}

    def get(self, path: str):
        return self.request("GET", path)

    def who(self, token: str) -> dict | None:
        """Whose access token this is; None if OpenProject does not accept it."""
        try:
            return Api(self.url[:-len("/api/v3")], token).get("/users/me")
        except ApiError as exc:
            if exc.status == 401:
                return None
            raise

    def all(self, path: str) -> list[dict]:
        """Every element of a collection, however many pages it has."""
        found: list[dict] = []
        page = 1
        while True:
            answer = self.get(f"{path}{'&' if '?' in path else '?'}pageSize=200&offset={page}")
            elements = (answer.get("_embedded") or {}).get("elements") or []
            found += elements
            if not elements or len(found) >= int(answer.get("total", 0)):
                return found
            page += 1

    def post(self, path: str, body):
        return self.request("POST", path, body)

    def patch(self, path: str, body):
        return self.request("PATCH", path, body)


class Local:
    """Inside OpenProject, from where the server runs: for settings and access tokens."""

    def __init__(self, run: list[str]):
        self.run = list(run)

    def server_side(self, request: dict) -> dict:
        script = SERVER_SIDE % base64.b64encode(json.dumps(request).encode()).decode()
        try:
            done = subprocess.run(self.run + ["bundle", "exec", "rails", "runner", "-"], input=script,
                                  capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise PlanningError(f"cannot run {self.run[0]}: {exc}") from None
        for line in done.stdout.splitlines():
            if line.startswith(MARK):
                return json.loads(line[len(MARK):])
        # Never echo standard output: it may hold a token.
        raise PlanningError(f"could not work inside OpenProject ({' '.join(self.run)}): {done.stderr.strip()[-300:]}")


def strong_password() -> str:
    return secrets.token_urlsafe(24) + "aA1!"


def read_secret(path: Path) -> str | None:
    try:
        text = path.read_text().strip()
    except (FileNotFoundError, PermissionError):
        return None
    return text or None


def write_secret(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(text)


def ident(link: dict | None) -> int | None:
    """The number at the end of a link such as /api/v3/users/7."""
    href = (link or {}).get("href")
    return int(href.rstrip("/").rsplit("/", 1)[1]) if href else None


class Structure:
    def __init__(self, cfg: dict, api, local, apply: bool, out=print):
        self.cfg, self.api, self.local, self.apply, self.out = cfg, api, local, apply, out
        self.plan = cfg.get("planning")
        if not self.plan:
            raise ConfigError("the file has no `planning` section; see gitlab/platform.example.yml")
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.teams = list(self.plan.get("teams") or [])
        self.usernames = self.plan.get("usernames") or {}
        self.admin = {**DEFAULT_ADMIN, **(self.plan.get("admin") or {})}
        self.roles = {**DEFAULT_ROLES, **(self.plan.get("roles") or {})}
        self.products_parent = {"identifier": "products", "name": "Products", **(self.plan.get("products_project") or {})}
        self.customers_parent = {"identifier": "customers", "name": "Customers", **(self.plan.get("customers_project") or {})}
        self.customer_prefix = self.plan.get("customer_prefix", "cust-")
        # The account GitLab reports merge requests with; None when the file does not ask for the link.
        self.link = {**DEFAULT_LINK, **(self.plan.get("gitlab") or {})} if "gitlab" in self.plan else None
        self.signed_in = False
        self.desk_link = {**DEFAULT_DESK_LINK, **(self.plan.get("zammad") or {})} if "zammad" in self.plan else None
        self.link_planned = False
        self.desk_link_planned = False
        self.users: dict[str, dict] = {}       # login -> account
        self.groups: dict[str, dict] = {}      # name -> group
        self.role_ids: dict[str, int] = {}     # role name -> id
        self.projects: dict[int, dict] = {}    # id -> project
        self.memberships: dict[int, list[dict]] = {}   # project id -> memberships
        errors = [f"planning.teams: no such team {t!r}" for t in self.teams if t not in cfg["teams"]]
        if not self.teams:
            errors.append("planning.teams: name at least one team")
        for area in ("products", "customers"):
            errors += [f"planning.roles.{area}: no such team {t!r} in planning.teams"
                       for t in self.roles.get(area) or {} if t not in self.teams]
        for identifier in [self.products_parent["identifier"], self.customers_parent["identifier"],
                           *(p for p in cfg.get("products") or {}),
                           *(self.customer_prefix + c for c in cfg.get("customers") or {})]:
            if not IDENTIFIER.match(str(identifier)):
                errors.append(f"planning: {identifier!r} cannot be a project identifier "
                              "(lowercase letters, digits, - or _, starting with a letter)")
        clash = set(cfg.get("products") or {}) & {self.products_parent["identifier"], self.customers_parent["identifier"]}
        errors += [f"planning: product {p!r} has the same identifier as a parent project" for p in sorted(clash)]
        if errors:
            raise ConfigError("\n".join(errors))

    # ------------------------------------------------------------ reporting

    def change(self, message: str) -> None:
        self.changes.append(message)
        self.out(f"  {'changed ' if self.apply else 'would   '} {message}")

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        self.out(f"  WARNING   {message}")

    # ------------------------------------------------------------ what the file asks for

    def op_user(self, username: str) -> str:
        return self.usernames.get(username, username)

    def members(self, team: str) -> list[str]:
        return [self.op_user(u) for u in (self.cfg["teams"][team] or {}).get("members") or []]

    def isolated(self) -> dict[str, list[str]]:
        return {name: [self.op_user(u) for u in (entry or {}).get("members") or []]
                for name, entry in sorted((self.cfg.get("customers") or {}).items()) if (entry or {}).get("isolated")}

    def everyone(self) -> list[str]:
        """Who has a place in planning: the listed teams and the people of isolated customers."""
        people = [u for team in self.teams for u in self.members(team)]
        people += [u for members in self.isolated().values() for u in members]
        return sorted(set(people))

    def product_access(self) -> dict[str, str]:
        """Group -> role, in every product's project."""
        return dict(self.roles.get("products") or {})

    def customer_access(self, customer: str) -> tuple[dict[str, str], dict[str, str]]:
        """(group -> role, person -> role) for one customer, and for every project inside it.

        The same rule as in GitLab, the documents and chat. Teams GitLab invites into the
        customers group see every customer. The default team, and teams that have a role here
        but none in GitLab (project managers), see every customer that is not isolated. An
        isolated customer is otherwise open only to the people listed under it; each of them
        gets the role their team has for customers.
        """
        roles = self.roles.get("customers") or {}
        team_role = self.roles.get("customer_team", "Member")
        sees_all = [t for t in (self.cfg.get("access") or {}).get("customers") or {} if t in self.teams]
        groups = {team: roles.get(team, team_role) for team in sees_all}
        people: dict[str, str] = {}
        isolated = self.isolated()
        if customer in isolated:
            for person in isolated[customer]:
                own = [t for t in self.teams if t in roles and t not in sees_all and person in self.members(t)]
                if not any(person in self.members(t) for t in sees_all):
                    people[person] = roles[own[0]] if own else team_role
        else:
            default_team = self.cfg.get("customer_default_team")
            if default_team in self.teams:
                groups.setdefault(default_team, roles.get(default_team, team_role))
            for team in roles:
                groups.setdefault(team, roles[team])
        return groups, people

    def settings(self) -> dict[str, object]:
        wanted: dict[str, object] = {"self_registration": 0}      # 0: nobody registers by themselves
        if self.plan.get("gitlab_tab", True):
            wanted["gitlab_module"] = True
        if "require_two_factor" in self.plan:
            wanted["two_factor_enforced"] = bool(self.plan["require_two_factor"])
        return wanted

    def tab_roles(self) -> list[str]:
        """The roles the file hands out: each must be allowed to see the GitLab tab."""
        # A role this tool keeps carries that permission by its definition.
        return sorted({self.roles.get("customer_team", "Member"), *self.product_access().values(),
                       *(self.roles.get("customers") or {}).values()} - set(ROLES))

    # ------------------------------------------------------------ signing in

    def sign_in(self) -> bool:
        """Use the tools' access token. Returns False when the account has still to be made."""
        self.out("Administrator account for the tools")
        token_file = Path(self.admin["token_file"])
        token = os.environ.get("OPENPROJECT_TOKEN") or read_secret(token_file)
        if token:
            self.api.token = token
            try:
                me = self.api.get("/users/me")
            except ApiError as exc:
                if exc.status != 401:
                    raise
                me = None
            if me and me.get("admin"):
                self.signed_in = True
                return True
            if me:
                raise PlanningError(f"{me.get('login')} is not an OpenProject administrator; the tools need one")
        self.change(f"account {self.admin['login']}: create as administrator, access token kept in "
                    f"{token_file} (root only)")
        return False

    def link_needed(self, link: dict | None = ..., purpose: str = "for GitLab to report merge requests with") -> bool:
        """Does a link account still need to be made, or its token replaced?"""
        link = self.link if link is ... else link
        if not link:
            return False
        token_file = Path(link["token_file"])
        token = read_secret(token_file)
        owner = self.api.who(token) if token and self.signed_in else None
        if owner and owner.get("login") == link["user"]:
            return False
        if token and not self.signed_in:
            return False                 # cannot be checked yet; the next run will
        self.change(f"account {link['user']}: {'new access token' if token else 'create'}, {purpose}; "
                    f"its access token is kept in {token_file} (root only)")
        return True

    def server_side(self, need_account: bool) -> None:
        """One visit inside the server: read the settings, and when applying, set them and make the account."""
        need_link = self.link_needed()
        need_desk = self.link_needed(self.desk_link, "for the support desk to create work packages with")
        self.out("Settings")
        request: dict = {"accounts": []}
        if need_account and self.apply:
            request["accounts"].append({"login": self.admin["login"], "mail": self.admin["email"], "firstname": "Matrix",
                                        "lastname": "Tools", "admin": True, "create": True, "token_name": "matrix-tools"})
        if need_link and self.apply:
            request["accounts"].append({"login": self.link["user"], "mail": self.link["email"], "firstname": "GitLab",
                                        "lastname": "Link", "admin": False, "create": True, "token_name": "gitlab"})
        if need_desk and self.apply:
            request["accounts"].append({"login": self.desk_link["user"], "mail": self.desk_link["email"], "firstname": "Zammad",
                                        "lastname": "Link", "admin": False, "create": True, "token_name": "zammad"})
        if not request["accounts"]:
            request = {}
        answer = self.local.server_side(request)
        current = answer.get("settings") or {}
        to_set: dict[str, object] = {}
        for key, value in self.settings().items():
            if key == "gitlab_module":
                modules = list(current.get("default_projects_modules") or [])
                if "gitlab" not in modules:
                    self.change("setting: new projects get the GitLab tab")
                    to_set["default_projects_modules"] = modules + ["gitlab"]
            elif current.get(key) != value:
                self.change(f"setting {key}: {json.dumps(value)}")
                to_set[key] = value
        if self.plan.get("gitlab_tab", True):
            blind = [r for r in self.tab_roles() if r not in (current.get("gitlab_tab_roles") or [])]
            if blind:
                self.change(f"roles {', '.join(blind)}: may see the GitLab tab of a work package")
                to_set["gitlab_tab_roles"] = blind
        if to_set and self.apply:
            answer["errors"] = (answer.get("errors") or []) + (self.local.server_side({"set": to_set}).get("errors") or [])
        for error in answer.get("errors") or []:
            self.warn(f"inside OpenProject: {error}")
        made = (answer.get("tokens") or {}).get(self.admin["login"])
        if made:
            write_secret(Path(self.admin["token_file"]), made["value"] + "\n")
            self.api.token = made["value"]
            self.signed_in = True
        elif need_account and self.apply:
            raise PlanningError(f"the account {self.admin['login']} could not be made; see the warnings above")
        linked = (answer.get("tokens") or {}).get(self.link["user"]) if self.link else None
        if linked:
            write_secret(Path(self.link["token_file"]), linked["value"] + "\n")
        self.link_planned = need_link and not linked
        desk = (answer.get("tokens") or {}).get(self.desk_link["user"]) if self.desk_link else None
        if desk:
            write_secret(Path(self.desk_link["token_file"]), desk["value"] + "\n")
        self.desk_link_planned = need_desk and not desk

    # ------------------------------------------------------------ doing it

    def ensure_accounts(self) -> None:
        self.out("Accounts")
        if self.signed_in:
            self.users = {u["login"]: u for u in self.api.all("/users") if u.get("login")}
        if self.link and self.link_planned:
            self.users.setdefault(self.link["user"], {"id": None, "login": self.link["user"]})
        if self.desk_link and self.desk_link_planned:
            self.users.setdefault(self.desk_link["user"], {"id": None, "login": self.desk_link["user"]})
        managed = {self.op_user(u["username"]): u for u in self.cfg.get("users") or []}
        for login in self.everyone():
            found = self.users.get(login)
            if found:
                if found.get("status") == "locked":
                    self.warn(f"account {login} is locked in OpenProject but is in the file")
                continue
            source = managed.get(login)
            if source is None:
                self.warn(f"{login} has no OpenProject account and is not under `users`; skipped")
                continue
            self.change(f"account {login}: create (random password; set one in OpenProject or reset it)")
            self.users[login] = {"id": None, "login": login}
            if self.apply:
                first, _, last = source["name"].partition(" ")
                self.users[login] = self.api.post("/users", {
                    "login": login, "email": source["email"], "firstName": first, "lastName": last or first,
                    "admin": False, "status": "active", "password": strong_password()})

    def ensure_groups(self) -> None:
        self.out("Groups and members")
        if self.signed_in:
            self.groups = {g["name"]: g for g in self.api.all("/groups")}
            # The list may leave the members out; each group by itself always names them.
            self.groups = {name: self.api.get(f"/groups/{g['id']}") if name in self.teams else g
                           for name, g in self.groups.items()}
        by_id = {u["id"]: login for login, u in self.users.items() if u.get("id")}
        for team in self.teams:
            wanted = [u for u in self.members(team) if u in self.users]
            group = self.groups.get(team)
            if group is None:
                self.change(f"group {team}: create")
                group = {"id": None, "name": team, "_links": {"members": []}}
                if self.apply:
                    group = self.api.post("/groups", {"name": team})
                self.groups[team] = group
            have_ids = [ident(m) for m in (group.get("_links") or {}).get("members") or []]
            have = {by_id.get(i, f"account {i}") for i in have_ids}
            missing = [u for u in wanted if u not in have]
            for login in missing:
                self.change(f"group {team}: add {login}")
            for login in sorted(have - set(self.members(team))):
                self.warn(f"group {team}: {login} is a member but is not in the file")
            if missing and self.apply:
                ids = have_ids + [self.users[u]["id"] for u in missing]
                self.groups[team] = self.api.patch(f"/groups/{group['id']}", {
                    "_links": {"members": [{"href": f"/api/v3/users/{i}"} for i in ids]}})

    def project(self, identifier: str, name: str, parent: dict | None, parent_planned: bool = False) -> dict | None:
        """Make sure a private project exists; returns it, or None while it is only planned."""
        found = next((p for p in self.projects.values() if p["identifier"] == identifier), None)
        if found:
            if not found.get("active", True):
                self.warn(f"project {identifier} is archived in OpenProject but is in the file")
            elif found.get("public"):
                self.warn(f"project {identifier} is public: everybody who signs in can see it")
            if parent and parent.get("id") and ident((found.get("_links") or {}).get("parent")) != parent["id"]:
                self.warn(f"project {identifier} is not inside {parent['identifier']}; left where it is")
            return found
        self.change(f"project {identifier}: create{' inside ' + parent['identifier'] if parent else ''}")
        if not self.apply or parent_planned:
            return None
        body: dict = {"name": name, "identifier": identifier, "public": False}
        if parent:
            body["_links"] = {"parent": {"href": f"/api/v3/projects/{parent['id']}"}}
        made = self.api.post("/projects", body)
        self.projects[made["id"]] = made
        return made

    def inside(self, project: dict) -> list[dict]:
        """Every project below this one, at any depth: the engagements people create by hand."""
        found, level = [], [project["id"]]
        while level:
            children = [p for p in self.projects.values()
                        if ident((p.get("_links") or {}).get("parent")) in level and p.get("active", True)]
            found += children
            level = [p["id"] for p in children]
        return sorted(found, key=lambda p: p["identifier"])

    def ensure_members(self, label: str, project: dict | None, groups: dict[str, str], people: dict[str, str]) -> None:
        """Give the named groups and people their role in one project, and name who else is in it."""
        if self.link:      # GitLab's account comments on work packages wherever they are
            people = {**people, self.link["user"]: self.link["role"]}
        wanted: list[tuple[str, str, dict | None, str]] = []      # (kind, name, principal, role)
        wanted += [("groups", team, self.groups.get(team), role) for team, role in sorted(groups.items())]
        wanted += [("users", login, self.users.get(login), role) for login, role in sorted(people.items())
                   if login in self.users]
        current = {(m["_links"]["principal"]["href"].split("/")[-2], ident(m["_links"]["principal"])): m
                   for m in self.memberships.get((project or {}).get("id"), [])}
        expected_users = {login for team in groups for login in self.members(team)} | set(people)
        expected_users.add(self.admin["login"])      # OpenProject may add whoever creates a project
        for kind, name, principal, role in wanted:
            what = f"group {name}" if kind == "groups" else name
            membership = current.get((kind, (principal or {}).get("id")))
            if membership is None:
                self.change(f"project {label}: {what} becomes {role}")
                if self.apply and project and principal and principal.get("id"):
                    self.api.post("/memberships", {"_links": {
                        "project": {"href": f"/api/v3/projects/{project['id']}"},
                        "principal": {"href": f"/api/v3/{kind}/{principal['id']}"},
                        "roles": [{"href": f"/api/v3/roles/{self.role_ids[role]}"}]}})
                continue
            have = {ident(r) for r in membership["_links"].get("roles") or []}
            if self.role_ids[role] not in have:
                self.change(f"project {label}: {what} becomes {role}")
                if self.apply:
                    self.api.patch(f"/memberships/{membership['id']}", {"_links": {
                        "roles": [{"href": f"/api/v3/roles/{self.role_ids[role]}"}]}})
        users_by_id = {u["id"]: login for login, u in self.users.items() if u.get("id")}
        groups_by_id = {g["id"]: name for name, g in self.groups.items() if g.get("id")}
        for (kind, principal_id), _ in sorted(current.items(), key=lambda item: (item[0][0], item[0][1] or 0)):
            if kind == "groups" and groups_by_id.get(principal_id) not in groups:
                self.warn(f"project {label}: group {groups_by_id.get(principal_id, principal_id)} is a member "
                          "but the file gives it no place here")
            elif kind == "users" and users_by_id.get(principal_id) not in expected_users:
                self.warn(f"project {label}: {users_by_id.get(principal_id, principal_id)} is a member "
                          "but the file gives them no place here")

    def ensure_projects(self) -> None:
        if self.signed_in:
            self.projects = {p["id"]: p for p in self.api.all("/projects")}
            self.role_ids = {r["name"]: r["id"] for r in self.api.all("/roles")}
            for membership in self.api.all("/memberships"):
                project_id = ident(membership["_links"].get("project"))
                if project_id:
                    self.memberships.setdefault(project_id, []).append(membership)
            if not self.apply:           # a role this run would create has no number yet
                self.role_ids = {**{name: None for name in self.kept_roles()}, **self.role_ids}
            used = {*self.tab_roles(), *self.kept_roles(), *([self.link["role"]] if self.link else []),
                    *([self.desk_link["role"]] if self.desk_link else [])}
            unknown = sorted(r for r in used if r not in self.role_ids)
            if unknown:
                raise PlanningError(f"planning.roles: OpenProject has no role named {', '.join(unknown)} "
                                    f"(it has: {', '.join(sorted(self.role_ids))})")

        self.out("Products")
        parent = self.project(self.products_parent["identifier"], self.products_parent["name"], None)
        for product in sorted(self.cfg.get("products") or {}):
            project = self.project(product, product, parent or self.products_parent, parent_planned=parent is None)
            self.ensure_members(product, project, self.product_access(), {})

        self.out("Customers")
        parent = self.project(self.customers_parent["identifier"], self.customers_parent["name"], None)
        for customer in sorted(self.cfg.get("customers") or {}):
            identifier = self.customer_prefix + customer
            project = self.project(identifier, customer, parent or self.customers_parent, parent_planned=parent is None)
            groups, people = self.customer_access(customer)
            if self.desk_link:      # the support desk files work packages in customers' projects, nowhere else
                people = {**people, self.desk_link["user"]: self.desk_link["role"]}
            self.ensure_members(identifier, project, groups, people)
            for engagement in self.inside(project) if project else []:
                self.ensure_members(f"{identifier} / {engagement['identifier']}", engagement, groups, people)

    def kept_roles(self) -> list[str]:
        """The roles the file hands out that this tool defines and keeps."""
        named = {*self.product_access().values(), *(self.roles.get("customers") or {}).values(),
                 self.roles.get("customer_team", "Member")}
        return sorted(name for name in named if name in ROLES)

    def ensure_roles(self) -> None:
        """Make the roles by responsibility the file uses, and keep them as defined here."""
        names = self.kept_roles()
        if not names:
            return
        self.out("Roles")
        wanted = [{"name": name, "permissions": sorted(set(ROLES[name]["permissions"])),
                   "workflow": {kind: {"from": TYPE_STATUSES[kind], "to": targets}
                                for kind, targets in ROLES[name]["may_set"].items()}} for name in names]
        have = self.local.server_side({"roles": wanted}).get("roles") or {}
        late = False
        for name in names:
            state = have.get(name)
            moves = ", ".join(sorted(ROLES[name]["may_set"]))
            if state is None:
                self.change(f"role {name}: create, with its own status rules for {moves}")
                late = True
                continue
            parts = []
            if state["permissions_missing"] or state["permissions_extra"]:
                parts.append("what it may do (" + ", ".join(
                    [f"+{p}" for p in state["permissions_missing"]] + [f"-{p}" for p in state["permissions_extra"]])[:160] + ")")
            if state["rules_missing"] or state["rules_extra"]:
                parts.append(f"its status rules ({state['rules_missing']} to add, {state['rules_extra']} to take away)")
            if parts:
                self.change(f"role {name}: brought back to its definition: " + "; ".join(parts))
                late = True
        if late and self.apply:
            answer = self.local.server_side({"roles": wanted, "set_roles": True})
            for error in answer.get("errors") or []:
                self.warn(f"inside OpenProject: {error}")
            have = answer.get("roles") or {}
        for name in names:
            state = have.get(name) or {}
            if state.get("unknown_permissions"):
                self.warn(f"role {name}: this OpenProject does not know {', '.join(state['unknown_permissions'])}; "
                          "the role is kept without")
            if state.get("unknown"):
                self.warn(f"role {name}: this OpenProject has no type or status {', '.join(state['unknown'])}; "
                          "the role has no status rule for it")

    def tracking_fields(self) -> list[dict]:
        tracking = self.plan.get("tracking") or {}
        projects = sorted(self.cfg.get("products") or {})
        wanted = []
        for key, name, kind, pattern in (("belongs_to", BELONGS_TO, "int", ""), ("roadmap_id", ROADMAP_ID, "string", ROADMAP_ID_PATTERN)):
            types = tracking.get(key) or []
            if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
                raise ConfigError(f"planning.tracking.{key}: a list of work package types, for example [Task, Bug]")
            if types:
                wanted.append({"name": name, "format": kind, "regexp": pattern, "types": sorted(types), "projects": projects})
        return wanted

    def ensure_tracking(self) -> None:
        """The compulsory fields of the products' projects. Customers' projects are left alone:
        the support desk files work there, from tickets, and has no user story to name."""
        wanted = self.tracking_fields()
        if not wanted:
            return
        self.out("Tracking")
        if not self.signed_in:
            for field in wanted:
                self.change(f"field {field['name']}: compulsory on {', '.join(field['types'])} in the products' projects")
            return
        # A new project uses only some of OpenProject's types. The ones that are tied to the
        # roadmap are switched on in every product, so that a bug can be filed from the first day.
        types = sorted({name for field in wanted for name in field["types"]})
        known = {t["name"] for t in self.api.all("/types")}
        for name in [t for t in types if t not in known]:
            self.warn(f"planning.tracking names the work package type {name}, which OpenProject does not have")
        for product in sorted(self.cfg.get("products") or {}):
            project = next((p for p in self.projects.values() if p["identifier"] == product), None)
            on = {t["name"] for t in self.api.all(f"/projects/{project['id']}/types")} if project and project.get("id") else set()
            off = [name for name in types if name in known and name not in on]
            if off:
                self.change(f"project {product}: switch on the work package type{'s' if len(off) > 1 else ''} {', '.join(off)}")
                if self.apply and project and project.get("id"):
                    for error in self.local.server_side({"project_types": {"project": product, "types": off}}).get("errors") or []:
                        self.warn(f"inside OpenProject: {error}")
        have = self.local.server_side({"fields": wanted}).get("fields") or {}
        late = False
        for field in wanted:
            state = have.get(field["name"])
            if state is None:
                self.change(f"field {field['name']}: create, compulsory on {', '.join(field['types'])} in "
                            f"{', '.join(field['projects']) or 'no product yet'}")
                late = True
                continue
            if state["format"] != field["format"]:
                self.warn(f"field {field['name']} exists as {state['format']}, not {field['format']}; left as it is. "
                          "Rename or remove it in OpenProject (Administration, Custom fields)")
                continue
            for what, missing in (("type", sorted(set(field["types"]) - set(state["types"]))),
                                  ("project", sorted(set(field["projects"]) - set(state["projects"])))):
                if missing:
                    self.change(f"field {field['name']}: also for the {what}{'s' if len(missing) > 1 else ''} {', '.join(missing)}")
                    late = True
            hidden = sorted((set(field["types"]) & set(state["types"])) - set(state.get("on_form") or []))
            if hidden:
                self.change(f"field {field['name']}: put under \"Other\" on the form of {', '.join(hidden)}, "
                            "where it is on every form")
                late = True
            if not state["required"] or state["regexp"] != field["regexp"]:
                self.change(f"field {field['name']}: compulsory" + (", in the form of a roadmap ID" if field["regexp"] else ""))
                late = True
        if late and self.apply:
            answer = self.local.server_side({"fields": wanted, "set_fields": True})
            for error in answer.get("errors") or []:
                self.warn(f"inside OpenProject: {error}")
            for field in wanted:
                state = (answer.get("fields") or {}).get(field["name"]) or {}
                unseen = sorted(set(field["types"]) & set(state.get("types") or []) - set(state.get("on_form") or []))
                if unseen:
                    self.warn(f"field {field['name']} is compulsory on {', '.join(unseen)} but could not be put under "
                              "\"Other\" on the form. If it is not on the form at all, nobody can create one in the browser: "
                              "check it in OpenProject (Administration, Work packages, Types, Form configuration)")

    def run(self) -> None:
        need_account = not self.sign_in()
        self.server_side(need_account)
        self.ensure_roles()
        self.ensure_accounts()
        self.ensure_groups()
        self.ensure_projects()
        self.ensure_tracking()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply", "account"])
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    apply = args.command != "plan"
    try:
        cfg = load_config(args.config)
        plan = cfg.get("planning") or {}
        structure = Structure(cfg, Api(plan.get("url", "http://localhost:8085")),
                              Local(plan["run"] if "run" in plan else DEFAULT_RUN), apply)
        if args.command == "account":
            if not structure.sign_in():      # makes the tools' account if it is missing, and nothing else
                answer = structure.local.server_side({"accounts": [{
                    "login": structure.admin["login"], "mail": structure.admin["email"], "firstname": "Matrix",
                    "lastname": "Tools", "admin": True, "create": True, "token_name": "matrix-tools"}]})
                made = (answer.get("tokens") or {}).get(structure.admin["login"])
                if not made:
                    raise PlanningError("; ".join(answer.get("errors") or ["the account could not be made"]))
                write_secret(Path(structure.admin["token_file"]), made["value"] + "\n")
        else:
            structure.run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (PlanningError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print(f"\n{len(structure.changes)} {'changed' if apply else 'to change'}, {len(structure.warnings)} warning(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
