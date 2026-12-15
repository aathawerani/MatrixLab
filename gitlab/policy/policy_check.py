#!/usr/bin/env python3
"""Merge request policy checks, run by the central pipeline in every product and customer repository.

    python3 policy_check.py request     facts of the merge request: work item, block, labels, paths
    python3 policy_check.py approvals   the approval gate: who approved, and were they allowed to

The job cannot be edited from a product repository: the pipeline that runs it lives in the
platform's policy project. Which merge request is being checked is asked from GitLab with the
job's own token, so it cannot be redirected with a pipeline variable. The rules for protected
paths are read from the *target* branch, so a merge request cannot relax the rules that judge it.

An author's own approval never counts, with one exception the platform file can grant by name:
`policy.own_approval` lists a person and the paths for which that person may approve their own
merge request (a team whose only architect also writes the specifications). It applies only
when every file the merge request changes is inside those paths, and the job's log says so.

Needs Python 3 and PyYAML.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

import yaml

RULES_FILE = ".gitlab/protected-paths.yml"
PIPELINE_FILE = ".gitlab-ci.yml"
# Names the product pipeline must not define: they belong to the central policy pipeline.
RESERVED_PIPELINE_KEYS = {"merge-request-checks", "approval-gate", "spec-checks", "publish-documents", "announce-release",
                          ".matrix-policy", "workflow"}

# Branches that are not work on one work package (section 4.4 of the operating policy).
EXEMPT_SOURCE = re.compile(r"^(main|release/.+|customer/.+|upgrade/.+)$")
WORK_BRANCH = re.compile(r"^(feature|fix|chore|hotfix|patch|change)/WP-(\d+)(-[a-z0-9]+)*$")
TITLE = re.compile(r"^OP#(\d+)\s+\S")
BLOCK = re.compile(r"```ya?ml\s*\n(.*?)\n```", re.S)
SERVICE_ACCOUNT = re.compile(r"^(project|group)_\d+_bot")

TYPES = {"feature", "fix", "hotfix", "tech-debt", "customer-change"}
RISKS = {"low", "medium", "high"}
DB = {"none", "additive", "transformational", "destructive"}
SIGNALS = {"defect", "gap", "wrong-rule", "hidden-dependency"}
DB_PATHS = ["db/changelog/**"]
SPEC_PATHS = ["docs/specs/**", "customer/specs/deltas/**"]
SPEC_BLOCK = re.compile(r"^```ya?ml[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
SPEC_FACTS = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


# ------------------------------------------------------------------ paths

def glob_to_regex(pattern: str) -> re.Pattern:
    """`*` stays inside one folder, `**` crosses folders, a trailing `/` means everything below."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile("^" + out + "$")


def matching(paths: list[str], patterns: list[str]) -> list[str]:
    compiled = [glob_to_regex(p) for p in patterns]
    return [p for p in paths if any(c.match(p) for c in compiled)]


# ------------------------------------------------------------------ facts

class Facts:
    """Everything the checks need to know about one merge request."""

    def __init__(self, *, source: str, target: str, title: str, description: str, labels: list[str],
                 author: str, changed: list[str], approvers: list[str] | None = None,
                 teams: dict[str, list[str]] | None = None, rules: list[dict] | None = None,
                 agent_team: str = "agents", pipeline_keys: list[str] | None = None,
                 spec_owners: dict[str, list[str]] | None = None,
                 own_approval: list[dict] | None = None):
        # person -> the paths for which that person may approve their own merge request
        self.own_approval = {str(e.get("person")): [str(p) for p in e.get("paths") or []]
                             for e in own_approval or [] if isinstance(e, dict)}
        self.spec_owners = dict(spec_owners or {})          # changed specification -> the owners who must approve
        self.source, self.target, self.title = source, target, title
        self.description, self.labels, self.author = description or "", list(labels), author
        self.changed = sorted(set(changed))
        self.approvers = list(approvers or [])
        self.teams = {name: set(members) for name, members in (teams or {}).items()}
        self.rules = rules or []
        self.agent_team = agent_team
        self.pipeline_keys = set(pipeline_keys or [])

    def is_agent(self, username: str) -> bool:
        return username in self.teams.get(self.agent_team, set()) or bool(SERVICE_ACCOUNT.match(username))

    def own_approval_counts(self) -> bool:
        """The author approved, is allowed to for some paths, and changed nothing outside them."""
        paths = self.own_approval.get(self.author)
        return bool(paths and self.changed and self.author in self.approvers and not self.is_agent(self.author)
                    and len(matching(self.changed, paths)) == len(self.changed))

    def block(self) -> dict | None:
        found = BLOCK.search(self.description)
        if not found:
            return None
        try:
            data = yaml.safe_load(found.group(1))
        except yaml.YAMLError:
            return None
        return data if isinstance(data, dict) else None

    def scoped(self, scope: str) -> list[str]:
        prefix = scope + "::"
        return sorted(label[len(prefix):] for label in self.labels if label.startswith(prefix))


def spec_parts(text: str | None) -> tuple[str | None, dict[str, dict]]:
    """A specification's own decision owner, and its rules and invariants by ID."""
    found = SPEC_FACTS.match(text or "")
    if not found:
        return None, {}
    try:
        facts = yaml.safe_load(found.group(1))
    except yaml.YAMLError:
        facts = None
    entries: dict[str, dict] = {}
    for block in SPEC_BLOCK.findall((text or "")[found.end():]):
        try:
            data = yaml.safe_load(block)
        except yaml.YAMLError:
            continue
        for key in ("rules", "invariants"):
            for entry in (data.get(key) or []) if isinstance(data, dict) and isinstance(data.get(key), list) else []:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    entries[entry["id"]] = entry
    return (facts.get("decisionOwner") if isinstance(facts, dict) else None), entries


def spec_owners(before: str | None, after: str | None) -> list[str]:
    """Whose approval a change to a specification needs: the decision owner of the file, and
    of every rule the change adds, alters or removes. For what already exists the owner is the
    one named before the change, so a merge request cannot hand a rule to a friendlier owner
    and approve itself. `unassigned` is nobody: the protected path's approvers stand in."""
    old_owner, old = spec_parts(before)
    new_owner, new = spec_parts(after)
    owners = {old_owner or new_owner}
    for name in set(old) | set(new):
        if old.get(name) != new.get(name):
            owners.add((old.get(name) or new[name]).get("decisionOwner") or old_owner or new_owner)
    return sorted(o for o in owners if isinstance(o, str) and o.strip() and o != "unassigned")


def parse_rules(text: str | None) -> list[dict]:
    """Rules from .gitlab/protected-paths.yml. A missing file means no protected paths."""
    if not text:
        return []
    data = yaml.safe_load(text) or {}
    rules = []
    for rule in data.get("rules") or []:
        rules.append({
            "paths": list(rule.get("paths") or []),
            "approvers": list(rule.get("approvers") or []),
            "requires_change_in": list(rule.get("requires_change_in") or []),
            "reason": rule.get("reason", ""),
        })
    return rules


# ------------------------------------------------------------------ checks
# Every check returns (name, passed, explanation).

def check_request(f: Facts) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        out.append((name, bool(ok), detail))

    reserved = sorted(f.pipeline_keys & RESERVED_PIPELINE_KEYS)
    add("pipeline file leaves the policy jobs alone", not reserved,
        f"{PIPELINE_FILE} defines {', '.join(reserved)}; those names belong to the policy pipeline" if reserved else "")

    exempt = bool(EXEMPT_SOURCE.match(f.source))
    branch = WORK_BRANCH.match(f.source)
    title = TITLE.match(f.title)
    if exempt:
        add("work item", True, f"{f.source} is a release-line branch; no work item is needed")
    else:
        add("branch names its work item", bool(branch),
            "" if branch else f"'{f.source}' is not <kind>/WP-<id>-<short-name> "
                              "(kind: feature, fix, chore, hotfix, patch or change; lowercase, hyphens)")
        add("title starts with the work item", bool(title),
            "" if title else f"'{f.title}' does not start with OP#<id> and a description")
        if branch and title:
            add("branch and title name the same work item", branch.group(2) == title.group(1),
                f"branch says WP-{branch.group(2)}, title says OP#{title.group(1)}")

    block = f.block()
    add("merge request block is present", block is not None,
        "" if block is not None else "the description must start with the ```yaml block from the template")
    if block is None:
        return out

    for key, allowed in (("type", TYPES), ("risk", RISKS), ("db", DB)):
        value = block.get(key)
        ok = value in allowed
        add(f"block: {key}", ok, "" if ok else f"{key} is {value!r}; use one of {', '.join(sorted(allowed))}")
        if ok:
            labels = f.scoped(key)
            add(f"label {key}::{value}", labels == [value],
                "" if labels == [value] else
                f"the block says {key}: {value}, the labels say {', '.join(key + '::' + l for l in labels) or 'nothing'}")

    if not exempt and title:
        stated = str(block.get("work_item", ""))
        add("block names the same work item", stated == f"OP#{title.group(1)}",
            f"block says {stated or 'nothing'}, title says OP#{title.group(1)}")

    if block.get("type") in ("fix", "hotfix"):
        signal = block.get("signal")
        ok = signal in SIGNALS
        add("fix is classified", ok, "" if ok else f"signal is {signal!r}; use one of {', '.join(sorted(SIGNALS))}")
        if ok:
            add(f"label signal::{signal}", f.scoped("signal") == [signal],
                f"the labels say {', '.join('signal::' + l for l in f.scoped('signal')) or 'nothing'}")

    assisted = block.get("ai_assisted") is True
    if f.is_agent(f.author):
        add("agent work is declared", assisted, "the author is an agent account; set ai_assisted: true")
    add("label ai::assisted matches the block", ("ai::assisted" in f.labels) == assisted,
        f"ai_assisted is {str(assisted).lower()}, the ai::assisted label is "
        f"{'present' if 'ai::assisted' in f.labels else 'absent'}")
    if assisted:
        allowed_paths = block.get("allowed_paths") or []
        add("agent task names its allowed paths", bool(allowed_paths),
            "ai_assisted merge requests list allowed_paths")
        if allowed_paths:
            outside = [p for p in f.changed if p not in matching(f.changed, list(allowed_paths))]
            add("changes stay within the allowed paths", not outside,
                "outside: " + ", ".join(outside[:10]) if outside else "")

    touched_db = matching(f.changed, DB_PATHS)
    if touched_db:
        add("database change is declared", block.get("db") != "none",
            f"{touched_db[0]} changed but the block says db: none")

    for rule in f.rules:
        needed = rule["requires_change_in"]
        touched = matching(f.changed, rule["paths"])
        if needed and touched:
            ok = bool(matching(f.changed, needed))
            add(f"change to {', '.join(rule['paths'])} carries its record", ok,
                "" if ok else f"{touched[0]} changed; the same merge request must change {' or '.join(needed)}")
    return out


def check_approvals(f: Facts) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []
    own = f.own_approval_counts()
    people = [a for a in f.approvers if (a != f.author or own) and not f.is_agent(a)]
    ignored = [a for a in f.approvers if a not in people]
    detail = f"approved by {', '.join(people)}" if people else "nobody other than the author has approved"
    if ignored:
        detail += f" (not counted: {', '.join(ignored)}; the author and agent accounts cannot approve)"
    if own and people == [f.author]:
        # Said in the name, so it is in the log of every merge request that used it.
        out.append((f"approved by its author {f.author}, whom the platform file allows to approve their own "
                    f"changes to {', '.join(f.own_approval[f.author])}", True, detail))
    else:
        out.append(("approved by a person who is not the author", bool(people), detail))

    for rule in f.rules:
        if not rule["approvers"]:
            continue
        touched = matching(f.changed, rule["paths"])
        if not touched:
            continue
        owners = set().union(*(f.teams.get(team, set()) for team in rule["approvers"]))
        by = sorted(set(people) & owners)
        name = f"{', '.join(rule['paths'])} approved by {' or '.join(rule['approvers'])}"
        out.append((name, bool(by),
                    f"approved by {', '.join(by)}" if by else
                    f"{touched[0]} changed; needs approval from a member of {' or '.join(rule['approvers'])}"))

    # A rule is changed only with its decision owner: the team or person the specification names.
    for path, owner in sorted((path, owner) for path, owners in f.spec_owners.items() for owner in owners):
        owners = set(f.teams[owner]) if owner in f.teams else {owner}
        able = {o for o in owners if (o != f.author or own) and not f.is_agent(o)}
        name = f"{path} approved by its decision owner ({owner})"
        if not able:
            out.append((name, True, ""))       # the owner is the author: the protected path's approvers stand in
            continue
        by = sorted(set(people) & able)
        out.append((name, bool(by), f"approved by {', '.join(by)}" if by else
                    f"needs approval from {owner}" + (f" ({', '.join(sorted(able))})" if owner in f.teams else "")))
    return out


# ------------------------------------------------------------------ GitLab

class GitLab:
    def __init__(self, base: str, ca_file: str | None = None):
        self.base = base.rstrip("/")
        self.ctx = ssl.create_default_context()
        if ca_file and os.path.exists(ca_file):
            self.ctx.load_verify_locations(cafile=ca_file)

    def get(self, path: str, header: tuple[str, str], raw: bool = False, missing_ok: bool = False):
        req = urllib.request.Request(self.base + path)
        req.add_header(*header)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=60) as resp:
                body = resp.read().decode()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            raise SystemExit(f"policy check: GET {path.split('?')[0]} -> HTTP {exc.code}") from None
        return body if raw else json.loads(body)

    def pages(self, path: str, header: tuple[str, str]) -> list:
        out, page = [], 1
        while True:
            chunk = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}", header)
            out += chunk
            if len(chunk) < 100:
                return out
            page += 1


def load_facts(env: dict) -> Facts:
    for name in ("CI_API_V4_URL", "CI_JOB_TOKEN"):
        if not env.get(name):
            raise SystemExit(f"policy check: {name} is not set; this runs inside a GitLab pipeline job")
    gate = env.get("MATRIX_GATE_TOKEN")
    if not gate:
        raise SystemExit("policy check: the project variable MATRIX_GATE_TOKEN is missing. "
                         "It is created by the platform configuration (gitlab/opentofu); apply it again.")
    api = GitLab(env["CI_API_V4_URL"], env.get("CI_SERVER_TLS_CA_FILE"))
    token = ("PRIVATE-TOKEN", gate)

    # Ask GitLab which pipeline this job belongs to, instead of trusting variables.
    job = api.get("/job", ("JOB-TOKEN", env["CI_JOB_TOKEN"]))
    ref = job["pipeline"]["ref"]
    found = re.match(r"^refs/merge-requests/(\d+)/", ref)
    if not found:
        raise SystemExit(f"policy check: this pipeline is for {ref}, not for a merge request")
    project, iid, sha = job["pipeline"]["project_id"], found.group(1), job["pipeline"]["sha"]
    base = f"/projects/{project}/merge_requests/{iid}"

    mr = api.get(base, token)
    diffs = api.pages(base + "/diffs", token)
    changed = [d[k] for d in diffs for k in ("old_path", "new_path") if d.get(k)]
    approvals = api.get(base + "/approvals", token)

    def file_at(path: str, ref: str) -> str | None:
        quoted = urllib.parse.quote(path, safe="")
        return api.get(f"/projects/{project}/repository/files/{quoted}/raw?ref={urllib.parse.quote(ref, safe='')}",
                       token, raw=True, missing_ok=True)

    pipeline_text = file_at(PIPELINE_FILE, sha)
    try:
        pipeline = yaml.safe_load(pipeline_text) if pipeline_text else {}
    except yaml.YAMLError:
        pipeline = {}
    owners = {}
    for path in sorted(set(matching(changed, SPEC_PATHS))):
        if path.endswith(".md"):
            needed = spec_owners(file_at(path, mr["target_branch"]), file_at(path, sha))
            if needed:
                owners[path] = needed
    return Facts(
        spec_owners=owners,
        source=mr["source_branch"], target=mr["target_branch"], title=mr["title"],
        description=mr.get("description") or "", labels=mr.get("labels") or [],
        author=mr["author"]["username"], changed=changed,
        approvers=[a["user"]["username"] for a in approvals.get("approved_by") or []],
        teams=json.loads(env.get("MATRIX_TEAMS") or "{}"),
        rules=parse_rules(file_at(RULES_FILE, mr["target_branch"])),
        agent_team=env.get("MATRIX_AGENT_TEAM") or "agents",
        own_approval=json.loads(env.get("MATRIX_OWN_APPROVAL") or "[]"),
        pipeline_keys=list(pipeline) if isinstance(pipeline, dict) else [],
    )


def report(results: list[tuple[str, bool, str]], out=print) -> int:
    for name, ok, detail in results:
        out(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"\n      {detail}" if detail and not ok else ""))
    failed = sum(1 for _, ok, _ in results if not ok)
    out("")
    out("All checks passed." if not failed else
        f"{failed} check(s) failed. Correct the merge request, then run this job again.")
    return 1 if failed else 0


def main(argv: list[str] | None = None, env: dict | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["request"], ["approvals"]):
        print("usage: policy_check.py request|approvals", file=sys.stderr)
        return 2
    facts = load_facts(dict(os.environ) if env is None else env)
    return report(check_request(facts) if argv == ["request"] else check_approvals(facts))


if __name__ == "__main__":
    sys.exit(main())
