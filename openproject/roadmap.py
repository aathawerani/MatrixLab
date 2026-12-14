#!/usr/bin/env python3
"""Load a product's roadmap into its OpenProject project, and keep it loaded.

    sudo python3 openproject/roadmap.py plan  --config <platform file> --roadmap <roadmap.json>
    sudo python3 openproject/roadmap.py apply --config <platform file> --roadmap <roadmap.json> --index work-items.yaml

A roadmap is one JSON file: epics, features, user stories and tasks, each with an ID of its
own (PAY-F-01.02), its parent, its version (release) and what it requires. `plan` shows what
would change and changes nothing. `apply` makes OpenProject agree with the file:

  - the versions the file names are created in the project;
  - every item becomes a work package of its type, under its parent, in its version. Its ID
    is the first word of the subject, and that is how the item is found again: running the
    same file twice creates nothing twice;
  - an item that already exists is brought back to the file in subject, description, type,
    parent, version and priority. What people do in OpenProject is theirs and is never
    touched: status, assignee, dates, progress, comments;
  - `requires` becomes OpenProject's relation of that name, also to an item of another
    product, once that product's roadmap has been loaded;
  - nothing is ever deleted. A work package whose ID is no longer in the file is reported.

`--index` writes the list every later step works from: for each ID, the number OpenProject
gave it, with its type, parent, version and the specification the roadmap assigns it to. The
numbers differ from one OpenProject to the next, the IDs do not. The index holds no secret; it
belongs in the product's repository (docs/specs/work-items.yaml), where the specification
check reads it.

The project is the one the file names (`openproject_project`), or `--project`. It must exist:
it is made by openproject/configure.py when the product is added to the platform file. A new
project uses only some of OpenProject's work package types; the ones the file needs (Epic,
Feature, User story) are switched on for it.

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
    def __init__(self, road: dict, api, apply: bool, project: str | None = None, out=print, local=None):
        self.road, self.api, self.apply, self.out = road, api, apply, out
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
        # filters=[] : every work package, the closed ones too (OpenProject shows only open ones otherwise).
        self.existing: dict[str, dict] = {}
        self.strangers: list[dict] = []
        prefix = re.compile(r"^(\S+)\s")
        for package in self.api.all(f"/projects/{pid}/work_packages?filters=%5B%5D"):
            found = prefix.match(package.get("subject") or "")
            name = found.group(1) if found else None
            if name in self.ids:
                if name in self.existing:
                    self.warn(f"{name} is the first word of two work packages (#{self.existing[name]['id']} and "
                              f"#{package['id']}); the first is used. Rename or delete the other by hand")
                else:
                    self.existing[name] = package
            elif name and ITEM_ID.match(name):
                self.strangers.append(package)
        self.numbers = {name: package["id"] for name, package in self.existing.items()}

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
                    "subject": item["subject"], "description": {"format": "markdown", "raw": text}, "_links": links})
                self.numbers[name] = made["id"]
                if self.created % 50 == 0:
                    self.out(f"    {self.created} of {len(missing)} created ...")
                continue
            # It exists: what the roadmap owns is brought back to the file; the rest is left alone.
            have = package.get("_links") or {}
            differs, body = [], {"_links": {}}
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
            if not differs:
                continue
            self.change(f"{name} (#{package['id']}): {', '.join(differs)} back to the roadmap")
            self.updated += 1
            if self.apply:
                body["lockVersion"] = package["lockVersion"]
                self.api.patch(f"/work_packages/{package['id']}?notify=false", body)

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
                      "the file; left as it is")

    # ------------------------------------------------------------ the index

    def index(self) -> dict:
        """ID -> the number OpenProject gave it, and where the roadmap places it."""
        items = {}
        for item in self.items:
            if item["id"] not in self.numbers:
                continue
            entry = {"work_item": self.numbers[item["id"]], "type": item["type"]}
            for key, field in (("parent", "parent_id"), ("version", "version"), ("spec", "spec")):
                if item.get(field):
                    entry[key] = str(item[field])
            items[item["id"]] = entry
        return {"product": self.road.get("product", self.identifier), "project": self.identifier, "items": items}


def write_index(path: Path, index: dict) -> None:
    head = ("# Generated by openproject/roadmap.py from the roadmap. Do not edit by hand.\n"
            "# For each roadmap item: the work package number in this OpenProject, and where the\n"
            "# roadmap places the item. The numbers differ between installations; the IDs do not.\n")
    path.write_text(head + yaml.safe_dump(index, sort_keys=False, width=200), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply"])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--roadmap", required=True, type=Path)
    parser.add_argument("--project", help="the OpenProject project, if not the one the roadmap names")
    parser.add_argument("--index", type=Path, help="write the list of IDs and work package numbers here")
    args = parser.parse_args(argv)
    apply = args.command == "apply"
    try:
        cfg = load_config(args.config)
        plan = cfg.get("planning")
        if not plan:
            raise ConfigError("the file has no `planning` section; see gitlab/platform.example.yml")
        road = load_roadmap(args.roadmap)
        admin = {**DEFAULT_ADMIN, **(plan.get("admin") or {})}
        token = os.environ.get("OPENPROJECT_TOKEN") or read_secret(Path(admin["token_file"]))
        if not token:
            raise RoadmapError(f"no access token in {admin['token_file']}; run openproject/configure.py apply first")
        roadmap = Roadmap(road, Api(plan.get("url", "http://localhost:8085"), token), apply, args.project,
                          local=structure.Local(plan["run"] if "run" in plan else structure.DEFAULT_RUN))
        roadmap.run()
        complete = len(roadmap.numbers) == len(roadmap.items)
        if args.index and complete:
            write_index(args.index, roadmap.index())
            print(f"\nIndex of {len(roadmap.numbers)} item(s) written to {args.index}")
        elif args.index:
            print(f"\nNo index written: {len(roadmap.items) - len(roadmap.numbers)} item(s) have no work package yet.")
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (PlanningError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    done = "created" if apply else "to create"
    print(f"\n{roadmap.created} {done}, {roadmap.updated} {'brought back' if apply else 'to bring back'} to the roadmap, "
          f"{len(roadmap.changes) - roadmap.created - roadmap.updated} other change(s), {len(roadmap.warnings)} warning(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
