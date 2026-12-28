#!/usr/bin/env python3
"""A product's roadmap in OpenProject: load it from a file, tie work to it, and list it for GitLab.

    sudo python3 openproject/roadmap.py plan  --config <platform file> --roadmap <roadmap.json>
    sudo python3 openproject/roadmap.py apply --config <platform file> --roadmap <roadmap.json>
    sudo python3 openproject/roadmap.py link  --config <platform file> [--preview]
    sudo python3 openproject/roadmap.py index --config <platform file> --project <product> --index work-items.yaml

**OpenProject is where the roadmap lives.** People keep it there, in the browser. A file is
for bringing many items in at once: a new product, or a new release of one.

`plan` and `apply` load a roadmap file: epics, features, user stories and tasks, each with an
ID of its own (PAY-F-01.02), its parent, its version (release) and what it requires.

  - What OpenProject does not have yet is created: the versions, every missing item as a work
    package of its type under its parent, and the `requires` relations (also to an item of
    another product, once that product's roadmap has been loaded).
  - What already exists is **left as it is**. Where an existing item differs from the file
    (somebody renamed it, moved it to another release), the difference is listed and nothing
    is changed: what people did in the browser is not undone by a file. `--take-file` makes
    the file win for subject, description, type, parent, version and priority, for the
    occasion when that is what is wanted. Status, assignee, dates, progress and comments are
    never touched either way.
  - An item is found again by its roadmap ID (the compulsory field, or the first word of its
    subject), so loading the same file twice creates nothing twice.
  - Nothing is ever deleted. No mail is sent.

Where the project has the compulsory fields of `planning.tracking` (openproject/configure.py),
the load fills them: an epic, feature or user story gets its roadmap ID, a task the number of
the user story it is under. People who create a task or a bug by hand fill "Belongs to"
themselves; OpenProject does not save it otherwise.

`link` puts every task and bug of the products' projects under the user story its "Belongs
to" names, and every user story and feature under the feature and epic its roadmap ID names
(PAY-US-01.01.02 under PAY-F-01.01, under PAY-EP-01). It lists the ones it cannot place (a
number that is no user story of that product, an ID whose feature does not exist), with who
made them, for whoever keeps the board.

`index` writes what GitLab holds specifications to: for every epic, feature and user story of
the product **as OpenProject has it now**, its roadmap ID, the number OpenProject gave it, its
type, parent, version and the file its specification belongs in. Whether an item came from a
file or was made in the browser makes no difference. It also says what is wrong with the
roadmap itself: an ID used twice, an item without one, a story that is not under a feature.
An item with the status Rejected, and everything under it, is left out of the items and listed
under `rejected`: that is how an item is dropped from the roadmap. Nothing is deleted, the
item keeps its number, its ID and its history, and no specification can be written for it.
The index holds no secret. It belongs in the product's repository as
`docs/specs/work-items.yaml`; nobody edits it by hand, it is written again whenever the
roadmap has changed. (`apply --index <file>` writes it straight after a load.)

The project is the one the file names (`openproject_project`), or `--project`. It must exist:
it is made by openproject/configure.py when the product is added to the platform file.

Needs Python 3 and PyYAML, and the access token openproject/configure.py keeps for the tools.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402  (gitlab/configure.py: the shared loader)

_spec = importlib.util.spec_from_file_location("matrix_openproject_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("matrix_openproject_configure", structure)
_spec.loader.exec_module(structure)
DEFAULT_ADMIN, Api, ApiError, PlanningError = structure.DEFAULT_ADMIN, structure.Api, structure.ApiError, structure.PlanningError
ident, read_secret = structure.ident, structure.read_secret
BELONGS_TO, ROADMAP_ID = structure.BELONGS_TO, structure.ROADMAP_ID
REJECTED = "Rejected"       # the status that drops an item from the roadmap (openproject/configure.py)

FORMAT = re.compile(r"^[a-z0-9-]*roadmap/1$")
ITEM_ID = re.compile(r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)+([.-][A-Z0-9]+)*$")
FIELDS = ("id", "type", "subject")


class RoadmapError(PlanningError):
    pass


def load_roadmap(path: Path) -> dict:
    """Read the file and refuse one that could not be loaded as it stands."""
    try:
        road = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RoadmapError(f"{path}: not valid JSON ({exc})") from None
    if not isinstance(road, dict) or not FORMAT.match(str(road.get("format", ""))):
        raise RoadmapError(f"{path}: not a roadmap file (its `format` must end in roadmap/1)")
    items = road.get("items")
    if not isinstance(items, list) or not items:
        raise RoadmapError(f"{path}: no items")
    types, versions = list(road.get("types") or []), [str(v) for v in road.get("versions") or []]
    errors, seen = [], {}
    for position, item in enumerate(items, 1):
        name = item.get("id") or f"item {position}"
        for field in FIELDS:
            if not str(item.get(field) or "").strip():
                errors.append(f"{name}: no {field}")
        if item.get("id"):
            if not ITEM_ID.match(item["id"]):
                errors.append(f"{name}: an ID is capitals, digits, hyphens and dots (PAY-F-01.02)")
            if item["id"] in seen:
                errors.append(f"{name}: the ID is used twice (items {seen[item['id']]} and {position})")
            seen.setdefault(item["id"], position)
            if not str(item.get("subject", "")).startswith(item["id"] + " "):
                errors.append(f"{name}: the subject must start with the ID and a space; that is how the item is found again")
        if item.get("type") and item["type"] not in types:
            errors.append(f"{name}: type {item['type']!r} is not among the file's types ({', '.join(types)})")
        if item.get("version") and str(item["version"]) not in versions:
            errors.append(f"{name}: version {item['version']!r} is not among the file's versions ({', '.join(versions)})")
    for position, item in enumerate(items, 1):
        parent = item.get("parent_id")
        if parent and parent not in seen:
            errors.append(f"{item.get('id')}: its parent {parent} is not in the file")
        elif parent and seen[parent] >= position:
            errors.append(f"{item.get('id')}: its parent {parent} comes after it; parents come first")
        if item.get("id") in (item.get("requires") or []):
            errors.append(f"{item.get('id')}: requires itself")
    if errors:
        raise RoadmapError(f"{path}: {len(errors)} thing(s) wrong\n  " + "\n  ".join(errors[:30])
                           + ("\n  ..." if len(errors) > 30 else ""))
    return road


def description(item: dict) -> str:
    """What the work package says: the item's own text, then the facts the roadmap holds about
    it that OpenProject has no field for. Always built the same way, so it can be compared."""
    text = str(item.get("description") or "").strip()
    facts = [(label, str(item.get(field) or "").strip()) for label, field in (
        ("Specification", "spec"), ("Paths this task may change", "allowed_paths"), ("Component", "component"),
        ("MoSCoW", "moscow"), ("Earlier reference", "legacy_ref"))]
    lines = [f"{label}: {value}" for label, value in facts if value and f"{label}: {value}" not in text]
    return "\n\n".join(part for part in (text, "\n".join(lines)) if part)


def numbers(link) -> list[int]:
    """The numbers a link, or a list of links, points at."""
    links = link if isinstance(link, list) else [link]
    return sorted(n for n in (ident(one) for one in links) if n is not None)


def same_text(a: str | None, b: str | None) -> bool:
    def tidy(text):
        return "\n".join(line.rstrip() for line in (text or "").replace("\r\n", "\n").strip().split("\n"))
    return tidy(a) == tidy(b)


class Roadmap:
    def __init__(self, road: dict, api, apply: bool, project: str | None = None, out=print, local=None,
                 take_file: bool = False):
        self.road, self.api, self.apply, self.out = road, api, apply, out
        self.take_file = take_file               # the file wins over what people changed in the browser
        self.differing: list[str] = []           # existing items that differ from the file and were left
        self.local = local                       # inside the server: for switching on work package types
        self.identifier = project or road.get("openproject_project")
        if not self.identifier:
            raise RoadmapError("the roadmap names no project (`openproject_project`); give --project")
        self.items = road["items"]
        self.ids = {item["id"] for item in self.items}
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.created = self.updated = 0
        self.numbers: dict[str, int] = {}        # item ID -> work package number
        self.project: dict = {}

    def change(self, message: str, show: bool = True) -> None:
        self.changes.append(message)
        if show:
            self.out(f"  {'changed' if self.apply else 'would change'}: {message}")

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        self.out(f"  warning: {message}")

    def href(self, kind: str, number) -> dict:
        return {"href": f"/api/v3/{kind}/{number}"}

    # ------------------------------------------------------------ what OpenProject has

    def read(self) -> None:
        try:
            self.project = self.api.get(f"/projects/{urllib.parse.quote(self.identifier, safe='')}")
        except ApiError as exc:
            if exc.status != 404:
                raise
            raise RoadmapError(f"OpenProject has no project {self.identifier!r}. Add the product to the platform "
                               "file and run openproject/configure.py first; the roadmap goes into that project.") from None
        pid = self.project["id"]
        self.out(f"Roadmap of {self.road.get('product', self.identifier)}: {len(self.items)} item(s) "
                 f"into the project {self.identifier}")
        self.types = {t["name"]: t["id"] for t in self.api.all(f"/projects/{pid}/types")}
        used = sorted({item["type"] for item in self.items})
        off = [name for name in used if name not in self.types]
        if off:
            self.switch_on(off)
        self.priorities = {p["name"]: p["id"] for p in self.api.all("/priorities")}
        self.statuses = {s["name"]: s["id"] for s in self.api.all("/statuses")}
        for field, known in (("priority", self.priorities), ("status", self.statuses)):
            for name in sorted({str(item.get(field)) for item in self.items if item.get(field)} - set(known)):
                self.warn(f"OpenProject has no {field} {name!r}; items that name it get OpenProject's default")
        self.versions = {v["name"]: v["id"] for v in self.api.all(f"/projects/{pid}/versions")}
        # Where a work package keeps its release differs by OpenProject version: one `version`
        # in older ones, a list of `targetVersions` from 17 on. OpenProject drops a field it
        # does not know without a word, so the right one is asked for, not assumed.
        try:
            schema = self.api.get(f"/work_packages/schemas/{pid}-{self.types[used[0]]}")
        except ApiError:
            # The same answer from the form OpenProject fills in before a work package is made; nothing is saved.
            schema = (self.api.post(f"/projects/{pid}/work_packages/form", {}).get("_embedded") or {}).get("schema") or {}
        self.version_field = next((name for name in ("version", "targetVersions") if name in schema), None)
        if self.version_field is None and any(item.get("version") for item in self.items):
            self.warn("this OpenProject has no field for a work package's version; items are loaded without one")
        # The compulsory fields of planning.tracking, where this project has them: per type, the
        # name OpenProject's API gives each (customField7).
        self.fields = {name: field_keys(schema if name == used[0] else
                                        self.schema_of(pid, self.types[name])) for name in used}
        # filters=[] : every work package, the closed ones too (OpenProject shows only open ones otherwise).
        self.existing: dict[str, dict] = {}
        self.strangers: list[dict] = []
        prefix = re.compile(r"^(\S+)\s")
        for package in self.api.all(f"/projects/{pid}/work_packages?filters=%5B%5D"):
            found = prefix.match(package.get("subject") or "")
            name = found.group(1) if found else None
            # Made in the browser, an item carries its ID in the field and maybe not in its subject.
            carried = next((package[key] for key in package if key.startswith("customField")
                            and isinstance(package[key], str) and package[key] in self.ids), None)
            name = carried or name
            if name in self.ids:
                if name in self.existing:
                    self.warn(f"{name} is the first word of two work packages (#{self.existing[name]['id']} and "
                              f"#{package['id']}); the first is used. Rename or delete the other by hand")
                else:
                    self.existing[name] = package
            elif name and ITEM_ID.match(name):
                self.strangers.append(package)
        self.numbers = {name: package["id"] for name, package in self.existing.items()}

    def schema_of(self, pid: int, type_id: int) -> dict:
        try:
            return self.api.get(f"/work_packages/schemas/{pid}-{type_id}")
        except ApiError:
            return {}

    def tracking(self, item: dict) -> dict:
        """The values of the compulsory fields for this item, by the API's name for each field."""
        keys, values = self.fields.get(item["type"]) or {}, {}
        if ROADMAP_ID in keys:
            values[keys[ROADMAP_ID]] = item["id"]
        parent = self.numbers.get(item.get("parent_id") or "")
        if BELONGS_TO in keys and parent:
            values[keys[BELONGS_TO]] = parent
        return values

    def switch_on(self, off: list[str]) -> None:
        """A new project uses only some of OpenProject's work package types. The ones the
        roadmap needs are switched on for this project; a type OpenProject does not have at
        all is for an administrator to make (it needs its own status rules)."""
        everywhere = {t["name"]: t["id"] for t in self.api.all("/types")}
        unknown = [name for name in off if name not in everywhere]
        if unknown:
            raise RoadmapError(f"OpenProject has no work package type {', '.join(unknown)}. An administrator creates "
                               f"{'it' if len(unknown) == 1 else 'them'} (Administration, Work packages, Types), then run "
                               f"this again. OpenProject has: {', '.join(sorted(everywhere))}.")
        self.change(f"project {self.identifier}: switch on the work package type{'s' if len(off) > 1 else ''} {', '.join(off)}")
        if not self.apply:
            self.types.update({name: everywhere[name] for name in off})      # for the rest of the preview
            return
        if self.local is None:
            raise RoadmapError(f"cannot switch on {', '.join(off)} in {self.identifier} from here; do it in the "
                               "project's settings (Work package types), then run this again")
        answer = self.local.server_side({"project_types": {"project": self.identifier, "types": off}})
        self.types = {t["name"]: t["id"] for t in self.api.all(f"/projects/{self.project['id']}/types")}
        still = [name for name in off if name not in self.types]
        if still:
            raise RoadmapError(f"could not switch on {', '.join(still)} in {self.identifier}: "
                               + ("; ".join(answer.get("errors") or []) or "OpenProject gave no reason")
                               + ". Do it in the project's settings (Work package types), then run this again")

    # ------------------------------------------------------------ making it agree

    def ensure_versions(self) -> None:
        for name in [str(v) for v in self.road.get("versions") or []]:
            if name in self.versions:
                continue
            self.change(f"version {name}: create in {self.identifier}")
            if self.apply:
                made = self.api.post("/versions", {"name": name, "_links": {
                    "definingProject": self.href("projects", self.project["id"])}})
                self.versions[name] = made["id"]

    def wanted_links(self, item: dict) -> dict:
        links = {"type": self.href("types", self.types[item["type"]])}
        parent = item.get("parent_id")
        links["parent"] = self.href("work_packages", self.numbers[parent]) if parent and parent in self.numbers \
            else {"href": None}
        version = str(item.get("version") or "")
        release = self.href("versions", self.versions[version]) if version in self.versions else None
        if self.version_field == "targetVersions":
            links["targetVersions"] = [release] if release else []
        elif self.version_field:
            links[self.version_field] = release or {"href": None}
        if item.get("priority") in self.priorities:
            links["priority"] = self.href("priorities", self.priorities[item["priority"]])
        return links

    def ensure_items(self) -> None:
        missing = [item for item in self.items if item["id"] not in self.existing]
        if missing:
            kinds: dict[str, int] = {}
            for item in missing:
                kinds[item["type"]] = kinds.get(item["type"], 0) + 1
            self.out(f"  {'creating' if self.apply else 'would create'} {len(missing)} work package(s): "
                     + ", ".join(f"{count} {kind}" for kind, count in kinds.items()))
        for item in self.items:
            name, package = item["id"], self.existing.get(item["id"])
            text = description(item)
            if package is None:
                self.change(f"{name}: create", show=False)
                self.created += 1
                if not self.apply:
                    continue
                links = {key: link for key, link in self.wanted_links(item).items() if numbers(link)}
                if item.get("status") in self.statuses:
                    links["status"] = self.href("statuses", self.statuses[item["status"]])
                made = self.api.post(f"/projects/{self.project['id']}/work_packages?notify=false", {
                    "subject": item["subject"], "description": {"format": "markdown", "raw": text}, "_links": links,
                    **self.tracking(item)})
                self.numbers[name] = made["id"]
                if self.created % 50 == 0:
                    self.out(f"    {self.created} of {len(missing)} created ...")
                continue
            # It exists. OpenProject is where the roadmap lives: a difference is listed and left,
            # unless this run was told that the file wins. A compulsory field that is still empty
            # is filled either way; that undoes nobody's work.
            have = package.get("_links") or {}
            differs, body = [], {"_links": {}}
            filled, fill = [], {}
            if package.get("subject") != item["subject"]:
                differs.append("subject")
                body["subject"] = item["subject"]
            if not same_text((package.get("description") or {}).get("raw"), text):
                differs.append("description")
                body["description"] = {"format": "markdown", "raw": text}
            parent_planned = bool(item.get("parent_id")) and item["parent_id"] not in self.numbers
            for key, link in self.wanted_links(item).items():
                if key == "parent" and parent_planned:
                    continue                      # its parent is only planned: decided once it exists
                if numbers(have.get(key)) != numbers(link):
                    differs.append("version" if key == self.version_field else key)
                    body["_links"][key] = link
            labels = {key: label for label, key in (self.fields.get(item["type"]) or {}).items()}
            for key, value in self.tracking(item).items():
                if package.get(key) in (None, ""):
                    filled.append(labels[key])
                    fill[key] = value
                elif package.get(key) != value:
                    differs.append(labels[key])
                    body[key] = value
            if differs and not self.take_file:
                self.differing.append(name)
                self.out(f"  differs from the file, left as it is: {name} (#{package['id']}): {', '.join(differs)}")
                differs, body = [], {"_links": {}}
            if not differs and not filled:
                continue
            said = [f"{', '.join(differs)} taken from the file"] if differs else []
            said += [f"{', '.join(filled)} filled in"] if filled else []
            self.change(f"{name} (#{package['id']}): {'; '.join(said)}")
            self.updated += 1
            if self.apply:
                self.api.patch(f"/work_packages/{package['id']}?notify=false",
                               {**body, **fill, "lockVersion": package["lockVersion"]})

    def ensure_relations(self) -> None:
        elsewhere: dict[str, int | None] = {}
        for item in self.items:
            for target in item.get("requires") or []:
                source_number, number = self.numbers.get(item["id"]), self.numbers.get(target)
                if target not in self.ids:
                    if target not in elsewhere:
                        elsewhere[target] = self.find_elsewhere(target)
                    number = elsewhere[target]
                    if number is None:
                        self.warn(f"{item['id']} requires {target}, which is not in OpenProject yet (another product's "
                                  "roadmap?). Run this again once it is")
                        continue
                if source_number is None or number is None:
                    self.change(f"{item['id']} requires {target}")       # one of them is only planned
                    continue
                if self.related(source_number, number):
                    continue
                self.change(f"{item['id']} requires {target}")
                if self.apply:
                    self.api.post(f"/work_packages/{source_number}/relations", {
                        "type": "requires", "_links": {"to": self.href("work_packages", number)}})

    def related(self, source: int, target: int) -> bool:
        for relation in self.api.all(f"/work_packages/{source}/relations"):
            links = relation.get("_links") or {}
            ends = (ident(links.get("from")), ident(links.get("to")))
            kind = relation.get("type")
            if (kind == "requires" and ends == (source, target)) or (kind == "required" and ends == (target, source)):
                return True
        return False

    def find_elsewhere(self, name: str) -> int | None:
        """An item of another product: the work package, in any project, whose subject starts with the ID."""
        filters = json.dumps([{"subject": {"operator": "~", "values": [name]}}])
        for package in self.api.all("/work_packages?filters=" + urllib.parse.quote(filters)):
            if (package.get("subject") or "").startswith(name + " "):
                return package["id"]
        return None

    def run(self) -> None:
        self.read()
        self.ensure_versions()
        self.ensure_items()
        self.ensure_relations()
        for package in self.strangers:
            self.warn(f"#{package['id']} {package.get('subject', '')[:60]!r} looks like a roadmap item but is not in "
                      "the file; left as it is. If it was dropped from the roadmap, give it the status "
                      f"{REJECTED} in OpenProject: the index then leaves it out, and nothing is deleted")

def field_keys(schema: dict) -> dict[str, str]:
    """{"Belongs to": "customField7", ...} for the tracking fields a type has."""
    return {entry["name"]: key for key, entry in schema.items()
            if key.startswith("customField") and isinstance(entry, dict) and entry.get("name") in (BELONGS_TO, ROADMAP_ID)}


def implied_parent(name: str) -> str | None:
    """PAY-US-01.01.02 belongs under PAY-F-01.01, and PAY-F-01.01 under PAY-EP-01."""
    found = re.match(r"^([A-Z][A-Z0-9]*)-(US|F)-([0-9]+(?:[.][0-9]+)*)[.][0-9]+$", name or "")
    return f"{found.group(1)}-{'F' if found.group(2) == 'US' else 'EP'}-{found.group(3)}" if found else None


class Linker:
    """Puts work where it belongs: tasks and bugs under the user story their "Belongs to"
    names, user stories and features under the feature and epic their roadmap ID names.

    OpenProject cannot make a parent compulsory, so the people who create a task or a bug
    name the story in a compulsory field, and whoever creates a roadmap item gives it its ID;
    this sets the parent from them. What it cannot place is listed with who made it; nothing
    is moved on a guess, and nothing is deleted."""

    def __init__(self, api, apply: bool, out=print):
        self.api, self.apply, self.out = api, apply, out
        self.changes: list[str] = []
        self.strays: list[str] = []

    def project(self, identifier: str) -> None:
        try:
            project = self.api.get(f"/projects/{urllib.parse.quote(identifier, safe='')}")
        except ApiError as exc:
            if exc.status != 404:
                raise
            self.out(f"{identifier}: no such project in OpenProject; skipped")
            return
        pid = project["id"]
        types = {t["id"]: t["name"] for t in self.api.all(f"/projects/{pid}/types")}
        keys = {}
        for type_id, name in types.items():
            try:
                found = field_keys(self.api.get(f"/work_packages/schemas/{pid}-{type_id}"))
            except ApiError:
                found = {}
            if BELONGS_TO in found:
                keys[type_id] = found[BELONGS_TO]
        self.out(f"{identifier}")
        packages = {p["id"]: p for p in self.api.all(f"/projects/{pid}/work_packages?filters=%5B%5D")}
        self.roadmap_items(identifier, pid, types, packages)
        if not keys:
            self.out(f"  no type of this project has the field {BELONGS_TO} (planning.tracking in the platform file)")
            return
        for number, package in sorted(packages.items()):
            links = package.get("_links") or {}
            key = keys.get(ident(links.get("type")))
            if key is None:
                continue
            kind = types.get(ident(links.get("type")), "?")
            label = f"#{number} {kind} {(package.get('subject') or '')[:50]!r}"
            parent, named = ident(links.get("parent")), package.get(key)
            target = packages.get(named) if isinstance(named, int) else None
            story = target is not None and types.get(ident((target.get("_links") or {}).get("type"))) == "User story"
            if not story:
                by = (links.get("author") or {}).get("title") or "somebody"
                why = (f"names no user story ({BELONGS_TO} is empty)" if named in (None, "") else
                       f"{BELONGS_TO} is {named}, which is " + ("not a work package of this project" if target is None
                                                              else "not a user story"))
                self.strays.append(f"{identifier}: {label}, made by {by}, {why}")
                self.out(f"  cannot place: {label}, made by {by}: {why}")
                continue
            if parent == named:
                continue
            self.changes.append(f"{identifier}: #{number} under #{named}")
            self.out(f"  {'placed' if self.apply else 'would place'}: {label} under #{named} {(target.get('subject') or '')[:40]!r}")
            if self.apply:
                self.api.patch(f"/work_packages/{number}?notify=false", {
                    "lockVersion": package["lockVersion"], "_links": {"parent": {"href": f"/api/v3/work_packages/{named}"}}})


LEVELS = {"Epic": None, "Feature": "Epic", "User story": "Feature"}     # a roadmap item's type: what it must be under
SUBJECT_ID = re.compile(r"^([A-Z][A-Z0-9]*-(?:EP|F|US)-[0-9]+(?:[.][0-9]+)*)\s")


class Index:
    """The roadmap as OpenProject has it now, as the list GitLab holds specifications to."""

    def __init__(self, api, out=print):
        self.api, self.out = api, out
        self.warnings: list[str] = []

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        self.out(f"  warning: {message}")

    def project(self, identifier: str) -> dict:
        try:
            project = self.api.get(f"/projects/{urllib.parse.quote(identifier, safe='')}")
        except ApiError as exc:
            if exc.status != 404:
                raise
            raise RoadmapError(f"OpenProject has no project {identifier!r}") from None
        pid = project["id"]
        types = {t["id"]: t["name"] for t in self.api.all(f"/projects/{pid}/types")}
        keys = {}
        for type_id, name in types.items():
            if name in LEVELS:
                try:
                    keys[type_id] = field_keys(self.api.get(f"/work_packages/schemas/{pid}-{type_id}")).get(ROADMAP_ID)
                except ApiError:
                    keys[type_id] = None
        packages = {p["id"]: p for p in self.api.all(f"/projects/{pid}/work_packages?filters=%5B%5D")}

        def kind(package) -> str | None:
            return types.get(ident((package.get("_links") or {}).get("type")))

        def label(package) -> str:
            by = ((package.get("_links") or {}).get("author") or {}).get("title") or "somebody"
            return f"#{package['id']} {kind(package)} {(package.get('subject') or '')[:50]!r}, made by {by}"

        named: dict[int, str] = {}
        for number, package in sorted(packages.items()):
            if kind(package) not in LEVELS:
                continue
            key = keys.get(ident(package["_links"].get("type")))
            name = package.get(key) if key else None
            if not name:
                found = SUBJECT_ID.match(package.get("subject") or "")
                name = found.group(1) if found else None
            if not name:
                self.warn(f"{label(package)}, has no roadmap ID; it is left out, and no specification can be written for it")
                continue
            first = next((n for n, taken in named.items() if taken == name), None)
            if first is not None:
                self.warn(f"{label(package)}, has the roadmap ID {name}, which #{first} already has; the lower number keeps it")
                continue
            named[number] = name
        # Dropped from the roadmap: an item with the status Rejected, and whatever is under it.
        # It keeps its ID (nobody else may take it) and is listed apart from the items.
        def dropped_by(number: int) -> str | None:
            seen = set()
            while number in packages and number not in seen:
                seen.add(number)
                links = packages[number].get("_links") or {}
                if ((links.get("status") or {}).get("title") or "").strip().lower() == REJECTED.lower() and number in named:
                    return named[number]
                number = ident(links.get("parent"))
            return None

        items, rejected = {}, {}
        for number, name in named.items():
            package = packages[number]
            links, mine = package.get("_links") or {}, kind(package)
            entry: dict = {"work_item": number, "type": mine}
            cause = dropped_by(number)
            if cause is not None:
                rejected[name] = entry if cause == name else {**entry, "under": cause}
                continue
            parent = packages.get(ident(links.get("parent")))
            above = LEVELS[mine]
            if above is None and parent is not None:
                self.warn(f"{label(package)}, is under #{parent['id']}; an epic stands on its own")
            elif above is not None and (parent is None or kind(parent) != above or parent["id"] not in named):
                self.warn(f"{label(package)}, is not under {'an' if above == 'Epic' else 'a'} {above.lower()} of the roadmap"
                          + (f" (it is under #{parent['id']} {kind(parent)})" if parent is not None else " (it has no parent)"))
            if parent is not None and parent["id"] in named:
                entry["parent"] = named[parent["id"]]
            version = links.get("targetVersions") or links.get("version")
            version = (version[0] if version else None) if isinstance(version, list) else version
            if isinstance(version, dict) and version.get("title"):
                entry["version"] = str(version["title"])
            # Where its specification belongs, by the form of docs/specs/README.md.
            if mine == "Epic":
                entry["spec"] = f"docs/specs/{name}/README.md"
            elif mine == "Feature" and "parent" in entry:
                entry["spec"] = f"docs/specs/{entry['parent']}/{name}.md"
            items[name] = entry
        for name, entry in items.items():
            feature = items.get(entry.get("parent") or "")
            if entry["type"] == "User story" and feature and feature.get("spec"):
                entry["spec"] = f"{feature['spec']}#{name}"
        self.out(f"{identifier}: {len(items)} roadmap item(s): " + ", ".join(
            f"{sum(1 for e in items.values() if e['type'] == level)} {level}" for level in LEVELS)
            + (f"; {len(rejected)} more left out as {REJECTED}" if rejected else ""))
        index = {"product": project.get("name") or identifier, "project": identifier, "items": items}
        if rejected:
            index["rejected"] = rejected
        return index


def _roadmap_items(self, identifier: str, pid: int, types: dict, packages: dict) -> None:
    """User stories under their feature, features under their epic, by what their ID says."""
    keys = {}
    for type_id, name in types.items():
        if name in LEVELS:
            try:
                keys[type_id] = field_keys(self.api.get(f"/work_packages/schemas/{pid}-{type_id}")).get(ROADMAP_ID)
            except ApiError:
                keys[type_id] = None
    named: dict[str, int] = {}
    for number, package in sorted(packages.items()):
        type_id = ident((package.get("_links") or {}).get("type"))
        if types.get(type_id) not in LEVELS:
            continue
        name = package.get(keys.get(type_id) or "") or None
        if not name:
            found = SUBJECT_ID.match(package.get("subject") or "")
            name = found.group(1) if found else None
        if name:
            named.setdefault(name, number)
    for name, number in sorted(named.items(), key=lambda item: item[1]):
        above = implied_parent(name)
        if above is None:
            continue                               # an epic stands on its own
        package = packages[number]
        links = package.get("_links") or {}
        kind = types.get(ident(links.get("type")), "?")
        label = f"#{number} {kind} {(package.get('subject') or '')[:50]!r}"
        target = named.get(above)
        if target is None:
            by = (links.get("author") or {}).get("title") or "somebody"
            self.strays.append(f"{identifier}: {label}, made by {by}, its ID {name} puts it under {above}, which does not exist")
            self.out(f"  cannot place: {label}, made by {by}: its ID {name} puts it under {above}, which does not exist")
            continue
        if ident(links.get("parent")) == target:
            continue
        self.changes.append(f"{identifier}: #{number} under #{target}")
        self.out(f"  {'placed' if self.apply else 'would place'}: {label} under #{target} {above}")
        if self.apply:
            self.api.patch(f"/work_packages/{number}?notify=false", {
                "lockVersion": package["lockVersion"], "_links": {"parent": {"href": f"/api/v3/work_packages/{target}"}}})


Linker.roadmap_items = _roadmap_items


def write_index(path: Path, index: dict) -> None:
    head = ("# Generated by openproject/roadmap.py from the roadmap in OpenProject. Do not edit by hand:\n"
            "# change the roadmap in OpenProject and write this file again.\n"
            "# For each epic, feature and user story: its work package number in this OpenProject, and\n"
            "# where it stands. The numbers differ between installations; the IDs do not.\n"
            "# `rejected` lists the items dropped from the roadmap (status Rejected, or under such an\n"
            "# item): they keep their IDs, and no specification is written for them.\n")
    path.write_text(head + yaml.safe_dump(index, sort_keys=False, width=200), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply", "link", "index"])
    parser.add_argument("--take-file", action="store_true",
                        help="plan, apply: where an existing item differs from the file, the file wins")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--roadmap", type=Path, help="the roadmap file (plan, apply)")
    parser.add_argument("--preview", action="store_true", help="link: show what would be placed, and place nothing")
    parser.add_argument("--project", help="the OpenProject project, if not the one the roadmap names")
    parser.add_argument("--index", type=Path, help="write the list of IDs and work package numbers here")
    args = parser.parse_args(argv)
    apply = args.command == "apply"
    try:
        cfg = load_config(args.config)
        plan = cfg.get("planning")
        if not plan:
            raise ConfigError("the file has no `planning` section; see gitlab/platform.example.yml")
        admin = {**DEFAULT_ADMIN, **(plan.get("admin") or {})}
        token = os.environ.get("OPENPROJECT_TOKEN") or read_secret(Path(admin["token_file"]))
        if not token:
            raise RoadmapError(f"no access token in {admin['token_file']}; run openproject/configure.py apply first")
        if args.command == "link":
            linker = Linker(Api(plan.get("url", "http://localhost:8085"), token), not args.preview)
            for product in [args.project] if args.project else sorted(cfg.get("products") or {}):
                linker.project(product)
            print(f"\n{len(linker.changes)} {'to place' if args.preview else 'placed'} where they belong, "
                  f"{len(linker.strays)} that cannot be placed.")
            return 0
        api = Api(plan.get("url", "http://localhost:8085"), token)
        if args.command == "index":
            products = sorted(cfg.get("products") or {})
            product = args.project or (products[0] if len(products) == 1 else None)
            if not product or not args.index:
                raise RoadmapError("index needs --project <product> and --index <file>"
                                   + (f" (products: {', '.join(products)})" if products else ""))
            index = Index(api)
            listing = index.project(product)
            write_index(args.index, listing)
            print(f"\nIndex of {len(listing['items'])} item(s) written to {args.index}, {len(index.warnings)} warning(s).")
            return 0
        if not args.roadmap:
            raise RoadmapError("plan and apply need --roadmap <file>")
        road = load_roadmap(args.roadmap)
        roadmap = Roadmap(road, api, apply, args.project, take_file=args.take_file,
                          local=structure.Local(plan["run"] if "run" in plan else structure.DEFAULT_RUN))
        roadmap.run()
        if args.index and apply:
            listing = Index(api).project(roadmap.identifier)
            write_index(args.index, listing)
            print(f"\nIndex of {len(listing['items'])} item(s) written to {args.index}")
        elif args.index:
            print("\nNo index written by a preview.")
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (PlanningError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    done = "created" if apply else "to create"
    print(f"\n{roadmap.created} {done}, {roadmap.updated} {'updated' if apply else 'to update'}, "
          f"{len(roadmap.changes) - roadmap.created - roadmap.updated} other change(s), "
          f"{len(roadmap.differing)} that differ from the file and {'were' if apply else 'are'} left, "
          f"{len(roadmap.warnings)} warning(s).")
    if roadmap.differing and not args.take_file:
        print("OpenProject is where the roadmap lives. To make the file win for the items that differ, run again with --take-file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
