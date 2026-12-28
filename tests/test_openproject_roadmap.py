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

    def __init__(self, types=("Task", "Milestone", "Epic", "Feature", "User story"), instance=ALL_TYPES, stuck=False, release="targetVersions", tracking=False):
        # With tracking, the project has the compulsory fields: customField7 on tasks and bugs, customField8 on roadmap items.
        self.tracking = tracking
        self.release = release              # the field a work package keeps its version in: OpenProject 17, or older
        self.projects = {7: "payments", 8: "platform"}
        self.instance = {n: name for n, name in enumerate(instance, 1)}
        self.types = {n: name for n, name in self.instance.items() if name in types}
        self.stuck, self.inside = stuck, []
        self.priorities = {7: "Low", 8: "Normal", 9: "High"}
        self.statuses = {1: "New", 2: "In progress", 12: "Closed", 14: "Rejected"}
        self.versions: dict[int, dict] = {}
        self.packages: dict[int, dict] = {}
        self.relations: list[dict] = []
        self.calls: list[tuple[str, str]] = []
        self.next = 100

    def link(self, kind, number):
        link = {"href": f"/api/v3/{kind}/{number}" if number else None}
        if kind == "versions" and number:
            link["title"] = self.versions[number]["name"]
        if kind == "statuses" and number:
            link["title"] = self.statuses[number]
        return link

    def number(self, link):
        href = (link or {}).get("href")
        return int(href.rsplit("/", 1)[1]) if href else None

    def view(self, package):
        return {"id": package["id"], "subject": package["subject"], "lockVersion": package["lock"],
                **{key: value for key, value in package.items() if key.startswith("customField")},
                "description": {"raw": package["description"]},
                "_links": {
                    **{key: self.link(kind, package[key]) for key, kind in (
                        ("type", "types"), ("parent", "work_packages"),
                        ("priority", "priorities"), ("status", "statuses"), ("project", "projects"))},
                    "author": {"href": "/api/v3/users/9", "title": package.get("author", "somebody")},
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
            if self.tracking:                 # a compulsory field left empty: OpenProject does not save it
                kind = self.types[self.number(links["type"])]
                need = "customField7" if kind in ("Task", "Bug") else "customField8" if kind in ("Epic", "Feature", "User story") else None
                if need and body.get(need) in (None, ""):
                    raise R.ApiError(422, method, path, "can't be blank")
            self.next += 1
            self.packages[self.next] = {
                **{key: value for key, value in body.items() if key.startswith("customField")}, "author": "matrix-tools",
                "id": self.next, "project": pid, "subject": body["subject"], "description": body["description"]["raw"],
                "lock": 0, "type": self.number(links["type"]), "parent": self.number(links.get("parent")),
                "version": self.release_of(links), "priority": self.number(links.get("priority")) or 8,
                "status": self.number(links.get("status")) or 1}
            return self.view(self.packages[self.next])
        if re.match(r"^/work_packages/schemas/\d+-\d+$", path) and self.tracking:
            kind = self.instance[int(path.rsplit("-", 1)[1])]
            field = ({"customField7": {"name": "Belongs to", "required": True}} if kind in ("Task", "Bug") else
                     {"customField8": {"name": "Roadmap ID", "required": True}} if kind in ("Epic", "Feature", "User story") else {})
            return {"subject": {}, "lockVersion": {}, self.release: {}, **field}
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
            package.update({key: value for key, value in body.items() if key.startswith("customField")})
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

    def changed_by_people(self):
        run(self.road, self.server, apply=True)
        story = self.server.by_id("PAY-US-01.01.01")
        story.update(subject="PAY-US-01.01.01 Renamed in the browser", priority=7, status=12)
        self.server.by_id("PAY-F-01.02")["version"] = self.server.by_id("PAY-F-01.01")["version"]   # moved to release 1.0
        return story

    def test_what_people_changed_in_openproject_is_listed_and_left(self):
        story = self.changed_by_people()
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual((again.changes, again.updated, again.differing), ([], 0, ["PAY-US-01.01.01", "PAY-F-01.02"]))
        self.assertIn(f"differs from the file, left as it is: PAY-US-01.01.01 (#{story['id']}): subject, priority", text)
        self.assertIn("differs from the file, left as it is: PAY-F-01.02", text)
        self.assertEqual(story["subject"], "PAY-US-01.01.01 Renamed in the browser")
        self.assertEqual(self.server.versions[self.server.by_id("PAY-F-01.02")["version"]]["name"], "1.0")

    def test_a_file_adds_what_is_new_beside_what_people_changed(self):
        story = self.changed_by_people()
        self.road["versions"].append("2.0")                          # a new release arrives as a file
        self.road["items"].append({"order": 9, "id": "PAY-F-01.03", "type": "Feature", "parent_id": "PAY-EP-01",
                                   "version": "2.0", "subject": "PAY-F-01.03 Report held debits", "priority": "Normal",
                                   "status": "New", "requires": [], "description": "A daily list of held debits."})
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual((again.created, again.updated, len(again.differing)), (1, 0, 2))
        self.assertEqual(self.server.versions[self.server.by_id("PAY-F-01.03")["version"]]["name"], "2.0")
        self.assertEqual(story["subject"], "PAY-US-01.01.01 Renamed in the browser")

    def test_told_to_the_file_wins_for_what_the_roadmap_owns_and_never_for_what_people_own(self):
        story = self.changed_by_people()
        self.road["items"][3]["description"] += " And read the specification twice."
        again, text = run(self.road, self.server, apply=True, take_file=True)
        self.assertEqual((again.updated, again.differing), (3, []))
        self.assertIn(f"PAY-US-01.01.01 (#{story['id']}): subject, priority taken from the file", text)
        self.assertEqual(story["subject"], "PAY-US-01.01.01 Hold a timed-out debit")
        self.assertEqual(story["status"], 12)                        # closed by a person: stays closed
        self.assertEqual(self.server.versions[self.server.by_id("PAY-F-01.02")["version"]]["name"], "1.1")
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

class TiedToTheRoadmap(unittest.TestCase):
    """Where the project has the compulsory fields of planning.tracking."""

    def setUp(self):
        self.server = FakeOpenProject(tracking=True, types=FakeOpenProject.ALL_TYPES)
        self.road = example()

    def by_hand(self, kind, subject, author="dana", **more):
        number = max([*self.server.packages, 900]) + 1
        type_id = next(n for n, name in self.server.types.items() if name == kind)
        self.server.packages[number] = {"id": number, "project": 7, "subject": subject, "description": "", "lock": 0,
                                        "type": type_id, "parent": None, "version": None, "priority": 8, "status": 1,
                                        "author": author, **more}
        return number

    def link(self, apply=True):
        lines = []
        linker = R.Linker(self.server, apply, out=lines.append)
        linker.project("payments")
        return linker, "\n".join(lines)

    def test_the_load_fills_the_fields_so_nothing_it_makes_is_refused(self):
        roadmap, _ = run(self.road, self.server, apply=True)
        self.assertEqual(len(self.server.packages), 8)
        story, task = self.server.by_id("PAY-US-01.01.01"), self.server.by_id("PAY-TK-01.01.01.01")
        self.assertEqual((story["customField8"], task["customField7"]), ("PAY-US-01.01.01", story["id"]))
        self.assertNotIn("customField7", story)
        self.assertEqual(run(self.road, self.server, apply=True)[0].changes, [])

    def test_a_project_that_gets_the_fields_later_has_them_filled_on_the_next_load(self):
        self.server.tracking = False
        run(self.road, self.server, apply=True)
        self.server.tracking = True
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual((again.updated, again.differing), (8, []))     # an empty compulsory field is filled, file wins or not
        self.assertIn("Roadmap ID filled in", text)
        self.assertIn("Belongs to filled in", text)
        self.assertEqual(run(self.road, self.server, apply=True)[0].changes, [])

    def test_an_item_made_in_the_browser_is_found_by_its_field_not_its_subject(self):
        run(self.road, self.server, apply=True)
        epic = self.server.by_id("PAY-EP-01")
        epic["subject"] = "Debits to partners"                         # renamed in the browser, ID kept in the field
        again, text = run(self.road, self.server, apply=True)
        self.assertEqual((again.created, len(self.server.packages)), (0, 8))
        self.assertIn(f"differs from the file, left as it is: PAY-EP-01 (#{epic['id']}): subject", text)

    def test_tasks_and_bugs_are_put_under_the_story_they_name(self):
        run(self.road, self.server, apply=True)
        story = self.server.by_id("PAY-US-01.01.01")["id"]
        bug = self.by_hand("Bug", "Held debit shown as failed", customField7=story)
        task = self.by_hand("Task", "Tidy the retry table", author="lee", customField7=story)
        preview, text = self.link(apply=False)
        self.assertEqual((len(preview.changes), self.server.packages[bug]["parent"]), (2, None))
        self.assertIn(f"would place: #{bug} Bug 'Held debit shown as failed' under #{story}", text)
        done, _ = self.link()
        self.assertEqual((self.server.packages[bug]["parent"], self.server.packages[task]["parent"]), (story, story))
        self.assertEqual(self.link()[0].changes, [])                    # a second run has nothing to place
        # Somebody drags the bug elsewhere: the field still says where it belongs, and it goes back.
        self.server.packages[bug]["parent"] = self.server.by_id("PAY-EP-01")["id"]
        self.assertEqual(self.link()[0].changes, [f"payments: #{bug} under #{story}"])

    def test_what_cannot_be_placed_is_listed_with_who_made_it_and_not_moved(self):
        run(self.road, self.server, apply=True)
        feature = self.server.by_id("PAY-F-01.01")["id"]
        wrong = self.by_hand("Bug", "Wrong home", customField7=feature)
        lost = self.by_hand("Task", "Nowhere", author="pam", customField7=99999)
        empty = self.by_hand("Task", "Older than the field")
        done, text = self.link()
        self.assertEqual(done.changes, [])
        self.assertEqual(len(done.strays), 3)
        self.assertIn(f"cannot place: #{wrong} Bug 'Wrong home', made by dana: Belongs to is {feature}, which is not a user story", text)
        self.assertIn(f"cannot place: #{lost} Task 'Nowhere', made by pam: Belongs to is 99999, which is not a work package of this project", text)
        self.assertIn(f"cannot place: #{empty} Task 'Older than the field', made by dana: names no user story (Belongs to is empty)", text)
        self.assertEqual([self.server.packages[n]["parent"] for n in (wrong, lost, empty)], [None, None, None])
        # A story or an epic made by hand is not this command's business.
        self.by_hand("User story", "A story from the browser", customField8="PAY-US-01.01.02")
        self.assertEqual(len(self.link()[0].strays), 3)

    def test_stories_and_features_are_put_where_their_id_says(self):
        run(self.road, self.server, apply=True)
        feature, epic = self.server.by_id("PAY-F-01.01")["id"], self.server.by_id("PAY-EP-01")["id"]
        story = self.by_hand("User story", "Tell the customer a debit is held", author="pam", customField8="PAY-US-01.01.02")
        new = self.by_hand("Feature", "Report held debits", author="pam", customField8="PAY-F-01.03")
        orphan = self.by_hand("User story", "A story of a feature nobody made", author="pete", customField8="PAY-US-07.02.01")
        self.assertEqual([R.implied_parent(n) for n in ("PAY-US-01.01.02", "PAY-F-01.03", "PAY-EP-01", "PAY-TK-01.01.01.01", "x")],
                         ["PAY-F-01.01", "PAY-EP-01", None, None, None])
        preview, text = self.link(apply=False)
        self.assertIn(f"would place: #{story} User story 'Tell the customer a debit is held' under #{feature} PAY-F-01.01", text)
        self.assertEqual(self.server.packages[story]["parent"], None)
        done, text = self.link()
        self.assertEqual((self.server.packages[story]["parent"], self.server.packages[new]["parent"]), (feature, epic))
        self.assertIn(f"cannot place: #{orphan} User story 'A story of a feature nobody made', made by pete: its ID "
                      "PAY-US-07.02.01 puts it under PAY-F-07.02, which does not exist", text)
        self.assertEqual((len(done.strays), self.server.packages[orphan]["parent"]), (1, None))
        self.assertEqual(self.link()[0].changes, [])
        # The index then has the new story with its place, and only the orphan is left to be said.
        listing, warnings = (lambda i: (i.project("payments"), i.warnings))(R.Index(self.server, out=lambda line: None))
        self.assertEqual(listing["items"]["PAY-US-01.01.02"]["spec"], "docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.02")
        self.assertEqual(len(warnings), 1)

    def test_a_project_without_the_field_is_said_and_left(self):
        self.server.tracking = False
        run(self.road, self.server, apply=True)
        done, text = self.link()
        self.assertIn("no type of this project has the field Belongs to", text)
        self.assertEqual((done.changes, done.strays), ([], []))
        linker = R.Linker(self.server, True, out=lambda line: None)
        linker.project("nowhere")
        self.assertEqual(linker.changes, [])


class TheIndexFromOpenProject(unittest.TestCase):
    """What GitLab holds specifications to is read from OpenProject, however an item got there."""

    def setUp(self):
        self.server = FakeOpenProject(tracking=True, types=FakeOpenProject.ALL_TYPES)
        run(example(), self.server, apply=True)
        self.by_hand = TiedToTheRoadmap.by_hand.__get__(self)

    def index(self):
        lines = []
        index = R.Index(self.server, out=lines.append)
        return index.project("payments"), index.warnings, "\n".join(lines)

    def test_each_roadmap_item_has_its_number_its_place_and_where_its_specification_belongs(self):
        listing, warnings, text = self.index()
        self.assertEqual((listing["project"], len(listing["items"]), warnings), ("payments", 5, []))
        self.assertIn("payments: 5 roadmap item(s): 1 Epic, 2 Feature, 2 User story", text)
        story = self.server.by_id("PAY-US-01.01.01")["id"]
        self.assertEqual(listing["items"]["PAY-US-01.01.01"], {
            "work_item": story, "type": "User story", "parent": "PAY-F-01.01", "version": "1.0",
            "spec": "docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.01"})
        self.assertEqual(listing["items"]["PAY-EP-01"]["spec"], "docs/specs/PAY-EP-01/README.md")
        self.assertNotIn("parent", listing["items"]["PAY-EP-01"])
        self.assertFalse(any(name.startswith("PAY-TK") for name in listing["items"]))      # tasks are work, not roadmap
        # It agrees with what the example roadmap file itself says about where specifications go.
        placed = {item["id"]: item["spec"] for item in example()["items"] if item["type"] != "Task"}
        self.assertEqual({name: entry["spec"] for name, entry in listing["items"].items()}, placed)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "work-items.yaml"
            R.write_index(path, listing)
            self.assertTrue(path.read_text().startswith("# Generated by openproject/roadmap.py from the roadmap in OpenProject"))
            self.assertEqual(yaml.safe_load(path.read_text()), listing)

    def test_an_item_made_or_changed_in_the_browser_is_in_the_index_as_it_now_is(self):
        feature = self.server.by_id("PAY-F-01.01")
        made = self.by_hand("User story", "Tell the customer a debit is held", author="pam",
                            customField8="PAY-US-01.01.02", parent=feature["id"], version=feature["version"])
        self.server.by_id("PAY-F-01.02")["version"] = feature["version"]          # moved to release 1.0 by the product owner
        listing, warnings, _ = self.index()
        self.assertEqual(warnings, [])
        self.assertEqual(listing["items"]["PAY-US-01.01.02"], {
            "work_item": made, "type": "User story", "parent": "PAY-F-01.01", "version": "1.0",
            "spec": "docs/specs/PAY-EP-01/PAY-F-01.01.md#PAY-US-01.01.02"})
        self.assertEqual(listing["items"]["PAY-F-01.02"]["version"], "1.0")

    def test_a_rejected_item_and_what_is_under_it_are_left_out_and_nothing_is_deleted(self):
        before = len(self.server.packages)
        self.server.by_id("PAY-F-01.01")["status"] = 14                 # the product owner drops the feature
        self.server.by_id("PAY-US-01.02.01")["status"] = 12             # a closed story is delivered, not dropped
        listing, warnings, text = self.index()
        self.assertEqual(warnings, [])                                  # its story is not "under nothing"
        self.assertEqual(sorted(listing["items"]), ["PAY-EP-01", "PAY-F-01.02", "PAY-US-01.02.01"])
        feature, story = self.server.by_id("PAY-F-01.01")["id"], self.server.by_id("PAY-US-01.01.01")["id"]
        self.assertEqual(listing["rejected"], {
            "PAY-F-01.01": {"work_item": feature, "type": "Feature"},
            "PAY-US-01.01.01": {"work_item": story, "type": "User story", "under": "PAY-F-01.01"}})
        self.assertIn("payments: 3 roadmap item(s): 1 Epic, 1 Feature, 1 User story; 2 more left out as Rejected", text)
        self.assertEqual(len(self.server.packages), before)
        # The ID stays taken: a new item cannot be given it.
        again = self.by_hand("Feature", "A new feature with the dropped ID", author="pam", customField8="PAY-F-01.01",
                             parent=self.server.by_id("PAY-EP-01")["id"])
        listing, warnings, _ = self.index()
        self.assertIn(f"#{again} Feature", warnings[0])
        self.assertIn("has the roadmap ID PAY-F-01.01, which", warnings[0])
        self.assertNotIn("PAY-F-01.01", listing["items"])
        # Taken back into the roadmap by its status, it is an item again.
        self.server.packages.pop(again)
        self.server.by_id("PAY-F-01.01")["status"] = 1
        listing, _, _ = self.index()
        self.assertNotIn("rejected", listing)
        self.assertEqual(len(listing["items"]), 5)

    def test_what_is_wrong_with_the_roadmap_itself_is_said_with_who_made_it(self):
        feature, epic = self.server.by_id("PAY-F-01.01")["id"], self.server.by_id("PAY-EP-01")["id"]
        twice = self.by_hand("Feature", "A second feature with a used ID", author="pam", customField8="PAY-F-01.01", parent=epic)
        loose = self.by_hand("User story", "A story under nothing", author="dana", customField8="PAY-US-09.01.01")
        high = self.by_hand("User story", "A story hung on the epic", author="pam", customField8="PAY-US-09.01.02", parent=epic)
        blank = self.by_hand("Epic", "An epic without an ID", author="dana")
        listing, warnings, _ = self.index()
        self.assertEqual(len(warnings), 4)
        self.assertIn(f"#{twice} Feature 'A second feature with a used ID', made by pam, has the roadmap ID PAY-F-01.01, "
                      f"which #{feature} already has; the lower number keeps it", warnings)
        self.assertIn(f"#{loose} User story 'A story under nothing', made by dana, is not under a feature of the roadmap "
                      "(it has no parent)", warnings)
        self.assertIn(f"#{high} User story 'A story hung on the epic', made by pam, is not under a feature of the roadmap "
                      f"(it is under #{epic} Epic)", warnings)
        self.assertIn(f"#{blank} Epic 'An epic without an ID', made by dana, has no roadmap ID; it is left out, "
                      "and no specification can be written for it", warnings)
        self.assertEqual(listing["items"]["PAY-F-01.01"]["work_item"], feature)
        self.assertNotIn("spec", listing["items"]["PAY-US-09.01.01"])              # nowhere to put its specification
        with self.assertRaises(R.RoadmapError):
            R.Index(self.server, out=lambda line: None).project("nowhere")

    def test_items_loaded_before_the_field_existed_are_found_by_their_subject(self):
        server = FakeOpenProject()
        run(example(), server, apply=True)
        listing = R.Index(server, out=lambda line: None).project("payments")
        self.assertEqual(len(listing["items"]), 5)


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
                self.assertFalse(index.exists())                               # a preview writes nothing
                self.assertEqual(R.main(["apply", *arguments]), 0)
                self.assertEqual(len(yaml.safe_load(index.read_text())["items"]), 5)
                index.unlink()
                self.assertEqual(R.main(["index", "--config", str(config), "--project", "payments", "--index", str(index)]), 0)
                self.assertEqual(len(yaml.safe_load(index.read_text())["items"]), 5)
                self.assertEqual(R.main(["index", "--config", str(config), "--index", str(index)]), 1)     # two products: say which
                self.assertEqual(R.main(["apply", "--take-file", *arguments]), 0)
                self.assertEqual(R.main(["link", "--config", str(config), "--preview"]), 0)
                self.assertEqual(R.main(["apply", "--config", str(config)]), 1)        # a load needs its roadmap file
                self.assertNotIn("secret-token", index.read_text())
        finally:
            R.Api, R.structure.Local = original, original_local


if __name__ == "__main__":
    unittest.main()
