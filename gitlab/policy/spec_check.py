#!/usr/bin/env python3
"""Specification checks, run by the central pipeline on every merge request.

    python3 spec_check.py        inside a merge request pipeline, in a checkout of the repository
    python3 spec_check.py --all <folder> [--roadmap <roadmap.json>] [--review] [--agents <AGENTS.md>]
                                 anywhere, with no GitLab: every specification under
                                 <folder>/docs/specs is judged as if it were new. For whoever
                                 writes specifications, before they are handed over.
                                 --roadmap  the roadmap file, while it is not loaded yet and
                                            there is no index: the specifications are held to
                                            its items, and work package numbers are not asked for
                                 --review   every rule must have a complete review record
                                 --agents   the platform's AGENTS.md (gitlab/skeleton/AGENTS.md), to
                                            compare the product's with, above "This product"
                                 What the repository standard still asks for (decision records,
                                 fitness functions, the module table and the data model, README
                                 and AGENTS.md) is listed under "Before this can be accepted" and
                                 fails nothing here: proposed work can be handed over with it.

Specifications live in `docs/specs/` and are written at three levels:

    root/<ID>-<name>.md      what holds for the whole product; carries the invariants
    <EPIC>/README.md         a module of the product: its value, its conditions, its features
    <EPIC>/<FEATURE>.md      one feature: its user stories, their acceptance tests, its rules

The unit is the rule, not the file. Every rule and invariant has an ID of its own and says
where its force comes from (`authority`), why it exists (`origin`), who decides when it
meets another rule (`decisionOwner`) and what proves it (`validatedBy`).

This job reads every specification the merge request adds or changes and says, by name,
what is missing or does not fit:

  - the facts each file and each rule must carry;
  - the roadmap: a feature and each of its user stories name their work package, and
    `docs/specs/work-items.yaml` (written by openproject/roadmap.py) must agree that the
    number is that item's and that the story belongs to that feature;
  - the relations between rules: one replaces another only by naming it, what a rule relies
    on is in force, links do not run in circles, every acceptance test a rule names exists;
  - a customer's delta changes only what a rule lets vary;
  - the product's glossary (`docs/specs/glossary.yaml`), when the merge request changes it:
    every term has a meaning, no term is defined twice, and a word to avoid points at one
    term only.

Anything missing fails the job, so the merge request cannot merge. Things only an owner can
judge are listed as notes. A merge request that breaks a specification it does not itself
touch (it removes an acceptance test a rule relies on) is refused as well.

Where the platform asks for it (`policy.review_record`), a rule that the merge request adds
or changes must be covered by a review record: `<specification>.review.yaml` beside the file,
with an entry added in the same merge request that names two reviewers, one who looked for
gaps and one who looked for contradictions, and for every finding a concrete situation and
what the rule's decision owner decided. The reviews are done outside the pipeline; this job
checks that the record is there and complete, not that the review was good.

A rule whose statement uses a word the glossary says to avoid gets a note naming the term to
use. It is a note and not a refusal: a word search cannot tell "client" the customer from
"client certificate".

Whether two rules contradict each other in what they say is not decided here.

The job cannot be edited from a product repository: the pipeline that runs it lives in the
platform's policy project. Which files changed is asked from GitLab with the job's own token.

Needs Python 3 and PyYAML.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

SPEC_DIR, DELTA_DIR = "docs/specs/", "customer/specs/deltas/"
INDEX, DECISIONS, SUPERSEDED = "docs/specs/work-items.yaml", "docs/decisions.md", "docs/adr/SUPERSEDED.md"
GLOSSARY = "docs/specs/glossary.yaml"
GLOSSARY_KEYS = ("term", "means", "avoid", "see")
REVIEW_SUFFIX = ".review.yaml"
BRIEFS = ("gaps", "contradictions")          # what each of the two reviewers looked for
DECISIONS_ON_A_FINDING = ("changed", "dismissed")
ADR_DIR, FITNESS_DIR, README, AGENTS = "docs/adr/", "docs/fitness/", "README.md", "AGENTS.md"
REPOSITORY = "the repository"            # what is asked of the repository as a whole, not of one file
EXAMPLES = {"specification": SPEC_DIR + "SPEC-000-example.md", "decision record": ADR_DIR + "ADR-000-example.md",
            "fitness function": FITNESS_DIR + "FF-000-example.md"}
ADR_ID = re.compile(r"\b[A-Z][A-Z0-9]*-ADR-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
FF_ID = re.compile(r"\bFF-(\d+)\b")
ADR_STATUSES = ("proposed", "accepted", "superseded")
ADR_FACTS = {"id": "the record's ID (<PRODUCT>-ADR-<number>)", "title": "what was decided, in a few words",
             "status": "one of " + ", ".join(ADR_STATUSES), "date": "the day it was decided",
             "decisionOwner": "the team or person who decides"}
ADR_LINKS = ("supersedes", "narrows")      # present on every record, empty when it replaces and limits nothing
ADR_SECTIONS = ("Context", "Decision", "Rejected", "Consequences")
COMPONENTS = ("backend", "worker", "web", "mobile", "adapter", "shared", "database")
VAGUE_MODULES = ("core", "service", "common", "app")
DATA_MODEL = "data-model"                  # the fact `holds: data-model` on the root specification that is the data model
DOCS_TOP = ("decisions.md", "specs", "adr", "fitness", "architecture", "support", "guides")
README_HEADINGS = ("What it is", "This release", "Where to start")
GITLAB_README = "To make it easy for you to get started with GitLab"
PRODUCT_PART = "## This product"
NEVER_A_RECORD = "never a record"          # a row of SUPERSEDED.md that names something that was never a record here
FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)\Z", re.S)
YAML_BLOCK = re.compile(r"^```ya?ml[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
STORY = re.compile(r"^###[ \t]+([A-Z][A-Z0-9]*-US-[\d.]+)\b(.*)$", re.M)
HEADING = re.compile(r"^#{1,3}[ \t]+\S", re.M)
TEST = re.compile(r"^\*\*([A-Z][A-Z0-9]*-AT-\d+)\*\*", re.M)
WORK_ITEM = re.compile(r"\bOP#(\d+)\b")
MARKER = re.compile(r"\[NEEDS CLARIFICATION\b([^\]]*)\]")
DECISION = re.compile(r"\bD-\d+\b")
ID = re.compile(r"^[A-Z][A-Z0-9]*-(EP|F|US|FR|INV|AT|GR|QA|ROOT|ADR|DELTA|CON)-[A-Z0-9.-]+$")
OBLIGATION = re.compile(r"\bMUST(?: NOT)?\b|\bMAY\b")

KINDS = {"root": "ROOT", "epic": "EP", "feature": "F", "delta": "DELTA"}
STATUSES = ("proposed", "accepted", "superseded", "retired")
IN_FORCE = ("proposed", "accepted")
# Highest first: when two rules meet in one transaction, the higher authority wins.
AUTHORITIES = ("regulation", "scheme", "contract", "product-invariant", "product-default", "customer")
FIXED = ("regulation", "product-invariant")        # a customer's delta never changes these unless they say how
UNASSIGNED = "unassigned"

FILE_FACTS = {
    "id": "its ID, the same as in the file's name",
    "title": "one line saying what it is about",
    "type": "one of " + ", ".join(KINDS),
    "status": "one of " + ", ".join(STATUSES),
    "decisionOwner": f"who decides: a team or a username ({UNASSIGNED} only while it is proposed)",
}
FEATURE_FACTS = {"partOf": "the epic it belongs to", "release": "the release it is planned for"}
DELTA_FACTS = {"customer": "which customer the delta is for", "release": "the product release it is a delta to"}
RULE_FACTS = {
    "id": "its ID (PAY-FR-0012)",
    "statement": "the rule, with MUST, MUST NOT or MAY",
    "status": "one of " + ", ".join(STATUSES),
    "partOf": "the feature it belongs to",
    "authority": "where its force comes from, one of " + ", ".join(AUTHORITIES),
    "origin": "why it exists: a regulation clause, a decision record, an agreement",
    "decisionOwner": f"who decides when it meets another rule ({UNASSIGNED} only while it is proposed)",
    "scope": "product, or something narrower such as a channel",
    "validatedBy": "the acceptance tests, invariants or fitness rules that prove it",
}
INVARIANT_FACTS = {key: RULE_FACTS[key] for key in ("id", "statement", "authority", "origin", "validatedBy")}
RULE_OPTIONAL = ("dependsOn", "supersedes", "conflictsWith", "variesBy", "implementedBy")
# Wording that no test can fail. Reported, not refused: a person decides whether it matters.
VAGUE = ("appropriate", "as needed", "as required", "easy", "easily", "efficient", "etc", "fast", "flexible",
         "intuitive", "quickly", "reasonable", "robust", "seamless", "simple", "user-friendly", "where possible")


def filled(value) -> bool:
    return value not in (None, "", [], {}) and not (isinstance(value, str) and not value.strip())


def as_list(value) -> list:
    return value if isinstance(value, list) else ([] if value is None else [value])


def whole_words(words) -> re.Pattern | None:
    """Finds any of the words as whole words, whatever the case and the spacing inside them."""
    parts = [r"\s+".join(re.escape(part) for part in str(word).split()) for word in words if str(word).split()]
    return re.compile(r"(?<![\w-])(?:" + "|".join(sorted(parts, key=len, reverse=True)) + r")(?![\w-])", re.I) if parts else None


def same(word) -> str:
    return " ".join(str(word).lower().split())


def read_glossary(text: str | None) -> tuple[list[dict], dict[str, str], list[str]]:
    """The product's words: (terms, {word to avoid: the term to use}, what is wrong with the file).
    A glossary entry is `term`, `means`, and optionally `avoid` and `see`, both lists."""
    if text is None:
        return [], {}, []
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [], {}, [f"is not readable YAML ({str(exc).splitlines()[0]})"]
    entries = data.get("terms") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [], {}, ["has no list of terms; it starts with `terms:` and one entry per term (docs/specs/README.md)"]
    wrong: list[str] = []
    terms: list[dict] = []
    known: dict[str, str] = {}
    for number, entry in enumerate(entries, 1):
        name = entry.get("term") if isinstance(entry, dict) else None
        if not (isinstance(name, str) and name.strip()):
            wrong.append(f"entry {number}: has no term")
            continue
        name = " ".join(name.split())
        label = f"{name}: "
        if same(name) in known:
            wrong.append(f"{label}is defined twice; one meaning for one term")
            continue
        known[same(name)] = name
        if not (isinstance(entry.get("means"), str) and entry["means"].strip()):
            wrong.append(f"{label}means: what the term means, in a sentence")
        extra = sorted(set(entry) - set(GLOSSARY_KEYS))
        if extra:
            wrong.append(f"{label}has {', '.join(extra)}; an entry is {', '.join(GLOSSARY_KEYS)}")
        for field in ("avoid", "see"):
            value = entry.get(field)
            if value is not None and not (isinstance(value, list) and all(isinstance(w, str) and w.strip() for w in value)):
                wrong.append(f"{label}{field}: is a list of words")
                entry = {**entry, field: []}
        terms.append({"term": name, "means": " ".join(str(entry.get("means") or "").split()),
                      "avoid": [" ".join(w.split()) for w in entry.get("avoid") or []],
                      "see": [" ".join(w.split()) for w in entry.get("see") or []]})
    avoid: dict[str, str] = {}
    for entry in terms:
        label = f"{entry['term']}: "
        for word in entry["avoid"]:
            if same(word) in known:
                wrong.append(f"{label}avoid: {word!r} is itself a term of the glossary; a word is used or avoided, not both")
            elif same(word) in avoid and avoid[same(word)] != entry["term"]:
                wrong.append(f"{label}avoid: {word!r} is already to be avoided for {avoid[same(word)]!r}; "
                             "a reader must be told one term to use")
            else:
                avoid[same(word)] = entry["term"]
        for other in entry["see"]:
            if same(other) not in known:
                wrong.append(f"{label}see: {other!r} is not a term of the glossary")
    return terms, avoid, wrong


def is_spec(path: str) -> bool:
    """A file this job judges: under docs/specs/ in root/ or an epic's folder, or a customer's delta."""
    if not path.endswith(".md"):
        return False
    if path.startswith(DELTA_DIR):
        return path.rsplit("/", 1)[-1].lower() != "readme.md"
    return path.startswith(SPEC_DIR) and path.count("/") == 3


class Spec:
    """One specification file: its facts, and the rules, invariants, stories and tests in it."""

    def __init__(self, path: str, text: str):
        self.path, self.text = path, text
        self.folder, self.name = path.split("/")[-2], path.rsplit("/", 1)[-1]
        self.facts: dict | None = None
        self.problems: list[str] = []
        self.rules: list[dict] = []
        self.invariants: list[dict] = []
        self.modules: list = []                  # the module table, in the root specification that has one
        self.stories: dict[str, dict] = {}       # story ID -> {"work_item": number or None, "tests": [...]}
        self.tests: list[str] = []
        found = FRONT.match(text)
        if not found:
            self.problems.append("the file does not start with a block of facts between two --- lines")
            return
        try:
            facts = yaml.safe_load(found.group(1))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            self.problems.append("the block of facts is not valid YAML" + (f" (line {mark.line + 2})" if mark else ""))
            return
        if not isinstance(facts, dict):
            self.problems.append("the block of facts is empty")
            return
        self.facts, body = facts, found.group(2)
        for number, block in enumerate(YAML_BLOCK.findall(body), 1):
            try:
                data = yaml.safe_load(block)
            except yaml.YAMLError:
                self.problems.append(f"yaml block {number} is not valid YAML")
                continue
            if isinstance(data, dict):
                self.rules += [r for r in as_list(data.get("rules")) if isinstance(r, dict)]
                self.invariants += [r for r in as_list(data.get("invariants")) if isinstance(r, dict)]
                self.modules += as_list(data.get("modules"))
        self.tests = TEST.findall(body)
        heads = list(STORY.finditer(body))
        for index, head in enumerate(heads):
            nxt = HEADING.search(body, head.end())
            end = heads[index + 1].start() if index + 1 < len(heads) else len(body)
            end = min(end, nxt.start()) if nxt else end
            number = WORK_ITEM.search(head.group(2))
            self.stories[head.group(1)] = {"work_item": int(number.group(1)) if number else None,
                                           "tests": TEST.findall(body[head.end():end])}

    @property
    def id(self) -> str | None:
        value = (self.facts or {}).get("id")
        return value if isinstance(value, str) else None

    @property
    def kind(self) -> str | None:
        value = (self.facts or {}).get("type")
        return value if value in KINDS else None

    def markers(self) -> list[str]:
        return MARKER.findall(self.text)


class Record:
    """One decision record: its facts and the sections it has."""

    def __init__(self, path: str, text: str):
        self.path, self.name, self.text = path, path.rsplit("/", 1)[-1], text
        self.facts: dict = {}
        self.problems: list[str] = []
        found = FRONT.match(text)
        try:
            facts = yaml.safe_load(found.group(1)) if found else None
        except yaml.YAMLError:
            facts = None
        if isinstance(facts, dict):
            self.facts = facts
        else:
            self.problems.append("the record does not start with a valid block of facts between two --- lines")
        self.sections = {name for name in ADR_SECTIONS
                         if re.search(rf"^#{{2,3}}[ \t]+{name}\b", found.group(2) if found else text, re.M | re.I)}

    @property
    def id(self) -> str | None:
        value = self.facts.get("id")
        return value if isinstance(value, str) else None

    @property
    def status(self) -> str | None:
        value = self.facts.get("status")
        return value if isinstance(value, str) else None


class Repository:
    """Everything the specifications of one repository say, looked up by ID."""

    def __init__(self, files: dict[str, str], exists=lambda path: False):
        self.exists = exists
        self.specs = {path: Spec(path, text) for path, text in sorted(files.items()) if is_spec(path)}
        self.items: dict[str, tuple[Spec, dict, str]] = {}       # rule or invariant ID -> (file, facts, "rule"|"invariant")
        self.places: dict[str, list[str]] = {}                   # any ID -> the files that define it
        for spec in self.specs.values():
            if spec.id:
                self.places.setdefault(spec.id, []).append(spec.path)
            for kind, entries in (("rule", spec.rules), ("invariant", spec.invariants)):
                for entry in entries:
                    name = entry.get("id")
                    if isinstance(name, str):
                        self.places.setdefault(name, []).append(spec.path)
                        self.items.setdefault(name, (spec, entry, kind))
            for name in [*spec.stories, *spec.tests]:
                self.places.setdefault(name, []).append(spec.path)
        index = files.get(INDEX)
        self.index: dict | None = None
        self.rejected: dict = {}                 # items dropped from the roadmap: ID -> its entry
        self.index_problem: str | None = None
        if index is not None:
            try:
                data = yaml.safe_load(index)
                self.index = data.get("items") if isinstance(data, dict) and isinstance(data.get("items"), dict) else None
                if self.index is not None and isinstance(data.get("rejected"), dict):
                    self.rejected = data["rejected"]
            except yaml.YAMLError:
                data = None
            if self.index is None:
                self.index_problem = f"{INDEX} is not a roadmap index (it is written by openproject/roadmap.py)"
        self.glossary, self.avoid, self.glossary_wrong = read_glossary(files.get(GLOSSARY))
        self.avoided = whole_words(self.avoid)
        self.decisions = set(DECISION.findall(files.get(DECISIONS, "")))
        # Decision records an earlier design made and a later one changed: ID -> what became of it.
        self.changed_records = {m.group(1): m.group(2).strip() for m in re.finditer(
            r"^\|[ \t]*([A-Z][A-Z0-9]*-ADR-[A-Z0-9-]+)[ \t]*\|.*\|[ \t]*([^|]+?)[ \t]*\|[ \t]*$", files.get(SUPERSEDED, ""), re.M)}
        self.used_tests = {str(name) for _, entry, _ in self.items.values() for name in as_list(entry.get("validatedBy"))}
        # Decision records and fitness functions: what a rule's origin and proof may name.
        self.record_files = [Record(path, text) for path, text in sorted(files.items())
                             if path.startswith(ADR_DIR) and path.endswith(".md") and path.count("/") == 2
                             and path.rsplit("/", 1)[-1] not in ("README.md", "SUPERSEDED.md") and path != EXAMPLES["decision record"]]
        self.records: dict[str, Record] = {}
        for record in self.record_files:
            if record.id:
                self.records.setdefault(record.id, record)
        self.fitness: dict[str, str] = {}        # number -> file
        for path in sorted(files):
            found = re.match(r"^FF-(\d+)-.+\.md$", path.rsplit("/", 1)[-1]) if path.startswith(FITNESS_DIR) else None
            if found and path != EXAMPLES["fitness function"]:
                self.fitness.setdefault(found.group(1), path)
        self.superseded_text = files.get(SUPERSEDED, "")
        self.prefixes = {spec.id.split("-")[0] for spec in self.specs.values() if spec.id}

    def status(self, name: str) -> str | None:
        found = self.items.get(name)
        if not found:
            return None
        spec, entry, kind = found
        return str(entry.get("status") or (spec.facts or {}).get("status") or "accepted") if kind == "rule" else "accepted"


# ------------------------------------------------------------------ the review record

def review_path(spec_path: str) -> str:
    return spec_path[:-len(".md")] + REVIEW_SUFFIX


def spec_of_review(path: str) -> str | None:
    """The specification a review record belongs to, or None if the path is no review record."""
    spec = path[:-len(REVIEW_SUFFIX)] + ".md" if path.endswith(REVIEW_SUFFIX) else None
    return spec if spec and is_spec(spec) else None


def said_by(spec: Spec) -> dict[str, str]:
    """What each rule and invariant of a file says: its statement and what a customer may vary.
    A change to either is a change to the rule; a change of owner or status is not."""
    found = {}
    for entry in [*spec.rules, *spec.invariants]:
        if isinstance(entry.get("id"), str):
            found[entry["id"]] = json.dumps([" ".join(str(entry.get("statement") or "").split()), entry.get("variesBy")],
                                            sort_keys=True, default=str)
    return found


def review_entries(text: str | None) -> tuple[list, str | None]:
    """(the entries of a review record, what is wrong with the file as a whole)."""
    if text is None:
        return [], None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [], f"is not readable YAML ({str(exc).splitlines()[0]})"
    entries = data.get("reviews") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [], "has no list of reviews; it starts with `reviews:` and one entry per review (docs/specs/README.md)"
    return entries, None


def may_decide(spec: Spec, rule: str, teams: dict[str, list[str]]) -> set[str] | None:
    """Who may decide a finding on a rule: its decision owner, a member of the owning team, or
    an architect while nobody owns it. None when the platform's teams are not known here."""
    if not teams:
        return None
    entry = next((e for e in [*spec.rules, *spec.invariants] if e.get("id") == rule), {})
    owner = entry.get("decisionOwner") or (spec.facts or {}).get("decisionOwner")
    if isinstance(owner, str) and owner in teams:
        return set(teams[owner])
    people = {member for members in teams.values() for member in members}
    if isinstance(owner, str) and owner in people:
        return {owner}
    return set(teams.get("architects") or [])


def check_review_entry(spec: Spec, entry, number: int, teams: dict[str, list[str]]) -> tuple[set[str], list[str]]:
    """One entry of a review record: (the rules it covers, what is wrong with it)."""
    if not isinstance(entry, dict):
        return set(), [f"review entry {number}: is not an entry (date, covers, reviewers)"]
    when = entry.get("date")
    label = f"review of {when}: " if isinstance(when, (str, datetime.date)) and str(when).strip() else f"review entry {number}: "
    wrong: list[str] = []
    if isinstance(when, datetime.datetime) or not (isinstance(when, datetime.date)
                                                   or (isinstance(when, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", when.strip()))):
        wrong.append(f"{label}date: the day of the review, as YYYY-MM-DD")
    extra = sorted(set(entry) - {"date", "covers", "reviewers", "kind", "note"})
    if extra:
        wrong.append(f"{label}has {', '.join(extra)}; an entry is date, covers, reviewers (or kind and note)")
    known = said_by(spec)
    covers = [str(name) for name in as_list(entry.get("covers")) if isinstance(name, str)]
    if not covers or not isinstance(entry.get("covers"), list):
        wrong.append(f"{label}covers: the IDs of the rules this review is about, as a list")
    for name in covers:
        if name not in known:
            wrong.append(f"{label}covers: {name} is not a rule or invariant of this file")
    if "kind" in entry:
        if entry.get("kind") != "wording":
            wrong.append(f"{label}kind: is {entry.get('kind')!r}; the only kind is wording, for a change that alters no meaning")
        if not filled(entry.get("note")) or not isinstance(entry.get("note"), str):
            wrong.append(f"{label}note: what was reworded, in a line")
        if "reviewers" in entry:
            wrong.append(f"{label}has both kind: wording and reviewers; a reworded rule needs no reviewers, a changed one needs two")
        return set(covers), wrong
    reviewers = entry.get("reviewers")
    if not isinstance(reviewers, list) or not all(isinstance(r, dict) for r in reviewers):
        wrong.append(f"{label}reviewers: two reviewers, each with by, brief and findings")
        return set(covers), wrong
    names = {" ".join(str(r.get("by")).lower().split()) for r in reviewers if filled(r.get("by"))}
    if len(names) < 2:
        wrong.append(f"{label}reviewers: two different reviewers are needed; {len(names)} named")
    for brief in BRIEFS:
        if not any(r.get("brief") == brief for r in reviewers):
            wrong.append(f"{label}reviewers: nobody had the brief {brief!r} (the two briefs are {' and '.join(BRIEFS)})")
    for reviewer in reviewers:
        who = f"{label}{reviewer.get('by') if filled(reviewer.get('by')) else 'a reviewer without a name'}: "
        if not filled(reviewer.get("by")):
            wrong.append(f"{who}by: who or what did the review")
        if reviewer.get("brief") not in BRIEFS:
            wrong.append(f"{who}brief: is {reviewer.get('brief')!r}; use {' or '.join(BRIEFS)}")
        extra = sorted(set(reviewer) - {"by", "brief", "findings"})
        if extra:
            wrong.append(f"{who}has {', '.join(extra)}; a reviewer is by, brief, findings")
        findings = reviewer.get("findings")
        if not isinstance(findings, list):
            wrong.append(f"{who}findings: a list; write [] when nothing was found")
            continue
        for index, finding in enumerate(findings, 1):
            at = f"{who}finding {index}: "
            if not isinstance(finding, dict):
                wrong.append(f"{at}is not a finding (rule, situation, decision, decidedBy, note)")
                continue
            # A finding is about one rule the review covers, or about the file as a whole (what no
            # single rule says: how the feature ends, what holds across its rules). Then it names the
            # specification's own ID, and the file's decision owner decides it.
            rule = finding.get("rule")
            if not isinstance(rule, str) or (rule not in covers and rule != spec.id):
                wrong.append(f"{at}rule: names {rule!r}, which this review does not cover (a rule under covers, "
                             f"or {spec.id} for a finding about the specification as a whole)")
            if not isinstance(finding.get("situation"), str) or not finding["situation"].strip():
                wrong.append(f"{at}situation: the concrete situation in which the rule fails or is unclear")
            if finding.get("decision") not in DECISIONS_ON_A_FINDING:
                wrong.append(f"{at}decision: is {finding.get('decision')!r}; the rule's owner writes "
                             f"{' or '.join(DECISIONS_ON_A_FINDING)}")
            if not isinstance(finding.get("note"), str) or not finding["note"].strip():
                wrong.append(f"{at}note: what was changed, or why the finding is dismissed")
            decider, allowed = finding.get("decidedBy"), may_decide(spec, rule, teams) if isinstance(rule, str) else None
            if not filled(decider):
                wrong.append(f"{at}decidedBy: who decided it")
            elif allowed is not None and decider not in allowed:
                wrong.append(f"{at}decidedBy: {decider!r} may not decide for {rule}; its decision owner does "
                             f"({', '.join(sorted(allowed)) or 'nobody is named'})")
            extra = sorted(set(finding) - {"rule", "situation", "decision", "decidedBy", "note"})
            if extra:
                wrong.append(f"{at}has {', '.join(extra)}; a finding is rule, situation, decision, decidedBy, note")
    return set(covers), wrong


def check_review(files: dict[str, str], spec: Spec, before: dict[str, str | None], teams: dict[str, list[str]]) -> list[str]:
    """What this merge request owes the review record of one specification. `before` holds the
    file and its record as they are on the target branch (None: not there)."""
    path, record = spec.path, review_path(spec.path)
    old = before.get(path)
    was = said_by(Spec(path, old)) if old is not None else {}
    now = said_by(spec)
    owed = {name: ("adds" if name not in was else "changes") for name, said in now.items() if was.get(name) != said}
    entries, broken = review_entries(files.get(record))
    if broken:
        return [f"review: {record} {broken}"]
    earlier, _ = review_entries(before.get(record))
    covered: set[str] = set()
    wrong: list[str] = []
    for number, entry in enumerate(entries, 1):
        if entry in earlier:
            continue                              # an earlier review: it stands as it was approved
        covers, found = check_review_entry(spec, entry, number, teams)
        covered |= covers
        wrong += found
    for name in sorted(set(owed) - covered):
        wrong.append(f"{name}: review: this merge request {owed[name]} it, and no entry it adds to {record} covers it. "
                     "Two reviewers, one for gaps and one for contradictions, and the owner's decision on each finding "
                     "(docs/specs/README.md, \"The review record\")")
    return wrong


# ------------------------------------------------------------------ one file

def dropped(repo: Repository, name: str) -> str:
    entry = repo.rejected.get(name)
    entry = entry if isinstance(entry, dict) else {}
    above = f", because {entry['under']} was" if entry.get("under") else ""
    number = f" (OP#{entry['work_item']})" if entry.get("work_item") else ""
    return (f"was dropped from the roadmap{number}: it is Rejected in OpenProject{above}. No specification is written "
            "for it. Take it out of this change, or have its status changed in OpenProject and the index written again")


def check_roadmap(repo: Repository, spec: Spec, missing: list[str], notes: list[str]) -> None:
    """A feature (or an epic) names its work package, and the index agrees it is that item's."""
    facts, kind = spec.facts, spec.kind
    wanted = "Epic" if kind == "epic" else "Feature"
    if repo.index is None:
        missing.append(repo.index_problem or
                       f"{INDEX} is not in the repository. The roadmap comes first: load it into OpenProject "
                       "(openproject/roadmap.py) and add the index it writes, then the specification")
        return
    cited = WORK_ITEM.fullmatch(str(facts.get("work_item") or "").strip())
    entry = repo.index.get(spec.id) if spec.id else None
    if not cited:
        missing.append("work_item: the work package of this " + kind + ", as OP#<number>"
                       + (f" (the roadmap says OP#{entry['work_item']})" if isinstance(entry, dict) and entry.get("work_item") else ""))
    if not isinstance(entry, dict):
        if spec.id and spec.id in repo.rejected:
            missing.append(f"roadmap: {spec.id} {dropped(repo, spec.id)}")
        elif spec.id:
            missing.append(f"roadmap: {spec.id} is not an item of the roadmap ({INDEX}). A specification is written "
                           "for a roadmap item; add the item to the roadmap first")
        return
    if entry.get("type") != wanted:
        missing.append(f"roadmap: {spec.id} is a {entry.get('type')} in the roadmap, and this file is {'an' if kind == 'epic' else 'a'} {kind}")
    if cited and int(cited.group(1)) != entry.get("work_item"):
        missing.append(f"work_item: OP#{cited.group(1)} is not the work package of {spec.id}; the roadmap says OP#{entry.get('work_item')}")
    placed = str(entry.get("spec") or "").split("#")[0]
    if placed and placed != spec.path:
        missing.append(f"roadmap: the roadmap places {spec.id} in {placed}, not in this file")
    if kind == "feature" and filled(facts.get("partOf")) and entry.get("parent") != facts.get("partOf"):
        missing.append(f"partOf: is {facts.get('partOf')}, but in the roadmap {spec.id} belongs to {entry.get('parent')}")
    if kind != "feature":
        return
    for story, found in spec.stories.items():
        item = repo.index.get(story)
        if not isinstance(item, dict):
            missing.append(f"{story}: {dropped(repo, story)}" if story in repo.rejected else
                           f"{story}: is not an item of the roadmap; a user story is added to the roadmap first")
            continue
        if item.get("type") != "User story":
            missing.append(f"{story}: is a {item.get('type')} in the roadmap, not a user story")
        if item.get("parent") != spec.id:
            missing.append(f"{story}: belongs to {item.get('parent')} in the roadmap, not to {spec.id}; "
                           "it is specified in that feature's file")
        if found["work_item"] is None:
            missing.append(f"{story}: its heading names no work package; write ### {story} (OP#{item.get('work_item')})")
        elif found["work_item"] != item.get("work_item"):
            missing.append(f"{story}: OP#{found['work_item']} is not its work package; the roadmap says OP#{item.get('work_item')}")
    absent = sorted(name for name, item in repo.index.items() if isinstance(item, dict)
                    and item.get("type") == "User story" and item.get("parent") == spec.id and name not in spec.stories)
    if absent:
        notes.append(f"the roadmap has user stories of {spec.id} that this file does not specify yet: {', '.join(absent)}")


def check_file(repo: Repository, spec: Spec, teams: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """(missing, notes) for what the file itself must carry. Rules are judged one by one elsewhere."""
    missing, notes = list(spec.problems), []
    if spec.facts is None:
        return missing, notes
    facts, kind = spec.facts, spec.kind
    for field, meaning in FILE_FACTS.items():
        if not filled(facts.get(field)):
            missing.append(f"{field}: {meaning}")
    if filled(facts.get("type")) and kind is None:
        missing.append(f"type: is {facts.get('type')!r}; use one of {', '.join(KINDS)}")
    if filled(facts.get("status")) and facts.get("status") not in STATUSES:
        missing.append(f"status: is {facts.get('status')!r}; use one of {', '.join(STATUSES)}")
    check_owner(facts, teams, "", missing)
    name = spec.id
    if name and kind:
        found = ID.match(name)
        if not found or found.group(1) != KINDS[kind]:
            missing.append(f"id: {name!r} is not the ID of {'an' if kind == 'epic' else 'a'} {kind} (<PRODUCT>-{KINDS[kind]}-...)")
        others = [p for p in repo.places.get(name, []) if p != spec.path]
        if others:
            missing.append(f"id: {name} is already used in {', '.join(sorted(set(others)))}")
        in_delta = spec.path.startswith(DELTA_DIR)
        if (kind == "delta") != in_delta:
            missing.append(f"type: a delta lives in {DELTA_DIR} of the customer's repository, and only deltas do")
        elif kind == "epic" and (spec.name != "README.md" or spec.folder != name):
            missing.append(f"file: an epic is specified in {SPEC_DIR}{name}/README.md")
        elif kind == "feature" and spec.name != name + ".md":
            missing.append(f"file: the feature {name} is specified in a file named {name}.md")
        elif kind == "feature" and filled(facts.get("partOf")) and spec.folder != facts.get("partOf"):
            missing.append(f"file: {name} is part of {facts.get('partOf')}, so it lives in {SPEC_DIR}{facts.get('partOf')}/")
        elif kind in ("root", "delta") and not spec.name.startswith(name):
            missing.append(f"file: the file's name starts with its ID ({name}-<short-name>.md)")
        elif kind == "root" and spec.folder != "root":
            missing.append(f"file: a root specification lives in {SPEC_DIR}root/")
    for field, meaning in {"feature": FEATURE_FACTS, "delta": DELTA_FACTS}.get(kind, {}).items():
        if not filled(facts.get(field)):
            missing.append(f"{field}: {meaning}")
    if kind in ("epic", "feature"):
        check_roadmap(repo, spec, missing, notes)
    if kind == "feature":
        for story, found in spec.stories.items():
            if not found["tests"]:
                missing.append(f"{story}: has no acceptance test (**<PRODUCT>-AT-<number>** with GIVEN, WHEN, THEN)")
        if not spec.rules:
            notes.append("no rules yet: a feature's rules go in a yaml block under `rules:`")
        if not spec.stories:
            notes.append("no user stories yet (### <PRODUCT>-US-... (OP#<number>))")
    if spec.invariants and kind != "root":
        missing.append("invariants belong in a root specification")
    if spec.rules and kind != "feature":
        missing.append("rules belong in a feature's specification")
    for test in sorted(set(spec.tests)):
        if len([p for p in repo.places.get(test, []) if p != spec.path]) or spec.tests.count(test) > 1:
            missing.append(f"{test}: is the name of two acceptance tests")
        elif test not in repo.used_tests:
            notes.append(f"{test}: no rule names it under validatedBy")
    for marker in spec.markers():
        cited = DECISION.findall(marker)
        if not cited:
            missing.append(f"[NEEDS CLARIFICATION{marker[:50]}...]: names no entry of {DECISIONS} (write "
                           "[NEEDS CLARIFICATION D-<number>: ...]); every open point has a default there")
        for name in cited:
            if name not in repo.decisions:
                missing.append(f"[NEEDS CLARIFICATION {name}]: {DECISIONS} has no entry {name}")
    return missing, notes


def check_owner(facts: dict, teams: dict[str, list[str]], label: str, missing: list[str]) -> None:
    owner = facts.get("decisionOwner")
    if not filled(owner):
        return
    if owner == UNASSIGNED:
        if facts.get("status") == "accepted":
            missing.append(f"{label}decisionOwner: is {UNASSIGNED}, and the status is accepted. Somebody accepted it: name them")
        return
    people = {member for members in teams.values() for member in members}
    if teams and owner not in teams and owner not in people:
        missing.append(f"{label}decisionOwner: {owner!r} is neither a team nor a person in the platform file "
                       f"(teams: {', '.join(sorted(teams))})")


# ------------------------------------------------------------------ one rule

def check_entry(repo: Repository, spec: Spec, entry: dict, kind: str, teams: dict[str, list[str]]):
    """One rule or invariant: ([(message, files it involves)], notes). The files let a merge
    request be held to what it broke in a specification it did not touch."""
    wrong: list[tuple[str, set[str]]] = []
    notes: list[str] = []
    name = entry.get("id") if isinstance(entry.get("id"), str) else None
    label = f"{name or 'a ' + kind + ' without an id'}: "
    mine = {spec.path}

    def say(message: str, involved: set[str] | None = None) -> None:
        wrong.append((label + message, involved if involved is not None else mine))

    for field, meaning in (RULE_FACTS if kind == "rule" else INVARIANT_FACTS).items():
        if not filled(entry.get(field)):
            say(f"{field}: {meaning}")
    if name:
        found = ID.match(name)
        if not found or found.group(1) != ("FR" if kind == "rule" else "INV"):
            say(f"id: is not the ID of {'a rule (<PRODUCT>-FR-<number>)' if kind == 'rule' else 'an invariant (<PRODUCT>-INV-<number>)'}")
        places = repo.places.get(name, [])
        if len(places) > 1:
            say(f"id: is used {len(places)} times ({', '.join(sorted(set(places)))})", set(places))
    if filled(entry.get("authority")) and entry["authority"] not in AUTHORITIES:
        say(f"authority: is {entry['authority']!r}; use one of {', '.join(AUTHORITIES)}")
    statement = str(entry.get("statement") or "")
    if statement.strip():
        obligations = OBLIGATION.findall(statement)
        if not obligations:
            say("statement: says no MUST, MUST NOT or MAY, so it describes and obliges nobody")
        elif len(obligations) > 2:
            notes.append(f"{label}statement: carries {len(obligations)} obligations; one rule each is easier to test and to own")
        words = [w for w in VAGUE if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", statement, re.I)]
        if words:
            notes.append(f"{label}statement: says {', '.join(repr(w) for w in words)}: could a test fail it?")
        said: dict[str, str] = {}
        for found in repo.avoided.finditer(statement) if repo.avoided else ():
            said.setdefault(same(found.group(0)), found.group(0))
        for word, written in said.items():
            notes.append(f"{label}statement: says {written!r}; the glossary's term is {repo.avoid[word]!r} ({GLOSSARY})")
    for proof in as_list(entry.get("validatedBy")):
        proof = str(proof)
        if "to be written" in proof:
            notes.append(f"{label}validatedBy: {proof}")
        elif re.match(r"^[A-Z][A-Z0-9]*-AT-\d+$", proof) and proof not in repo.places:
            say(f"validatedBy: no specification defines the acceptance test {proof}", {"(gone)"})
        elif re.match(r"^[A-Z][A-Z0-9]*-INV-\d+$", proof) and proof not in repo.items:
            say(f"validatedBy: {proof} is not an invariant of this product", {"(gone)"})
    for origin in as_list(entry.get("origin")):
        fate = repo.changed_records.get(str(origin))
        if fate:
            notes.append(f"{label}origin: {origin} was changed by a later decision ({fate}); cite the later record as well")
    if kind == "invariant":
        return wrong, notes

    if filled(entry.get("status")) and entry["status"] not in STATUSES:
        say(f"status: is {entry['status']!r}; use one of {', '.join(STATUSES)}")
    if filled(entry.get("partOf")) and spec.id and entry["partOf"] != spec.id:
        say(f"partOf: is {entry['partOf']}, but the rule is written in the specification of {spec.id}")
    check = []
    check_owner(entry, teams, "", check)
    for message in check:
        say(message)
    status = entry.get("status")
    varies = entry.get("variesBy")
    if varies is not None:
        if not (isinstance(varies, dict) and filled(varies.get("setting")) and filled(varies.get("bounds"))):
            say("variesBy: names the setting a customer may vary and its bounds (setting: ..., bounds: ...)")
        elif entry.get("authority") in FIXED:
            notes.append(f"{label}variesBy: the rule's authority is {entry['authority']}, and it varies by "
                         f"{varies.get('setting')}. Say in the statement what is fixed and what may vary; its owner decides")
    for conflict in as_list(entry.get("conflictsWith")):
        if not (isinstance(conflict, dict) and filled(conflict.get("id")) and filled(conflict.get("resolution"))):
            say("conflictsWith: each known conflict names what it is with (id) and how it was resolved (resolution)")
        elif not filled(conflict.get("decidedBy")) or conflict.get("decidedBy") == UNASSIGNED:
            notes.append(f"{label}conflictsWith: the conflict with {str(conflict['id'])[:50]!r} is resolved by nobody yet (decidedBy)")
    unknown = sorted(set(entry) - set(RULE_FACTS) - set(RULE_OPTIONAL))
    if unknown:
        notes.append(f"{label}not understood and ignored: {', '.join(unknown)} (a typing mistake?)")

    # How it stands to other rules.
    def other(link: str, target) -> tuple[Spec, dict, str] | None:
        if target == name:
            say(f"{link}: names itself")
            return None
        found = repo.items.get(target) if isinstance(target, str) else None
        if found is None:
            say(f"{link}: {target!r} is not a rule or invariant of this product", {"(gone)"})
        return found

    for target in as_list(entry.get("supersedes")):
        found = other("supersedes", target)
        if found is None:
            continue
        their_spec, theirs, their_kind = found
        if their_kind == "invariant":
            say(f"supersedes: {target} is an invariant. An invariant is changed in the root specification by its "
                "owner, not replaced by a rule", {their_spec.path})
            continue
        if status == "accepted" and repo.status(target) == "accepted":
            say(f"supersedes: {target} is still accepted. Two rules would be in force; mark {target} as "
                "superseded in the same merge request", {their_spec.path})
        rank = {authority: place for place, authority in enumerate(AUTHORITIES)}
        ours, their_rank = rank.get(entry.get("authority")), rank.get(theirs.get("authority"))
        if ours is not None and their_rank is not None and ours > their_rank:
            notes.append(f"{label}supersedes: {target} has the higher authority ({theirs.get('authority')} over "
                         f"{entry.get('authority')}); its owner decides whether it can be replaced")
    if status == "superseded":
        by = [(s, e) for s, e, k in repo.items.values() if k == "rule" and name in as_list(e.get("supersedes"))]
        if not any(repo.status(e.get("id")) in IN_FORCE for _, e in by):
            say("status: superseded, but no rule in force names it under supersedes. A rule is replaced by "
                "another rule, or it is retired", {s.path for s, _ in by} | {"(gone)"})
    for target in as_list(entry.get("dependsOn")):
        found = other("dependsOn", target)
        if found is not None and status in IN_FORCE and repo.status(target) not in IN_FORCE:
            say(f"dependsOn: {target} is {repo.status(target)}; depend on the rule that is in force", {found[0].path})
    # Following supersedes and dependsOn from here must never lead back here.
    trail, seen = [(name, [name])], set()
    while trail and name:
        current, way = trail.pop()
        links = [t for key in ("supersedes", "dependsOn") for t in as_list((repo.items.get(current) or (0, {}, 0))[1].get(key))]
        for target in links:
            if target == name and len(way) > 1:
                say(f"a circle of links: {' -> '.join([*way, target])}", {repo.items[s][0].path for s in way if s in repo.items})
                trail = []
                break
            if isinstance(target, str) and target not in seen and target in repo.items and target != name:
                seen.add(target)
                trail.append((target, [*way, target]))
    return wrong, notes


def check_delta(repo: Repository, spec: Spec) -> list[tuple[str, set[str]]]:
    """A customer's delta changes only what a rule lets vary, and removes nothing that is fixed."""
    wrong: list[tuple[str, set[str]]] = []
    delta = (spec.facts or {}).get("delta")
    named = {key: as_list(delta.get(key)) for key in ("adds", "modifies", "removes")} if isinstance(delta, dict) else {}
    if not any(named.values()):
        wrong.append(("delta: what it does to the product's rules: adds, modifies or removes (a list of each)", {spec.path}))
    if isinstance(delta, dict) and set(delta) - {"adds", "modifies", "removes"}:
        wrong.append((f"delta: only adds, modifies and removes are understood, not "
                      f"{', '.join(sorted(set(delta) - {'adds', 'modifies', 'removes'}))}", {spec.path}))
    for kind in ("modifies", "removes"):
        for target in named.get(kind, []):
            found = repo.items.get(target) if isinstance(target, str) else None
            if found is None:
                wrong.append((f"delta.{kind}: {target!r} is not a rule of the product in this repository", {"(gone)"}))
                continue
            their_spec, theirs, their_kind = found
            owner = theirs.get("decisionOwner") or (their_spec.facts or {}).get("decisionOwner")
            if their_kind == "invariant":
                wrong.append((f"delta.{kind}: {target} is an invariant; no customer's delta may {'modify' if kind == 'modifies' else 'remove'} it. "
                              f"Raise it with its owner ({owner})", {their_spec.path}))
            elif repo.status(target) not in IN_FORCE:
                wrong.append((f"delta.{kind}: {target} is {repo.status(target)}; a delta refers to the rule in force", {their_spec.path}))
            elif kind == "modifies" and not filled(theirs.get("variesBy")):
                wrong.append((f"delta.modifies: {target} names nothing a customer may vary (no variesBy). "
                              f"Its owner ({owner}) decides whether it may, and adds the bounds to the rule first", {their_spec.path}))
            elif kind == "removes" and theirs.get("authority") in FIXED:
                wrong.append((f"delta.removes: the authority of {target} is {theirs.get('authority')}; a customer cannot do "
                              f"without it. Raise it with its owner ({owner})", {their_spec.path}))
    return wrong


# ------------------------------------------------------------------ the whole repository

# ------------------------------------------------------------------ the repository standard
#
# What a specification rests on before it can be accepted: the decision records it cites, the
# fitness functions it names, the root specifications with the module table and the data
# model, and a repository laid out as AGENTS.md says. None of this stops work that is still
# `proposed`; it is listed under "Before this can be accepted". It is asked for when a merge
# request sets something to `accepted`.

Item = tuple[str, set]                    # (what is not in place, the files or folders it involves)


def platform_part(text: str) -> str | None:
    """AGENTS.md above "This product", without the differences an editor makes."""
    found = re.search(rf"^{re.escape(PRODUCT_PART)}[ \t]*$", text, re.M)
    if not found:
        return None
    return "\n".join(line.rstrip() for line in text[:found.start()].strip().splitlines())


def check_record(repo: Repository, record: Record, teams: dict[str, list[str]]) -> list[Item]:
    """A decision record has its facts, its four sections and its name (docs/adr/README.md)."""
    wrong, mine = [], {record.path}
    for problem in record.problems:
        wrong.append((problem, mine))
    if not record.facts:
        return wrong
    facts = record.facts
    for field, meaning in ADR_FACTS.items():
        if not filled(facts.get(field)):
            wrong.append((f"{field}: {meaning}", mine))
    for field in ADR_LINKS:
        if field not in facts:
            wrong.append((f"{field}: the records this one {'replaces' if field == 'supersedes' else 'limits'}; [] when none", mine))
    if record.status and record.status not in ADR_STATUSES:
        wrong.append((f"status: is {record.status!r}; use one of {', '.join(ADR_STATUSES)}", mine))
    if record.id:
        if not ADR_ID.fullmatch(record.id):
            wrong.append((f"id: {record.id!r} is not the ID of a decision record (<PRODUCT>-ADR-<number>)", mine))
        elif not re.fullmatch(re.escape(record.id) + r"-[a-z0-9]+(?:-[a-z0-9]+)*\.md", record.name):
            wrong.append((f"file: the record {record.id} is in a file named {record.id}-<short-name>.md", mine))
        twins = sorted(r.path for r in repo.record_files if r.id == record.id and r.path != record.path)
        if twins:
            wrong.append((f"id: {record.id} is also the ID of {', '.join(twins)}", mine | set(twins)))
    for section in ADR_SECTIONS:
        if section not in record.sections:
            wrong.append((f"section: has no \"## {section}\""
                          + (": what else was considered, and why not" if section == "Rejected" else ""), mine))
    for field in ADR_LINKS:
        for name in as_list(facts.get(field)):
            if name not in repo.records:
                wrong.append((f"{field}: {name!r} has no record in {ADR_DIR}", mine | {ADR_DIR}))
            elif not re.search(rf"\b{re.escape(str(name))}\b", repo.superseded_text):
                wrong.append((f"{field}: {SUPERSEDED} does not list {name}", mine | {SUPERSEDED}))
    owner: list[str] = []
    check_owner(facts, teams, "", owner)
    return wrong + [(message, mine) for message in owner]


def check_modules(spec: Spec) -> tuple[list[Item], list[str]]:
    """The module table of a root specification: every module has a folder <module>-<component>/."""
    wrong, notes, mine = [], [], {spec.path}
    folders: dict[str, list] = {}
    for number, module in enumerate(spec.modules, 1):
        if not isinstance(module, dict):
            wrong.append((f"modules: entry {number} is not a module (name, folder, component, dependsOn)", mine))
            continue
        label = f"module {module.get('name') or number}: "
        for field in ("name", "folder", "component"):
            if not filled(module.get(field)):
                wrong.append((f"{label}{field}: is missing", mine))
        folder, component = str(module.get("folder") or "").rstrip("/"), module.get("component")
        if filled(component) and component not in COMPONENTS:
            wrong.append((f"{label}component: is {component!r}; use one of {', '.join(COMPONENTS)}", mine))
        if folder:
            if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+", folder):
                wrong.append((f"{label}folder: {folder!r} is not <module>-<component>/ in lower case with hyphens", mine))
            elif component in COMPONENTS and not folder.endswith("-" + component):
                wrong.append((f"{label}folder: {folder}/ does not end in its component, -{component}/", mine))
            elif folder.split("-")[0] in VAGUE_MODULES:
                notes.append(f"{label}folder: {folder}/ says what kind of thing it is, not what it is for")
            folders.setdefault(folder, []).append(module)
    for folder, twice in folders.items():
        if len(twice) > 1:
            wrong.append((f"modules: {len(twice)} modules share the folder {folder}/", mine))
    links = {folder: [str(d).rstrip("/") for d in as_list(found[0].get("dependsOn"))] for folder, found in folders.items()}
    for folder, targets in links.items():
        for target in targets:
            if target not in folders:
                wrong.append((f"module {folders[folder][0].get('name')}: dependsOn: {target}/ is not a folder of the module table", mine))
    for start in links:                   # following dependsOn must never lead back
        trail, seen = [(start, [start])], set()
        while trail:
            current, way = trail.pop()
            for target in links.get(current, []):
                if target == start:
                    if start == min(way):             # say each circle once
                        wrong.append((f"modules: a circle of dependencies: {' -> '.join(f'{f}/' for f in [*way, start])}", mine))
                    trail = []
                    break
                if target in links and target not in seen:
                    seen.add(target)
                    trail.append((target, [*way, target]))
    return wrong, notes


def check_repository(repo: Repository, files: dict[str, str], agents: str | None) -> list[Item]:
    """What a product's repository always holds, and what does not belong in it."""
    wrong: list[Item] = []
    roots = [spec for spec in repo.specs.values() if spec.kind == "root"]
    tables = [spec for spec in roots if spec.modules]
    models = [spec for spec in roots if (spec.facts or {}).get("holds") == DATA_MODEL]
    if not tables:
        wrong.append((f"{SPEC_DIR}root/: no root specification has the module table (a yaml block `modules:`, each "
                      "module with name, folder, component and dependsOn)", {SPEC_DIR + "root/"}))
    elif len(tables) > 1:
        wrong.append(("the module table is in " + " and ".join(sorted(s.path for s in tables)) + "; one root specification "
                      "has it", {s.path for s in tables}))
    if not models:
        wrong.append((f"{SPEC_DIR}root/: no root specification is the data model (the fact `holds: {DATA_MODEL}`)",
                      {SPEC_DIR + "root/"}))
    elif len(models) > 1:
        wrong.append(("the data model is " + " and ".join(sorted(s.path for s in models)) + "; one root specification is it",
                      {s.path for s in models}))
    readme = files.get(README)
    if readme is None:
        wrong.append((f"{README}: is missing. It has the headings " + ", ".join(f'"## {h}"' for h in README_HEADINGS), {README}))
    elif GITLAB_README in readme:
        wrong.append((f"{README}: is still the text GitLab starts a project with", {README}))
    else:
        lacks = [h for h in README_HEADINGS if not re.search(rf"^#{{1,3}}[ \t]+{re.escape(h)}\b", readme, re.M | re.I)]
        if lacks:
            wrong.append((f"{README}: has no heading " + ", ".join(f'"## {h}"' for h in lacks), {README}))
    ours = files.get(AGENTS)
    if ours is None:
        wrong.append((f"{AGENTS}: is missing", {AGENTS}))
    else:
        part = platform_part(ours)
        if part is None:
            wrong.append((f"{AGENTS}: has no heading \"{PRODUCT_PART}\"; the platform's rules stand above it and the "
                          "product's own below", {AGENTS}))
        else:
            if agents is not None and part != platform_part(agents):
                wrong.append((f"{AGENTS}: the text above \"{PRODUCT_PART}\" is not the platform's. It is the same in every "
                              "product: take it word for word from the platform's AGENTS.md", {AGENTS}))
            below = re.sub(r"<!--.*?-->", "", ours.split(PRODUCT_PART, 1)[1], flags=re.S)
            if not below.strip():
                wrong.append((f"{AGENTS}: \"{PRODUCT_PART}\" says nothing yet (the build tool and its commands, where "
                              "versions are recorded, the root specification with the module table)", {AGENTS}))
    for path in (DECISIONS, GLOSSARY):
        if path not in files:
            wrong.append((f"{path}: is missing", {path}))
    real = {"specification": bool(repo.specs), "decision record": bool(repo.record_files), "fitness function": bool(repo.fitness)}
    for kind, path in EXAMPLES.items():
        if path in files and real[kind]:
            wrong.append((f"{path}: the example is still there beside a real {kind}; delete it", {path}))
    strays = sorted({path.split("/")[1] for path in files if path.startswith("docs/") and path.split("/")[1]} - set(DOCS_TOP))
    for name in strays:
        wrong.append((f"docs/{name}: does not belong at the top of docs/ ({', '.join(DOCS_TOP)}). What was decided is a "
                      f"decision record in {ADR_DIR}; what is open is an entry in {DECISIONS}", {"docs/" + name}))
    for path, text in sorted(files.items()):
        first = next((line for line in text.splitlines() if line.strip()), "")
        if path.startswith("docs/") and path != INDEX and first.lstrip().startswith(("#", "<!--")) \
                and re.search(r"\bgenerated\b", first, re.I):
            wrong.append((f"{path}: says it is generated, and nothing in the platform generates it (today only {INDEX})", {path}))
    for line in repo.superseded_text.splitlines():
        if not line.lstrip().startswith("|") or NEVER_A_RECORD in line.lower():
            continue
        for name in dict.fromkeys(ADR_ID.findall(line)):
            if name.split("-ADR-")[0] in repo.prefixes and name not in repo.records:
                wrong.append((f"{SUPERSEDED}: names {name}, which has no record in {ADR_DIR}. Write the record, or say in "
                              f"the row that it was \"{NEVER_A_RECORD}\" of this product", {SUPERSEDED, ADR_DIR}))
    return wrong


def entry_standard(repo: Repository, spec: Spec, entry: dict, kind: str) -> list[Item]:
    """One rule or invariant: the records its origin cites and the fitness functions it names exist."""
    wrong, mine = [], {spec.path}
    name = entry.get("id") if isinstance(entry.get("id"), str) else None
    label = f"{name or 'a ' + kind + ' without an id'}: "
    prefix = (spec.id or name or "").split("-")[0]
    for origin in as_list(entry.get("origin")):
        for cited in dict.fromkeys(ADR_ID.findall(str(origin))):
            if cited.split("-ADR-")[0] != prefix:
                wrong.append((f"{label}origin: {cited} is another product's record. Write this product's own record of the "
                              f"decision and name {cited} in it as \"see also\"", mine))
            elif cited not in repo.records:
                wrong.append((f"{label}origin: {cited} has no record in {ADR_DIR} (a file whose facts say id: {cited})",
                              mine | {ADR_DIR}))
    for proof in map(str, as_list(entry.get("validatedBy"))):
        for number in dict.fromkeys(FF_ID.findall(proof)):
            if number not in repo.fitness:
                wrong.append((f"{label}validatedBy: FF-{number} has no file {FITNESS_DIR}FF-{number}-<short-name>.md",
                              mine | {FITNESS_DIR}))
        waits = re.search(r"to be written with[ \t]+([A-Z][A-Z0-9]*-(?:F|EP)-[\d.]*\d)", proof)
        if waits and waits.group(1) in repo.places:
            wrong.append((f"{label}validatedBy: says \"to be written with {waits.group(1)}\", and {waits.group(1)} is "
                          "specified now: name the acceptance test or the fitness function that holds it",
                          mine | set(repo.places[waits.group(1)])))
    return wrong


class Standard:
    """Everything that is not in place yet, by the file it is said of."""

    def __init__(self, repo: Repository, files: dict[str, str], teams: dict[str, list[str]], agents: str | None):
        self.repo = repo
        self.own: dict[str, list[tuple[str, set, str | None]]] = {}      # path -> [(message, involved, rule ID or None)]
        self.notes: dict[str, list[str]] = {}
        for record in repo.record_files:
            self.own[record.path] = [(m, i, None) for m, i in check_record(repo, record, teams)]
        for path, spec in repo.specs.items():
            found: list[tuple[str, set, str | None]] = []
            if spec.modules:
                wrong, notes = check_modules(spec)
                found += [(m, i, None) for m, i in wrong]
                self.notes[path] = notes
            for kind, entries in (("rule", spec.rules), ("invariant", spec.invariants)):
                for entry in entries:
                    found += [(m, i, entry.get("id")) for m, i in entry_standard(repo, spec, entry, kind)]
            self.own[path] = found
        self.whole = check_repository(repo, files, agents)
        named = {number for _, entry, _ in repo.items.values() for proof in as_list(entry.get("validatedBy"))
                 for number in FF_ID.findall(str(proof))}
        for number, path in repo.fitness.items():
            if number not in named:
                self.notes.setdefault(path, []).append(f"FF-{number}: no rule or invariant names it under validatedBy")

    def of(self, path: str, only: set | None = None) -> list[Item]:
        return [(m, i) for m, i, rule in self.own.get(path, []) if only is None or rule is None or rule in only]

    def rests_on(self, spec: Spec, only: set | None = None) -> list[Item]:
        """What must be in place for this specification (or just the rules named) to be accepted:
        its own points, the records it cites, the invariants it is proved by, the root
        specifications, and the repository as a whole."""
        repo, found = self.repo, self.of(spec.path, only)
        prefix = (spec.id or "").split("-")[0]
        for entry in [*spec.rules, *spec.invariants]:
            name = entry.get("id")
            if only is not None and name not in only:
                continue
            for origin in as_list(entry.get("origin")):
                for cited in dict.fromkeys(ADR_ID.findall(str(origin))):
                    record = repo.records.get(cited)
                    if record is None or cited.split("-ADR-")[0] != prefix:
                        continue
                    found += [(f"{cited}: {m}", i) for m, i in self.of(record.path)]
                    if record.status != "accepted":
                        found.append((f"{name}: origin: {cited} is {record.status or 'without a status'}; a rule is built on "
                                      "only when its record is accepted", {record.path}))
            for proof in map(str, as_list(entry.get("validatedBy"))):
                held = repo.items.get(proof)
                if not held or held[2] != "invariant":
                    continue
                theirs, invariant, _ = held
                for waiting in [str(v) for v in as_list(invariant.get("validatedBy")) if "to be written" in str(v)]:
                    found.append((f"{name}: validatedBy: the invariant {proof} has no proof yet ({waiting})", {theirs.path}))
                found += [(m, i) for m, i in self.of(theirs.path, {proof}) if m.startswith(f"{proof}: ")]
        if spec.kind == "feature":
            for path, root in repo.specs.items():
                if root.kind != "root":
                    continue
                if (root.facts or {}).get("status") != "accepted":
                    found.append((f"the root specification {root.id or path} is {(root.facts or {}).get('status')}; the root "
                                  "specifications are accepted first", {path}))
                found += [(f"{root.id or path}: {m}", i) for m, i, rule in self.own.get(path, []) if rule is None]
        seen, kept = set(), []
        for message, involved in found + self.whole:
            if message not in seen:
                seen.add(message)
                kept.append((message, involved))
        return kept


def accepted_now(repo: Repository, spec: Spec) -> tuple[bool, set]:
    """(the file is accepted, the rules and invariants in it that are accepted)."""
    whole = (spec.facts or {}).get("status") == "accepted"
    names = {e.get("id") for e in spec.rules if isinstance(e.get("id"), str) and repo.status(e["id"]) == "accepted"}
    if whole:
        names |= {e.get("id") for e in spec.invariants if isinstance(e.get("id"), str)}
    return whole, names


def status_changes(repo: Repository, spec: Spec, previous: dict[str, str | None] | None) -> tuple[bool, set, set]:
    """(the file becomes accepted here, the rules that become accepted here, the ones that were
    accepted already). With nothing known of the file before, nothing becomes accepted."""
    whole, names = accepted_now(repo, spec)
    if previous is None or spec.path not in previous:
        return False, set(), set()
    text = previous[spec.path]
    if text is None:
        return whole, names, set()
    earlier = Repository({spec.path: text})
    was_whole, was = accepted_now(earlier, earlier.specs[spec.path]) if spec.path in earlier.specs else (False, set())
    return whole and not was_whole, names - was, names & was


def broken(item: Item, touched: set, deleted) -> bool:
    """Whether this merge request is what took the thing away: it changed or deleted a file the
    point involves, or deleted something from the folder the point looks into."""
    _, involved = item
    return bool(involved & touched) or any(folder.endswith("/") and any(path.startswith(folder) for path in deleted)
                                           for folder in involved)


def check_all(files: dict[str, str], changed: set[str], exists, teams: dict[str, list[str]],
              deleted: set[str] | frozenset = frozenset(), before: dict[str, str | None] | None = None,
              previous: dict[str, str | None] | None = None, agents: str | None = None, waiting: list | None = None):
    """Every specification in the repository is read; the ones this merge request touches are
    judged in full. One it does not touch is judged only for what this merge request did to
    it: an acceptance test it removed, a rule it changed or took away that another relies on.
    Returns [(path, missing, notes)] for those and [(path, count)] for untouched ones that
    were already incomplete.

    The repository standard is held differently. What is not in place is put into `waiting`,
    [(path, [lines])], and stops nothing. It becomes `missing` for whatever this merge request
    sets to `accepted`, and for what was accepted already when this merge request is what
    broke it. `previous` holds the files as they were (None: not there); without it nothing
    is known to change status, as when a whole folder is judged outside a pipeline."""
    repo = Repository(files, exists)
    standard = Standard(repo, files, teams, agents)
    waiting = [] if waiting is None else waiting
    touched = set(changed) | set(deleted)
    spec_deleted = any(is_spec(path) for path in deleted)
    index_changed = INDEX in touched
    judged, old = [], []
    if GLOSSARY in changed:
        judged.append((GLOSSARY, list(repo.glossary_wrong), []))
    elif repo.glossary_wrong:
        old.append((GLOSSARY, len(repo.glossary_wrong)))
    for path, spec in repo.specs.items():
        missing, notes = check_file(repo, spec, teams)
        wrong: list[tuple[str, set[str]]] = []
        for kind, entries in (("rule", spec.rules), ("invariant", spec.invariants)):
            for entry in entries:
                found, more = check_entry(repo, spec, entry, kind, teams)
                wrong += found
                notes += more
        if spec.kind == "delta":
            wrong += check_delta(repo, spec)
        notes += standard.notes.get(path, [])
        whole, names, were = status_changes(repo, spec, previous)
        if path in changed:
            # The review record is asked for only where the platform requires it (`before` is given).
            owed = check_review(files, spec, before, teams) if before is not None and spec.kind != "delta" else []
            asked = standard.rests_on(spec, None if whole else names) if whole or names else []
            asked += [item for item in (standard.rests_on(spec, were) if were else [])
                      if item not in asked and item not in standard.whole and broken((item[0], item[1] - {path}), touched, deleted)]
            held = [f"cannot be accepted yet: {message}" for message, _ in asked]
            judged.append((path, missing + [message for message, _ in wrong] + owed + held, notes))
            rest = [message for message, involved in standard.of(path) if (message, involved) not in asked]
            if rest:
                waiting.append((path, rest))
            continue
        caused = [message for message, involved in wrong
                  if (involved - {path}) & touched or ("(gone)" in involved and spec_deleted)]
        if previous is not None:
            # It was accepted and is not changed here: what it rests on must not be taken away.
            mine = accepted_now(repo, spec)
            caused += [message for message, involved in (standard.rests_on(spec, None if mine[0] else mine[1]) if any(mine) else [])
                       if (message, involved) not in standard.whole and broken((message, involved - {path}), touched, deleted)]
        if index_changed:      # the roadmap moved under a specification nobody touched
            caused += [message for message in missing if "roadmap" in message or message.startswith("work_item") or "OP#" in message]
        if caused:
            judged.append((path, [f"(not changed here, but this merge request breaks it) {m}" for m in caused], []))
        elif missing or wrong:
            old.append((path, len(missing) + len(wrong)))
    for record in repo.record_files:
        if record.path not in changed:
            continue
        found = [message for message, _ in standard.of(record.path)]
        was = Record(record.path, previous[record.path]).status if previous and previous.get(record.path) else None
        becomes = previous is not None and record.path in previous and record.status == "accepted" and was != "accepted"
        if becomes:
            judged.append((record.path, [f"cannot be accepted yet: {message}" for message in found], []))
        elif found:
            waiting.append((record.path, found))
    for path, notes in standard.notes.items():
        if path in changed and path.startswith(FITNESS_DIR) and notes:
            judged.append((path, [], notes))
    if standard.whole and (judged or waiting):
        waiting.append((REPOSITORY, [message for message, _ in standard.whole]))
    return judged, old


def report(judged, old, out=print, waiting=()) -> int:
    if not judged:
        out("No specification is added, changed or broken by this merge request.")
    total = 0
    for path, missing, notes in judged:
        out(f"{'FAIL' if missing else 'PASS'}  {path}")
        for line in missing:
            out(f"      missing  {line}")
        for line in notes:
            out(f"      note     {line}")
        total += len(missing)
    for path, count in old:
        out(f"note  {path} is already in the repository with {count} thing(s) missing; "
            "it is judged when a merge request changes it")
    count = sum(len(lines) for _, lines in waiting)
    if count:
        out("")
        out(f"Before this can be accepted ({count}):")
        for path, lines in waiting:
            out(f"  {path}")
            for line in lines:
                out(f"      before   {line}")
        out("  These stop nothing while the work is proposed. They are asked for when a merge request sets a "
            "specification, a rule or a decision record to accepted.")
    out("")
    if total:
        out(f"{total} thing(s) missing or wrong in {sum(1 for _, m, _ in judged if m)} file(s). "
            "Put them right, then push again. The form is described in docs/specs/README.md.")
        return 1
    if judged:
        out("Every specification in this merge request is complete and fits the others.")
    return 0


# ------------------------------------------------------------------ GitLab

def api_get(base: str, path: str, header: tuple[str, str], ctx):
    request = urllib.request.Request(base.rstrip("/") + path)
    request.add_header(*header)
    try:
        with urllib.request.urlopen(request, context=ctx, timeout=60) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"specification check: GET {path.split('?')[0]} -> HTTP {exc.code}") from None


def api_text(base: str, path: str, header: tuple[str, str], ctx) -> str | None:
    """A file's text, or None where it does not exist."""
    request = urllib.request.Request(base.rstrip("/") + path)
    request.add_header(*header)
    try:
        with urllib.request.urlopen(request, context=ctx, timeout=60) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise SystemExit(f"specification check: GET {path.split('?')[0]} -> HTTP {exc.code}") from None


def texts_before(env: dict, paths: set[str], get=api_get, text=api_text) -> dict[str, str | None]:
    """Each of the files as it is on the branch the merge request goes into (None: not there)."""
    ctx = ssl.create_default_context()
    ca_file = env.get("CI_SERVER_TLS_CA_FILE")
    if ca_file and os.path.exists(ca_file):
        ctx.load_verify_locations(cafile=ca_file)
    base, gate = env["CI_API_V4_URL"], ("PRIVATE-TOKEN", env["MATRIX_GATE_TOKEN"])
    job = get(base, "/job", ("JOB-TOKEN", env["CI_JOB_TOKEN"]), ctx)
    number = re.match(r"^refs/merge-requests/(\d+)/", job["pipeline"]["ref"]).group(1)
    project = f"/projects/{job['pipeline']['project_id']}"
    target = urllib.parse.quote(get(base, f"{project}/merge_requests/{number}", gate, ctx)["target_branch"], safe="")
    return {path: text(base, f"{project}/repository/files/{urllib.parse.quote(path, safe='')}/raw?ref={target}", gate, ctx)
            for path in sorted(paths)}


def changed_paths(env: dict, get=api_get) -> tuple[set[str], set[str]]:
    """The files this merge request changes, and the ones it deletes. Asked from GitLab, not
    taken from variables."""
    for name in ("CI_API_V4_URL", "CI_JOB_TOKEN"):
        if not env.get(name):
            raise SystemExit(f"specification check: {name} is not set; this runs inside a GitLab pipeline job")
    gate = env.get("MATRIX_GATE_TOKEN")
    if not gate:
        raise SystemExit("specification check: the project variable MATRIX_GATE_TOKEN is missing. "
                         "It is created by the platform configuration (gitlab/opentofu); apply it again.")
    ctx = ssl.create_default_context()
    ca_file = env.get("CI_SERVER_TLS_CA_FILE")
    if ca_file and os.path.exists(ca_file):
        ctx.load_verify_locations(cafile=ca_file)
    base = env["CI_API_V4_URL"]
    job = get(base, "/job", ("JOB-TOKEN", env["CI_JOB_TOKEN"]), ctx)
    ref = job["pipeline"]["ref"]
    found = re.match(r"^refs/merge-requests/(\d+)/", ref)
    if not found:
        raise SystemExit(f"specification check: this pipeline is for {ref}, not for a merge request")
    path = f"/projects/{job['pipeline']['project_id']}/merge_requests/{found.group(1)}/diffs"
    changed, deleted, page = set(), set(), 1
    while True:
        chunk = get(base, f"{path}?per_page=100&page={page}", ("PRIVATE-TOKEN", gate), ctx)
        # A deleted specification has nothing left to judge; what relied on it has.
        changed |= {d["new_path"] for d in chunk if d.get("new_path") and not d.get("deleted_file")}
        deleted |= {d["old_path"] for d in chunk if d.get("old_path") and (d.get("deleted_file") or d.get("renamed_file"))}
        if len(chunk) < 100:
            return changed, deleted - changed
        page += 1


def read_files(root: Path) -> dict[str, str]:
    files = {}
    for folder in (SPEC_DIR, DELTA_DIR):
        for path in sorted((root / folder).rglob("*")) if (root / folder).is_dir() else []:
            if path.is_file() and path.suffix in (".md", ".yaml"):
                files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    for folder in (ADR_DIR, FITNESS_DIR):
        for path in sorted((root / folder).glob("*.md")) if (root / folder).is_dir() else []:
            files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    for single in (DECISIONS, SUPERSEDED, README, AGENTS):
        if (root / single).is_file():
            files[single] = (root / single).read_text(encoding="utf-8", errors="replace")
    # What lies at the top of docs/: a folder is named with a closing slash, a file is read for its first lines.
    for path in sorted((root / "docs").iterdir()) if (root / "docs").is_dir() else []:
        name = path.relative_to(root).as_posix()
        if path.is_dir():
            files.setdefault(name + "/", "")
        elif name not in files:
            files[name] = path.read_text(encoding="utf-8", errors="replace")[:2000]
    return files


def is_standard(path: str) -> bool:
    """A file of the repository standard that is judged when a merge request changes it."""
    return path.endswith(".md") and path.count("/") == 2 and (path.startswith(ADR_DIR) or path.startswith(FITNESS_DIR))


def main(env: dict | None = None, root: Path | None = None, out=print) -> int:
    env = dict(os.environ) if env is None else env
    root = Path(env.get("CI_PROJECT_DIR") or ".") if root is None else root
    changed, deleted = changed_paths(env)
    teams = json.loads(env.get("MATRIX_TEAMS") or "{}")

    def exists(path: str) -> bool:
        return not path.startswith("/") and ".." not in path.split("/") and (root / path).is_file()

    wanted = {p for p in changed if is_spec(p) or is_standard(p) or p in (INDEX, GLOSSARY)}
    # A review record changed on its own is judged with the specification it belongs to.
    wanted |= {spec for spec in map(spec_of_review, changed) if spec and (root / spec).is_file()}
    files = read_files(root)
    # A file can only become accepted here if it says `accepted` somewhere: only those are asked for as they were.
    asked = {p for p in wanted if (is_spec(p) or is_standard(p)) and "accepted" in files.get(p, "")}
    required = (env.get("MATRIX_REVIEW_RECORD") or "").strip() == "required"
    if required:
        specs = {p for p in wanted if is_spec(p)}
        asked |= specs | {review_path(p) for p in specs}
    earlier = texts_before(env, asked) if asked else {}
    agents = Path(env["MATRIX_AGENTS_FILE"]).read_text(encoding="utf-8") if env.get("MATRIX_AGENTS_FILE") else None
    waiting: list = []
    judged, old = check_all(files, wanted, exists, teams, deleted, earlier if required else None,
                            previous=earlier, agents=agents, waiting=waiting)
    return report(judged, old, out, waiting)


# ------------------------------------------------------------------ outside a pipeline

def index_of_roadmap(text: str) -> str:
    """A roadmap file (openproject/roadmap.example.json) as an index without work package
    numbers: what the index will say once the roadmap is loaded, except for the numbers."""
    try:
        data = json.loads(text)
        items = {item["id"]: {key: value for key, value in (("work_item", None), ("type", item.get("type")),
                                                             ("parent", item.get("parent_id") or None), ("spec", item.get("spec") or None))
                              if value is not None or key == "work_item"}
                 for item in data["items"] if item.get("type") in ("Epic", "Feature", "User story")}
    except (ValueError, KeyError, TypeError):
        raise SystemExit("specification check: --roadmap is not a roadmap file (see openproject/roadmap.example.json)") from None
    return yaml.safe_dump({"items": items}, sort_keys=False)


def check_folder(argv: list[str], out=print) -> int:
    """Every specification of a folder, judged as new, with no GitLab. Owners are not held to
    the platform's teams, which are not known here."""
    review = "--review" in argv
    rest = [word for word in argv if word not in ("--all", "--review")]
    given = {}
    for option, meaning in (("--roadmap", "the roadmap file"), ("--agents", "the platform's AGENTS.md (gitlab/skeleton/AGENTS.md)")):
        if option in rest:
            at = rest.index(option)
            if at + 1 >= len(rest):
                raise SystemExit(f"specification check: {option} needs {meaning}")
            given[option], rest = Path(rest[at + 1]), rest[:at] + rest[at + 2:]
    roadmap = given.get("--roadmap")
    agents = given["--agents"].read_text(encoding="utf-8") if "--agents" in given else None
    root = Path(rest[0]) if rest else Path(".")
    if not (root / SPEC_DIR).is_dir():
        raise SystemExit(f"specification check: {root / SPEC_DIR} is not a folder. Name the folder that holds docs/specs")
    files = read_files(root)
    numbers = INDEX in files            # the roadmap is loaded: the index holds the work package numbers
    if not numbers and roadmap is not None:
        files[INDEX] = index_of_roadmap(roadmap.read_text(encoding="utf-8"))
    changed = {path for path in files if is_spec(path) or is_standard(path)} | ({GLOSSARY} & set(files))
    before = {path: None for path in files} if review else None
    standing: list = []

    def exists(path: str) -> bool:
        return not path.startswith("/") and ".." not in path.split("/") and (root / path).is_file()

    judged, old = check_all(files, changed, exists, {}, before=before, agents=agents, waiting=standing)
    waiting = 0
    if not numbers and roadmap is not None:
        kept = []
        for path, missing, notes in judged:
            rest_of = [line for line in missing if not (line.startswith("work_item:") or "OP#" in line)]
            waiting += len(missing) - len(rest_of)
            kept.append((path, rest_of, notes))
        judged = kept
    code = report(judged, old, out, standing)
    if agents is None:
        out("The platform's part of AGENTS.md was not compared (--agents <the platform's AGENTS.md>).")
    if waiting:
        out(f"{waiting} work package number(s) are still to be written in. They exist once the roadmap is loaded: "
            f"take them from {INDEX} and run this again without --roadmap.")
    if not review:
        out("Review records were not asked for (--review).")
    return code


if __name__ == "__main__":
    sys.exit(check_folder(sys.argv[1:]) if "--all" in sys.argv[1:] else main())
