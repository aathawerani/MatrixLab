#!/usr/bin/env python3
"""Prove the planning structure by using OpenProject as the example people. LAB ONLY.

    sudo python3 openproject/simulate.py --config gitlab/platform.example.yml

Signs in as a developer, a developer assigned to an isolated customer, a lead, a security
reviewer and two project managers (one assigned to the isolated customer, one not), and tries
what each should and should not be able to do: see the products and their customers, add work
to a product, keep its roadmap, create an engagement project inside a customer, and link a
customer's work to a roadmap item. It also shows the two things the edition leaves to the
tool: a new engagement project has only its creator until the tool runs, and a Project admin
can add anybody, which the tool's preview must then report. Prints PASS or FAIL per scenario;
exits 1 on any failure.

It works through OpenProject's own API. To act as a person it creates an access token for
them from inside the server (passwords are left alone) and removes it at the end; that takes
about a minute each way. The projects, versions and work packages it creates carry
"sim-<run>" and are deleted at the end.

Refuses to run unless the file says `simulation: {enabled: true}`.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402  (gitlab/configure.py: the shared loader)

_spec = importlib.util.spec_from_file_location("matrix_openproject_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(structure)

REFUSED = {401, 403, 404, 422}   # not allowed, not visible, or not a valid thing for this person to ask
DONE = {200, 201}


def call(api, method: str, path: str, body=None):
    """(status, answer) instead of an exception: a refusal is a result here, not an error."""
    try:
        return 200, api.request(method, path, body)
    except structure.ApiError as exc:
        return exc.status, None


class View:
    """What one signed-in person can do."""

    def __init__(self, api, server):
        self.api, self.server = api, server

    def projects(self) -> set[str]:
        return {p["identifier"] for p in self.api.all("/projects")}

    def open(self, identifier: str) -> int:
        return call(self.api, "GET", f"/projects/{identifier}")[0]

    def new_work_package(self, project: str, subject: str) -> tuple[int, int | None]:
        status, made = call(self.api, "POST", f"/projects/{project}/work_packages", {
            "subject": subject, "_links": {"type": {"href": f"/api/v3/types/{self.server.type_id(project)}"}}})
        if made:
            self.server.made.append(("work_packages", made["id"]))
        return status, (made or {}).get("id")

    def new_project(self, identifier: str, parent: str | None) -> int:
        body: dict = {"name": identifier, "identifier": identifier, "public": False}
        if parent:
            body["_links"] = {"parent": {"href": f"/api/v3/projects/{self.server.project_id(parent)}"}}
        status, made = call(self.api, "POST", "/projects", body)
        if made:
            self.server.made.append(("projects", made["id"]))
        return status

    def new_version(self, project: str, name: str) -> int:
        status, made = call(self.api, "POST", "/versions", {
            "name": name, "_links": {"definingProject": {"href": f"/api/v3/projects/{self.server.project_id(project)}"}}})
        if made:
            self.server.made.append(("versions", made["id"]))
        return status

    def relate(self, work_package: int, to: int) -> int:
        return call(self.api, "POST", f"/work_packages/{work_package}/relations", {
            "type": "relates", "_links": {"to": {"href": f"/api/v3/work_packages/{to}"}}})[0]

    def add_member(self, project: str, login: str, role: str) -> int:
        return call(self.api, "POST", "/memberships", {"_links": {
            "project": {"href": f"/api/v3/projects/{self.server.project_id(project)}"},
            "principal": {"href": f"/api/v3/users/{self.server.user_id(login)}"},
            "roles": [{"href": f"/api/v3/roles/{self.server.role_id(role)}"}]}})[0]


    # ------------------------------------------------ work on the roadmap

    def create(self, project: str, kind: str, subject: str, **fields) -> tuple[int, int | None]:
        """A work package of a named type; `fields` by the name a person sees (Belongs to=53)."""
        keys = self.server.field_keys(project, kind)
        body = {"subject": subject, "_links": {"type": {"href": f"/api/v3/types/{self.server.kind_id(project, kind)}"}},
                **{keys[name]: value for name, value in fields.items() if name in keys}}
        status, made = call(self.api, "POST", f"/projects/{project}/work_packages?notify=false", body)
        if made:
            self.server.made.append(("work_packages", made["id"]))
        return status, (made or {}).get("id")

    def change(self, number: int, **body) -> int:
        status, package = call(self.api, "GET", f"/work_packages/{number}")
        if not package:
            return status
        return call(self.api, "PATCH", f"/work_packages/{number}?notify=false", {"lockVersion": package["lockVersion"], **body})[0]

    def rename(self, number: int, subject: str) -> int:
        return self.change(number, subject=subject)

    def move_to(self, number: int, status: str) -> int:
        return self.change(number, _links={"status": {"href": f"/api/v3/statuses/{self.server.status_id(status)}"}})

    def delete(self, number: int) -> int:
        return call(self.api, "DELETE", f"/work_packages/{number}")[0]


class Server:
    """The real OpenProject, reached as the tools' administrator and, per person, with a token of theirs."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        plan = cfg["planning"]
        self.url = plan.get("url", "http://localhost:8085")
        self.local = structure.Local(plan["run"] if "run" in plan else structure.DEFAULT_RUN)
        self.tool = structure.Structure(cfg, structure.Api(self.url), self.local, apply=False, out=lambda line: None)
        if not self.tool.sign_in():
            raise ConfigError("cannot sign in to OpenProject: run openproject/configure.py apply first")
        self.api = self.tool.api
        self.made: list[tuple[str, int]] = []
        self.roadmap_made: dict[str, int] = {}
        self.token_ids: list[int] = []
        self.views: dict[str, View] = {}
        self.cache: dict = {}

    def sign_in_all(self, logins: list[str]) -> None:
        """One visit inside the server for everybody's token: each visit takes about a minute."""
        answer = self.local.server_side({"accounts": [{"login": u, "token_name": "MatrixLab simulation"} for u in logins]})
        if answer.get("errors"):
            raise ConfigError("; ".join(answer["errors"]) + ": run openproject/configure.py apply first")
        for login, token in answer["tokens"].items():
            self.token_ids.append(token["id"])
            self.views[login] = View(structure.Api(self.url, token["value"]), self)

    def sign_in(self, login: str) -> View:
        return self.views[login]

    def project_id(self, identifier: str) -> int:
        return self.api.get(f"/projects/{identifier}")["id"]

    def user_id(self, login: str) -> int:
        if "users" not in self.cache:
            self.cache["users"] = {u.get("login"): u["id"] for u in self.api.all("/users")}
        return self.cache["users"][login]

    def role_id(self, name: str) -> int:
        if "roles" not in self.cache:
            self.cache["roles"] = {r["name"]: r["id"] for r in self.api.all("/roles")}
        return self.cache["roles"][name]

    def type_id(self, project: str) -> int:
        # A type nobody has to tie to the roadmap: tasks and bugs must name their user story.
        types = self.api.all(f"/projects/{project}/types")
        free = [t for t in types if t["name"] not in ("Task", "Bug", "Epic", "Feature", "User story")]
        return (free or types)[0]["id"]

    def kind_id(self, project: str, kind: str) -> int:
        return next(t["id"] for t in self.api.all(f"/projects/{project}/types") if t["name"] == kind)

    def status_id(self, name: str) -> int:
        if "statuses" not in self.cache:
            self.cache["statuses"] = {s["name"]: s["id"] for s in self.api.all("/statuses")}
        return self.cache["statuses"][name]

    def field_keys(self, project: str, kind: str) -> dict[str, str]:
        """{"Belongs to": "customField1"}: the compulsory fields of a type, by OpenProject's name for each."""
        key = ("fields", project, kind)
        if key not in self.cache:
            schema = self.api.get(f"/work_packages/schemas/{self.project_id(project)}-{self.kind_id(project, kind)}")
            self.cache[key] = {entry["name"]: name for name, entry in schema.items()
                               if name.startswith("customField") and isinstance(entry, dict)}
        return self.cache[key]

    def roadmap_story(self, project: str, number: int) -> int:
        """An epic, a feature and a user story for the simulation, made as the tools do; returns the story."""
        tools, parent = View(self.api, self), None
        for kind, name in (("Epic", f"SIM-EP-{number}"), ("Feature", f"SIM-F-{number}.01"), ("User story", f"SIM-US-{number}.01.01")):
            body = {"subject": f"{name} simulation", **{self.field_keys(project, kind).get(structure.ROADMAP_ID, "x"): name},
                    "_links": {"type": {"href": f"/api/v3/types/{self.kind_id(project, kind)}"},
                               **({"parent": {"href": f"/api/v3/work_packages/{parent}"}} if parent else {})}}
            body.pop("x", None)
            made = self.api.post(f"/projects/{project}/work_packages?notify=false", body)
            self.made.append(("work_packages", made["id"]))
            self.roadmap_made[name] = made["id"]
            parent = made["id"]
        return parent

    def roadmap_number(self, name: str) -> int:
        """The work package the simulation made for a roadmap ID (SIM-F-<n>.01)."""
        return self.roadmap_made[name]

    def index(self, project: str) -> dict:
        """The roadmap index of a project, written the way `openproject/roadmap.py index` writes it."""
        spec = importlib.util.spec_from_file_location("matrix_openproject_roadmap", Path(__file__).resolve().parent / "roadmap.py")
        roadmap = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(roadmap)
        return roadmap.Index(self.api, out=lambda line: None).project(project)

    def run_tool(self, apply: bool) -> list[str]:
        """Run the structure tool's accounts, groups and projects steps; returns its warnings.
        The settings step is left out: it needs a visit inside the server and changes nothing here."""
        tool = structure.Structure(self.cfg, structure.Api(self.url), self.local, apply=apply, out=lambda line: None)
        tool.sign_in()
        tool.ensure_accounts()
        tool.ensure_groups()
        tool.ensure_projects()
        return tool.warnings

    def close(self) -> None:
        for kind, number in reversed(self.made):      # work packages and versions before their projects
            call(self.api, "DELETE", f"/{kind}/{number}")
        if self.token_ids:
            try:
                self.local.server_side({"revoke": self.token_ids})
            except structure.PlanningError:
                pass


class Simulation:
    def __init__(self, cfg: dict, server, out=print, run_id: str | None = None):
        self.cfg, self.server, self.out = cfg, server, out
        self.run_id = run_id or time.strftime("%m%d%H%M%S")
        self.results: list[tuple[str, str, str, str, bool]] = []
        tool = structure.Structure(cfg, None, None, apply=False, out=lambda line: None)
        self.tool = tool
        teams, plan = cfg["teams"], cfg["planning"]

        def first(team: str) -> str:
            return tool.members(team)[0]

        isolated = tool.isolated()
        if not cfg.get("products") or not isolated or len(cfg.get("customers") or {}) == len(isolated):
            raise ConfigError("the simulation needs a product, a customer that is isolated and one that is not")
        self.product = sorted(cfg["products"])[0]
        self.secret = sorted(isolated)[0]
        self.open_customer = sorted(c for c in cfg["customers"] if c not in isolated)[0]
        default = cfg["customer_default_team"]
        self.developer = next(u for u in tool.members(default) if u not in isolated[self.secret])
        self.assigned = next(u for u in tool.members(default) if u in isolated[self.secret])
        managers_team = next(t for t in plan["teams"] if (teams.get(t) or {}).get("gitlab") is False)
        self.manager = next(u for u in tool.members(managers_team) if u not in isolated[self.secret])
        self.assigned_manager = next(u for u in tool.members(managers_team) if u in isolated[self.secret])
        roles = tool.roles
        self.lead = first(next(t for t, r in roles["products"].items() if r == "Project admin"))
        self.reader = first(next(t for t, r in roles["products"].items() if r == "Reader"))
        self.cast = [self.developer, self.assigned, self.manager, self.assigned_manager, self.lead, self.reader]

    def customer(self, name: str) -> str:
        return self.tool.customer_prefix + name

    def may_see(self, login: str) -> set[str]:
        """The products and customers the file opens to this person."""
        seen = {p for p in self.cfg["products"]
                if any(login in self.tool.members(t) for t in self.tool.product_access())}
        for customer in self.cfg["customers"]:
            groups, people = self.tool.customer_access(customer)
            if login in people or any(login in self.tool.members(t) for t in groups):
                seen.add(self.customer(customer))
        return seen

    def record(self, sid: str, text: str, expected: str, observed: str, ok: bool) -> bool:
        self.results.append((sid, text, expected, observed, ok))
        self.out(f"  {'PASS' if ok else 'FAIL'}  {sid}  {text}\n        expected: {expected}; observed: {observed}")
        return ok

    def sees(self, sid: str, login: str, note: str = "") -> None:
        managed = set(self.cfg["products"]) | {self.customer(c) for c in self.cfg["customers"]}
        expected, seen = self.may_see(login), self.server.sign_in(login).projects() & managed
        self.record(sid, f"{login} sees the products and customers the file gives them, and only those{note}",
                    ", ".join(sorted(expected)), ", ".join(sorted(seen)) or "none", seen == expected)

    def does(self, sid: str, text: str, status: int, allowed: bool) -> bool:
        ok = status in (DONE if allowed else REFUSED)
        return self.record(sid, text, "allowed" if allowed else "refused",
                           f"{'allowed' if status in DONE else 'refused'} (HTTP {status})", ok)

    def roadmap(self, dev, master, lead) -> None:
        """Who may do what to the roadmap, where the file hands out the roles by responsibility
        and ties work to the roadmap (planning.roles, planning.tracking)."""
        tool, plan = self.tool, self.cfg["planning"]
        role_of = {login: next((role for team, role in tool.product_access().items() if login in tool.members(team)), None)
                   for login in (self.developer, self.manager)}
        if role_of[self.developer] not in structure.ROLES or "Task" not in ((plan.get("tracking") or {}).get("belongs_to") or []):
            return
        s, p = self.server, self.product
        self.out("\nWho may do what to the roadmap")
        story = s.roadmap_story(p, int(self.run_id) % 90000 + 10000)
        status, _ = dev.create(p, "Task", f"sim-{self.run_id} a task that names no story")
        self.does("W22", f"{self.developer} ({role_of[self.developer]}) creates a task that names no user story", status, False)
        status, task = dev.create(p, "Task", f"sim-{self.run_id} a task for the story", **{structure.BELONGS_TO: story})
        self.does("W23", f"{self.developer} creates a task that names the user story", status, True)
        self.does("W24", f"{self.developer} takes that task into work", dev.move_to(task, "In progress") if task else 0, True)
        self.does("W25", f"{self.developer} rewrites the user story's subject", dev.rename(story, "Rewritten by a developer"), False)
        self.does("W26", f"{self.developer} closes the user story", dev.move_to(story, "Closed"), False)
        self.does("W27", f"{self.developer} takes the user story into work", dev.move_to(story, "In progress"), True)
        self.does("W28", f"{self.manager} ({role_of[self.manager]}) rewrites the user story's subject",
                  master.rename(story, f"SIM-US simulation {self.run_id}, arranged"), True)
        self.does("W29", f"{self.manager} deletes the task", master.delete(task) if task else 0, False)
        self.does("W30", f"{self.lead}, who keeps the roadmap, closes the user story", lead.move_to(story, "Closed"), True)

        # Dropping an item from the roadmap: its status, never a deletion. The index is what
        # GitLab holds specifications to, so that is where a dropped item must disappear.
        number = int(self.run_id) % 90000 + 10000
        epic, feature, kept = f"SIM-EP-{number}", f"SIM-F-{number}.01", f"SIM-US-{number}.01.01"
        self.does("W31", f"{self.lead} drops the feature {feature} from the roadmap by giving it the status Rejected",
                  lead.move_to(s.roadmap_number(feature), "Rejected"), True)
        index = s.index(p)
        items, rejected = index.get("items") or {}, index.get("rejected") or {}
        seen = (f"{epic} {'an item' if epic in items else 'NOT an item'}; "
                f"{feature} {'left out' if feature not in items and feature in rejected else 'NOT left out'}; "
                f"{kept} {'left out with it' if kept not in items and (rejected.get(kept) or {}).get('under') == feature else 'NOT left out with it'}; "
                f"its work package {'kept' if (rejected.get(feature) or {}).get('work_item') == s.roadmap_number(feature) else 'NOT kept'}")
        self.record("W32", "the index then leaves the feature and the story under it out, keeps the epic, and nothing is deleted",
                    f"{epic} an item; {feature} left out; {kept} left out with it; its work package kept", seen,
                    "NOT" not in seen)

    def run(self) -> int:
        s, rid = self.server, self.run_id
        self.out(f"Simulation run {rid} as {self.developer} (developer), {self.assigned} (developer assigned to "
                 f"{self.secret}), {self.lead} (lead), {self.reader} (reviewer), {self.manager} (project manager) and "
                 f"{self.assigned_manager} (project manager assigned to {self.secret})")
        self.out("        signing in as each of them (about a minute) ...")
        s.sign_in_all(self.cast)
        dev, lead, manager, boss = (s.sign_in(u) for u in (self.developer, self.lead, self.manager, self.assigned_manager))
        secret, open_customer = self.customer(self.secret), self.customer(self.open_customer)

        self.out("\nWho sees what")
        self.sees("W1", self.developer)
        self.sees("W2", self.manager, " (no GitLab account)")
        self.sees("W3", self.assigned_manager, f" ({self.secret} included)")
        self.does("W4", f"{self.developer} opens {secret} by its name", dev.open(secret), False)

        self.out("\nWork on a product and its roadmap")
        status, roadmap_item = dev.new_work_package(self.product, f"sim-{rid} a roadmap item")
        self.does("W5", f"{self.developer} adds a work package to {self.product}", status, True)
        status, _ = s.sign_in(self.reader).new_work_package(self.product, f"sim-{rid} from a reviewer")
        self.does("W6", f"{self.reader}, who only reads, adds a work package to {self.product}", status, False)
        self.does("W7", f"{self.developer} adds a version to the roadmap of {self.product}",
                  dev.new_version(self.product, f"sim-{rid}-dev"), False)
        self.does("W8", f"{self.lead} adds a version to the roadmap of {self.product}",
                  lead.new_version(self.product, f"sim-{rid}"), True)

        self.out("\nEngagement projects inside a customer")
        self.does("W9", f"{self.developer} creates a project inside {open_customer}",
                  dev.new_project(f"sim-{rid}-dev", open_customer), False)
        engagement = f"sim-{rid}-upgrade"
        self.does("W10", f"{self.manager} (project manager) creates {engagement} inside {open_customer}",
                  manager.new_project(engagement, open_customer), True)
        self.does("W11", f"{self.manager} creates a project inside {secret}, which they are not assigned to",
                  manager.new_project(f"sim-{rid}-notmine", secret), False)
        self.does("W12", f"{self.manager} creates a project outside any customer",
                  manager.new_project(f"sim-{rid}-loose", None), False)
        self.does("W13", f"{self.manager} creates a project inside the product {self.product}",
                  manager.new_project(f"sim-{rid}-product", self.product), False)
        hidden = f"sim-{rid}-migration"
        self.does("W14", f"{self.assigned_manager} (assigned) creates {hidden} inside {secret}",
                  boss.new_project(hidden, secret), True)

        self.out("\nA customer's work that depends on the roadmap")
        status, customer_item = manager.new_work_package(engagement, f"sim-{rid} roll out to the customer")
        self.does("W15", f"{self.manager} adds a work package to {engagement}", status, True)
        linked = manager.relate(customer_item, roadmap_item) if customer_item and roadmap_item else 0
        self.does("W16", f"{self.manager} links it to the roadmap item in {self.product}", linked, True)

        self.out("\nWhat the tool does for a project created by hand")
        before = s.sign_in(self.assigned).open(hidden)
        self.record("W17", f"before the tool runs, {self.assigned} (assigned to {self.secret}) opens {hidden}: "
                           "OpenProject gives a new project only to its creator",
                    "not yet visible", "not yet visible" if before in REFUSED else f"visible (HTTP {before})",
                    before in REFUSED)
        s.run_tool(apply=True)
        self.does("W18", f"after the tool ran, {self.assigned} opens {hidden}", s.sign_in(self.assigned).open(hidden), True)
        self.does("W19", f"after the tool ran, {self.developer} opens {engagement}", dev.open(engagement), True)
        self.does("W20", f"after the tool ran, {self.developer}, who is not assigned, opens {hidden}",
                  dev.open(hidden), False)

        self.out("\nWhat the edition cannot forbid")
        added = boss.add_member(hidden, self.manager, "Member")
        warnings = s.run_tool(apply=False) if added in DONE else []
        wanted = f"project {secret} / {hidden}: {self.manager} is a member but the file gives them no place here"
        self.record("W21", f"{self.assigned_manager}, a Project admin, adds {self.manager} to {hidden}: OpenProject "
                           "allows it, so the structure tool must report it",
                    "reported", "reported" if wanted in warnings else f"NOT reported (HTTP {added})", wanted in warnings)

        self.roadmap(dev, manager, lead)

        failed = [r for r in self.results if not r[4]]
        self.out(f"\n{len(self.results) - len(failed)} of {len(self.results)} scenarios went as the structure says.")
        return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    server = None
    try:
        cfg = load_config(args.config)
        if not (cfg.get("simulation") or {}).get("enabled"):
            raise ConfigError("simulation.enabled is not true in this file. The simulation creates test "
                              "projects and is meant for a lab; it will not run against this configuration.")
        if not cfg.get("planning"):
            raise ConfigError("the file has no `planning` section")
        server = Server(cfg)
        return Simulation(cfg, server).run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (structure.PlanningError, FileNotFoundError, urllib.error.URLError) as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            server.close()


if __name__ == "__main__":
    sys.exit(main())
