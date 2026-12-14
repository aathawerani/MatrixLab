#!/usr/bin/env python3
"""Specification checks, run by the central pipeline on every merge request.

    python3 spec_check.py        inside a merge request pipeline, in a checkout of the repository

A specification is a markdown file with a block of facts at its top (between two `---` lines)
and a few named sections below it. This job reads every specification the merge request adds
or changes and says, by name, what is missing or malformed. Anything missing fails the job, so
the merge request cannot merge until the specification is complete. Things worth a look but
not required (the value fields, wording that no test could fail) are listed as notes.

What it checks is the *form* (is everything there that a reviewer and an agent need) and the
*relations* between specifications: a rule is replaced only by naming it, and the replaced one
is then marked so; an extension builds on a rule that is in force; a customer's delta changes
only what the product allows to vary and never an invariant; links do not run in circles or
into retired rules; an invariant keeps its test. A merge request that breaks one of these in a
specification it does not itself touch (it deletes a test, say) is refused as well.

Whether two rules contradict each other in what they *say* cannot be decided by a rule like
these. Two specifications on the same subject with no declared relation are pointed out, and
their owner decides.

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
import urllib.request
from pathlib import Path

import yaml

PRODUCT_DIR, DELTA_DIR = "docs/specs/", "customer/specs/deltas/"
FILE_NAME = re.compile(r"^((?:SPEC|DELTA)-\d{3,})(-[a-z0-9]+)*\.md$")
FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)\Z", re.S)
SECTION = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.M)
NUMBERED = re.compile(r"^[ \t]*\d+[.)][ \t]+(\S.*)$", re.M)
WORK_ITEM = re.compile(r"^OP#\d+$")
SPEC_ID = re.compile(r"^(SPEC|DELTA)-\d{3,}$")

TYPES = ("invariant", "rule", "feature", "quality")
STATUSES = ("draft", "accepted", "superseded", "retired")
# Highest first: when two rules meet, the higher authority wins (a regulation outranks a request).
AUTHORITIES = ("regulation", "scheme", "contract", "product", "customer")
SCOPES = ("product", "customer")

REQUIRED = {
    "id": "its number, the same as in the file name (SPEC-017)",
    "title": "one line saying what the rule is about",
    "type": "one of " + ", ".join(TYPES),
    "status": "one of " + ", ".join(STATUSES),
    "authority": "where its force comes from, one of " + ", ".join(AUTHORITIES),
    "origin": "why the rule exists: the regulation, contract clause, incident or request behind it",
    "owner": "who decides when this rule meets another: a team, or one person's username",
    "scope": "product (every customer) or customer (one customer)",
    "work_item": "the work package it belongs to, as OP#<number>",
}
OPTIONAL = {
    "subject": "what it governs, in a few dotted words (payments.idempotency), so related rules find each other",
    "bounds": "what a customer may vary, and within which limits",
    "depends_on": "other specifications this one relies on",
    "value": "what it is worth, and to whom",
    "cost_of_delay": "what waiting costs",
    "evidence": "what shows that the problem is real, and that this solves it",
    "review": "when it is looked at again, by whom, and what is expected by then",
}
CONDITIONAL = ("verified_by", "supersedes", "extends", "customer", "product_version", "delta")
LINKS = ("supersedes", "extends", "depends_on")
IN_FORCE = ("draft", "accepted")
SECTIONS = {
    "what must be true": "the rule itself, as numbered statements",
    "within what bounds": "where it applies and where it does not",
}
CONSEQUENCE = "violation consequence"
# Wording that no test can fail. Reported, not refused: a person decides whether it matters.
VAGUE = ("appropriate", "as needed", "as required", "easy", "easily", "efficient", "etc", "fast", "flexible",
         "intuitive", "quickly", "reasonable", "robust", "seamless", "simple", "user-friendly", "where possible")


class Spec:
    def __init__(self, path: str, text: str):
        self.path, self.text = path, text
        self.name = path.rsplit("/", 1)[-1]
        self.delta = path.startswith(DELTA_DIR)
        self.facts: dict | None = None
        self.sections: dict[str, str] = {}
        self.problem: str | None = None
        found = FRONT.match(text)
        if not found:
            self.problem = "the file does not start with a block of facts between two --- lines"
            return
        try:
            facts = yaml.safe_load(found.group(1))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            self.problem = "the block of facts is not valid YAML" + (f" (line {mark.line + 2})" if mark else "")
            return
        if not isinstance(facts, dict):
            self.problem = "the block of facts is empty"
            return
        self.facts = facts
        body = found.group(2)
        heads = list(SECTION.finditer(body))
        for index, head in enumerate(heads):
            end = heads[index + 1].start() if index + 1 < len(heads) else len(body)
            self.sections[head.group(1).strip().lower()] = body[head.end():end].strip()

    @property
    def id(self) -> str | None:
        value = (self.facts or {}).get("id")
        return value if isinstance(value, str) else None


def is_spec(path: str) -> bool:
    return (path.startswith(PRODUCT_DIR) or path.startswith(DELTA_DIR)) and path.endswith(".md") \
        and path.rsplit("/", 1)[-1].lower() != "readme.md"


def filled(value) -> bool:
    return value not in (None, "", [], {}) and not (isinstance(value, str) and not value.strip())


def as_list(value) -> list:
    return value if isinstance(value, list) else ([] if value is None else [value])


def check_spec(spec: Spec, ids: dict[str, list[str]], exists, teams: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """(missing, notes) for one specification. `ids`: id -> paths that carry it, in the whole
    repository. `exists(path)`: is this file in the repository. `teams`: team -> members."""
    missing: list[str] = []
    notes: list[str] = []
    if not FILE_NAME.match(spec.name):
        missing.append(f"file name: '{spec.name}' is not SPEC-<number>-<short-name>.md "
                       "(DELTA-<number>-... for a customer's delta; lowercase, hyphens)")
    if spec.facts is None:
        missing.append(spec.problem)
        return missing, notes
    facts = spec.facts

    for field, meaning in REQUIRED.items():
        if not filled(facts.get(field)):
            missing.append(f"{field}: {meaning}")
    for field, allowed in (("type", TYPES), ("status", STATUSES), ("authority", AUTHORITIES), ("scope", SCOPES)):
        value = facts.get(field)
        if filled(value) and value not in allowed:
            missing.append(f"{field}: is {value!r}; use one of {', '.join(allowed)}")

    spec_id = facts.get("id")
    if filled(spec_id):
        if not (isinstance(spec_id, str) and SPEC_ID.match(spec_id)):
            missing.append(f"id: is {spec_id!r}; use SPEC-<number> (DELTA-<number> for a customer's delta)")
        else:
            if not spec.name.startswith(spec_id + "-") and spec.name != spec_id + ".md":
                missing.append(f"id: the file is named {spec.name} but says id: {spec_id}")
            if spec_id.startswith("DELTA") != spec.delta:
                missing.append(f"id: {spec_id} in {spec.path}; a product's specifications are SPEC-<number> in "
                               f"{PRODUCT_DIR}, a customer's deltas are DELTA-<number> in {DELTA_DIR}")
            others = [p for p in ids.get(spec_id, []) if p != spec.path]
            if others:
                missing.append(f"id: {spec_id} is already the id of {', '.join(others)}")
    work_item = facts.get("work_item")
    if filled(work_item) and not (isinstance(work_item, str) and WORK_ITEM.match(work_item)):
        missing.append(f"work_item: is {work_item!r}; write it as OP#<number>")
    owner = facts.get("owner")
    if filled(owner) and teams:
        people = {member for members in teams.values() for member in members}
        if owner not in teams and owner not in people:
            missing.append(f"owner: {owner!r} is neither a team nor a person in the platform file "
                           f"(teams: {', '.join(sorted(teams))})")

    # What the kind of specification asks for.
    if facts.get("type") == "invariant":
        tests = as_list(facts.get("verified_by"))
        if not tests:
            missing.append("verified_by: an invariant names the test file that fails when it is broken")
        for test in tests:
            if not (isinstance(test, str) and exists(test)):
                missing.append(f"verified_by: {test!r} is not a file in this repository")
        if not spec.sections.get(CONSEQUENCE):
            missing.append("section '## Violation consequence': what happens, and to whom, when the invariant is broken")
    for link in LINKS:
        for other in as_list(facts.get(link)):
            if other == spec_id:
                missing.append(f"{link}: {other} names itself")

    if spec.delta:
        if facts.get("scope") == "product":
            missing.append("scope: a delta belongs to one customer; write scope: customer")
        for field, meaning in (("customer", "which customer the delta is for"),
                               ("product_version", "the product version it is a delta to, for example \"1.8\"")):
            if not filled(facts.get(field)):
                missing.append(f"{field}: {meaning}")
        delta = facts.get("delta")
        named = {k: as_list((delta or {}).get(k)) for k in ("adds", "changes", "removes")} if isinstance(delta, dict) else {}
        if not any(named.values()):
            missing.append("delta: what it does to the product's rules: adds, changes or removes (a list of each)")
        if isinstance(delta, dict) and set(delta) - {"adds", "changes", "removes"}:
            missing.append(f"delta: only adds, changes and removes are understood, not "
                           f"{', '.join(sorted(set(delta) - {'adds', 'changes', 'removes'}))}")
    elif facts.get("scope") == "customer":
        missing.append(f"scope: customer, but the file is in {PRODUCT_DIR}; a customer's rules are deltas in {DELTA_DIR}")

    for section, meaning in SECTIONS.items():
        if not spec.sections.get(section):
            missing.append(f"section '## {section.capitalize()}': {meaning}")
    statements = NUMBERED.findall(spec.sections.get("what must be true", ""))
    if spec.sections.get("what must be true") and not statements:
        missing.append("section '## What must be true': write the rule as numbered statements (1. ...), "
                       "so that tests and reviews can cite each one")

    # Worth a look, not required.
    unknown = sorted(set(facts) - set(REQUIRED) - set(OPTIONAL) - set(CONDITIONAL))
    if unknown:
        notes.append(f"not understood and ignored: {', '.join(unknown)} (a typing mistake?)")
    empty = [field for field in OPTIONAL if not filled(facts.get(field))]
    if empty:
        notes.append("not filled: " + ", ".join(empty))
    review = facts.get("review")
    if isinstance(review, dict) and isinstance(review.get("date"), datetime.date) and review["date"] < datetime.date.today():
        notes.append(f"review: the review date {review['date']} has passed")
    for number, statement in enumerate(statements, 1):
        words = [w for w in VAGUE if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", statement, re.I)]
        if words:
            notes.append(f"statement {number} says {', '.join(repr(w) for w in words)}: could a test fail it?")
    return missing, notes


def links(spec: Spec, kind: str) -> list[str]:
    return [other for other in as_list((spec.facts or {}).get(kind)) if isinstance(other, str)]


def check_relations(spec: Spec, by_id: dict[str, Spec], exists) -> tuple[list[tuple[str, set[str]]], list[str]]:
    """What is wrong between this specification and others: ([(message, files it involves)], notes).
    The files let a merge request be held to what it broke in a specification it did not touch."""
    wrong: list[tuple[str, set[str]]] = []
    notes: list[str] = []
    if spec.facts is None or not spec.id:
        return wrong, notes
    facts, status = spec.facts, spec.facts.get("status")

    def other_spec(kind: str, name) -> Spec | None:
        found = by_id.get(name) if isinstance(name, str) else None
        if found is None and name != spec.id:
            wrong.append((f"{kind}: {name!r} is not a specification in this repository", {"(deleted)"}))
        return None if found is spec else found

    def state(other: Spec) -> str:
        return str((other.facts or {}).get("status"))

    for name in as_list(facts.get("supersedes")):
        other = other_spec("supersedes", name)
        if other is None:
            continue
        if status == "accepted" and state(other) == "accepted":
            wrong.append((f"supersedes: {name} is still accepted. Two rules would be in force; mark {name} "
                          "as superseded in the same merge request", {other.path}))
        rank = {authority: index for index, authority in enumerate(AUTHORITIES)}
        mine, theirs = rank.get(facts.get("authority")), rank.get((other.facts or {}).get("authority"))
        if mine is not None and theirs is not None and mine > theirs:
            notes.append(f"supersedes: {name} has the higher authority ({AUTHORITIES[theirs]} over "
                         f"{AUTHORITIES[mine]}); its owner decides whether it can be replaced")
    if status == "superseded" and not any(spec.id in links(other, "supersedes") and state(other) in IN_FORCE
                                          for other in by_id.values() if other is not spec):
        wrong.append(("status: superseded, but no specification in force names it under supersedes. "
                      "A rule is replaced by another rule, or it is retired",
                      {other.path for other in by_id.values() if spec.id in links(other, "supersedes")} | {"(deleted)"}))
    for kind in ("extends", "depends_on"):
        for name in as_list(facts.get(kind)):
            other = other_spec(kind, name)
            if other is not None and status in IN_FORCE and state(other) not in IN_FORCE:
                wrong.append((f"{kind}: {name} is {state(other)}; "
                              + ("extend" if kind == "extends" else "depend on") + " the rule that is in force", {other.path}))

    # Following supersedes, extends and depends_on from here must never lead back here.
    trail, seen = [(spec.id, [spec.id])], set()
    while trail:
        current, way = trail.pop()
        for kind in LINKS:
            for name in links(by_id[current], kind) if current in by_id else []:
                if name == spec.id and len(way) == 1:
                    continue                      # naming itself is already said by the form check
                if name == spec.id:
                    wrong.append((f"a circle of links: {' -> '.join([*way, name])}",
                                  {by_id[step].path for step in way if step in by_id}))
                    trail = []
                    break
                if name not in seen and name in by_id:
                    seen.add(name)
                    trail.append((name, [*way, name]))
            else:
                continue
            break

    if spec.delta:
        delta = facts.get("delta") if isinstance(facts.get("delta"), dict) else {}
        for kind in ("changes", "removes"):
            for name in as_list(delta.get(kind)):
                other = by_id.get(name) if isinstance(name, str) and name.startswith("SPEC-") else None
                if other is None:
                    wrong.append((f"delta.{kind}: {name!r} is not a product specification in this repository", {"(deleted)"}))
                    continue
                theirs = other.facts or {}
                if theirs.get("type") == "invariant":
                    wrong.append((f"delta.{kind}: {name} is an invariant; no customer's delta may "
                                  f"{kind[:-1]} it. Raise it with its owner ({theirs.get('owner')})", {other.path}))
                elif state(other) not in IN_FORCE:
                    wrong.append((f"delta.{kind}: {name} is {state(other)}; a delta refers to the rule in force", {other.path}))
                elif kind == "changes" and not filled(theirs.get("bounds")):
                    wrong.append((f"delta.changes: {name} declares no bounds, so nothing in it may vary by customer. "
                                  f"Its owner ({theirs.get('owner')}) adds bounds to {name} first", {other.path}))

    if facts.get("type") == "invariant" and status in IN_FORCE:
        for test in as_list(facts.get("verified_by")):
            if isinstance(test, str) and not exists(test):
                wrong.append((f"verified_by: {test} is not in this repository any more; "
                              f"the invariant {spec.id} has lost its test", {test}))

    subject = facts.get("subject")
    if filled(subject) and status == "accepted":
        related = set(links(spec, "supersedes")) | set(links(spec, "extends")) | set(links(spec, "depends_on"))
        for other in by_id.values():
            theirs = other.facts or {}
            if other is spec or theirs.get("subject") != subject or theirs.get("status") != "accepted" \
                    or theirs.get("scope") != facts.get("scope") or theirs.get("customer") != facts.get("customer"):
                continue
            if other.id not in related and spec.id not in {n for kind in LINKS for n in links(other, kind)}:
                notes.append(f"subject: {other.id} is accepted on the same subject ({subject}) and no relation is "
                             "declared. Does this extend it, replace it, or stand beside it? Their owners decide")
    return wrong, notes


def check_all(files: dict[str, str], changed: set[str], exists, teams: dict[str, list[str]],
              deleted: set[str] | frozenset = frozenset()):
    """Every specification in the repository is read; the ones this merge request touches are
    judged in full. One it does not touch is judged only for what this merge request did to
    it: a test it deleted, a specification it changed or removed that the other relies on.
    Returns [(path, missing, notes)] for those and [(path, count)] for untouched ones that
    were already incomplete."""
    specs = {path: Spec(path, text) for path, text in sorted(files.items()) if is_spec(path)}
    ids: dict[str, list[str]] = {}
    by_id: dict[str, Spec] = {}
    for spec in specs.values():
        if spec.id:
            ids.setdefault(spec.id, []).append(spec.path)
            by_id.setdefault(spec.id, spec)
    touched = set(changed) | set(deleted)
    spec_deleted = any(is_spec(path) for path in deleted)
    judged, old = [], []
    for path, spec in specs.items():
        missing, notes = check_spec(spec, ids, exists, teams)
        wrong, more = check_relations(spec, by_id, exists)
        if path in changed:
            # verified_by of a changed invariant is already named by the form check.
            seen = set(missing)
            relations = [message for message, _ in wrong if not message.startswith("verified_by:")]
            judged.append((path, missing + [m for m in relations if m not in seen], notes + more))
            continue
        caused = [message for message, involved in wrong
                  if involved & touched or ("(deleted)" in involved and spec_deleted)]
        if caused:
            judged.append((path, [f"(not changed here, but this merge request breaks it) {m}" for m in caused], []))
        elif missing or wrong:
            old.append((path, len(missing) + len([m for m, _ in wrong if not m.startswith("verified_by:")])))
    return judged, old


def report(judged, old, out=print) -> int:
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
    out("")
    if total:
        out(f"{total} thing(s) missing or wrong in {sum(1 for _, m, _ in judged if m)} specification(s). "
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


def read_specs(root: Path) -> dict[str, str]:
    files = {}
    for folder in (PRODUCT_DIR, DELTA_DIR):
        for path in sorted((root / folder).rglob("*.md")) if (root / folder).is_dir() else []:
            files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    return files


def main(env: dict | None = None, root: Path | None = None, out=print) -> int:
    env = dict(os.environ) if env is None else env
    root = Path(env.get("CI_PROJECT_DIR") or ".") if root is None else root
    changed, deleted = changed_paths(env)
    teams = json.loads(env.get("MATRIX_TEAMS") or "{}")

    def exists(path: str) -> bool:
        return not path.startswith("/") and ".." not in path.split("/") and (root / path).is_file()

    judged, old = check_all(read_specs(root), {p for p in changed if is_spec(p)}, exists, teams, deleted)
    return report(judged, old, out)


if __name__ == "__main__":
    sys.exit(main())
