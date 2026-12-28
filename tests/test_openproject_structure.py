"""The planning structure in OpenProject, against a stand-in for OpenProject's API."""
from __future__ import annotations

import copy
import importlib.util
import stat
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "gitlab" / "platform.example.yml"
STARTER = REPO / "gitlab" / "platform.starter.yml"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


O = load("openproject_configure", REPO / "openproject" / "configure.py")


class FakeOpenProject:
    """Answers the API calls the tool makes, and plays the inside of the server too."""

    def __init__(self):
        self.token = None
        self.valid: dict[str, str] = {}        # token -> login
        self.users = {1: {"id": 1, "login": "admin", "admin": True, "status": "active"}}
        self.groups: dict[int, dict] = {}
        self.projects: dict[int, dict] = {}
        self.memberships: dict[int, dict] = {}
        self.roles = {3: "Member", 4: "Reader", 5: "Project admin", 8: "Staff and projects manager"}
        self.fields: dict[str, dict] = {}      # compulsory fields, as the inside of the server holds them
        self.no_form: set = set()              # types whose form will not take a field
        self.role_specs: dict[str, dict] = {}  # the roles the tool keeps: what each may do and its status rules
        self.unknown_permissions: set = set()  # permissions this OpenProject's version does not have
        self.types = ["Task", "Milestone", "Summary task", "Feature", "Epic", "User story", "Bug"]
        self.project_types: dict[str, set] = {}        # identifier -> the types switched on; a new project has three
        self.settings = {"self_registration": 2, "default_projects_modules": ["work_package_tracking", "gantt"],
                         "two_factor_enforced": False, "gitlab_tab_roles": ["Project admin"]}
        self.writes: list[tuple[str, str]] = []
        self.visits: list[dict] = []
        self.next = 10

    def new_id(self) -> int:
        self.next += 1
        return self.next

    # -- the inside of the server
    def server_side(self, request: dict) -> dict:
        self.visits.append(copy.deepcopy(request))
        out = {"errors": [], "changed": [], "tokens": {}, "settings": copy.deepcopy(self.settings)}
        for key, value in (request.get("set") or {}).items():
            self.settings[key] = self.settings[key] + value if key == "gitlab_tab_roles" else value
            out["changed"].append(key)
        for account in request.get("accounts") or []:
            user = self.by_login(account["login"])
            if user is None and account.get("create"):
                user = {"id": self.new_id(), "login": account["login"], "admin": bool(account.get("admin")), "status": "active"}
                self.users[user["id"]] = user
            if user is None:
                out["errors"].append(f"account {account['login']}: does not exist")
                continue
            value = f"secret-token-{len(self.valid) + 1}"
            self.valid[value] = user["login"]
            out["tokens"][account["login"]] = {"id": len(self.valid), "value": value}
        for role in request.get("roles") or []:
            spec = {"permissions": sorted(p for p in role["permissions"] if p not in self.unknown_permissions),
                    "rules": sorted((kind, old, new) for kind, rule in role["workflow"].items()
                                    for old in rule["from"] for new in rule["to"] if old != new)}
            have = self.role_specs.get(role["name"])
            if request.get("set_roles"):
                if have is None:
                    self.roles[max(self.roles) + 1] = role["name"]
                have = self.role_specs[role["name"]] = copy.deepcopy(spec)
            out.setdefault("roles", {})[role["name"]] = None if have is None else {
                "permissions_missing": sorted(set(spec["permissions"]) - set(have["permissions"])),
                "permissions_extra": sorted(set(have["permissions"]) - set(spec["permissions"])),
                "rules_missing": len(set(spec["rules"]) - set(have["rules"])),
                "rules_extra": len(set(have["rules"]) - set(spec["rules"])),
                "unknown_permissions": sorted(set(role["permissions"]) & self.unknown_permissions), "unknown": []}
        if request.get("project_types"):
            wanted = request["project_types"]
            self.project_types.setdefault(wanted["project"], {"Task", "Milestone", "Summary task"}).update(
                name for name in wanted["types"] if name in self.types)
        for field in request.get("fields") or []:
            have = self.fields.get(field["name"])
            if request.get("set_fields"):
                have = self.fields.setdefault(field["name"], {"id": 20 + len(self.fields), "format": field["format"],
                                                              "types": [], "projects": [], "on_form": []})
                have.update(required=True, regexp=field["regexp"],
                            types=sorted({*have["types"], *field["types"]}),
                            on_form=sorted({*have["on_form"], *field["types"]} - self.no_form),
                            projects=sorted({*have["projects"], *field["projects"]}))
            out.setdefault("fields", {})[field["name"]] = copy.deepcopy(have)
        return out

    # -- the API
    def by_login(self, login: str):
        return next((u for u in self.users.values() if u["login"] == login), None)

    def check(self) -> dict:
        if self.valid.get(self.token) != "matrix-tools":
            raise O.ApiError(401, "GET", "/", "{}")
        return self.by_login("matrix-tools")

    def who(self, token: str):
        return self.by_login(self.valid[token]) if token in self.valid else None

    def get(self, path: str):
        me = self.check()
        if path == "/users/me":
            return me
        if path.startswith("/groups/"):
            return self.groups[int(path.rsplit("/", 1)[1])]
        raise AssertionError(path)

    def all(self, path: str) -> list[dict]:
        self.check()
        if path == "/groups":       # as the real list may: without the members
            return [{"id": g["id"], "name": g["name"], "_links": {}} for g in self.groups.values()]
        if path == "/roles":
            return [{"id": i, "name": n} for i, n in self.roles.items()]
        if path == "/types":
            return [{"id": i, "name": n} for i, n in enumerate(self.types, 1)]
        if path.startswith("/projects/") and path.endswith("/types"):
            identifier = self.projects[int(path.split("/")[2])]["identifier"]
            on = self.project_types.setdefault(identifier, {"Task", "Milestone", "Summary task"})
            return [{"id": i, "name": n} for i, n in enumerate(self.types, 1) if n in on]
        return list({"/users": self.users, "/projects": self.projects, "/memberships": self.memberships}[path].values())

    def post(self, path: str, body: dict):
        self.check()
        self.writes.append(("POST", path))
        made = {"id": self.new_id()}
        if path == "/users":
            assert body["password"] and body["status"] == "active" and body["admin"] is False
            made.update(login=body["login"], status="active", admin=False, email=body["email"])
            self.users[made["id"]] = made
        elif path == "/groups":
            made.update(name=body["name"], _links={"members": []})
            self.groups[made["id"]] = made
        elif path == "/projects":
            assert body["public"] is False
            assert not any(p["identifier"] == body["identifier"] for p in self.projects.values()), "duplicate project"
            made.update(identifier=body["identifier"], name=body["name"], public=False, active=True,
                        _links={"parent": (body.get("_links") or {}).get("parent") or {"href": None}})
            self.projects[made["id"]] = made
        elif path == "/memberships":
            links = body["_links"]
            assert not any(m["_links"]["project"] == links["project"] and m["_links"]["principal"] == links["principal"]
                           for m in self.memberships.values()), "duplicate membership"
            made.update(_links=links)
            self.memberships[made["id"]] = made
        else:
            raise AssertionError(path)
        return made

    def patch(self, path: str, body: dict):
        self.check()
        self.writes.append(("PATCH", path))
        kind, number = path.strip("/").split("/")
        target = {"groups": self.groups, "memberships": self.memberships}[kind][int(number)]
        target["_links"].update(body["_links"])
        return target

    # -- for the tests
    def project(self, identifier: str) -> dict:
        return next(p for p in self.projects.values() if p["identifier"] == identifier)

    def parent_of(self, identifier: str) -> str | None:
        parent = O.ident(self.project(identifier)["_links"]["parent"])
        return self.projects[parent]["identifier"] if parent else None

    def members_of(self, identifier: str) -> dict[str, str]:
        """Who is a member of a project, and as what. Groups are written as 'group name'."""
        project, found = self.project(identifier), {}
        for m in self.memberships.values():
            if O.ident(m["_links"]["project"]) != project["id"]:
                continue
            kind, number = m["_links"]["principal"]["href"].split("/")[-2:]
            name = f"group {self.groups[int(number)]['name']}" if kind == "groups" else self.users[int(number)]["login"]
            found[name] = ", ".join(self.roles[O.ident(r)] for r in m["_links"]["roles"])
        return found

    def add_member(self, identifier: str, login: str, role: str = "Member") -> None:
        role_id = next(i for i, n in self.roles.items() if n == role)
        self.memberships[self.new_id()] = {"id": self.next, "_links": {
            "project": {"href": f"/api/v3/projects/{self.project(identifier)['id']}"},
            "principal": {"href": f"/api/v3/users/{self.by_login(login)['id']}"},
            "roles": [{"href": f"/api/v3/roles/{role_id}"}]}}

    def add_project(self, identifier: str, parent: str) -> None:
        self.projects[self.new_id()] = {"id": self.next, "identifier": identifier, "name": identifier, "public": False,
                                        "active": True, "_links": {"parent": {"href": f"/api/v3/projects/{self.project(parent)['id']}"}}}


def example(tmp: str, source: Path = EXAMPLE) -> dict:
    cfg = yaml.safe_load(source.read_text())
    cfg["planning"]["admin"] = {"token_file": str(Path(tmp) / "openproject-tools-token")}
    cfg["planning"]["gitlab"]["token_file"] = str(Path(tmp) / "openproject-gitlab-token")
    cfg["planning"]["zammad"]["token_file"] = str(Path(tmp) / "openproject-zammad-token")
    return cfg


def run(cfg, server, apply):
    lines = []
    structure = O.Structure(cfg, server, server, apply, out=lines.append)
    structure.run()
    return structure, lines


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = example(self.tmp.name)
        self.server = FakeOpenProject()


class ExampleCompany(Base):
    def setUp(self):
        super().setUp()
        self.first, self.first_lines = run(self.cfg, self.server, apply=True)

    def test_the_first_run_makes_an_administrator_for_the_tools_and_keeps_only_its_token(self):
        token_file = Path(self.cfg["planning"]["admin"]["token_file"])
        self.assertEqual(stat.S_IMODE(token_file.stat().st_mode), 0o600)
        kept = token_file.read_text().strip()
        self.assertIn(kept, self.server.valid)
        self.assertTrue(self.server.by_login("matrix-tools")["admin"])
        self.assertFalse(any(kept in line for line in self.first_lines))     # the token is never shown
        self.assertNotIn(kept, O.SERVER_SIDE)

    def test_the_server_is_closed_and_new_projects_get_the_gitlab_tab(self):
        self.assertEqual(self.server.settings["self_registration"], 0)
        self.assertEqual(self.server.settings["default_projects_modules"], ["work_package_tracking", "gantt", "gitlab"])
        self.assertIs(self.server.settings["two_factor_enforced"], False)   # the example people are not real

    def test_gitlab_gets_an_account_that_only_reads_and_comments_and_everybody_sees_the_gitlab_tab(self):
        link = self.server.by_login("gitlab-link")
        self.assertFalse(link["admin"])
        token_file = Path(self.cfg["planning"]["gitlab"]["token_file"])
        self.assertEqual(stat.S_IMODE(token_file.stat().st_mode), 0o600)
        kept = token_file.read_text().strip()
        self.assertEqual(self.server.valid[kept], "gitlab-link")
        self.assertFalse(any(kept in line for line in self.first_lines))
        self.assertEqual(sorted(self.server.settings["gitlab_tab_roles"]), ["Member", "Project admin", "Reader"])
        # One to look and make the accounts, one to set; one per product to switch on its types; then one to look
        # at the compulsory fields and one to make them.
        # ... and before them one to look at the roles the tool keeps and one to make them.
        self.assertEqual(len(self.server.visits), 6 + len(self.cfg["products"]))

    def test_tasks_and_bugs_must_name_their_user_story_and_roadmap_items_their_id(self):
        belongs, roadmap = self.server.fields["Belongs to"], self.server.fields["Roadmap ID"]
        self.assertEqual((belongs["format"], belongs["required"], belongs["types"]), ("int", True, ["Bug", "Task"]))
        self.assertEqual((roadmap["format"], roadmap["required"], roadmap["types"]),
                         ("string", True, ["Epic", "Feature", "User story"]))
        import re
        for good in ("PAY-EP-01", "PAY-F-01.02", "FRM-US-01.05.01"):
            self.assertRegex(good, roadmap["regexp"])
        for bad in ("pay-f-01", "PAY-TK-01.01.01.01", "PAY-F-", "Feature 12", "PAY-FR-0012"):
            self.assertIsNone(re.match(roadmap["regexp"], bad), bad)
        # Only the products' projects: the support desk files work in customers' projects, with no story to name.
        self.assertEqual(belongs["projects"], sorted(self.cfg["products"]))
        self.assertIn("field Belongs to: create, compulsory on Bug, Task in " + ", ".join(sorted(self.cfg["products"])),
                      self.first.changes)

    def test_a_compulsory_field_is_on_the_form_of_every_type_it_is_compulsory_for(self):
        self.assertEqual(self.server.fields["Belongs to"]["on_form"], ["Bug", "Task"])
        self.assertEqual(self.server.fields["Roadmap ID"]["on_form"], ["Epic", "Feature", "User story"])
        # A form arranged by hand has lost the field: nobody can create a bug. It is put back.
        self.server.fields["Belongs to"]["on_form"] = ["Task"]
        preview, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual(preview.changes, ['field Belongs to: put under "Other" on the form of Bug, where it is on every form'])
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual((self.server.fields["Belongs to"]["on_form"], again.warnings), (["Bug", "Task"], []))
        # Where it cannot be placed, that is said plainly: a compulsory field nobody can see stops all work.
        self.server.no_form = {"Bug"}
        self.server.fields["Belongs to"]["on_form"] = ["Task"]
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(len(again.warnings), 1)
        self.assertIn('field Belongs to is compulsory on Bug but could not be put under "Other" on the form', again.warnings[0])

    def test_the_types_tied_to_the_roadmap_are_switched_on_in_every_product(self):
        for product in self.cfg["products"]:
            self.assertEqual(self.server.project_types[product],
                             {"Task", "Milestone", "Summary task", "Bug", "Epic", "Feature", "User story"})
            self.assertIn(f"project {product}: switch on the work package types Bug, Epic, Feature, User story", self.first.changes)
        self.assertFalse(any(name.startswith("cust-") for name in self.server.project_types))     # customers' projects are left
        self.cfg["planning"]["tracking"]["belongs_to"] = ["Task", "Bug", "Defect"]
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertIn("planning.tracking names the work package type Defect, which OpenProject does not have", again.warnings)

    def test_a_new_product_or_type_is_added_to_the_fields_and_nothing_is_taken_away(self):
        self.cfg["products"]["ledger"] = copy.deepcopy(self.cfg["products"]["payments"])
        self.cfg["planning"]["tracking"]["belongs_to"] = ["Task"]              # Bug is no longer asked for
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertIn("field Belongs to: also for the project ledger", again.changes)
        self.assertIn("field Roadmap ID: also for the project ledger", again.changes)
        self.assertEqual(self.server.fields["Belongs to"]["types"], ["Bug", "Task"])       # warn, never remove
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])
        # Somebody switched the field to optional by hand: it is made compulsory again.
        self.server.fields["Roadmap ID"]["required"] = False
        self.assertEqual(run(self.cfg, self.server, apply=True)[0].changes,
                         ["field Roadmap ID: compulsory, in the form of a roadmap ID"])
        # A field of that name and another kind is somebody's own: left alone, and said.
        self.server.fields["Belongs to"]["format"] = "list"
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(len(again.warnings), 1)
        self.assertIn("field Belongs to exists as list, not int; left as it is", again.warnings[0])

    def test_without_the_tracking_section_no_field_is_made(self):
        del self.cfg["planning"]["tracking"]
        server = FakeOpenProject()
        done, _ = run(self.cfg, server, apply=True)
        self.assertEqual(server.fields, {})
        self.assertFalse(any("field" in change for change in done.changes))
        self.cfg["planning"]["tracking"] = {"belongs_to": "Task"}
        with self.assertRaises(O.ConfigError):
            run(self.cfg, FakeOpenProject(), apply=False)

    def test_a_lost_or_foreign_token_for_gitlab_is_replaced(self):
        token_file = Path(self.cfg["planning"]["gitlab"]["token_file"])
        token_file.write_text("not-a-token\n")
        plan, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual(len(plan.changes), 1)
        self.assertIn("account gitlab-link: new access token", plan.changes[0])
        run(self.cfg, self.server, apply=True)
        self.assertEqual(self.server.valid[token_file.read_text().strip()], "gitlab-link")
        self.assertEqual(self.server.members_of("payments")["gitlab-link"], "Reader")   # still one membership

    def test_the_support_desk_gets_an_account_that_works_in_customers_projects_only(self):
        desk = self.server.by_login("zammad-link")
        self.assertFalse(desk["admin"])
        kept = Path(self.cfg["planning"]["zammad"]["token_file"]).read_text().strip()
        self.assertEqual(self.server.valid[kept], "zammad-link")
        self.assertFalse(any(kept in line for line in self.first_lines))
        for customer in ("cust-bank-a", "cust-bank-b"):
            self.assertEqual(self.server.members_of(customer)["zammad-link"], "Member")
        for product in ("payments", "wallet"):
            self.assertNotIn("zammad-link", self.server.members_of(product))      # the roadmap is the leads' to fill

    def test_without_the_link_there_is_no_account_for_gitlab(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, server = example(tmp), FakeOpenProject()
            del cfg["planning"]["gitlab"]
            run(cfg, server, apply=True)
            self.assertIsNone(server.by_login("gitlab-link"))
            self.assertNotIn("gitlab-link", server.members_of("payments"))

    def test_everybody_gets_an_account_and_a_group_per_team_except_agents(self):
        logins = {u["login"] for u in self.server.users.values()}
        self.assertEqual(logins, {"admin", "matrix-tools", "gitlab-link", "zammad-link", "dana", "devi", "lee", "ari", "sam", "rita", "pam", "pete",
                                  "sue", "sid"})
        groups = {g["name"]: sorted(self.server.users[O.ident(m)]["login"] for m in g["_links"]["members"])
                  for g in self.server.groups.values()}
        self.assertEqual(groups, {"developers": ["dana", "devi"], "leads": ["lee"], "architects": ["ari"],
                                  "security": ["sam"], "release-managers": ["rita"], "project-managers": ["pam", "pete"], "support": ["sid", "sue"]})

    def test_a_project_per_product_and_per_customer_all_private(self):
        tree = {p["identifier"]: self.server.parent_of(p["identifier"]) for p in self.server.projects.values()}
        self.assertEqual(tree, {"products": None, "payments": "products", "wallet": "products",
                                "customers": None, "cust-bank-a": "customers", "cust-bank-b": "customers"})
        self.assertFalse(any(p["public"] for p in self.server.projects.values()))
        self.assertEqual(self.server.project("cust-bank-a")["name"], "bank-a")

    def test_roles_in_a_product(self):
        self.assertEqual(self.server.members_of("payments"), {
            "group developers": "Developer", "group leads": "Project admin", "group architects": "Reviewer",
            "group security": "Reader", "group release-managers": "Release manager", "group project-managers": "Scrum master",
            "group support": "Reader", "gitlab-link": "Reader"})
        self.assertEqual(self.server.members_of("products"), {})

    def test_roles_by_responsibility_are_made_and_kept_as_defined(self):
        self.assertEqual(sorted(self.server.role_specs), ["Developer", "Release manager", "Reviewer", "Scrum master"])
        developer, master = self.server.role_specs["Developer"], self.server.role_specs["Scrum master"]
        # The line between doing work and rewriting it: only those who arrange the roadmap may edit a work package.
        self.assertIn("add_work_packages", developer["permissions"])
        self.assertIn("change_work_package_status", developer["permissions"])
        for permission in ("edit_work_packages", "manage_subtasks", "assign_versions", "manage_versions", "move_work_packages"):
            self.assertNotIn(permission, developer["permissions"], permission)
        self.assertIn("edit_work_packages", master["permissions"])
        self.assertIn("create_sprints", master["permissions"])
        for name, role in O.ROLES.items():
            self.assertFalse([p for p in role["permissions"] if p.startswith("delete_work_package") and p != "delete_work_package_watchers"], name)
            for kind, targets in role["may_set"].items():
                self.assertFalse(set(targets) - set(O.TYPE_STATUSES[kind]), (name, kind))
        # A developer moves a task and takes a story into work, and cannot close, reject or schedule a story.
        gives = {(kind, new) for kind, _, new in developer["rules"]}
        self.assertIn(("Task", "Developed"), gives)
        self.assertIn(("User story", "In progress"), gives)
        for refused in (("User story", "Closed"), ("User story", "Rejected"), ("User story", "Scheduled"),
                        ("Epic", "Closed"), ("Feature", "In progress"), ("Task", "Closed")):
            self.assertNotIn(refused, gives, refused)
        self.assertIn(("User story", "Closed"), {(kind, new) for kind, _, new in
                                                 self.server.role_specs["Release manager"]["rules"]})
        self.assertIn("role Developer: create, with its own status rules for Bug, Task, User story", self.first.changes)

    def test_a_role_changed_by_hand_is_brought_back_and_what_this_version_lacks_is_said(self):
        self.server.role_specs["Developer"]["permissions"].append("edit_work_packages")     # somebody ticked a box
        self.server.role_specs["Developer"]["rules"].append(("User story", "Tested", "Closed"))
        preview, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual(preview.changes, ["role Developer: brought back to its definition: what it may do "
                                           "(-edit_work_packages); its status rules (0 to add, 1 to take away)"])
        run(self.cfg, self.server, apply=True)
        self.assertNotIn("edit_work_packages", self.server.role_specs["Developer"]["permissions"])
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])
        self.server.unknown_permissions = {"change_work_package_status"}
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertTrue(any("this OpenProject does not know change_work_package_status" in w for w in again.warnings))

    def test_roles_the_file_does_not_use_are_not_made_and_openprojects_own_are_left(self):
        self.assertNotIn("Tester", self.server.role_specs)
        self.assertNotIn("Product owner", self.server.role_specs)
        self.assertNotIn("Member", self.server.role_specs)
        self.cfg["planning"]["roles"]["products"]["leads"] = "Product owner"
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertIn("role Product owner: create, with its own status rules for Bug, Epic, Feature, Task, User story", again.changes)
        self.assertIn("project payments: group leads becomes Product owner", again.changes)
        self.assertEqual(self.server.members_of("payments")["group leads"], "Product owner")

    def test_a_customer_is_open_to_the_same_people_as_everywhere_else(self):
        self.assertEqual(self.server.members_of("cust-bank-a"), {
            "group developers": "Member", "group leads": "Project admin", "group architects": "Member",
            "group security": "Reader", "group release-managers": "Member", "group project-managers": "Project admin",
            "group support": "Member", "gitlab-link": "Reader", "zammad-link": "Member"})
        # bank-b is isolated: no developers group and no project-managers group, only the two
        # people listed under it. pam manages its projects; devi works on them.
        self.assertEqual(self.server.members_of("cust-bank-b"), {
            "group leads": "Project admin", "group architects": "Member", "group security": "Reader",
            "group release-managers": "Member", "devi": "Member", "pam": "Project admin", "sue": "Member",
            "gitlab-link": "Reader", "zammad-link": "Member"})

    def test_a_second_run_changes_nothing(self):
        before = len(self.server.writes)
        for apply in (False, True):
            again, _ = run(self.cfg, self.server, apply=apply)
            self.assertEqual((again.changes, again.warnings), ([], []))
        self.assertEqual(len(self.server.writes), before)
        self.assertEqual(len(self.server.valid), 3)        # and no further tokens


class Engagements(Base):
    """Project managers create projects inside a customer by hand; the tool follows."""

    def setUp(self):
        super().setUp()
        run(self.cfg, self.server, apply=True)
        self.server.add_project("bank-b-upgrade-2-4", "cust-bank-b")
        self.server.add_member("bank-b-upgrade-2-4", "pam", "Project admin")     # as OpenProject does for its creator
        self.server.add_project("bank-b-data-migration", "bank-b-upgrade-2-4")   # and one inside that

    def test_a_project_created_inside_a_customer_gets_the_customers_people(self):
        plan, _ = run(self.cfg, self.server, apply=False)
        self.assertIn("project cust-bank-b / bank-b-upgrade-2-4: devi becomes Member", plan.changes)
        self.assertIn("project cust-bank-b / bank-b-upgrade-2-4: gitlab-link becomes Reader", plan.changes)
        self.assertNotIn("project cust-bank-b / bank-b-upgrade-2-4: pam becomes Project admin", plan.changes)
        run(self.cfg, self.server, apply=True)
        for engagement in ("bank-b-upgrade-2-4", "bank-b-data-migration"):
            self.assertEqual(self.server.members_of(engagement), self.server.members_of("cust-bank-b"), engagement)
        again, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual((again.changes, again.warnings), ([], []))

    def test_somebody_added_by_hand_is_reported_and_never_removed(self):
        run(self.cfg, self.server, apply=True)
        self.server.add_member("bank-b-upgrade-2-4", "pete")
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, [])
        self.assertEqual(again.warnings, ["project cust-bank-b / bank-b-upgrade-2-4: pete is a member but the file "
                                          "gives them no place here"])
        self.assertIn("pete", self.server.members_of("bank-b-upgrade-2-4"))


class Preview(Base):
    def test_a_preview_of_a_fresh_server_lists_everything_and_touches_nothing(self):
        plan, lines = run(self.cfg, self.server, apply=False)
        self.assertEqual(self.server.writes, [])
        # One look at the settings and one at the roles; nothing set.
        self.assertEqual([sorted(visit) for visit in self.server.visits], [[], ["roles"]])
        self.assertEqual(self.server.settings["self_registration"], 2)
        self.assertFalse(Path(self.cfg["planning"]["admin"]["token_file"]).exists())
        for expected in ("setting self_registration: 0", "setting: new projects get the GitLab tab",
                         "account pam: create (random password; set one in OpenProject or reset it)",
                         "group project-managers: create", "group project-managers: add pete",
                         "project payments: create inside products", "project cust-bank-b: create inside customers",
                         "project cust-bank-b: pam becomes Project admin", "project payments: group leads becomes Project admin",
                         "project wallet: gitlab-link becomes Reader", "roles Member, Reader: may see the GitLab tab of a work package"):
            self.assertIn(expected, plan.changes)
        self.assertEqual(plan.warnings, [])

    def test_a_wrong_role_is_corrected_and_a_missing_member_added(self):
        run(self.cfg, self.server, apply=True)
        security = next(g for g in self.server.groups.values() if g["name"] == "security")
        membership = next(m for m in self.server.memberships.values()
                          if O.ident(m["_links"]["project"]) == self.server.project("payments")["id"]
                          and m["_links"]["principal"]["href"].endswith(f"/groups/{security['id']}"))
        membership["_links"]["roles"] = [{"href": "/api/v3/roles/3"}]
        self.cfg["teams"]["developers"]["members"].append("dino")
        self.cfg["users"].append({"username": "dino", "name": "Dino Developer", "email": "dino@acme.example"})
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, ["account dino: create (random password; set one in OpenProject or reset it)",
                                         "group developers: add dino", "project payments: group security becomes Reader"])
        self.assertEqual(self.server.members_of("payments")["group security"], "Reader")

    def test_what_the_file_does_not_know_is_reported(self):
        run(self.cfg, self.server, apply=True)
        self.cfg["teams"]["leads"]["members"].append("lou")              # no account, and not under `users`
        self.cfg["teams"]["developers"]["members"].remove("dana")        # still in the group in OpenProject
        self.server.project("wallet")["public"] = True
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, [])
        self.assertEqual(sorted(again.warnings), sorted([
            "lou has no OpenProject account and is not under `users`; skipped",
            "group developers: dana is a member but is not in the file",
            "project wallet is public: everybody who signs in can see it"]))

    def test_two_factor_is_required_when_the_file_says_so(self):
        self.cfg["planning"]["require_two_factor"] = True
        run(self.cfg, self.server, apply=True)
        self.assertIs(self.server.settings["two_factor_enforced"], True)


class Checks(Base):
    def test_the_file_is_checked_before_anything_happens(self):
        for mutate, message in (
                (lambda c: c["planning"]["teams"].append("ghosts"), "no such team 'ghosts'"),
                (lambda c: c["planning"]["roles"]["products"].update({"agents": "Member"}), "in planning.teams"),
                (lambda c: c.pop("planning"), "no `planning` section"),
                (lambda c: c["products"].update({"9lives": {}}), "cannot be a project identifier")):
            cfg = copy.deepcopy(self.cfg)
            mutate(cfg)
            with self.assertRaises(O.ConfigError) as ctx:
                O.Structure(cfg, self.server, self.server, False)
            self.assertIn(message, str(ctx.exception))
        self.assertEqual(self.server.writes, [])

    def test_a_role_openproject_does_not_have_stops_the_run(self):
        self.cfg["planning"]["roles"]["products"]["leads"] = "Boss"
        with self.assertRaises(O.PlanningError) as ctx:
            run(self.cfg, self.server, apply=True)
        self.assertIn("no role named Boss", str(ctx.exception))

    def test_the_script_that_runs_inside_the_server_takes_its_request_safely(self):
        calls = []

        def fake_run(command, input, capture_output, text):
            calls.append((command, input))
            return type("Done", (), {"stdout": 'noise\nMATRIX-RESULT {"errors": [], "settings": {}}\n', "stderr": ""})()

        original, O.subprocess.run = O.subprocess.run, fake_run
        try:
            answer = O.Local(["docker", "exec", "-i", "openproject-web-1"]).server_side({"set": {"x": "'; evil"}})
        finally:
            O.subprocess.run = original
        command, script = calls[0]
        self.assertEqual(command[-5:], ["bundle", "exec", "rails", "runner", "-"])
        self.assertNotIn("evil", script)          # the request travels encoded, never as code
        self.assertNotIn("evil", " ".join(command))
        self.assertEqual(answer["settings"], {})


class Starter(unittest.TestCase):
    def test_the_starter_file_makes_the_structure_and_no_people_products_or_customers(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, server = example(tmp, STARTER), FakeOpenProject()
            done, _ = run(cfg, server, apply=True)
            self.assertEqual(sorted(p["identifier"] for p in server.projects.values()), ["customers", "products"])
            self.assertEqual({u["login"] for u in server.users.values()}, {"admin", "matrix-tools", "gitlab-link", "zammad-link"})
            self.assertEqual(len(server.groups), 7)
            self.assertIs(server.settings["two_factor_enforced"], True)
            self.assertEqual(done.warnings, [])
            self.assertEqual(cfg["planning"]["roles"], yaml.safe_load(EXAMPLE.read_text())["planning"]["roles"])


if __name__ == "__main__":
    unittest.main()


SIM = load("openproject_simulate", REPO / "openproject" / "simulate.py")
RANK = {None: 0, "Reader": 1, "Reviewer": 1, "Member": 2, "Developer": 2, "Release manager": 2, "Scrum master": 2,
        "Project admin": 3}


class FakePlanning:
    """OpenProject as the simulation meets it: roles decide, and a project made by hand starts
    with only its creator. `leaky` makes every project visible to everybody."""

    def __init__(self, cfg: dict, leaky: bool = False, tool_follows: bool = True):
        self.cfg, self.leaky, self.tool_follows = cfg, leaky, tool_follows
        self.tool = O.Structure(cfg, None, None, apply=False, out=lambda line: None)
        self.by_hand: dict[str, dict] = {}       # engagement -> {"parent": customer project, "members": {login: role}, "synced": bool}
        self.items: dict[int, str] = {}          # work package -> project
        self.work: dict[int, dict] = {}          # work packages of the roadmap part: type, status, subject, project
        self.loose = False                       # an OpenProject whose developers may rewrite and close anything
        self.forgetful = False                   # an index that goes on listing a Rejected item
        self.signed_in: list[str] = []
        self.closed = False

    def role(self, login: str, project: str):
        if project in self.by_hand:
            entry = self.by_hand[project]
            inherited = self.role(login, entry["parent"]) if entry["synced"] else None
            return max(inherited, entry["members"].get(login), key=RANK.get)
        if project in self.cfg["products"]:
            groups, people = self.tool.product_access(), {}
        elif project.startswith("cust-") and project[5:] in self.cfg["customers"]:
            groups, people = self.tool.customer_access(project[5:])
        else:
            return None
        found = [role for team, role in groups.items() if login in self.tool.members(team)] + [people.get(login)]
        return max(found, key=RANK.get)

    def sign_in_all(self, logins):
        self.signed_in = list(logins)

    def sign_in(self, login: str):
        assert login in self.signed_in
        server = self

        class As:
            def projects(self):
                everything = [*server.cfg["products"], *("cust-" + c for c in server.cfg["customers"]), *server.by_hand]
                return {p for p in everything if server.leaky or server.role(login, p)}

            def open(self, identifier):
                return 200 if server.leaky or server.role(login, identifier) else 404

            def new_work_package(self, project, subject):
                if RANK[server.role(login, project)] < 2:
                    return 403, None
                server.items[len(server.items) + 1] = project
                return 201, len(server.items)

            def create(self, project, kind, subject, **fields):
                if kind in ("Task", "Bug") and not fields.get("Belongs to"):
                    return 422, None                         # the compulsory field
                if RANK[server.role(login, project)] < 2:
                    return 403, None
                number = 1000 + len(server.work)
                server.work[number] = {"project": project, "kind": kind, "status": "New", "subject": subject}
                return 201, number

            def may(self, number, permission):
                role = server.role(login, server.work[number]["project"])
                if role in O.ROLES and not server.loose:
                    return permission in O.ROLES[role]["permissions"]
                return RANK[role] >= (3 if permission == "delete_work_packages" else 2)

            def rename(self, number, subject):
                if not self.may(number, "edit_work_packages"):
                    return 403
                server.work[number]["subject"] = subject
                return 200

            def move_to(self, number, status):
                item = server.work[number]
                role = server.role(login, item["project"])
                if role in O.ROLES and not server.loose and status not in O.ROLES[role]["may_set"].get(item["kind"], []):
                    return 422
                item["status"] = status
                return 200

            def delete(self, number):
                return 204 if self.may(number, "delete_work_packages") else 403

            def new_project(self, identifier, parent):
                if not parent or server.role(login, parent) != "Project admin":
                    return 403 if parent else 422
                server.by_hand[identifier] = {"parent": parent, "members": {login: "Project admin"}, "synced": False}
                return 201

            def new_version(self, project, name):
                return 201 if server.role(login, project) == "Project admin" else 403

            def relate(self, work_package, to):
                allowed = RANK[server.role(login, server.items[work_package])] >= 2 and server.role(login, server.items[to])
                return 201 if allowed else 403

            def add_member(self, project, other, role):
                if server.role(login, project) != "Project admin":
                    return 403
                server.by_hand[project]["members"][other] = role
                return 201

        return As()

    def roadmap_story(self, project, number):
        # The story keeps the number it always had here; its feature and epic get the next two.
        self.work[number] = {"project": project, "kind": "User story", "status": "New", "subject": f"SIM-US-{number}.01.01",
                             "name": f"SIM-US-{number}.01.01"}
        self.work[number + 1] = {"project": project, "kind": "Feature", "status": "New", "subject": f"SIM-F-{number}.01", "name": f"SIM-F-{number}.01"}
        self.work[number + 2] = {"project": project, "kind": "Epic", "status": "New", "subject": f"SIM-EP-{number}", "name": f"SIM-EP-{number}"}
        self.above = {number: number + 1, number + 1: number + 2}
        return number

    def roadmap_number(self, name):
        return next(n for n, item in self.work.items() if item.get("name") == name)

    def index(self, project):
        """As openproject/roadmap.py writes it: a Rejected item and what is under it are listed apart.
        `forgetful` is an index that goes on listing them as items."""
        def dropped_by(number):
            while number is not None:
                if self.work[number]["status"] == "Rejected":
                    return self.work[number]["name"]
                number = self.above.get(number)
            return None
        items, rejected = {}, {}
        for number, item in self.work.items():
            if item["kind"] not in ("Epic", "Feature", "User story"):
                continue
            cause, entry = dropped_by(number), {"work_item": number, "type": item["kind"]}
            if cause is None or self.forgetful:
                items[item["name"]] = entry
            else:
                rejected[item["name"]] = entry if cause == item["name"] else {**entry, "under": cause}
        return {"items": items, **({"rejected": rejected} if rejected else {})}

    def run_tool(self, apply: bool):
        warnings = []
        for name, entry in sorted(self.by_hand.items()):
            if apply and self.tool_follows:
                entry["synced"] = True
            for login in sorted(entry["members"]):
                if not self.role(login, entry["parent"]):
                    warnings.append(f"project {entry['parent']} / {name}: {login} is a member but the file gives them no place here")
        return warnings

    def close(self):
        self.closed = True


class PlanningSimulation(unittest.TestCase):
    def run_simulation(self, **kind):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        server, lines = FakePlanning(cfg, **kind), []
        sim = SIM.Simulation(cfg, server, out=lines.append, run_id="1")
        return sim, sim.run(), server, "\n".join(lines)

    def test_every_scenario_passes_against_an_openproject_that_follows_the_structure(self):
        sim, code, server, text = self.run_simulation()
        self.assertEqual(code, 0, text)
        self.assertEqual([r[0] for r in sim.results], [f"W{n}" for n in range(1, 33)])
        self.assertEqual((sim.developer, sim.assigned, sim.manager, sim.assigned_manager, sim.lead, sim.reader),
                         ("dana", "devi", "pete", "pam", "lee", "sam"))
        self.assertEqual(sim.may_see("pete"), {"payments", "wallet", "cust-bank-a"})
        self.assertEqual(sim.may_see("pam"), {"payments", "wallet", "cust-bank-a", "cust-bank-b"})
        self.assertEqual(sorted(server.by_hand), ["sim-1-migration", "sim-1-upgrade"])   # only the two allowed ones
        self.assertIn("32 of 32", text)
        # Dropped by its status: the work package is still there.
        self.assertEqual(server.work[server.roadmap_number("SIM-F-10001.01")]["status"], "Rejected")

    def test_a_server_that_shows_everything_or_a_tool_that_does_not_follow_fails_it(self):
        sim, code, _, _ = self.run_simulation(leaky=True)
        self.assertEqual(code, 1)
        self.assertLessEqual({"W1", "W2", "W4", "W17", "W20"}, {r[0] for r in sim.results if not r[4]})
        sim, code, _, _ = self.run_simulation(tool_follows=False)
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"W18", "W19"})

    def test_an_openproject_where_developers_may_rewrite_and_close_the_roadmap_fails_it(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        server, lines = FakePlanning(cfg), []
        server.loose = True
        sim = SIM.Simulation(cfg, server, out=lines.append, run_id="1")
        self.assertEqual(sim.run(), 1)
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"W25", "W26"})

    def test_an_index_that_goes_on_listing_a_rejected_item_fails_it(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        server, lines = FakePlanning(cfg), []
        server.forgetful = True
        sim = SIM.Simulation(cfg, server, out=lines.append, run_id="1")
        self.assertEqual(sim.run(), 1)
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"W32"})

    def test_with_openprojects_own_roles_or_without_tracking_the_roadmap_part_is_left_out(self):
        for change in (lambda c: c["planning"]["roles"]["products"].update(developers="Member"),
                       lambda c: c["planning"].pop("tracking")):
            cfg = yaml.safe_load(EXAMPLE.read_text())
            change(cfg)
            sim = SIM.Simulation(cfg, FakePlanning(cfg), out=lambda line: None, run_id="1")
            self.assertEqual((sim.run(), len(sim.results)), (0, 21))

    def test_it_refuses_a_file_that_is_not_a_lab(self):
        self.assertEqual(SIM.main(["--config", str(STARTER)]), 1)

    def test_tidying_up_deletes_what_it_made_newest_first_and_takes_the_tokens_back(self):
        calls = []

        class Api:
            def request(self, method, path, body=None):
                calls.append((method, path))

        class Inside:
            def server_side(self, request):
                calls.append(("inside", request))
                return {}

        server = SIM.Server.__new__(SIM.Server)
        server.api, server.local = Api(), Inside()
        server.made, server.token_ids = [("work_packages", 4), ("projects", 9), ("work_packages", 5)], [11, 12]
        server.close()
        self.assertEqual(calls, [("DELETE", "/work_packages/5"), ("DELETE", "/projects/9"), ("DELETE", "/work_packages/4"),
                                 ("inside", {"revoke": [11, 12]})])


class PlanningPolicyPage(unittest.TestCase):
    """The policy people read says what the tool enforces: the same roles, the same statuses."""

    def setUp(self):
        self.text = (REPO / "nextcloud/content/common/Policies/Planning and tracking work.md").read_text()

    def test_the_status_table_is_the_one_the_tool_keeps(self):
        kinds = ["Epic", "Feature", "User story", "Task", "Bug"]
        for role, spec in O.ROLES.items():
            cells = []
            for kind in kinds:
                may = spec["may_set"].get(kind)
                cells.append("none" if not may else "all" if list(may) == O.TYPE_STATUSES[kind] else ", ".join(may))
            self.assertIn(f"| {role} | " + " | ".join(cells) + " |", self.text, role)

    def test_it_names_both_fields_and_every_role(self):
        for word in (O.BELONGS_TO, O.ROADMAP_ID, *O.ROLES):
            self.assertIn(f"**{word}**", self.text, word)

    def test_nobody_it_describes_may_delete(self):
        self.assertIn("Nobody deletes work packages", self.text)
        for role, spec in O.ROLES.items():
            self.assertNotIn("delete_work_packages", spec["permissions"], role)
