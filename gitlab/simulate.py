#!/usr/bin/env python3
"""Prove the GitLab operating policy by trying to break it. LAB ONLY.

Acts as the example users (a developer, a lead, an architect, a coding agent) and tries
each scenario: things that must be refused, and things that must work. Prints a table and
exits with status 1 if any scenario did not go as the policy says.

    sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml
    sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml --only access

It creates branches, merge requests and one small merged change in the first product, and
a throw-away project in the sandbox group. It refuses to run unless the configuration file
says `simulation: {enabled: true}`. Never enable that on a real instance.

The users' tokens are created for the run, kept in memory only, never printed, and revoked
at the end. Merge requests are closed at the end and stay visible for inspection.
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from configure import Api, ApiError, ConfigError, load_config, quote, read_token  # noqa: E402

REFUSED = {400, 401, 403, 404, 405, 406, 409, 422}
NOT_MERGEABLE = {405, 406, 422}   # the merge request is not in a state that can merge
NOT_PERMITTED = {401, 403}        # this user may not merge it
FINISHED = {"success", "failed", "canceled", "skipped"}
CHECKS, GATE = "merge-request-checks", "approval-gate"


class Simulation:
    def __init__(self, admin, cfg: dict, user_api, out=print, run_id: str | None = None,
                 sleep=time.sleep, pipeline_timeout: int = 1200):
        self.admin, self.cfg, self.user_api, self.out, self.sleep = admin, cfg, user_api, out, sleep
        self.run_id = run_id or time.strftime("%m%d%H%M")
        self.timeout = pipeline_timeout
        self.results: list[tuple[str, str, str, str, bool]] = []
        self.merge_requests: list[int] = []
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
        body = {"branch": branch, "commit_message": message,
                "actions": [{"action": "create", "file_path": p, "content": c} for p, c in files.items()]}
        if start:
            body["start_branch"] = start
        return api.request("POST", self.project() + "/repository/commits", body)

    def open_mr(self, user: str, branch: str, title: str, block: dict, labels: list[str],
                files: dict[str, str]) -> int:
        api = self.user_api(user)
        self.commit(api, branch, files, title, start="main")
        description = "```yaml\n" + yaml.safe_dump(block, sort_keys=False) + "```\n\nCreated by gitlab/simulate.py."
        mr = api.request("POST", self.project() + "/merge_requests", {
            "source_branch": branch, "target_branch": "main", "title": title,
            "description": description, "labels": ",".join(labels)})
        self.merge_requests.append(mr["iid"])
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
        return {"work_item": f"OP#{work_item}", "type": "feature", "risk": "low", "db": "none",
                "ai_assisted": False, **extra}

    LABELS = ["type::feature", "risk::low", "db::none"]

    # ------------------------------------------------------------ scenarios

    def access(self) -> None:
        self.out("\nAccess rules (no pipeline involved)")
        dev, lead, agent, rid = self.user_api(self.developer), self.user_api(self.lead), self.user_api(self.agent), self.run_id
        for sid, who, api in (("A1", self.developer, dev), ("A2", self.lead, lead), ("A3", self.agent, agent)):
            self.refused(sid, f"{who} commits straight to main of {self.project_path}",
                         lambda api=api, sid=sid: self.commit(api, "main", {f"sim/{sid}-{rid}.txt": "x"}, "direct push"))
        self.refused("A4", f"{self.developer} creates a release tag",
                     lambda: dev.request("POST", self.project() + "/repository/tags",
                                         {"tag_name": f"v0.0.{rid}", "ref": "main"}))
        self.refused("A5", f"{self.developer} creates a branch named release/0.{rid}",
                     lambda: dev.request("POST", self.project() + "/repository/branches",
                                         {"branch": f"release/0.{rid}", "ref": "main"}))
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
        strayed = self.open_mr(self.agent, f"feature/WP-9004-agent-{rid}", "OP#9004 Agent changes a file outside its task",
                               self.block(9004, ai_assisted=True, allowed_paths=["backend/**"]),
                               self.LABELS + ["ai::assisted"],
                               {f"backend/sim-{rid}.txt": "x", f"web/sim-{rid}.txt": "x"})
        self.status("P1", "branch name without a work item", CHECKS, "failed", self.job_status(bad_branch, CHECKS))
        self.status("P2", "labels that disagree with the merge request block", CHECKS, "failed",
                    self.job_status(wrong_label, CHECKS))
        self.status("P3", "guardrail test changed without an ADR", CHECKS, "failed", self.job_status(no_record, CHECKS))
        self.status("P4", f"agent {self.agent} changes a file outside its allowed paths", CHECKS, "failed",
                    self.job_status(strayed, CHECKS))

        # A correct change, taken through approval to merge.
        good = self.open_mr(dev, f"feature/WP-9005-good-{rid}", "OP#9005 A correct change",
                            self.block(9005), self.LABELS, {f"sim/P5-{rid}.txt": "x"})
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

    # ------------------------------------------------------------ run

    def run(self, only: str | None = None) -> int:
        project = self.admin.find(self.project(self.project_path))
        if project is None:
            raise ConfigError(f"{self.project_path} does not exist: apply the configuration first")
        self.pid = project["id"]
        self.out(f"Simulation run {self.run_id} in {self.project_path} as "
                 f"{self.developer} (developer), {self.lead} (lead), {self.architect} (architect), {self.agent} (agent)")
        try:
            if only in (None, "access"):
                self.access()
            if only in (None, "pipeline"):
                self.pipeline()
        finally:
            for iid in self.merge_requests:
                try:
                    self.admin.request("PUT", self.project() + f"/merge_requests/{iid}", {"state_event": "close"})
                except ApiError:
                    pass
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--only", choices=["access", "pipeline"], help="run one group of scenarios")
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
    try:
        return Simulation(admin, cfg, users).run(args.only)
    except (ConfigError, ApiError) as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        users.close()


if __name__ == "__main__":
    sys.exit(main())
