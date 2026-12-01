"""Tests for the merge request policy checks, the generated pipeline, the skeleton and the simulation."""
import contextlib
import importlib.util
import io
import json
import re
import sys
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
GITLAB = REPO / "gitlab"
EXAMPLE = GITLAB / "platform.example.yml"
SKELETON = GITLAB / "skeleton"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = load("matrix_policy_check", GITLAB / "policy" / "policy_check.py")
sys.path.insert(0, str(GITLAB))
S = load("matrix_simulate", GITLAB / "simulate.py")

TEAMS = {"developers": ["dana", "devi"], "leads": ["lee"], "architects": ["ari"], "agents": ["agent-coder"]}
RULES = C.parse_rules((SKELETON / ".gitlab" / "protected-paths.yml").read_text())


def description(**block):
    base = {"work_item": "OP#42", "type": "feature", "risk": "low", "db": "none", "ai_assisted": False}
    base.update(block)
    return "```yaml\n" + yaml.safe_dump(base, sort_keys=False) + "```\n\n## What and why\n"


def facts(**over):
    values = dict(source="feature/WP-42-hold-debits", target="main", title="OP#42 Hold timed-out debits",
                  description=description(), labels=["type::feature", "risk::low", "db::none"],
                  author="dana", changed=["backend/settlement/hold.py"], approvers=[], teams=TEAMS, rules=RULES)
    values.update(over)
    return C.Facts(**values)


def failures(results):
    return [name for name, ok, _ in results if not ok]


class Globs(unittest.TestCase):
    def test_star_stays_in_one_folder_and_double_star_crosses(self):
        cases = [("docs/adr/**", "docs/adr/a/b.md", True), ("docs/adr/**", "docs/adrx/b.md", False),
                 ("*.md", "a/b.md", False), ("**/*.md", "b.md", True), ("**/*.md", "a/c/b.md", True),
                 (".gitlab/**", ".gitlab/x/y", True), (".gitlab-ci.yml", "xgitlab-ci.yml", False),
                 ("backend/", "backend/a/b", True), ("backend/**", "backendx/a", False)]
        for pattern, path, expected in cases:
            self.assertEqual(bool(C.glob_to_regex(pattern).match(path)), expected, (pattern, path))


class RequestChecks(unittest.TestCase):
    def test_a_correct_merge_request_passes(self):
        self.assertEqual(failures(C.check_request(facts())), [])

    def test_branch_and_title_must_name_the_same_work_item(self):
        self.assertIn("branch names its work item", failures(C.check_request(facts(source="feature/hold-debits"))))
        self.assertIn("branch names its work item", failures(C.check_request(facts(source="feature/WP-42-Hold_Debits"))))
        self.assertIn("title starts with the work item", failures(C.check_request(facts(title="Hold debits"))))
        self.assertIn("branch and title name the same work item",
                      failures(C.check_request(facts(title="OP#43 Hold debits", description=description(work_item="OP#43")))))
        self.assertIn("block names the same work item",
                      failures(C.check_request(facts(description=description(work_item="OP#7")))))

    def test_release_line_branches_need_no_work_item(self):
        for source in ("release/2.3", "upgrade/2.4", "customer/2.3", "main"):
            self.assertEqual(failures(C.check_request(facts(source=source, title="Promote"))), [], source)

    def test_patch_and_change_branches_are_work_branches(self):
        for source in ("patch/WP-42", "change/WP-42-statement-format", "hotfix/WP-42-x", "fix/WP-42-x", "chore/WP-42-x"):
            self.assertEqual(failures(C.check_request(facts(source=source))), [], source)

    def test_block_is_required_and_validated(self):
        self.assertEqual(failures(C.check_request(facts(description="Just text"))), ["merge request block is present"])
        self.assertIn("block: risk", failures(C.check_request(facts(description=description(risk="tiny")))))
        self.assertIn("block: type", failures(C.check_request(facts(description=description(type="misc")))))

    def test_labels_must_agree_with_the_block(self):
        wrong = facts(labels=["type::feature", "risk::high", "db::none"])
        self.assertEqual(failures(C.check_request(wrong)), ["label risk::low"])
        both = facts(labels=["type::feature", "risk::low", "risk::high", "db::none"])
        self.assertEqual(failures(C.check_request(both)), ["label risk::low"])
        self.assertEqual(failures(C.check_request(facts(labels=[]))),
                         ["label type::feature", "label risk::low", "label db::none"])

    def test_a_fix_is_classified(self):
        fix = dict(labels=["type::fix", "risk::low", "db::none"])
        self.assertIn("fix is classified", failures(C.check_request(facts(description=description(type="fix"), **fix))))
        self.assertIn("label signal::gap",
                      failures(C.check_request(facts(description=description(type="fix", signal="gap"), **fix))))
        fix["labels"].append("signal::gap")
        self.assertEqual(failures(C.check_request(facts(description=description(type="fix", signal="gap"), **fix))), [])

    def test_agent_work_is_declared_and_stays_in_its_paths(self):
        undeclared = facts(author="agent-coder")
        self.assertIn("agent work is declared", failures(C.check_request(undeclared)))
        labels = ["type::feature", "risk::low", "db::none", "ai::assisted"]
        no_paths = facts(author="agent-coder", labels=labels, description=description(ai_assisted=True))
        self.assertEqual(failures(C.check_request(no_paths)), ["agent task names its allowed paths"])
        inside = facts(author="agent-coder", labels=labels,
                       description=description(ai_assisted=True, allowed_paths=["backend/**"]))
        self.assertEqual(failures(C.check_request(inside)), [])
        outside = facts(author="agent-coder", labels=labels, changed=["backend/a.py", "web/b.js"],
                        description=description(ai_assisted=True, allowed_paths=["backend/**"]))
        self.assertEqual(failures(C.check_request(outside)), ["changes stay within the allowed paths"])
        human_using_ai = facts(description=description(ai_assisted=True, allowed_paths=["backend/**"]))
        self.assertEqual(failures(C.check_request(human_using_ai)), ["label ai::assisted matches the block"])

    def test_database_changes_are_declared(self):
        hidden = facts(changed=["db/changelog/0042-hold.xml"])
        self.assertEqual(failures(C.check_request(hidden)), ["database change is declared"])
        declared = facts(changed=["db/changelog/0042-hold.xml"], description=description(db="additive"),
                         labels=["type::feature", "risk::low", "db::additive"])
        self.assertEqual(failures(C.check_request(declared)), [])

    def test_a_guardrail_change_needs_an_adr_in_the_same_merge_request(self):
        alone = facts(changed=["tests/architecture/test_layers.py"])
        self.assertEqual(len(failures(C.check_request(alone))), 1)
        with_adr = facts(changed=["tests/architecture/test_layers.py", "docs/adr/ADR-012-layers.md"])
        self.assertEqual(failures(C.check_request(with_adr)), [])

    def test_the_product_pipeline_may_not_redefine_policy_jobs(self):
        tampered = facts(pipeline_keys=["build", "approval-gate"])
        self.assertEqual(failures(C.check_request(tampered)), ["pipeline file leaves the policy jobs alone"])
        self.assertEqual(failures(C.check_request(facts(pipeline_keys=["build", "test"]))), [])


class ApprovalGate(unittest.TestCase):
    def test_needs_a_person_who_is_not_the_author(self):
        for approvers in ([], ["dana"], ["agent-coder"], ["project_7_bot_ab12"], ["dana", "agent-coder"]):
            self.assertEqual(len(failures(C.check_approvals(facts(approvers=approvers)))), 1, approvers)
        self.assertEqual(failures(C.check_approvals(facts(approvers=["devi"]))), [])
        self.assertEqual(failures(C.check_approvals(facts(approvers=["dana", "lee"]))), [])

    def test_protected_paths_need_their_owners(self):
        adr = dict(changed=["docs/adr/ADR-012-layers.md"])
        self.assertEqual(len(failures(C.check_approvals(facts(approvers=["lee"], **adr)))), 1)
        self.assertEqual(failures(C.check_approvals(facts(approvers=["ari"], **adr))), [])
        pipeline = dict(changed=[".gitlab-ci.yml"])
        self.assertEqual(len(failures(C.check_approvals(facts(approvers=["ari"], **pipeline)))), 1)
        self.assertEqual(failures(C.check_approvals(facts(approvers=["lee"], **pipeline))), [])

    def test_an_owner_cannot_approve_their_own_protected_change(self):
        own = facts(author="ari", approvers=["ari", "lee"], changed=["docs/adr/ADR-012-layers.md"])
        self.assertEqual(len(failures(C.check_approvals(own))), 1)

    def test_no_rules_file_means_only_the_basic_approval(self):
        self.assertEqual(C.parse_rules(None), [])
        bare = facts(rules=[], approvers=["lee"], changed=["docs/adr/x.md"])
        self.assertEqual(failures(C.check_approvals(bare)), [])


class LoadingFromGitLab(unittest.TestCase):
    ENV = {"CI_API_V4_URL": "https://gitlab.test/api/v4", "CI_JOB_TOKEN": "job", "MATRIX_GATE_TOKEN": "gate",
           "MATRIX_TEAMS": json.dumps(TEAMS), "CI_MERGE_REQUEST_IID": "999", "CI_PROJECT_ID": "999"}

    def setUp(self):
        self.calls = calls = []
        responses = {
            "/job": {"pipeline": {"project_id": 7, "ref": "refs/merge-requests/12/head", "sha": "abc"}},
            "/projects/7/merge_requests/12": {
                "source_branch": "feature/WP-42-hold-debits", "target_branch": "main",
                "title": "OP#42 Hold timed-out debits", "description": description(),
                "labels": ["type::feature", "risk::low", "db::none"], "author": {"username": "dana"}},
            "/projects/7/merge_requests/12/diffs": [{"old_path": "docs/adr/a.md", "new_path": "docs/adr/b.md"}],
            "/projects/7/merge_requests/12/approvals": {"approved_by": [{"user": {"username": "ari"}}]},
            "/projects/7/repository/files/.gitlab%2Fprotected-paths.yml/raw":
                (SKELETON / ".gitlab" / "protected-paths.yml").read_text(),
            "/projects/7/repository/files/.gitlab-ci.yml/raw": "build:\n  script: [make]\n",
        }

        class Fake(C.GitLab):
            def __init__(self, base, ca_file=None):
                pass

            def get(self, path, header, raw=False, missing_ok=False):
                calls.append((path, header[0]))
                return responses[path.split("?")[0]]

        self.original, C.GitLab = C.GitLab, Fake

    def tearDown(self):
        C.GitLab = self.original

    def test_the_merge_request_comes_from_the_job_not_from_variables(self):
        f = C.load_facts(self.ENV)
        self.assertEqual(self.calls[0], ("/job", "JOB-TOKEN"))
        self.assertTrue(all("/projects/7/" in path for path, _ in self.calls[1:]))
        self.assertTrue(all(header == "PRIVATE-TOKEN" for _, header in self.calls[1:]))
        self.assertEqual((f.author, f.approvers, f.changed), ("dana", ["ari"], ["docs/adr/a.md", "docs/adr/b.md"]))
        self.assertEqual(f.pipeline_keys, {"build"})
        self.assertEqual(failures(C.check_approvals(f)), [])

    def test_rules_are_read_from_the_target_branch_and_the_pipeline_file_from_the_commit(self):
        C.load_facts(self.ENV)
        paths = [path for path, _ in self.calls]
        self.assertIn("/projects/7/repository/files/.gitlab%2Fprotected-paths.yml/raw?ref=main", paths)
        self.assertIn("/projects/7/repository/files/.gitlab-ci.yml/raw?ref=abc", paths)

    def test_a_missing_token_is_explained(self):
        env = dict(self.ENV, MATRIX_GATE_TOKEN="")
        with self.assertRaises(SystemExit) as ctx:
            C.load_facts(env)
        self.assertIn("MATRIX_GATE_TOKEN", str(ctx.exception))

    def test_report_counts_failures(self):
        lines = []
        self.assertEqual(C.report([("a", True, ""), ("b", False, "why")], out=lines.append), 1)
        self.assertIn("FAIL  b\n      why", lines)
        self.assertEqual(C.report([("a", True, "")], out=lines.append), 0)


class GeneratedPipeline(unittest.TestCase):
    """Renders the template the way OpenTofu's templatefile() and indent() do."""

    def render(self):
        source = (GITLAB / "policy" / "policy_check.py").read_text().strip()
        template = (GITLAB / "policy" / "pipeline.gitlab-ci.yml.tftpl").read_text()
        values = {"image": "python:3.12-alpine", "agent_team": "agents", "teams_json": json.dumps(TEAMS),
                  "script": source.replace("\n", "\n" + " " * 6)}
        self.assertEqual(set(re.findall(r"\$\{(\w+)\}", template)), set(values))
        self.assertNotIn("%{", template)
        return source, yaml.safe_load(re.sub(r"\$\{(\w+)\}", lambda m: values[m.group(1)], template))

    def test_the_embedded_script_is_the_source_file(self):
        source, pipeline = self.render()
        heredoc = pipeline[".matrix-policy"]["script"][1]
        body = heredoc.split("<<'MATRIX_POLICY_EOF'\n", 1)[1].rsplit("\nMATRIX_POLICY_EOF", 1)[0]
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        self.assertNotIn("MATRIX_POLICY_EOF", source)
        compile(body, "policy_check.py", "exec")

    def test_policy_jobs_are_fixed_and_the_product_pipeline_is_included(self):
        _, pipeline = self.render()
        self.assertEqual(pipeline["include"], [{"project": "$CI_PROJECT_PATH", "ref": "$CI_COMMIT_SHA",
                                                "file": ".gitlab-ci.yml"}])
        base = pipeline[".matrix-policy"]
        self.assertEqual(base["stage"], ".pre")
        self.assertIs(base["allow_failure"], False)
        for key in ("image", "rules", "needs", "cache", "before_script", "after_script", "script"):
            self.assertIn(key, base)  # set here so the product pipeline cannot supply them
        for job, check in (("merge-request-checks", "request"), ("approval-gate", "approvals")):
            self.assertEqual(pipeline[job]["extends"], ".matrix-policy")
            self.assertEqual(pipeline[job]["variables"]["MATRIX_CHECK"], check)
            self.assertEqual(json.loads(pipeline[job]["variables"]["MATRIX_TEAMS"]), TEAMS)
        self.assertLessEqual({"merge-request-checks", "approval-gate", ".matrix-policy", "workflow"},
                             C.RESERVED_PIPELINE_KEYS)


class Skeleton(unittest.TestCase):
    def test_opentofu_seeds_exactly_the_files_in_the_skeleton(self):
        main = (GITLAB / "opentofu" / "main.tf").read_text()
        listed = re.search(r"skeleton_files = \[(.*?)\]", main, re.S).group(1)
        names = sorted(re.findall(r'"([^"]+)"', listed))
        on_disk = sorted(str(p.relative_to(SKELETON)) for p in SKELETON.rglob("*") if p.is_file())
        self.assertEqual(names, on_disk)

    def test_templates_start_with_a_valid_block(self):
        templates = sorted((SKELETON / ".gitlab" / "merge_request_templates").glob("*.md"))
        self.assertEqual([t.name for t in templates],
                         ["Customer-change.md", "Default.md", "Fix.md", "Guardrail-change.md", "Patch.md"])
        for template in templates:
            text = template.read_text()
            self.assertTrue(text.startswith("```yaml\n"), template.name)
            block = facts(description=text).block()
            self.assertIn(block["type"], C.TYPES)
            self.assertIn(block["risk"], C.RISKS)
            self.assertIn(block["db"], C.DB)

    def test_protected_paths_name_teams_and_labels_the_example_has(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        for rule in RULES:
            self.assertTrue(rule["paths"] and rule["approvers"])
            self.assertLessEqual(set(rule["approvers"]), set(cfg["teams"]))
        labels = {label["name"] for label in cfg["labels"]}
        for scope, values in (("type", C.TYPES), ("risk", C.RISKS), ("db", C.DB), ("signal", C.SIGNALS)):
            self.assertLessEqual({f"{scope}::{v}" for v in values}, labels)
        self.assertIn("ai::assisted", labels)

    def test_the_product_pipeline_keeps_a_job_and_avoids_reserved_names(self):
        pipeline = yaml.safe_load((SKELETON / ".gitlab-ci.yml").read_text())
        self.assertTrue(pipeline)
        self.assertFalse(set(pipeline) & C.RESERVED_PIPELINE_KEYS)


class FakeLab:
    """A GitLab that enforces the policy: protections by role, and jobs judged by the real checks."""

    def __init__(self, cfg, enforce=True):
        self.cfg, self.enforce = cfg, enforce
        self.teams = {team: spec["members"] for team, spec in cfg["teams"].items()}
        self.maintainers = set(self.teams["leads"]) | set(self.teams["release-managers"])
        self.mrs, self.job_ids, self.closed, self.revoked = {}, {}, [], []
        self.files = {}

    def deny(self, status, method, path):
        if self.enforce:
            raise S.ApiError(status, method, path, "refused")

    def job_status(self, iid, name):
        mr = self.mrs[iid]
        f = C.Facts(source=mr["source_branch"], target="main", title=mr["title"], description=mr["description"],
                    labels=mr["labels"], author=mr["author"], changed=mr["changed"], approvers=mr["approvers"],
                    teams=self.teams, rules=RULES)
        if name == "build" or not self.enforce:
            return "success"
        results = C.check_request(f) if name == S.CHECKS else C.check_approvals(f)
        return "failed" if failures(results) else "success"

    def api(self, user):
        lab = self

        class Api:
            def get(self, path, params=None):
                return self.request("GET", path, params)

            def find(self, path, params=None):
                return self.request("GET", path, params)

            def list(self, path, params=None):
                return self.request("GET", path, params)

            def request(self, method, path, body=None):
                body = body or {}
                if method == "GET" and path == "/users":
                    return [{"id": 5}]
                if "impersonation_tokens" in path:
                    if method == "DELETE":
                        lab.revoked.append(path)
                        return None
                    return {"id": 1, "token": "never-printed"}
                if method == "GET" and path.startswith("/groups/"):
                    return {"id": 100 if path.endswith("products") else 200}
                if method == "POST" and path == "/projects":
                    if body["namespace_id"] == 100:
                        lab.deny(403, method, path)
                    return {"id": 900}
                if method == "DELETE" and path == "/projects/900":
                    return None
                if method == "GET" and path == "/projects/products%2Fpayments":
                    return {"id": 1}
                if method == "GET" and path == "/projects/customers%2Fbank-b%2Fpayments":
                    if user not in lab.cfg["customers"]["bank-b"]["members"]:
                        lab.deny(404, method, path)
                    return {"id": 2}
                if path == "/projects/1/repository/commits":
                    if body["branch"] == "main" or body["branch"].startswith("release/"):
                        lab.deny(403, method, path)
                    lab.files.setdefault(body["branch"], []).extend(a["file_path"] for a in body["actions"])
                    return {"id": "sha"}
                if path == "/projects/1/repository/tags":
                    if user not in lab.maintainers:
                        lab.deny(403, method, path)
                    return {}
                if path == "/projects/1/repository/branches":
                    if body["branch"].startswith("release/"):
                        lab.deny(403, method, path)
                    return {}
                if method == "POST" and path == "/projects/1/merge_requests":
                    iid = len(lab.mrs) + 1
                    lab.mrs[iid] = dict(body, iid=iid, author=user, approvers=[], merged=False,
                                        labels=[l for l in body["labels"].split(",") if l],
                                        changed=lab.files[body["source_branch"]])
                    return {"iid": iid}
                found = re.match(r"^/projects/1/merge_requests/(\d+)(/\w+)?$", path)
                if found:
                    iid, action = int(found.group(1)), found.group(2)
                    if action == "/pipelines":
                        return [{"id": iid, "status": "failed"}]
                    if action == "/approve":
                        lab.mrs[iid]["approvers"].append(user)
                        return {}
                    if action == "/merge":
                        green = all(lab.job_status(iid, job) == "success" for job in (S.CHECKS, S.GATE))
                        if user not in lab.maintainers:
                            lab.deny(401, method, path)
                        if not green:
                            lab.deny(405, method, path)
                        lab.mrs[iid]["merged"] = True
                        return {}
                    if method == "PUT":
                        lab.closed.append(iid)
                        return {}
                found = re.match(r"^/projects/1/pipelines/(\d+)/jobs$", path)
                if found:
                    iid = int(found.group(1))
                    return [{"id": iid * 10 + n, "name": name, "status": lab.job_status(iid, name)}
                            for n, name in enumerate((S.CHECKS, S.GATE, "build"))]
                found = re.match(r"^/projects/1/jobs/(\d+)(/retry)?$", path)
                if found:
                    job = int(found.group(1))
                    name = (S.CHECKS, S.GATE, "build")[job % 10]
                    return {"id": job, "status": lab.job_status(job // 10, name)}
                raise AssertionError(f"unexpected request: {method} {path}")

        return Api()


class SimulationScenarios(unittest.TestCase):
    def run_simulation(self, enforce):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab, lines = FakeLab(cfg, enforce), []
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None)
        return sim, sim.run(), lab, "\n".join(lines)

    def test_every_scenario_passes_against_a_gitlab_that_enforces_the_policy(self):
        sim, code, lab, text = self.run_simulation(enforce=True)
        self.assertEqual(code, 0, text)
        ids = [r[0] for r in sim.results]
        self.assertEqual(ids, [f"A{n}" for n in range(1, 11)] + [f"P{n}" for n in range(1, 15)])
        self.assertEqual([mr["merged"] for mr in lab.mrs.values()].count(True), 1)
        self.assertEqual(sorted(lab.closed), sorted(lab.mrs))

    def test_a_gitlab_that_enforces_nothing_is_caught(self):
        sim, code, _, text = self.run_simulation(enforce=False)
        self.assertEqual(code, 1)
        failed = {r[0] for r in sim.results if not r[4]}
        self.assertLessEqual({"A1", "A2", "A3", "A4", "A5", "A7", "A9", "P1", "P6", "P7", "P11"}, failed, text)

    def test_it_refuses_to_run_unless_the_file_enables_it(self):
        import tempfile
        cfg = yaml.safe_load(EXAMPLE.read_text())
        self.assertIs(cfg["simulation"]["enabled"], True)
        cfg["simulation"]["enabled"] = False
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.yml"
            path.write_text(yaml.safe_dump(cfg))
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(S.main(["--config", str(path)]), 1)
            self.assertIn("simulation.enabled", err.getvalue())

    def test_tokens_are_revoked_and_never_printed(self):
        lab = FakeLab(yaml.safe_load(EXAMPLE.read_text()))
        users = S.Impersonation(lab.api("root"), "https://gitlab.test", None)
        users("dana"), users("dana"), users("lee")
        users.close()
        self.assertEqual(len(lab.revoked), 2)
        _, _, _, text = self.run_simulation(enforce=True)
        self.assertNotIn("never-printed", text)


if __name__ == "__main__":
    unittest.main()
