#!/usr/bin/env python3
"""Prove the GitLab operating policy by trying to break it. LAB ONLY.

Acts as the example users (a developer, a lead, an architect, a coding agent) and tries
each scenario: things that must be refused, and things that must work. Prints a table and
exits with status 1 if any scenario did not go as the policy says.

    sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml
    sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml --only release

It creates branches, merge requests and one small merged change in the first product, and
a throw-away project in the sandbox group. It refuses to run unless the configuration file
says `simulation: {enabled: true}`. Never enable that on a real instance.

The users' tokens are created for the run, kept in memory only, never printed, and revoked
at the end. Merge requests are closed at the end and stay visible for inspection.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from configure import Api, ApiError, ConfigError, load_config, quote, read_token  # noqa: E402
import release as release_tool  # noqa: E402

REFUSED = {400, 401, 403, 404, 405, 406, 409, 422}
NOT_MERGEABLE = {405, 406, 422}   # the merge request is not in a state that can merge
NOT_PERMITTED = {401, 403}        # this user may not merge it
NOT_ALLOWED = {400, 403}          # seen, but refused
FINISHED = {"success", "failed", "canceled", "skipped"}
CHECKS, GATE, SPECS, REVIEW = "merge-request-checks", "approval-gate", "spec-checks", "spec-review"
# Work packages 9000-9199 belong to the simulation.
SIMULATION_BRANCH = re.compile(r"^(feature|fix|chore|patch)/(WP-9[01]\d\d-.+|no-work-item-.+)$")


class Simulation:
    def __init__(self, admin, cfg: dict, user_api, out=print, run_id: str | None = None,
                 sleep=time.sleep, pipeline_timeout: int = 1200, releases=None, documents=None, chat=None,
                 planning=None, job_log=None):
        self.job_log = job_log or self.read_job_log  # job_log(project id, job id) -> the job's log
        self.admin, self.cfg, self.user_api, self.out, self.sleep = admin, cfg, user_api, out, sleep
        self.releases = releases
        self.planning = planning  # work packages in the planning tool: .create(subject) -> number, .shows(number, text)
        self.documents = documents  # documents(path) -> bool: is this file in the documents system?
        self.chat = chat  # chat(channel, text) -> bool: is there a message with this text in this channel?
        self.run_id = run_id or time.strftime("%m%d%H%M")
        self.timeout = pipeline_timeout
        self.results: list[tuple[str, str, str, str, bool]] = []
        self.merge_requests: list[tuple[int, int]] = []
        teams = cfg["teams"]
        cast = (cfg.get("simulation") or {}).get("cast") or {}
        agent_team = (cfg.get("policy") or {}).get("agent_team", "agents")

        def first(team: str) -> str:
            members = (teams.get(team) or {}).get("members") or []
            if not members:
                raise ConfigError(f"simulation: team '{team}' has no members; set simulation.cast")
            return members[0]

        self.developer = cast.get("developer") or first("developers")
        self.lead = cast.get("lead") or first("leads")
        self.architect = cast.get("architect") or first("architects")
        self.agent = cast.get("agent") or first(agent_team)
        self.release_manager = cast.get("release_manager") or first("release-managers")
        # A decision owner for a specification who is not an architect: the approval of the
        # architects alone must then not be enough.
        busy = {self.developer, self.architect, self.agent}
        self.owner_team, self.owner = next(
            ((team, member) for team, spec in teams.items()
             if team not in ("developers", "architects", agent_team) and spec.get("gitlab", True)
             for member in (spec.get("members") or []) if member not in busy), (None, None))
        self.product = sorted(cfg["products"])[0]
        self.project_path = f"{cfg['groups']['products']}/{self.product}"
        self.pid: int | None = None

    # ------------------------------------------------------------ recording

    def record(self, sid: str, text: str, expected: str, observed: str, ok: bool) -> bool:
        self.results.append((sid, text, expected, observed, ok))
        self.out(f"  {'PASS' if ok else 'FAIL'}  {sid}  {text}\n        expected: {expected}; observed: {observed}")
        return ok

    def refused(self, sid: str, text: str, action, because: tuple[str, set[int]] | None = None) -> bool:
        """`because` names the reason and its HTTP statuses, when any refusal is not good enough."""
        reason, statuses = because or ("", REFUSED)
        expected = f"refused{' because ' + reason if reason else ''}"
        try:
            action()
        except ApiError as exc:
            return self.record(sid, text, expected, f"refused (HTTP {exc.status})", exc.status in statuses)
        return self.record(sid, text, expected, "ALLOWED", False)

    def allowed(self, sid: str, text: str, action):
        try:
            value = action()
        except ApiError as exc:
            self.record(sid, text, "allowed", f"REFUSED (HTTP {exc.status}: {str(exc)[-120:]})", False)
            return None
        self.record(sid, text, "allowed", "allowed", True)
        return value if value is not None else True

    def status(self, sid: str, text: str, job: str, expected: str, observed: str) -> bool:
        return self.record(sid, text, f"{job} {expected}", f"{job} {observed}", observed == expected)

    # ------------------------------------------------------------ GitLab helpers

    def project(self, path: str | None = None) -> str:
        return f"/projects/{quote(path)}" if path else f"/projects/{self.pid}"

    def commit(self, api, branch: str, files: dict[str, str], message: str, start: str | None = None):
        there = getattr(self, "replaces", ())
        # A file given as None is taken away on the branch, if the product has it.
        body = {"branch": branch, "commit_message": message,
                "actions": [{"action": "update" if p in there else "create", "file_path": p, "content": c}
                            for p, c in files.items() if c is not None]
                + [{"action": "delete", "file_path": p} for p, c in files.items() if c is None and p in there]}
        if start:
            body["start_branch"] = start
        return api.request("POST", self.project() + "/repository/commits", body)

    def open_mr(self, user: str, branch: str, title: str, block: dict, labels: list[str],
                files: dict[str, str] | None, target: str = "main", start: str | None = None) -> int:
        """Open a merge request. With files, commit them on a new branch from `start` (default:
        the target); without, the new branch simply points at `start` (a tag, for a patch)."""
        api = self.user_api(user)
        if files:
            self.commit(api, branch, files, title, start=start or target)
        else:
            api.request("POST", self.project() + "/repository/branches", {"branch": branch, "ref": start})
        description = "```yaml\n" + yaml.safe_dump(block, sort_keys=False) + "```\n\nCreated by gitlab/simulate.py."
        mr = api.request("POST", self.project() + "/merge_requests", {
            "source_branch": branch, "target_branch": target, "title": title,
            "description": description, "labels": ",".join(labels)})
        self.merge_requests.append((self.pid, mr["iid"]))
        return mr["iid"]

    def jobs(self, iid: int) -> dict[str, dict]:
        """Wait for the merge request's pipeline; return its jobs by name (latest attempt)."""
        deadline, shown = time.time() + self.timeout, False
        while True:
            pipelines = self.admin.get(self.project() + f"/merge_requests/{iid}/pipelines")
            if pipelines and pipelines[0]["status"] in FINISHED:
                break
            if time.time() > deadline:
                state = pipelines[0]["status"] if pipelines else "no pipeline was created"
                return {"": {"status": f"timed out ({state})"}}
            if not shown:
                self.out(f"        waiting for the pipeline of merge request !{iid} ...")
                shown = True
            self.sleep(5)
        pipeline = pipelines[0]
        jobs = self.admin.list(self.project() + f"/pipelines/{pipeline['id']}/jobs")
        if not jobs:
            detail = self.admin.get(self.project() + f"/pipelines/{pipeline['id']}")
            return {"": {"status": f"no jobs ({detail.get('yaml_errors') or pipeline['status']})"}}
        latest: dict[str, dict] = {}
        for job in sorted(jobs, key=lambda j: j["id"]):
            latest[job["name"]] = job
        return latest

    def tag_job(self, pid: int, tag: str, name: str) -> str:
        """Wait for the pipeline of a tag; return the status of one of its jobs."""
        deadline, shown = time.time() + self.timeout, False
        while True:
            pipelines = self.admin.get(f"/projects/{pid}/pipelines", {"ref": tag})
            if pipelines and pipelines[0]["status"] in FINISHED:
                break
            if time.time() > deadline:
                return f"timed out ({pipelines[0]['status'] if pipelines else 'no pipeline was created'})"
            if not shown:
                self.out(f"        waiting for the pipeline of the tag {tag} ...")
                shown = True
            self.sleep(5)
        jobs = {j["name"]: j["status"] for j in self.admin.list(f"/projects/{pid}/pipelines/{pipelines[0]['id']}/jobs")}
        return jobs.get(name, "did not run")

    def job_status(self, iid: int, name: str) -> str:
        jobs = self.jobs(iid)
        if name in jobs:
            return jobs[name]["status"]
        return jobs.get("", {}).get("status", "missing")

    def rerun(self, iid: int, name: str, user: str) -> str:
        jobs = self.jobs(iid)
        if name not in jobs:
            return "missing"
        new = self.user_api(user).request("POST", self.project() + f"/jobs/{jobs[name]['id']}/retry")
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            job = self.admin.get(self.project() + f"/jobs/{new['id']}")
            if job["status"] in FINISHED:
                return job["status"]
            self.sleep(5)
        return "timed out"

    def read_job_log(self, pid: int, job: int) -> str:
        request = urllib.request.Request(f"{self.admin.base}/projects/{pid}/jobs/{job}/trace")
        request.add_header("PRIVATE-TOKEN", self.admin.token)
        with urllib.request.urlopen(request, context=self.admin.ctx, timeout=60) as response:
            return response.read().decode(errors="replace")

    def approve(self, iid: int, user: str) -> None:
        try:
            self.user_api(user).request("POST", self.project() + f"/merge_requests/{iid}/approve")
        except ApiError:
            pass  # GitLab itself may refuse (for example the author); the gate is what is tested

    def merge(self, iid: int, user: str, patient: bool = False):
        attempts = 12 if patient else 1  # GitLab needs a moment to notice a pipeline turned green
        for attempt in range(attempts):
            try:
                return self.user_api(user).request("PUT", self.project() + f"/merge_requests/{iid}/merge")
            except ApiError as exc:
                if attempt == attempts - 1 or exc.status not in (405, 406, 422):
                    raise
                self.sleep(5)

    def block(self, work_item: int, **extra) -> dict:
        return {"work_item": f"OP#{work_item}", "type": "feature", "risk": "low", "db": "none", **extra}

    LABELS = ["type::feature", "risk::low", "db::none"]

    # ------------------------------------------------------------ scenarios

    def access(self) -> None:
        self.out("\nAccess rules (no pipeline involved)")
        dev, lead, agent, rid = self.user_api(self.developer), self.user_api(self.lead), self.user_api(self.agent), self.run_id
        # "Not found" would mean the person cannot see the project at all: a different fault.
        protected = ("the branch or tag is protected", NOT_ALLOWED)
        for sid, who, api in (("A1", self.developer, dev), ("A2", self.lead, lead), ("A3", self.agent, agent)):
            self.refused(sid, f"{who} commits straight to main of {self.project_path}",
                         lambda api=api, sid=sid: self.commit(api, "main", {f"sim/{sid}-{rid}.txt": "x"}, "direct push"),
                         because=protected)
        self.refused("A4", f"{self.developer} creates a release tag",
                     lambda: dev.request("POST", self.project() + "/repository/tags",
                                         {"tag_name": f"v0.0.{rid}", "ref": "main"}), because=protected)
        self.refused("A5", f"{self.developer} creates a branch named release/0.{rid}",
                     lambda: dev.request("POST", self.project() + "/repository/branches",
                                         {"branch": f"release/0.{rid}", "ref": "main"}), because=protected)
        self.allowed("A6", f"{self.developer} creates a work branch",
                     lambda: self.commit(dev, f"chore/WP-9000-access-{rid}", {f"sim/A6-{rid}.txt": "x"},
                                         "OP#9000 work branch", start="main"))

        groups = self.cfg["groups"]
        products = self.admin.get(f"/groups/{quote(groups['products'])}")
        sandbox = self.admin.get(f"/groups/{quote(groups['sandbox'])}")
        self.refused("A7", f"{self.developer} creates a project in {groups['products']}/",
                     lambda: dev.request("POST", "/projects", {"name": f"sim-{rid}", "namespace_id": products["id"]}))
        made = self.allowed("A8", f"{self.developer} creates a project in {groups['sandbox']}/ (the sandbox)",
                            lambda: dev.request("POST", "/projects", {"name": f"sim-{rid}", "namespace_id": sandbox["id"]}))
        if isinstance(made, dict):
            try:
                self.admin.request("DELETE", f"/projects/{made['id']}")
            except ApiError:
                pass

        developers = set((self.cfg["teams"].get("developers") or {}).get("members") or [])
        for customer, entry in sorted((self.cfg.get("customers") or {}).items()):
            members = set(entry.get("members") or [])
            if not entry.get("isolated") or not entry.get("products"):
                continue
            path = f"{groups['customers']}/{customer}/{sorted(entry['products'])[0]}"
            outsiders, insiders = sorted(developers - members), sorted(members)
            if outsiders:
                self.refused("A9", f"{outsiders[0]} (not assigned) opens the isolated {path}",
                             lambda: self.user_api(outsiders[0]).get(self.project(path)))
            if insiders:
                self.allowed("A10", f"{insiders[0]} (assigned) opens {path}",
                             lambda: self.user_api(insiders[0]).get(self.project(path)))
            break

    def pipeline(self) -> None:
        self.out("\nMerge request rules (each waits for a pipeline; this takes several minutes)")
        rid, dev = self.run_id, self.developer

        # Open the merge requests that must fail first, so their pipelines queue together.
        bad_branch = self.open_mr(dev, f"feature/no-work-item-{rid}", "OP#9001 Branch without a work item",
                                  self.block(9001), self.LABELS, {f"sim/P1-{rid}.txt": "x"})
        wrong_label = self.open_mr(dev, f"feature/WP-9002-labels-{rid}", "OP#9002 Labels disagree with the block",
                                   self.block(9002, risk="low"), ["type::feature", "risk::high", "db::none"],
                                   {f"sim/P2-{rid}.txt": "x"})
        no_record = self.open_mr(dev, f"chore/WP-9003-guardrail-{rid}", "OP#9003 Relax a guardrail without an ADR",
                                 self.block(9003), self.LABELS, {f"tests/architecture/sim-{rid}.txt": "x"})
        strayed = self.open_mr(self.agent, f"feature/WP-9004-agent-{rid}", "OP#9004 A change outside the paths of its task",
                               self.block(9004, allowed_paths=["backend/**"]), self.LABELS,
                               {f"backend/sim-{rid}.txt": "x", f"web/sim-{rid}.txt": "x"})
        self.status("P1", "branch name without a work item", CHECKS, "failed", self.job_status(bad_branch, CHECKS))
        self.status("P2", "labels that disagree with the merge request block", CHECKS, "failed",
                    self.job_status(wrong_label, CHECKS))
        self.status("P3", "guardrail test changed without an ADR", CHECKS, "failed", self.job_status(no_record, CHECKS))
        self.status("P4", f"{self.agent} changes a file outside the paths the merge request allows", CHECKS, "failed",
                    self.job_status(strayed, CHECKS))

        # A correct change, taken through approval to merge.
        # Where planning is linked, this one is about a real work package, to see the link work.
        item = self.planning.create(f"Simulation {rid}: a correct change") if self.planning else 9005
        good = self.open_mr(dev, f"feature/WP-{item}-good-{rid}", f"OP#{item} A correct change",
                            self.block(item), self.LABELS, {f"sim/P5-{rid}.txt": "x"})
        self.status("P5", "correct merge request passes the checks", CHECKS, "success", self.job_status(good, CHECKS))
        self.status("P6", "without any approval", GATE, "failed", self.job_status(good, GATE))
        # 401 would mean the lead may not merge at all, which is a different (wrong) reason.
        self.refused("P7", f"{self.lead} merges while the gate is red", lambda: self.merge(good, self.lead),
                     because=("the pipeline is red", NOT_MERGEABLE))
        self.approve(good, dev)
        self.status("P8", f"after the author {dev} approves their own work", GATE, "failed", self.rerun(good, GATE, dev))
        self.approve(good, self.agent)
        self.status("P9", f"after the agent {self.agent} approves", GATE, "failed", self.rerun(good, GATE, dev))
        self.approve(good, self.lead)
        self.status("P10", f"after {self.lead} approves", GATE, "success", self.rerun(good, GATE, dev))
        self.refused("P11", f"{dev} (a developer) merges the approved merge request", lambda: self.merge(good, dev),
                     because=("developers may not merge", NOT_PERMITTED))
        self.allowed("P12", f"{self.lead} merges the approved merge request",
                     lambda: self.merge(good, self.lead, patient=True))

        # A protected path needs its owners, not just any approver.
        adr = self.open_mr(dev, f"chore/WP-9006-adr-{rid}", "OP#9006 Change an architecture decision record",
                           self.block(9006), self.LABELS, {f"docs/adr/ADR-9006-sim-{rid}.md": "# Simulation\n"})
        self.jobs(adr)
        self.approve(adr, self.lead)
        self.status("P13", f"ADR change approved only by {self.lead} (not an architect)", GATE, "failed",
                    self.rerun(adr, GATE, dev))
        self.approve(adr, self.architect)
        self.status("P14", f"ADR change after the architect {self.architect} approves", GATE, "success",
                    self.rerun(adr, GATE, dev))

        if self.planning:
            shown = self.planning.shows(item, f"merge_requests/{good}")
            self.record("P15", f"the merge request named work package OP#{item}: the planning tool shows it there",
                        "shown", "shown" if shown else "NOT SHOWN", shown)

    def spec_files(self, number: int, rules: list[dict] | None = None, story_parent: str | None = None,
                   work_item: bool = True, extra: dict | None = None, dropped: bool = False,
                   review: list | None | bool = True) -> dict[str, str]:
        """A feature specification in the form of docs/specs/README.md, with the roadmap index
        that goes with it: one epic, one feature, one user story with one acceptance test."""
        epic, feature, story, test = f"SIM-EP-{number}", f"SIM-F-{number}.01", f"SIM-US-{number}.01.01", f"SIM-AT-{number}"
        path = f"docs/specs/{epic}/{feature}.md"
        index = {
            epic: {"work_item": number * 10, "type": "Epic"},
            feature: {"work_item": number * 10 + 1, "type": "Feature", "parent": epic, "spec": path},
            story: {"work_item": number * 10 + 2, "type": "User story", "parent": story_parent or feature,
                    "spec": f"{path}#{story}"},
        }
        facts = {"id": feature, "title": "Hold a debit that gets no answer", "type": "feature", "partOf": epic,
                 "release": "1.0", "status": "proposed", "decisionOwner": "architects"}
        if work_item:
            facts["work_item"] = f"OP#{number * 10 + 1}"
        rules = [self.spec_rule(number)] if rules is None else rules
        text = ("---\n" + yaml.safe_dump(facts, sort_keys=False) + "---\n\n"
                f"# {feature}\n\n## User stories and acceptance tests\n\n### {story} (OP#{number * 10 + 2})\n\n"
                "As an operations officer, I want a debit without an answer to be held.\n\n"
                f"**{test}**\n\n- GIVEN a debit sent to a partner\n- WHEN no answer arrives in time\n"
                "- THEN the debit is held and is not sent again\n\n## Rules\n\n```yaml\n"
                + yaml.safe_dump({"rules": rules}, sort_keys=False) + "```\n")
        listing = {"product": "Simulation", "project": "simulation", "items": index}
        if dropped:
            # The index as openproject/roadmap.py writes it once the feature has the status Rejected.
            listing["items"] = {epic: index[epic]}
            listing["rejected"] = {feature: {"work_item": number * 10 + 1, "type": "Feature"},
                                   story: {"work_item": number * 10 + 2, "type": "User story", "under": feature}}
        files = {"docs/specs/work-items.yaml": yaml.safe_dump(listing, sort_keys=False), path: text, **(extra or {})}
        # Its review record, complete unless a scenario asks otherwise (False: none; a list: those entries).
        if review is not False:
            entries = self.review_of(rules) if review is True else review
            files[path[:-len(".md")] + ".review.yaml"] = yaml.safe_dump({"reviews": entries}, sort_keys=False)
        return files

    def review_of(self, rules: list[dict], **change) -> list[dict]:
        """One review of the rules, as docs/specs/README.md asks: two reviewers, a finding decided by the owner."""
        covers = [rule["id"] for rule in rules if rule.get("id")]
        finding = {"rule": covers[0] if covers else "?", "situation": "The partner answers one second after the time limit.",
                   "decision": "dismissed", "decidedBy": self.owner or self.architect,
                   "note": "A late answer is no answer; the rule already says so."}
        entry = {"date": datetime.date.today().isoformat(), "covers": covers,
                 "reviewers": [{"by": "reviewer-one", "brief": "gaps", "findings": [finding]},
                               {"by": "reviewer-two", "brief": "contradictions", "findings": []}]}
        entry.update(change)
        return [{key: value for key, value in entry.items() if value is not None}]

    def spec_rule(self, number: int, **facts) -> dict:
        rule = {"id": f"SIM-FR-{number}", "statement": "A debit that receives no answer in time MUST be held. It MUST NOT be retried.",
                "status": "proposed", "partOf": f"SIM-F-{number}.01", "authority": "product-default",
                "origin": [f"Simulation {self.run_id}"], "decisionOwner": self.owner_team or "architects", "scope": "product",
                "validatedBy": [f"SIM-AT-{number}"], **facts}
        return {key: value for key, value in rule.items() if value is not None}

    def spec_request(self, number: int, title: str, files: dict) -> int:
        # A product that already has its roadmap index or its glossary gets the simulation's own in its
        # place, on the branch only.
        self.replaces = {path for path in files if path in self.SEEDED and self.admin.find(
            self.project() + "/repository/files/" + quote(path), {"ref": "main"})}
        try:
            return self.spec_open(number, title, files)
        finally:
            self.replaces = set()

    def spec_open(self, number: int, title: str, files: dict) -> int:
        return self.open_mr(self.developer, f"chore/WP-{number}-spec-{self.run_id}", f"OP#{number} {title}",
                            self.block(number), self.LABELS, files)

    def specs(self) -> None:
        self.out("\nSpecifications (each waits for a pipeline)")
        dev = self.developer
        # No work package on the feature; a rule with no owner and no proof, whose statement obliges nobody.
        incomplete = self.spec_request(9021, "A specification with things missing", self.spec_files(
            9021, work_item=False, rules=[self.spec_rule(9021, decisionOwner=None, validatedBy=None,
                                                         statement="A debit without an answer is held.")]))
        complete = self.spec_request(9022, "A complete specification", self.spec_files(9022))
        stray = self.spec_request(9023, "A user story the roadmap places in another feature",
                                  self.spec_files(9023, story_parent="SIM-F-9023.02"))
        jobs = self.jobs(incomplete)
        self.status("S1", "a specification with things missing", SPECS, "failed",
                    jobs.get(SPECS, jobs.get("", {})).get("status", "missing"))
        log = self.job_log(self.pid, jobs[SPECS]["id"]) if SPECS in jobs else ""
        expected = ["work_item:", "decisionOwner:", "validatedBy:", "says no MUST"]
        named = [word for word in expected if word in log]
        self.record("S2", "the job's log names each thing that is missing", "names " + ", ".join(expected),
                    "names " + (", ".join(named) or "nothing"), named == expected)
        self.status("S3", "a complete specification, held to its roadmap items", SPECS, "success", self.job_status(complete, SPECS))
        if self.owner:
            self.approve(complete, self.architect)
            self.status("S4", f"its rule names {self.owner_team} as decision owner; approved only by the architect {self.architect}",
                        GATE, "failed", self.rerun(complete, GATE, dev))
            self.approve(complete, self.owner)
            self.status("S5", f"after {self.owner} ({self.owner_team}) approves as well", GATE, "success",
                        self.rerun(complete, GATE, dev))
        else:
            self.out("        no team other than developers and architects has a member to own a rule; "
                     "the owner's approval is not simulated")
        jobs = self.jobs(stray)
        self.status("S6", "a user story with a real work package, which the roadmap places in another feature", SPECS, "failed",
                    jobs.get(SPECS, {}).get("status", "missing"))
        log = self.job_log(self.pid, jobs[SPECS]["id"]) if SPECS in jobs else ""
        said = "belongs to SIM-F-9023.02 in the roadmap, not to SIM-F-9023.01" in log
        self.record("S7", "the job's log says where the story belongs", "names both features", "named" if said else "not named", said)

    # Files a product may already have on main: the simulation puts its own in their place, on the branch only.
    SEEDED = ("docs/specs/work-items.yaml", "docs/specs/glossary.yaml", "README.md", "AGENTS.md", "docs/decisions.md",
              "docs/specs/SPEC-000-example.md")

    def in_place(self, number: int) -> dict:
        """Everything a rule rests on before it can be accepted, as the repository standard asks: the
        root specifications with the module table and the data model, a README, the platform's rules
        with "This product" filled in, and no example beside a real specification."""
        def root(suffix: int, title: str, body: str, **facts) -> str:
            head = {"id": f"SIM-ROOT-{number}{suffix}", "title": title, "type": "root", "status": "accepted",
                    "decisionOwner": "architects", **facts}
            return "---\n" + yaml.safe_dump(head, sort_keys=False) + f"---\n\n# {title}\n\n{body}"

        modules = {"modules": [{"name": "Simulated", "folder": "simulated-backend/", "component": "backend", "dependsOn": []}]}
        platform = (Path(__file__).resolve().parent / "skeleton" / "AGENTS.md").read_text().split("## This product")[0]
        return {
            f"docs/specs/root/SIM-ROOT-{number}1-structure.md": root(1, "Simulated structure",
                                                                     "```yaml\n" + yaml.safe_dump(modules) + "```\n"),
            f"docs/specs/root/SIM-ROOT-{number}2-data-model.md": root(2, "Simulated data model", "One table.\n",
                                                                      holds="data-model"),
            "README.md": "# Simulation\n\n## What it is\n\nA simulated product.\n\n## This release\n\nNothing.\n\n"
                         "## Where to start\n\n`docs/specs/`.\n",
            "AGENTS.md": platform + "## This product\n\nA simulation; nothing is built.\n",
            "docs/decisions.md": "# Open points\n\n| # | Decision |\n|---|---|\n",
            self.GLOSSARY: yaml.safe_dump({"terms": [{"term": "held", "means": "Kept, and not sent again."}]}, sort_keys=False),
            "docs/specs/SPEC-000-example.md": None,
        }

    def spec_relations(self) -> None:
        self.out("\nHow rules relate (each waits for a pipeline)")
        accepted = {"status": "accepted"}

        def pair(number: int, old_status: str) -> dict:
            # A rule is set to accepted here, so everything it rests on is on the branch as well.
            return self.spec_files(number, extra=self.in_place(number), rules=[
                self.spec_rule(number, **accepted, supersedes=[f"SIM-FR-{number}9"]),
                self.spec_rule(number, id=f"SIM-FR-{number}9", status=old_status)])

        both = self.spec_request(9024, "A rule replaced, the old one left in force", pair(9024, "accepted"))
        replaced = self.spec_request(9025, "A rule replaced, the old one marked", pair(9025, "superseded"))
        delta = ("---\n" + yaml.safe_dump({
            "id": "SIM-DELTA-9026", "title": "A customer's own time limit", "type": "delta", "status": "proposed",
            "decisionOwner": "architects", "customer": "sim-bank", "release": "1.0",
            "delta": {"modifies": ["SIM-FR-9026"]}}, sort_keys=False) + "---\n\n# A customer's own time limit\n")
        varied = self.spec_request(9026, "A customer's delta that changes a rule which does not vary", self.spec_files(
            9026, extra={f"customer/specs/deltas/SIM-DELTA-9026-sim-{self.run_id}.md": delta}))
        self.status("S8", "a rule is replaced while the old one stays accepted", SPECS, "failed", self.job_status(both, SPECS))
        self.status("S9", "a rule is replaced and the old one is marked superseded", SPECS, "success",
                    self.job_status(replaced, SPECS))
        jobs = self.jobs(varied)
        self.status("S10", "a customer's delta changes a rule that names nothing a customer may vary", SPECS, "failed",
                    jobs.get(SPECS, {}).get("status", "missing"))
        log = self.job_log(self.pid, jobs[SPECS]["id"]) if SPECS in jobs else ""
        said = "names nothing a customer may vary" in log and "Its owner" in log
        self.record("S11", "the job's log says why, and whom to ask", "names the rule and its owner",
                    "named" if said else "not named", said)

    def spec_review(self) -> None:
        """Two complete rules that cannot both be obeyed. The specification check has nothing to
        say against either; the local model is asked, and its answer is advice."""
        model = (self.cfg.get("policy") or {}).get("review_model")
        if not model:
            self.out("\nNo local model is configured (policy.review_model): its review of rule statements is not simulated")
            return
        self.out(f"\nA local model compares rule statements ({model['name']}; waits for a pipeline and for the model)")
        number = 9027
        files = self.spec_files(number, rules=[
            self.spec_rule(number),
            self.spec_rule(number, id=f"SIM-FR-{number}9",
                           statement="A debit that receives no answer in time MUST be sent again once.")])
        clash = self.spec_request(number, "Two rules that cannot both be obeyed", files)
        jobs = self.jobs(clash)
        self.status("S12", "two complete rules that contradict each other: the specification check has nothing missing",
                    SPECS, "success", jobs.get(SPECS, jobs.get("", {})).get("status", "missing"))
        job = jobs.get(REVIEW, {})
        log = self.job_log(self.pid, job["id"]) if job.get("id") else ""
        wanted = ("possible contradiction", f"SIM-FR-{number} ", f"SIM-FR-{number}9 ")
        named = [word.strip() for word in wanted if word in log]
        self.record("S13", "the model's review lists the pair as a possible contradiction, with both rules",
                    "lists both rules", "lists both rules" if len(named) == 3 else "lists " + (", ".join(named) or "nothing"),
                    len(named) == 3)
        allowed = job.get("allow_failure") is True
        self.record("S14", "the review ends with a warning and cannot stop the merge request",
                    f"{REVIEW} failed, allowed to fail",
                    f"{REVIEW} {job.get('status', 'missing')}, {'allowed to fail' if allowed else 'NOT allowed to fail'}",
                    job.get("status") == "failed" and allowed)

    def spec_dropped(self) -> None:
        """A specification for a feature that was dropped from the roadmap (Rejected in OpenProject)."""
        self.out("\nAn item dropped from the roadmap (waits for a pipeline)")
        number = 9028
        gone = self.spec_request(number, "A specification for a feature the roadmap dropped", self.spec_files(number, dropped=True))
        jobs = self.jobs(gone)
        specs = jobs.get(SPECS, jobs.get("", {}))
        self.status("S15", "a specification for a feature that is Rejected in the roadmap", SPECS, "failed",
                    specs.get("status", "missing"))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        said = f"SIM-F-{number}.01 was dropped from the roadmap" in log and "No specification is written for it" in log
        self.record("S16", "the job's log says the feature was dropped from the roadmap, and what to do",
                    "says it was dropped", "says it was dropped" if said else "not said", said)

    def spec_record(self) -> None:
        """A changed rule needs a review record, where the platform asks for one (policy.review_record)."""
        if not (self.cfg.get("policy") or {}).get("review_record"):
            self.out("\nNo review record is asked for (policy.review_record): it is not simulated")
            return
        self.out("\nThe review record (each waits for a pipeline)")
        none = self.spec_request(9031, "A new rule without a review record", self.spec_files(9031, review=False))
        rule = self.spec_rule(9032)
        thin = self.review_of([rule])
        thin[0]["reviewers"] = [{"by": "reviewer-one", "brief": "gaps", "findings": [
            {"rule": rule["id"], "situation": "The partner answers late.", "decidedBy": self.agent}]}]
        half = self.spec_request(9032, "A review by one reviewer, with a finding nobody decided", self.spec_files(9032, review=thin))
        reworded = self.review_of([self.spec_rule(9033)], kind="wording", note="A comma, no change of meaning.", reviewers=None)
        wording = self.spec_request(9033, "A change of wording only", self.spec_files(9033, review=reworded))
        jobs = self.jobs(none)
        specs = jobs.get(SPECS, jobs.get("", {}))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        said = "SIM-FR-9031: review: this merge request adds it" in log
        self.status("S21", "a new rule with no review record", SPECS, "failed", specs.get("status", "missing"))
        self.record("S22", "the job's log names the rule and says what a review record needs", "named",
                    "named" if said else "not named", said)
        jobs = self.jobs(half)
        specs = jobs.get(SPECS, jobs.get("", {}))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        wanted = ("two different reviewers are needed", "nobody had the brief 'contradictions'", "decision: is None",
                  f"decidedBy: '{self.agent}' may not decide")
        named = [text for text in wanted if text in log]
        self.status("S23", "a review by one reviewer, whose finding the agent decided and left without a decision",
                    SPECS, "failed", specs.get("status", "missing"))
        self.record("S24", "the job's log names each of the four faults", "names all four",
                    "names all four" if len(named) == 4 else f"names {len(named)} of 4", len(named) == 4)
        self.status("S25", "a rule recorded as reworded only, with a note and no reviewers", SPECS, "success",
                    self.job_status(wording, SPECS))

    def spec_standard(self) -> None:
        """What a specification rests on: listed while it is proposed, asked for when it is set to accepted."""
        self.out("\nThe repository standard (each waits for a pipeline)")

        def files(number: int, status: str) -> dict:
            rule = self.spec_rule(number, status=status, origin=[f"SIM-ADR-{number}", f"SIM-ADR-{number}9"],
                                  validatedBy=[f"SIM-AT-{number}", f"FF-{number}"])
            record = ("---\n" + yaml.safe_dump({"id": f"SIM-ADR-{number}", "title": "A simulated decision", "status": "proposed",
                                                "date": datetime.date.today().isoformat(), "decisionOwner": "architects",
                                                "supersedes": [], "narrows": []}, sort_keys=False)
                      + "---\n\n## Context\n\nx\n\n## Decision\n\nx\n\n## Consequences\n\nx\n")
            structure = ("---\n" + yaml.safe_dump({"id": f"SIM-ROOT-{number}", "title": "Simulated structure", "type": "root",
                                                   "status": "proposed", "decisionOwner": "architects"}, sort_keys=False)
                         + "---\n\n```yaml\n" + yaml.safe_dump({"modules": [
                             {"name": "Simulated", "folder": "Simulated_Service/", "component": "backend", "dependsOn": []}]})
                         + "```\n")
            made = self.spec_files(number, rules=[rule], extra={
                f"docs/adr/SIM-ADR-{number}-sim-{self.run_id}.md": record,
                f"docs/specs/root/SIM-ROOT-{number}-structure.md": structure,
                f"docs/sim-plan-{number}-{self.run_id}.md": "# A working note\n"})
            path = f"docs/specs/SIM-EP-{number}/SIM-F-{number}.01.md"
            made[path] = made[path].replace("status: proposed\ndecisionOwner", f"status: {status}\ndecisionOwner", 1)
            return made

        waits = self.spec_request(9034, "Proposed work with things it rests on still missing", files(9034, "proposed"))
        asked = self.spec_request(9035, "The same work, set to accepted", files(9035, "accepted"))
        jobs = self.jobs(waits)
        specs = jobs.get(SPECS, jobs.get("", {}))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        wanted = ("Before this can be accepted", "SIM-ADR-90349 has no record in docs/adr/", 'section: has no "## Rejected"',
                  "is not <module>-<component>/ in lower case with hyphens", "FF-9034 has no file docs/fitness/",
                  f"docs/sim-plan-9034-{self.run_id}.md: does not belong at the top of docs/")
        named = [text for text in wanted if text in log]
        self.status("S26", "proposed work that cites a record nobody wrote, with a record that has no Rejected section, a "
                    "module folder off the standard, a fitness function that is not there and a working note under docs/",
                    SPECS, "success", specs.get("status", "missing"))
        self.record("S27", "the job's log lists all of it under \"Before this can be accepted\"", "lists all five",
                    "lists all five" if len(named) == len(wanted) else f"has {len(named)} of {len(wanted)} phrases",
                    len(named) == len(wanted))
        jobs = self.jobs(asked)
        specs = jobs.get(SPECS, jobs.get("", {}))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        said = ("cannot be accepted yet: SIM-FR-9035: origin: SIM-ADR-90359 has no record" in log
                and "cannot be accepted yet: SIM-FR-9035: origin: SIM-ADR-9035 is proposed" in log)
        self.status("S28", "the same work with the specification and its rule set to accepted", SPECS, "failed",
                    specs.get("status", "missing"))
        self.record("S29", "the job's log says it cannot be accepted yet, and names the record that is missing and the one "
                    "that is still proposed", "says both", "says both" if said else "not said", said)

    GLOSSARY = "docs/specs/glossary.yaml"

    def spec_glossary(self) -> None:
        """The product's words: a faulty glossary is refused; a rule that uses a word to avoid is told the term."""
        self.out("\nThe glossary (each waits for a pipeline)")
        held = {"term": "held", "means": "Kept by the product without being sent again.", "avoid": ["parked"]}
        number = 9029
        faulty = yaml.safe_dump({"terms": [held, {"term": "Held", "means": "Something else."},
                                           {"term": "sent again", "avoid": ["held"]}]}, sort_keys=False)
        first = self.spec_request(number, "A glossary that defines a term twice",
                                  self.spec_files(number, extra={self.GLOSSARY: faulty}))
        jobs = self.jobs(first)
        specs = jobs.get(SPECS, jobs.get("", {}))
        self.status("S17", "a glossary with a term defined twice, a term without a meaning and a term that is also to be avoided",
                    SPECS, "failed", specs.get("status", "missing"))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        wanted = ("Held: is defined twice", "sent again: means:", "'held' is itself a term of the glossary")
        named = [text for text in wanted if text in log]
        self.record("S18", "the job's log names each of the three faults", "names all three",
                    "names all three" if len(named) == 3 else f"names {len(named)} of 3", len(named) == 3)
        number = 9030
        rule = self.spec_rule(number, statement="A debit that receives no answer in time MUST be parked. It MUST NOT be retried.")
        second = self.spec_request(number, "A rule that uses a word the glossary says to avoid",
                                   self.spec_files(number, rules=[rule], extra={
                                       self.GLOSSARY: yaml.safe_dump({"terms": [held]}, sort_keys=False)}))
        jobs = self.jobs(second)
        specs = jobs.get(SPECS, jobs.get("", {}))
        self.status("S19", "a complete rule that says 'parked' where the glossary's term is 'held'", SPECS, "success",
                    specs.get("status", "missing"))
        log = self.job_log(self.pid, specs["id"]) if specs.get("id") else ""
        told = f"SIM-FR-{number}: statement: says 'parked'; the glossary's term is 'held'" in log
        self.record("S20", "the job's log has a note naming the word and the term to use", "noted",
                    "noted" if told else "not noted", told)

    def release(self) -> None:
        """One release line from product to a customer's production: release, deliver, fix, patch."""
        tool, rm, lead, dev, rid = self.releases, self.release_manager, self.lead, self.developer, self.run_id
        product_pid = self.pid
        chosen = None
        for customer, entry in sorted((self.cfg.get("customers") or {}).items()):
            lines = ((entry or {}).get("products") or {}).get(self.product) or {}
            active = sorted(str(l) for l, state in lines.items() if state == "active")
            if active and not (entry or {}).get("isolated"):
                chosen = (customer, active[0])
                break
        if chosen is None or tool is None:
            self.out("\nRelease flow: skipped (no open customer runs an active release of " + self.product + ")")
            return
        customer, line = chosen
        fork_path = f"{self.cfg['groups']['customers']}/{customer}/{self.product}"
        fork = self.admin.find(self.project(fork_path))
        if fork is None:
            raise ConfigError(f"{fork_path} does not exist: apply the configuration first")
        prefix = (self.cfg.get("branches") or {}).get("customer_branch_prefix", "customer/")
        rel, cust = f"release/{line}", f"{prefix}{line}"
        self.out(f"\nRelease flow: {self.product} {line} from the product to {customer}'s production")

        def branch_sha(pid: int, name: str) -> str | None:
            found = self.admin.find(f"/projects/{pid}/repository/branches/{quote(name)}")
            return found["commit"]["id"] if found else None

        def tags(pid: int) -> dict[str, str]:
            return {t["name"]: t["commit"]["id"] for t in self.admin.list(f"/projects/{pid}/repository/tags")}

        def released() -> list[tuple]:
            return sorted(v for v in (release_tool.version(n) for n in tags(product_pid))
                          if v and release_tool.line_of(v) == line)

        def publish(sid: str, number: str) -> None:
            self.allowed(sid, f"{rm} (release manager) publishes {self.product} {number} from {rel}",
                         lambda: self.user_api(rm).request("POST", f"/projects/{product_pid}/releases", {
                             "tag_name": f"v{number}", "ref": rel, "name": f"{self.product} {number}",
                             "description": f"Release {number}, published by the simulation run {rid}."}))

        def deliver(sid: str, text: str, check) -> None:
            try:
                tool.sync(apply=True)
                problem = check()
            except (ApiError, RuntimeError) as exc:
                problem = str(exc)[-200:]
            self.record(sid, text, "done", "done" if not problem else f"NOT DONE ({problem})", not problem)

        def approved_and_merged(sid: str, iid: int, what: str) -> None:
            self.jobs(iid)
            self.approve(iid, lead)
            gate = self.rerun(iid, GATE, dev)
            checks = self.job_status(iid, CHECKS)
            ok = (checks, gate) == ("success", "success")
            self.record(sid, f"{what} passes the checks and, once {lead} approves, the gate",
                        f"{CHECKS} success, {GATE} success", f"{CHECKS} {checks}, {GATE} {gate}", ok)
            self.allowed(sid.replace("a", "b"), f"{lead} merges it", lambda: self.merge(iid, lead, patient=True))

        # -- the product is released
        if branch_sha(product_pid, rel) is None:
            self.allowed("R1", f"{rm} (release manager) opens the release line {rel} from main",
                         lambda: self.user_api(rm).request("POST", f"/projects/{product_pid}/repository/branches",
                                                           {"branch": rel, "ref": "main"}))
        else:
            self.record("R1", f"the release line {rel} is open", "open", "open (from an earlier run)", True)
        if not released():
            publish("R2", f"{line}.0")
        else:
            self.record("R2", f"{self.product} {line}.0 is released", "released", "released (in an earlier run)", True)

        # -- it reaches the customer
        deliver("R3", f"the release tool brings {line} into {fork_path} and opens {cust}",
                lambda: None if f"v{line}.0" in tags(fork["id"]) and branch_sha(fork["id"], cust)
                else f"v{line}.0 or {cust} is missing in the customer repository")
        self.pid = fork["id"]
        try:
            self.refused("R4", f"{dev} commits straight to {cust} (what is in production at {customer})",
                         lambda: self.commit(self.user_api(dev), cust, {f"sim/R4-{rid}.txt": "x"}, "direct push"))
            self.refused("R5", f"{dev} commits to the customer's copy of {rel}",
                         lambda: self.commit(self.user_api(dev), rel, {f"sim/R5-{rid}.txt": "x"}, "direct push"))
        finally:
            self.pid = product_pid

        # -- a defect is fixed on the release line the customer runs
        patch = released()[-1][2] + 1 if released() else 1
        number, work = f"{line}.{patch}", 9100 + patch
        fix_labels = ["type::fix", "risk::low", "db::none", "signal::defect"]
        fix_block = self.block(work, type="fix", signal="defect")
        fix = self.open_mr(dev, f"fix/WP-{work}-sim-{rid}", f"OP#{work} Fix a defect reported by {customer}",
                           fix_block, fix_labels, {f"sim/fix-{number}-{rid}.txt": "fixed\n"}, target=rel)
        approved_and_merged("R6a", fix, f"the fix on {rel}")
        publish("R7", number)

        # -- the fix is delivered to the customer as a patch
        deliver("R8", f"the release tool brings {number} into {fork_path}",
                lambda: None if f"v{number}" in tags(fork["id"]) else f"v{number} is missing in the customer repository")
        self.pid = fork["id"]
        try:
            iid = self.open_mr(dev, f"patch/WP-{work}-{rid}", f"OP#{work} Patch {number} for {customer}",
                               fix_block, fix_labels, None, target=cust, start=f"v{number}")
            approved_and_merged("R9a", iid, f"the patch into {cust}")
            want, have = tags(fork["id"]).get(f"v{number}"), branch_sha(fork["id"], cust)
            self.record("R10", f"{cust} is now exactly product version {number}", f"at v{number}",
                        f"at v{number}" if want and want == have else "somewhere else", bool(want) and want == have)
            build = f"v{number}+{customer}.1"
            self.refused("R11", f"{dev} tags the deployed build {build}",
                         lambda: self.user_api(dev).request("POST", self.project() + "/repository/tags",
                                                            {"tag_name": build, "ref": cust}))
            self.allowed("R12", f"{rm} (release manager) tags the deployed build {build}",
                         lambda: self.user_api(rm).request("POST", self.project() + "/repository/tags",
                                                           {"tag_name": build, "ref": cust}))
        finally:
            self.pid = product_pid

        # -- and anyone can read what the customer runs
        expected = f"{number}+{customer}.1"
        try:
            tool.publish(apply=True)
            path = f"{self.cfg['groups']['admin']}/platform-config"
            stored = self.admin.get(self.project(path) + "/repository/files/INVENTORY.md", {"ref": "main"})
            page = base64.b64decode(stored["content"]).decode()
        except (ApiError, RuntimeError) as exc:
            page = ""
            self.out(f"        {str(exc)[-200:]}")
        shown = expected in page
        self.record("R13", f"the inventory shows {customer} running {self.product} {expected}",
                    "shown", "shown" if shown else "NOT SHOWN", shown)
        seen = self.admin.find(self.project(fork_path)) or {}
        listed = [r["tag_name"] for r in self.admin.list(f"/projects/{fork['id']}/releases")]
        missing = [what for what, ok in (("the version in its description", expected in (seen.get("description") or "")),
                                         (f"{cust} as the branch it opens on", seen.get("default_branch") == cust),
                                         (f"{expected} under Releases", f"v{expected}" in listed)) if not ok]
        self.record("R14", f"opening {fork_path} shows what {customer} runs", "shown",
                    "shown" if not missing else "MISSING: " + ", ".join(missing), not missing)

        self.release_published(product_pid, fork, line, number, customer, expected)
        self.release_announced(product_pid, fork, number, customer, expected)

    def release_published(self, product_pid: int, fork: dict, line: str, number: str, customer: str, expected: str) -> None:
        """The release pipeline has published to the documents system."""
        if self.documents is None:
            self.out("        (publishing to the documents system is not configured; skipped)")
            return
        folder = (self.cfg.get("documents") or {}).get("folder", "Engineering")

        def published(sid: str, pid: int, tag: str, text: str, files: list[str]) -> None:
            job = self.tag_job(pid, tag, "publish-documents")
            missing = [f for f in files if not self.documents(f)] if job == "success" else files
            observed = "published" if job == "success" and not missing else \
                f"publish-documents {job}" + (f"; missing {missing[0]}" if job == "success" else "")
            self.record(sid, text, "published", observed, job == "success" and not missing)

        pack = f"Products/{self.product}/v{line}/{number}"
        published("R15", product_pid, f"v{number}",
                  f"the pipeline publishes the support pack of {self.product} {number} to {folder}/{pack}",
                  [f"{pack}/Published.md", f"{pack}/Support/services.md", f"{pack}/CHANGELOG.md"])
        delivery = f"Customers/{customer}/Deliverables/{self.product}-{expected}"
        published("R16", fork["id"], f"v{expected}",
                  f"the pipeline records the delivery of {expected} in {folder}/{delivery}",
                  [f"{delivery}/Delivery.md"])

    def release_announced(self, product_pid: int, fork: dict, number: str, customer: str, expected: str) -> None:
        """The release pipeline has told the chat: everybody about the version, the customer's people about the delivery."""
        if self.chat is None:
            self.out("        (announcing releases in the chat is not configured; skipped)")
            return
        chat = self.cfg.get("chat") or {}
        prefix = (chat.get("customer_channels") or {}).get("prefix", "cust-")

        def announced(sid: str, pid: int, tag: str, channel: str, text: str) -> None:
            job = self.tag_job(pid, tag, "announce-release")
            try:
                seen = job == "success" and self.chat(channel, text)
            except Exception as exc:  # the chat is another system: report, do not stop the story
                self.out(f"        {str(exc)[-200:]}")
                seen = False
            observed = "announced" if seen else f"announce-release {job}" + ("; no such message" if job == "success" else "")
            self.record(sid, f"the pipeline announces \"{text}\" in the channel {channel}", "announced", observed, seen)

        announced("R17", product_pid, f"v{number}", chat.get("release_channel", "releases"),
                  f"{self.product} {number} is published")
        announced("R18", fork["id"], f"v{expected}", prefix + customer,
                  f"{self.product} {expected} was delivered to {customer}")

    # ------------------------------------------------------------ run

    def run(self, only: str | None = None) -> int:
        project = self.admin.find(self.project(self.project_path))
        if project is None:
            raise ConfigError(f"{self.project_path} does not exist: apply the configuration first")
        self.pid = project["id"]
        self.out(f"Simulation run {self.run_id} in {self.project_path} as "
                 f"{self.developer} (developer), {self.lead} (lead), {self.architect} (architect), {self.agent} (agent)")
        try:
            if not self.members_can_open():
                return self.finish()
            if only in (None, "access"):
                self.access()
            if only in (None, "pipeline"):
                self.pipeline()
            if only in (None, "specs"):
                self.specs()
                self.spec_relations()
                self.spec_review()
                self.spec_dropped()
                self.spec_glossary()
                self.spec_record()
                self.spec_standard()
            if only in (None, "release"):
                self.release()
        finally:
            projects = {self.pid}
            for pid, iid in self.merge_requests:
                projects.add(pid)
                try:
                    self.admin.request("PUT", f"/projects/{pid}/merge_requests/{iid}", {"state_event": "close"})
                except ApiError:
                    pass
            # Remove the simulation's work branches (this run's and earlier runs'). The merge
            # requests stay, closed, with their pipelines and changes.
            for pid in projects:
                try:
                    for branch in self.admin.list(f"/projects/{pid}/repository/branches"):
                        if SIMULATION_BRANCH.match(branch["name"]):
                            self.admin.request("DELETE", f"/projects/{pid}/repository/branches/{quote(branch['name'])}")
                except ApiError:
                    pass
        return self.finish()

    def members_can_open(self, patience: int = 300) -> bool:
        """Team members can open the product. GitLab works out who may see what in the background,
        so straight after an apply this can take a moment; wait for it rather than test too early."""
        cast = [self.developer, self.lead, self.architect, self.agent]
        deadline, waiting = time.time() + patience, False
        while True:
            blind = [user for user in cast if self.user_api(user).find(self.project()) is None]
            if not blind or time.time() > deadline:
                break
            if not waiting:
                self.out("        waiting for GitLab to finish working out who may see the product ...")
                waiting = True
            self.sleep(5)
        self.record("A0", f"team members can open {self.project_path}", "all can",
                    "all can" if not blind else f"CANNOT: {', '.join(blind)} (after {patience // 60} minutes)", not blind)
        return not blind

    def finish(self) -> int:
        failed = [r for r in self.results if not r[4]]
        self.out(f"\n{len(self.results) - len(failed)} of {len(self.results)} scenarios went as the policy says.")
        for sid, text, expected, observed, _ in failed:
            self.out(f"  FAIL  {sid}  {text}: expected {expected}, observed {observed}")
        return 1 if failed else 0


class Impersonation:
    """Short-lived tokens for the example users. Never printed; revoked on close()."""

    def __init__(self, admin, url: str, ca_file: str | None):
        self.admin, self.url, self.ca_file = admin, url, ca_file
        self.apis: dict[str, Api] = {}
        self.issued: list[tuple[int, int]] = []

    def __call__(self, username: str) -> Api:
        if username not in self.apis:
            users = self.admin.get("/users", {"username": username})
            if not users:
                raise ConfigError(f"simulation: user '{username}' does not exist in GitLab")
            expires = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
            token = self.admin.request("POST", f"/users/{users[0]['id']}/impersonation_tokens",
                                       {"name": "matrix-simulation", "scopes": ["api"], "expires_at": expires})
            self.issued.append((users[0]["id"], token["id"]))
            self.apis[username] = Api(self.url, token["token"], self.ca_file)
        return self.apis[username]

    def close(self) -> None:
        for user_id, token_id in self.issued:
            try:
                self.admin.request("DELETE", f"/users/{user_id}/impersonation_tokens/{token_id}")
            except ApiError:
                pass


def documents_view(cfg: dict):
    """A way to ask whether a file exists in the Nextcloud Team folder, or None if publishing is off.

    Looks at Nextcloud's own storage through its command line, so it needs no account there.
    """
    doc = cfg.get("documents") or {}
    if not doc.get("publish"):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "matrix_nextcloud_configure", Path(__file__).resolve().parent.parent / "nextcloud" / "configure.py")
    nextcloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nextcloud)
    occ = nextcloud.Occ(doc.get("run") or nextcloud.DEFAULT_RUN)
    structure = nextcloud.Structure(cfg, occ, apply=False, out=lambda line: None)
    state: dict = {}

    def exists(path: str) -> bool:
        if "root" not in state:
            folder_id = structure.ensure_folder()
            if folder_id is None:
                raise ConfigError("the Team folder does not exist in Nextcloud: run nextcloud/configure.py apply first")
            state["root"] = structure.storage(folder_id)
        return occ.exists(f"{state['root']}/{path}")

    return exists


def chat_view(cfg: dict):
    """A way to ask whether a channel holds a message, or None if the chat is not set up.

    Signs in to Mattermost as the tools' administrator account (mattermost/configure.py made it).
    """
    chat = cfg.get("chat") or {}
    if not chat:
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "matrix_mattermost_configure", Path(__file__).resolve().parent.parent / "mattermost" / "configure.py")
    mattermost = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mattermost)
    structure = mattermost.Structure(cfg, mattermost.Api(chat.get("url", "http://localhost:8065")), None,
                                     apply=False, out=lambda line: None)
    if not Path(structure.webhook_file).exists():
        return None
    state: dict = {}

    def holds(channel: str, text: str) -> bool:
        if "team" not in state:
            structure.sign_in()
            if not structure.signed_in:
                raise ConfigError("cannot sign in to Mattermost: run mattermost/configure.py apply first")
            state["team"] = structure.api.get(f"/teams/name/{structure.team_name}")["id"]
        found = structure.api.get(f"/teams/{state['team']}/channels/name/{channel}", missing_ok=True)
        if not found:
            return False
        posts = structure.api.get(f"/channels/{found['id']}/posts?per_page=200")
        return any(text in (post.get("message") or "") for post in (posts.get("posts") or {}).values())

    return holds


class PlanningView:
    """Work packages in OpenProject, through the tools' own account (openproject/configure.py made it).

    Creates a work package for a merge request to name, and looks whether GitLab's report about
    that merge request arrived on it. What it created is deleted again by close().
    """

    def __init__(self, api, project: str, sleep=time.sleep, patience: int = 90):
        self.api, self.project, self.sleep, self.patience = api, project, sleep, patience
        self.made: list[int] = []

    def create(self, subject: str) -> int:
        types = self.api.all(f"/projects/{self.project}/types")
        # A type nobody has to tie to the roadmap: tasks and bugs must name their user story.
        types = [t for t in types if t.get("name") not in ("Task", "Bug", "Epic", "Feature", "User story")] or types
        made = self.api.post(f"/projects/{self.project}/work_packages", {
            "subject": subject, "_links": {"type": {"href": f"/api/v3/types/{types[0]['id']}"}}})
        self.made.append(made["id"])
        return made["id"]

    def shows(self, number: int, text: str) -> bool:
        """GitLab reports a moment after the event: look until it is there, or patience runs out."""
        for _ in range(max(1, self.patience // 5)):
            notes = self.api.all(f"/work_packages/{number}/activities")
            if any(text in ((note.get("comment") or {}).get("raw") or "") for note in notes):
                return True
            self.sleep(5)
        return False

    def close(self) -> None:
        for number in self.made:
            try:
                self.api.request("DELETE", f"/work_packages/{number}")
            except Exception:  # noqa: BLE001  tidying up must not hide the result
                pass


def planning_view(cfg: dict):
    """A PlanningView, or None if planning is not linked to GitLab on this machine."""
    plan = cfg.get("planning") or {}
    if "gitlab" not in plan or not plan.get("publish_url"):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "matrix_openproject_configure", Path(__file__).resolve().parent.parent / "openproject" / "configure.py")
    openproject = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(openproject)
    structure = openproject.Structure(cfg, openproject.Api(plan.get("url", "http://localhost:8085")), None,
                                      apply=False, out=lambda line: None)
    if not Path(structure.link["token_file"]).exists():
        return None
    if not structure.sign_in():
        raise ConfigError("cannot sign in to OpenProject: run openproject/configure.py apply first")
    product = sorted(cfg.get("products") or {})[0]
    return PlanningView(structure.api, product)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--only", choices=["access", "pipeline", "specs", "release"], help="run one group of scenarios")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        if not (cfg.get("simulation") or {}).get("enabled"):
            raise ConfigError("simulation.enabled is not true in this file. The simulation writes test "
                              "data and is meant for a lab; it will not run against this configuration.")
        token = read_token(cfg)
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    url = os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"]
    ca_file = cfg["gitlab"].get("ca_file")
    admin = Api(url, token, ca_file)
    users = Impersonation(admin, url, ca_file)
    planning = None
    try:
        planning = planning_view(cfg)
        tool = release_tool.Releases(admin, cfg, release_tool.git_mirror(url, token, ca_file),
                                     out=lambda line: print("      " + line))
        return Simulation(admin, cfg, users, releases=tool, documents=documents_view(cfg),
                          chat=chat_view(cfg), planning=planning).run(args.only)
    except (ConfigError, ApiError) as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        users.close()
        if planning is not None:
            planning.close()


if __name__ == "__main__":
    sys.exit(main())
