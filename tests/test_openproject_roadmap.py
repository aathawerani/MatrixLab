"""The roadmap importer, against a stand-in for OpenProject's API."""
from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "openproject" / "roadmap.example.json"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


R = load("openproject_roadmap", REPO / "openproject" / "roadmap.py")


class FakeOpenProject:
    """Projects, types, versions, work packages and relations, as the importer uses them."""

    ALL_TYPES = ("Task", "Milestone", "Summary task", "Feature", "Epic", "User story", "Bug")

    def __init__(self, types=("Task", "Milestone", "Epic", "Feature", "User story"), instance=ALL_TYPES, stuck=False, release="targetVersions"):
        self.release = release              # the field a work package keeps its version in: OpenProject 17, or older
        self.projects = {7: "payments", 8: "platform"}
        self.instance = {n: name for n, name in enumerate(instance, 1)}
        self.types = {n: name for n, name in self.instance.items() if name in types}
        self.stuck, self.inside = stuck, []
        self.priorities = {7: "Low", 8: "Normal", 9: "High"}
        self.statuses = {1: "New", 2: "In progress", 12: "Closed"}
        self.versions: dict[int, dict] = {}
        self.packages: dict[int, dict] = {}
        self.relations: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.next = 100

    def link(self, kind, number):
        return {"href": f"/api/v3/{kind}/{number}" if number else None}

    def number(self, link):
        href = (link or {}).get("href")
        return int(href.rsplit("/", 1)[1]) if href else None

    def view(self, package):
        return {"id": package["id"], "subject": package["subject"], "lockVersion": package["lock"],
                "description": {"raw": package["description"]},
                "_links": {
                    **{key: self.link(kind, package[key]) for key, kind in (
                        ("type", "types"), ("parent", "work_packages"),
                        ("priority", "priorities"), ("status", "statuses"), ("project", "projects"))},
                    **({"targetVersions": [self.link("versions", package["version"])] if package["version"] else []}
                       if self.release == "targetVersions" else {"version": self.link("versions", package["version"])})}}

    def release_of(self, links, before=None):
        """A field this OpenProject does not have is dropped without a word, as the real one does."""
        if self.release not in links:
            return before
        value = links[self.release]
        return self.number(value[0]) if isinstance(value, list) and value else (None if isinstance(value, list) else self.number(value))

    def page(self, elements):
        return {"total": len(elements), "_embedded": {"elements": elements}}

    def request(self, method, path, body=None):
        path, _, query = path.partition("?")
        params = urllib.parse.parse_qs(query)
        self.calls.append((method, path))
        body = body or {}
        found = re.match(r"^/projects/([\w-]+)$", path)
        if found:
            pid = next((n for n, name in self.projects.items() if name == found.group(1)), None)
            if pid is None:
                raise R.ApiError(404, method, path, "not found")
            return {"id": pid, "identifier": found.group(1)}
        found = re.match(r"^/projects/(\d+)/(types|versions|work_packages)$", path)
        if found:
            pid, what = int(found.group(1)), found.group(2)
            if what == "types":
                return self.page([{"id": n, "name": name} for n, name in self.types.items()])
            if what == "versions":
                return self.page([v for v in self.versions.values() if v["project"] == pid])
            if method == "GET":
                assert params.get("filters") == ["[]"], "closed work packages must be listed too"
                return self.page([self.view(p) for p in self.packages.values() if p["project"] == pid])
            assert params.get("notify") == ["false"], "a bulk load must not send mail"
            links = body["_links"]
            self.next += 1
            self.packages[self.next] = {
                "id": self.next, "project": pid, "subject": body["subject"], "description": body["description"]["raw"],
                "lock": 0, "type": self.number(links["type"]), "parent": self.number(links.get("parent")),
                "version": self.release_of(links), "priority": self.number(links.get("priority")) or 8,
                "status": self.number(links.get("status")) or 1}
            return self.view(self.packages[self.next])
        if re.match(r"^/work_packages/schemas/\d+-\d+$", path):
            if self.release == "version":            # this stand-in's older OpenProject answers only through the form
                raise R.ApiError(404, method, path, "not found")
            return {"subject": {}, "lockVersion": {}, self.release: {}}
        if re.match(r"^/projects/\d+/work_packages/form$", path):
            return {"_embedded": {"schema": {"subject": {}, self.release: {}}}}
        if path == "/types":
            return self.page([{"id": n, "name": name} for n, name in self.instance.items()])
        if path in ("/priorities", "/statuses"):
            return self.page([{"id": n, "name": name} for n, name in getattr(self, path[1:]).items()])
        if path == "/versions":
            self.next += 1
            self.versions[self.next] = {"id": self.next, "name": body["name"],
                                        "project": self.number(body["_links"]["definingProject"])}
            return self.versions[self.next]
        if path == "/work_packages":
            wanted = json.loads(params["filters"][0])[0]["subject"]["values"][0]
            return self.page([self.view(p) for p in self.packages.values() if wanted in p["subject"]])
        found = re.match(r"^/work_packages/(\d+)(/relations)?$", path)
        if found:
            number = int(found.group(1))
            if found.group(2) and method == "GET":
                return self.page([r for r in self.relations if number in (self.number(r["_links"]["from"]),
                                                                          self.number(r["_links"]["to"]))])
            if found.group(2):
                # OpenProject keeps the relation as it was asked for.
                self.relations.append({"type": body["type"], "_links": {"from": self.link("work_packages", number),
                                                                        "to": body["_links"]["to"]}})
                return {}
            assert method == "PATCH" and params.get("notify") == ["false"]
            package = self.packages[number]
            if body["lockVersion"] != package["lock"]:
                raise R.ApiError(409, method, path, "changed meanwhile")
            package["lock"] += 1
            for key in ("subject",):
                if key in body:
                    package[key] = body[key]
            if "description" in body:
                package["description"] = body["description"]["raw"]
            links = body.get("_links") or {}
            package["version"] = self.release_of(links, package["version"])
            for key, link in links.items():
                if key not in ("version", "targetVersions"):
                    package[key] = self.number(link)
            return self.view(package)
        raise AssertionError(f"unexpected request: {method} {path}")

    def server_side(self, request):
        """The inside of the server: switches on types the instance has."""
        self.inside.append(request)
        wanted = request["project_types"]
        if self.stuck:
            return {"errors": [f"work package types of {wanted['project']}: not allowed"]}
        self.types.update({n: name for n, name in self.instance.items() if name in wanted["types"]})
        return {"errors": [], "project_types": list(self.types.values())}

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body):
        return self.request("POST", path, body)

    def patch(self, path, body):
        return self.request("PATCH", path, body)

    def all(self, path):
        return self.request("GET", path)["_embedded"]["elements"]

    def by_id(self, name):
        return next(p for p in self.packages.values() if p["subject"].startswith(name + " "))


def example():
    return json.loads(EXAMPLE.read_text())


def run(road, server, apply, **more):
    lines = []
    roadmap = R.Roadmap(road, server, apply, out=lines.append, **{"local": server, **more})
    roadmap.run()
    return roadmap, "\n".join(lines)


class LoadingARoadmap(unittest.TestCase):
    def setUp(self):
        self.server = FakeOpenProject()
        self.road = example()

    def test_a_preview_changes_nothing_and_counts_what_it_would_do(self):
        roadmap, text = run(self.road, self.server, apply=False)
        self.assertEqual((roadmap.created, roadmap.updated), (8, 0))
        self.assertEqual(self.server.packages, {})
        self.assertEqual(self.server.versions, {})
        self.assertFalse(any(method != "GET" for method, _ in self.server.calls))
        self.assertIn("would create 8 work package(s): 1 Epic, 2 Feature, 2 User story, 3 Task", text)
        self.assertIn("would change: version 1.0: create in payments", text)
        self.assertIn("would change: PAY-F-01.02 requires PAY-F-01.01", text)

    def test_apply_builds_the_tree_in_its_versions_and_a_second_run_changes_nothing(self):
        roadmap, _ = run(self.road, self.server, apply=True)
        self.assertEqual(len(self.server.packages), 8)
        story, task, feature = (self.server.by_id(n) for n in ("PAY-US-01.01.01", "PAY-TK-01.01.01.01", "PAY-F-01.02"))
        self.assertEqual(task["parent"], story["id"])
        self.assertEqual(story["parent"], self.server.by_id("PAY-F-01.01")["id"])
        self.assertIsNone(self.server.by_id("PAY-EP-01")["parent"])
        self.assertEqual(self.server.types[task["type"]], "Task")
        self.assertEqual(self.server.types[story["type"]], "User story")
        self.assertEqual(self.server.versions[feature["version"]]["name"], "1.1")
        self.assertEqual(self.server.priorities[story["priority"]], "High")
        self.assertIn("Paths this task may change: tests/acceptance/PAY-F-01.01/", task["description"])
        self.assertIn("Specification: docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.01", story["description"])
        self.assertEqual([(r["type"], self.server.number(r["_links"]["from"]), self.server.number(r["_links"]["to"]))
                          for r in self.server.relations],
                         [("requires", feature["id"], self.server.by_id("PAY-F-01.01")["id"])])
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual((again.changes, again.warnings, len(self.server.packages), len(self.server.relations)), ([], [], 8, 1))

    def test_the_version_goes_where_this_openproject_keeps_it(self):
        for release in ("targetVersions", "version"):
            server = FakeOpenProject(release=release)
            run(self.road, server, apply=True)
            self.assertEqual({server.versions[p["version"]]["name"] for p in server.packages.values()}, {"1.0", "1.1"}, release)
            self.assertEqual(run(self.road, server, apply=True)[0].changes, [], release)
        server = FakeOpenProject(release="sprint")                      # neither field: said once, loaded without
        roadmap, _ = run(self.road, server, apply=True)
        self.assertEqual(roadmap.warnings, ["this OpenProject has no field for a work package's version; "
                                            "items are loaded without one"])
        self.assertEqual((len(server.packages), run(self.road, server, apply=True)[0].changes), (8, []))

    def test_what_the_roadmap_owns_is_brought_back_and_what_people_did_is_left(self):
        run(self.road, self.server, apply=True)
        story = self.server.by_id("PAY-US-01.01.01")
        story.update(subject="PAY-US-01.01.01 Renamed in OpenProject", priority=7, status=12, parent=None)
        self.road["items"][5]["version"] = "1.0"                     # the roadmap moves a feature to another release
        self.road["items"][3]["description"] += " And read the specification twice."
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual(again.updated, 3)
        self.assertIn(f"PAY-US-01.01.01 (#{story['id']}): subject, parent, priority back to the roadmap", text)
        self.assertEqual(story["subject"], "PAY-US-01.01.01 Hold a timed-out debit")
        self.assertEqual(story["status"], 12)                        # closed by a person: stays closed
        self.assertEqual(self.server.versions[self.server.by_id("PAY-F-01.02")["version"]]["name"], "1.0")
        self.assertTrue(self.server.by_id("PAY-TK-01.01.01.01")["description"].count("twice") == 1)
        self.assertEqual(run(self.road, self.server, apply=False)[0].changes, [])

    def test_nothing_is_deleted_and_an_item_gone_from_the_file_is_reported(self):
        run(self.road, self.server, apply=True)
        gone = self.road["items"].pop()                               # the last task leaves the roadmap
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual(len(self.server.packages), 8)
        self.assertEqual(len(again.warnings), 1)
        self.assertIn("looks like a roadmap item but is not in the file; left as it is", again.warnings[0])
        self.assertIn(gone["id"], again.warnings[0])
        # A work package somebody made by hand, with an ordinary subject, is nobody's business here.
        self.server.packages[999] = dict(self.server.by_id("PAY-EP-01"), id=999, subject="Call the bank on Monday")
        self.assertEqual(len(run(self.road, self.server, apply=True)[0].warnings), 1)

    def test_an_item_of_another_product_is_linked_once_it_exists(self):
        self.road["items"][1]["requires"] = ["PLT-F-02.01"]
        first, _ = run(self.road, self.server, apply=True)
        self.assertEqual(len(first.warnings), 1)
        self.assertIn("PAY-F-01.01 requires PLT-F-02.01, which is not in OpenProject yet", first.warnings[0])
        self.server.packages[500] = dict(self.server.by_id("PAY-EP-01"), id=500, project=8, parent=None,
                                         subject="PLT-F-02.01 Shared audit module")
        second, _ = run(self.road, self.server, apply=True)
        self.assertEqual((second.warnings, second.changes), ([], ["PAY-F-01.01 requires PLT-F-02.01"]))
        self.assertEqual(self.server.number(self.server.relations[-1]["_links"]["to"]), 500)
        self.assertEqual(run(self.road, self.server, apply=True)[0].changes, [])
        # OpenProject may hold the same relation from the other end.
        self.server.relations[-1] = {"type": "required", "_links": {
            "from": self.server.link("work_packages", 500),
            "to": self.server.link("work_packages", self.server.by_id("PAY-F-01.01")["id"])}}
        self.assertEqual(run(self.road, self.server, apply=True)[0].changes, [])

    def test_the_project_must_exist_and_have_the_types(self):
        with self.assertRaises(R.RoadmapError) as stop:
            run(self.road, self.server, apply=True, project="fraud")
        self.assertIn("OpenProject has no project 'fraud'. Add the product to the platform file", str(stop.exception))
        with self.assertRaises(R.RoadmapError) as stop:
            run(self.road, FakeOpenProject(instance=("Task", "Feature", "Milestone")), apply=True)
        self.assertIn("OpenProject has no work package type Epic, User story. An administrator creates them",
                      str(stop.exception))
        self.assertEqual(self.server.packages, {})

    def test_types_a_new_project_does_not_use_yet_are_switched_on(self):
        new = ("Task", "Milestone", "Summary task")                 # what OpenProject gives a new project
        server = FakeOpenProject(types=new)
        preview, text = run(self.road, server, apply=False)
        self.assertIn("would change: project payments: switch on the work package types Epic, Feature, User story", text)
        self.assertEqual((preview.created, server.inside, sorted(server.types.values())), (8, [], sorted(new)))
        done, _ = run(self.road, server, apply=True)
        self.assertEqual(server.inside, [{"project_types": {"project": "payments", "types": ["Epic", "Feature", "User story"]}}])
        self.assertEqual((len(server.packages), server.types[server.by_id("PAY-EP-01")["type"]]), (8, "Epic"))
        self.assertEqual(run(self.road, server, apply=True)[0].changes, [])
        # Where it cannot be done from here, the run stops before making anything and says what to do.
        for stuck in (FakeOpenProject(types=new, stuck=True), None):
            server = FakeOpenProject(types=new)
            with self.assertRaises(R.RoadmapError) as stop:
                run(self.road, stuck or server, apply=True, **({} if stuck else {"local": None}))
            self.assertIn("project's settings (Work package types), then run this again", str(stop.exception))
            self.assertEqual((stuck or server).packages, {})
        self.road["items"][0]["priority"] = "Urgent"
        roadmap, _ = run(self.road, self.server, apply=True)
        self.assertEqual(roadmap.warnings, ["OpenProject has no priority 'Urgent'; items that name it get OpenProject's default"])
        self.assertEqual(self.server.by_id("PAY-EP-01")["priority"], 8)

    def test_the_index_gives_each_id_its_number_and_its_place(self):
        roadmap, _ = run(self.road, self.server, apply=True)
        index = roadmap.index()
        self.assertEqual((index["product"], index["project"], len(index["items"])), ("Payments (PAY)", "payments", 8))
        story = index["items"]["PAY-US-01.01.01"]
        self.assertEqual(story, {"work_item": self.server.by_id("PAY-US-01.01.01")["id"], "type": "User story",
                                 "parent": "PAY-F-01.01", "version": "1.0",
                                 "spec": "docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.01"})
        self.assertNotIn("parent", index["items"]["PAY-EP-01"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "work-items.yaml"
            R.write_index(path, index)
            self.assertTrue(path.read_text().startswith("# Generated by openproject/roadmap.py"))
            self.assertEqual(yaml.safe_load(path.read_text()), index)
        # A preview on an empty project has no numbers to give.
        preview, _ = run(self.road, FakeOpenProject(), apply=False)
        self.assertEqual(preview.index()["items"], {})


class ReadingTheFile(unittest.TestCase):
    def broken(self, change) -> str:
        road = example()
        change(road)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "roadmap.json"
            path.write_text(json.dumps(road))
            with self.assertRaises(R.RoadmapError) as stop:
                R.load_roadmap(path)
        return str(stop.exception)

    def test_the_example_is_a_roadmap_about_nobody_real(self):
        road = R.load_roadmap(EXAMPLE)
        self.assertEqual((road["format"], road["openproject_project"], len(road["items"])), ("matrixlab-roadmap/1", "payments", 8))
        platform = yaml.safe_load((REPO / "gitlab" / "platform.example.yml").read_text())
        self.assertIn(road["openproject_project"], platform["products"])

    def test_a_file_that_could_not_be_loaded_is_refused_with_every_reason(self):
        self.assertIn("not a roadmap file", self.broken(lambda r: r.update(format="something/2")))
        self.assertIn("no items", self.broken(lambda r: r.update(items=[])))
        self.assertIn("PAY-F-01.01: the ID is used twice (items 2 and 3)",
                      self.broken(lambda r: r["items"][2].update(id="PAY-F-01.01", subject="PAY-F-01.01 Again")))
        self.assertIn("its parent PAY-EP-09 is not in the file", self.broken(lambda r: r["items"][1].update(parent_id="PAY-EP-09")))
        self.assertIn("comes after it; parents come first", self.broken(lambda r: r["items"].reverse()))
        self.assertIn("the subject must start with the ID and a space", self.broken(lambda r: r["items"][0].update(subject="Debits")))
        self.assertIn("type 'Bug' is not among the file's types", self.broken(lambda r: r["items"][4].update(type="Bug")))
        self.assertIn("version '2.0' is not among the file's versions", self.broken(lambda r: r["items"][4].update(version="2.0")))
        self.assertIn("PAY-F-01.02: requires itself", self.broken(lambda r: r["items"][5].update(requires=["PAY-F-01.02"])))
        text = self.broken(lambda r: [item.update(type="") for item in r["items"]])
        self.assertIn("8 thing(s) wrong", text)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "roadmap.json"
            path.write_text("{not json")
            with self.assertRaises(R.RoadmapError):
                R.load_roadmap(path)

    def test_the_description_is_built_the_same_way_every_time(self):
        item = copy.deepcopy(example()["items"][3])
        text = R.description(item)
        self.assertEqual(text, R.description(item))
        self.assertEqual(text.split("\n\n")[1].split("\n"), [
            "Specification: docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.01",
            "Paths this task may change: tests/acceptance/PAY-F-01.01/", "Component: acceptance-tests", "MoSCoW: Must"])
        item["description"] += "\n\nSpecification: docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.01"
        self.assertEqual(R.description(item).count("Specification:"), 1)       # a fact already in the text is not repeated
        self.assertTrue(R.same_text("a  \r\nb\n", "a\nb"))
        self.assertFalse(R.same_text("a", "b"))


class CommandLine(unittest.TestCase):
    def test_plan_and_apply_from_the_command_line_write_the_index_only_when_it_is_complete(self):
        server = FakeOpenProject()
        original = R.Api
        R.Api = lambda url, token: server
        original_local, R.structure.Local = R.structure.Local, lambda run: server
        try:
            with tempfile.TemporaryDirectory() as tmp:
                token, index = Path(tmp) / "token", Path(tmp) / "work-items.yaml"
                cfg = yaml.safe_load((REPO / "gitlab" / "platform.example.yml").read_text())
                cfg["planning"]["admin"] = {"token_file": str(token)}
                config = Path(tmp) / "platform.yml"
                config.write_text(yaml.safe_dump(cfg))
                arguments = ["--config", str(config), "--roadmap", str(EXAMPLE), "--index", str(index)]
                self.assertEqual(R.main(["plan", *arguments]), 1)             # no access token yet
                token.write_text("secret-token\n")
                self.assertEqual(R.main(["plan", *arguments]), 0)
                self.assertFalse(index.exists())
                self.assertEqual(R.main(["apply", *arguments]), 0)
                self.assertEqual(len(yaml.safe_load(index.read_text())["items"]), 8)
                self.assertNotIn("secret-token", index.read_text())
        finally:
            R.Api, R.structure.Local = original, original_local


if __name__ == "__main__":
    unittest.main()
