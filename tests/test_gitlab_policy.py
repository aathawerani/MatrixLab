"""Tests for the merge request policy checks, the generated pipeline, the skeleton and the simulation."""
import base64
import contextlib
import copy
import importlib.util
import io
import json
import re
import sys
import unittest
import urllib.parse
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
SPEC = load("matrix_spec_check", GITLAB / "policy" / "spec_check.py")
REVIEW = load("matrix_spec_review", GITLAB / "policy" / "spec_review.py")
sys.path.insert(0, str(GITLAB))
S = load("matrix_simulate", GITLAB / "simulate.py")

TEAMS = {"developers": ["dana", "devi"], "leads": ["lee"], "architects": ["ari"], "agents": ["agent-coder"]}
RULES = C.parse_rules((SKELETON / ".gitlab" / "protected-paths.yml").read_text())


def description(**block):
    base = {"work_item": "OP#42", "type": "feature", "risk": "low", "db": "none"}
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

    def test_a_change_is_held_to_the_paths_its_merge_request_names_whoever_wrote_it(self):
        for author in ("dana", "agent-coder"):
            self.assertEqual(failures(C.check_request(facts(author=author))), [], author)   # nothing to declare
            inside = facts(author=author, description=description(allowed_paths=["backend/**"]))
            self.assertEqual(failures(C.check_request(inside)), [], author)
            outside = facts(author=author, changed=["backend/a.py", "web/b.js"],
                            description=description(allowed_paths=["backend/**"]))
            self.assertEqual(failures(C.check_request(outside)), ["changes stay within the allowed paths"], author)
        # What the old block said about who wrote it is ignored, with or without the old label.
        old = facts(description=description(ai_assisted=True))
        self.assertEqual(failures(C.check_request(old)), [])
        self.assertEqual(failures(C.check_request(facts(labels=old.labels + ["ai::assisted"]))), [])

    def test_database_changes_are_declared(self):
        for place in ("settlement-backend/db/changelog/0042-hold.xml", "ledger-database/db/changelog/a/0001.yaml"):
            self.assertEqual(failures(C.check_request(facts(changed=[place]))), ["database change is declared"], place)
            self.assertEqual(C.matching([place], next(r["paths"] for r in RULES if "Forward-only" in r["reason"])), [place])
        self.assertEqual(C.matching(["docs/db/changelog.md", "src/db/changelogs/x"], C.DB_PATHS), [])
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

    def test_own_approval_counts_only_for_the_person_and_the_paths_the_platform_file_names(self):
        allowed = [{"person": "ari", "paths": ["docs/**"]}]
        spec = dict(author="ari", approvers=["ari"], changed=["docs/specs/work-items.yaml", "docs/adr/ADR-012-layers.md"])
        self.assertEqual(len(failures(C.check_approvals(facts(**spec)))), 3)             # not granted: nothing changes
        results = C.check_approvals(facts(own_approval=allowed, **spec))
        self.assertEqual(failures(results), [])
        self.assertIn("approved by its author ari", results[0][0])                       # and the log says so
        self.assertIn("docs/**", results[0][0])
        # One file outside the paths, and the author's approval is worth nothing again.
        mixed = dict(spec, changed=spec["changed"] + ["backend/settlement/hold.py"])
        self.assertEqual(len(failures(C.check_approvals(facts(own_approval=allowed, **mixed)))), 3)
        # A rename out of the paths counts as a change outside them (both names are in `changed`).
        moved = dict(spec, changed=["docs/specs/a.md", "src/a.md"])
        self.assertTrue(failures(C.check_approvals(facts(own_approval=allowed, **moved))))
        # The author must actually approve, and nobody else inherits the permission.
        self.assertTrue(failures(C.check_approvals(facts(own_approval=allowed, **dict(spec, approvers=[])))))
        other = dict(spec, author="dana", approvers=["dana"])
        self.assertEqual(len(failures(C.check_approvals(facts(own_approval=allowed, **other)))), 3)
        # A second person's approval is reported the ordinary way.
        both = C.check_approvals(facts(own_approval=allowed, **dict(spec, approvers=["ari", "lee"])))
        self.assertEqual((failures(both), both[0][0]), ([], "approved by a person who is not the author"))
        # An agent is never allowed, whatever the file says.
        agent = dict(author="agent-coder", approvers=["agent-coder"], changed=["docs/specs/a.md"])
        self.assertTrue(failures(C.check_approvals(facts(own_approval=[{"person": "agent-coder", "paths": ["**"]}], **agent))))

    def test_own_approval_also_stands_for_the_decision_owner_of_a_specification(self):
        allowed = [{"person": "ari", "paths": ["docs/specs/**"]}]
        own = facts(author="ari", approvers=["ari"], changed=["docs/specs/PAY-EP-01/PAY-F-01.01.md"],
                    spec_owners={"docs/specs/PAY-EP-01/PAY-F-01.01.md": ["architects", "ari"]}, own_approval=allowed)
        self.assertEqual(failures(C.check_approvals(own)), [])
        own.spec_owners = {"docs/specs/PAY-EP-01/PAY-F-01.01.md": ["lee"]}                # somebody else owns the rule
        self.assertEqual(len(failures(C.check_approvals(own))), 1)

    def test_a_changed_specification_needs_its_decision_owner(self):
        teams = {**TEAMS, "security": ["sam"]}
        spec = {"docs/specs/PAY-EP-01/PAY-F-01.01.md": ["security"]}
        name = "docs/specs/PAY-EP-01/PAY-F-01.01.md approved by its decision owner (security)"
        f = facts(changed=list(spec), spec_owners=spec, teams=teams, approvers=["ari"])
        self.assertEqual(failures(C.check_approvals(f)), [name])             # the architect alone is not the owner
        f = facts(changed=list(spec), spec_owners=spec, teams=teams, approvers=["ari", "sam"])
        self.assertEqual(failures(C.check_approvals(f)), [])
        # One person may own a rule; an agent or the author never counts as the owner's approval.
        f = facts(changed=list(spec), spec_owners={list(spec)[0]: ["lee"]}, teams=teams, approvers=["ari", "agent-coder"])
        self.assertEqual(len(failures(C.check_approvals(f))), 1)
        f = facts(changed=list(spec), spec_owners={list(spec)[0]: ["lee"]}, teams=teams, approvers=["ari", "lee"])
        self.assertEqual(failures(C.check_approvals(f)), [])
        # A file of one owner with a rule of another: both are asked.
        f = facts(changed=list(spec), spec_owners={list(spec)[0]: ["lee", "security"]}, teams=teams, approvers=["ari", "lee"])
        self.assertEqual(failures(C.check_approvals(f)), [name])
        # The owner writes the change themselves: the architects' approval stands in.
        f = facts(author="sam", changed=list(spec), spec_owners=spec, teams=teams, approvers=["ari"])
        self.assertEqual(failures(C.check_approvals(f)), [])

    def test_a_change_needs_the_owner_of_the_file_and_of_every_rule_it_touches(self):
        def text(file_owner, **rule_owners):
            rules = [{"id": name.replace("_", "-"), "statement": "It MUST hold.", "decisionOwner": owner}
                     for name, owner in rule_owners.items()]
            return (f"---\nid: PAY-F-01.01\ndecisionOwner: {file_owner}\n---\n# x\n\n```yaml\n"
                    + yaml.safe_dump({"rules": rules}) + "```\n")

        before = text("architects", PAY_FR_0001="security", PAY_FR_0002="leads")
        self.assertEqual(C.spec_owners(before, before + "\nA sentence of prose.\n"), ["architects"])
        # One rule is reworded: its owner is asked, the other rule's owner is not.
        after = before.replace("It MUST hold.", "It MUST hold at once.", 1)
        self.assertEqual(C.spec_owners(before, after), ["architects", "security"])
        # The owner asked is the one named before the change, whatever the change says.
        self.assertEqual(C.spec_owners(before, text("developers", PAY_FR_0001="developers", PAY_FR_0002="leads")),
                         ["architects", "security"])
        self.assertEqual(C.spec_owners(before, text("architects", PAY_FR_0002="leads")), ["architects", "security"])   # removed
        self.assertEqual(C.spec_owners(None, before), ["architects", "leads", "security"])                             # a new file
        self.assertEqual(C.spec_owners(None, text("unassigned", PAY_FR_0001="unassigned")), [])    # nobody yet: architects stand in
        for broken in (None, "", "# no block", "---\nid: [a\n---\n"):
            self.assertEqual(C.spec_owners(None, broken), [])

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

    def test_the_owner_of_an_existing_specification_is_read_from_the_target_branch(self):
        path = "/projects/7/repository/files/docs%2Fspecs%2FPAY-EP-01%2FPAY-F-01.01.md/raw"
        asked = []

        class Fake(C.GitLab):
            def __init__(self, base, ca_file=None):
                pass

            def get(inner, url, header, raw=False, missing_ok=False):
                if url.startswith(path):
                    asked.append(url.split("ref=")[1])
                    # On main the rule belongs to security; the merge request renames the owner to developers.
                    return "---\ndecisionOwner: " + ("security" if url.endswith("ref=main") else "developers") + "\n---\n"
                if url.split("?")[0].endswith("/diffs"):
                    return [{"old_path": "docs/specs/PAY-EP-01/PAY-F-01.01.md", "new_path": "docs/specs/PAY-EP-01/PAY-F-01.01.md"}]
                return self_get(url, header, raw, missing_ok)

        self_get = C.GitLab(None).get
        C.GitLab = Fake
        f = C.load_facts(self.ENV)
        self.assertEqual(f.spec_owners, {"docs/specs/PAY-EP-01/PAY-F-01.01.md": ["security"]})
        self.assertEqual(asked, ["main", "abc"])               # before the change, and after it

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
        publish = (GITLAB / "policy" / "publish_documents.py").read_text().strip()
        announce = (GITLAB / "policy" / "announce_release.py").read_text().strip()
        spec = (GITLAB / "policy" / "spec_check.py").read_text().strip()
        review = (GITLAB / "policy" / "spec_review.py").read_text().strip()
        values = {"announce_script": announce.replace("\n", "\n" + " " * 6),
                  "review_script": review.replace("\n", "\n" + " " * 6),
                  "model_url": "http://10.250.10.11:11434", "model_name": "qwen3.5:4b", "model_max_pairs": "40",
                  "review_record": "required",
                  "spec_script": spec.replace("\n", "\n" + " " * 6),
                  "agents_text": (SKELETON / "AGENTS.md").read_text().strip().replace("\n", "\n" + " " * 6),
                  "image": "python:3.12-alpine", "agent_team": "agents", "teams_json": json.dumps(TEAMS),
                  "own_approval_json": json.dumps([{"person": "ari", "paths": ["docs/**"]}]),
                  "script": source.replace("\n", "\n" + " " * 6),
                  "publish_script": publish.replace("\n", "\n" + " " * 6),
                  "products_group": "products", "customers_group": "customers"}
        self.assertEqual(set(re.findall(r"\$\{(\w+)\}", template)), set(values))
        self.assertNotIn("%{", template)
        return source, yaml.safe_load(re.sub(r"\$\{(\w+)\}", lambda m: values[m.group(1)], template))

    def test_only_the_approval_gate_is_told_who_may_approve_their_own_work(self):
        _, pipeline = self.render()
        self.assertEqual(json.loads(pipeline["approval-gate"]["variables"]["MATRIX_OWN_APPROVAL"]),
                         [{"person": "ari", "paths": ["docs/**"]}])
        self.assertNotIn("MATRIX_OWN_APPROVAL", pipeline["merge-request-checks"]["variables"])

    def test_the_embedded_script_is_the_source_file(self):
        source, pipeline = self.render()
        heredoc = pipeline[".matrix-policy"]["script"][1]
        body = heredoc.split("<<'MATRIX_POLICY_EOF'\n", 1)[1].rsplit("\nMATRIX_POLICY_EOF", 1)[0]
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        self.assertNotIn("MATRIX_POLICY_EOF", source)
        compile(body, "policy_check.py", "exec")

    def test_the_specification_job_runs_on_every_merge_request_and_carries_its_script(self):
        _, pipeline = self.render()
        job = pipeline["spec-checks"]
        self.assertEqual((job["stage"], job["allow_failure"]), (".pre", False))
        self.assertEqual(job["rules"], [{"if": '$CI_PIPELINE_SOURCE == "merge_request_event"'}])
        self.assertNotIn("GIT_STRATEGY", job["variables"])           # it reads the files, so it needs the checkout
        body = job["script"][1].split("<<'MATRIX_SPEC_EOF'\n", 1)[1].rsplit("\nMATRIX_SPEC_EOF", 1)[0]
        source = (GITLAB / "policy" / "spec_check.py").read_text().strip()
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        compile(body, "spec_check.py", "exec")
        self.assertIn("spec-checks", C.RESERVED_PIPELINE_KEYS)
        self.assertIn('spec_script = indent(6, trimspace(file("${local.policy_dir}/spec_check.py")))',
                      re.sub(r" +", " ", (REPO / "gitlab/opentofu/main.tf").read_text()))

    def test_the_model_review_is_advice_that_follows_the_specification_check_and_carries_its_script(self):
        _, pipeline = self.render()
        job = pipeline["spec-review"]
        # Whatever it ends with, it cannot stop a merge request; and it waits for spec-checks.
        self.assertIs(job["allow_failure"], True)
        self.assertEqual((job["stage"], job["needs"]), (".pre", [{"job": "spec-checks"}]))
        self.assertEqual(job["rules"], [{"if": '$CI_PIPELINE_SOURCE == "merge_request_event"',
                                         "changes": ["docs/specs/**/*", "customer/specs/deltas/**/*"]}])
        self.assertEqual(job["variables"]["MATRIX_MODEL_URL"], "http://10.250.10.11:11434")
        self.assertEqual(job["variables"]["MATRIX_MODEL_NAME"], "qwen3.5:4b")
        self.assertEqual(job["variables"]["MATRIX_MODEL_MAX_PAIRS"], "40")       # a string: GitLab variables are
        for key in ("image", "cache", "before_script", "after_script", "timeout"):
            self.assertIn(key, job)  # set here so the product pipeline cannot supply them
        body = job["script"][1].split("<<'MATRIX_REVIEW_EOF'\n", 1)[1].rsplit("\nMATRIX_REVIEW_EOF", 1)[0]
        source = (GITLAB / "policy" / "spec_review.py").read_text().strip()
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        self.assertNotIn("MATRIX_REVIEW_EOF", source)
        self.assertNotIn("${", source)                                  # nothing OpenTofu would try to fill in
        compile(body, "spec_review.py", "exec")
        self.assertIn("spec-review", C.RESERVED_PIPELINE_KEYS)
        main = re.sub(r" +", " ", (REPO / "gitlab/opentofu/main.tf").read_text())
        self.assertIn('review_script = indent(6, trimspace(file("${local.policy_dir}/spec_review.py")))', main)
        # Without the setting the address is empty, and the job says no model is configured.
        self.assertIn('model_url = try(tostring(local.cfg.policy.review_model.url), "")', main)
        lines = []
        self.assertEqual(REVIEW.main([], {"MATRIX_MODEL_URL": "", "MATRIX_MODEL_NAME": ""}, lines.append), 0)
        self.assertIn("No local model is configured", lines[0])

    def test_the_specification_job_is_given_the_platforms_rules_for_agents_to_compare_with(self):
        _, pipeline = self.render()
        job = pipeline["spec-checks"]
        body = job["script"][2].split("<<'MATRIX_AGENTS_EOF'\n", 1)[1].rsplit("\nMATRIX_AGENTS_EOF", 1)[0]
        skeleton = (SKELETON / "AGENTS.md").read_text()
        self.assertEqual(SPEC.platform_part(body + "\n"), SPEC.platform_part(skeleton))
        self.assertIsNotNone(SPEC.platform_part(skeleton))
        self.assertEqual(job["variables"]["MATRIX_AGENTS_FILE"], "/tmp/matrix_agents.md")
        self.assertIn("cat > /tmp/matrix_agents.md", job["script"][2])
        self.assertNotIn("MATRIX_AGENTS_EOF", skeleton)
        main = re.sub(r" +", " ", (REPO / "gitlab/opentofu/main.tf").read_text())
        self.assertIn('agents_text = indent(6, trimspace(file("${local.skeleton_dir}/AGENTS.md")))', main)
        self.assertEqual(job["script"][-1], "python3 /tmp/matrix_spec_check.py")

    def test_the_specification_job_is_told_whether_a_review_record_is_required(self):
        _, pipeline = self.render()
        self.assertEqual(pipeline["spec-checks"]["variables"]["MATRIX_REVIEW_RECORD"], "required")
        self.assertNotIn("MATRIX_REVIEW_RECORD", pipeline["spec-review"]["variables"])
        main = re.sub(r" +", " ", (REPO / "gitlab/opentofu/main.tf").read_text())
        # Off unless the platform file says true: an environment switches it on when its people know the form.
        self.assertIn('review_record = try(local.cfg.policy.review_record, false) == true ? "required" : ""', main)
        self.assertIn("review_record = local.review_record", main)
        self.assertIn('required = (env.get("MATRIX_REVIEW_RECORD") or "").strip() == "required"',
                      (GITLAB / "policy" / "spec_check.py").read_text())

    def test_the_documents_password_is_never_printed_by_a_preview(self):
        source = (REPO / "gitlab/opentofu/main.tf").read_text()
        self.assertIn("sensitive(trimspace(file(local.publish_token)))", source)
        # Not in the for_each map: OpenTofu prints map keys and plain values in every plan.
        self.assertNotIn('value = trimspace(file(local.publish_token))', source)

    def test_the_publish_job_runs_only_on_version_tags_and_carries_its_script(self):
        _, pipeline = self.render()
        job = pipeline["publish-documents"]
        self.assertEqual(job["stage"], ".post")
        self.assertEqual(job["rules"], [{"if": "$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+/ && $MATRIX_DOCS_URL"}])
        self.assertIs(job["allow_failure"], False)
        body = job["script"][0].split("<<'MATRIX_PUBLISH_EOF'\n", 1)[1].rsplit("\nMATRIX_PUBLISH_EOF", 1)[0]
        source = (GITLAB / "policy" / "publish_documents.py").read_text().strip()
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        compile(body, "publish_documents.py", "exec")
        self.assertNotIn("import yaml", source)  # the job installs nothing
        self.assertIn("publish-documents", C.RESERVED_PIPELINE_KEYS)

    def test_the_announce_job_follows_publishing_and_never_fails_a_release(self):
        _, pipeline = self.render()
        job = pipeline["announce-release"]
        self.assertEqual(job["stage"], ".post")
        self.assertEqual(job["rules"], [{"if": "$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+/ && $MATRIX_CHAT_URL"}])
        self.assertEqual(job["needs"], [{"job": "publish-documents", "optional": True}])
        self.assertIs(job["allow_failure"], True)
        body = job["script"][0].split("<<'MATRIX_ANNOUNCE_EOF'\n", 1)[1].rsplit("\nMATRIX_ANNOUNCE_EOF", 1)[0]
        source = (GITLAB / "policy" / "announce_release.py").read_text().strip()
        self.assertEqual([line.rstrip() for line in body.split("\n")], source.split("\n"))
        compile(body, "announce_release.py", "exec")
        self.assertIn("announce-release", C.RESERVED_PIPELINE_KEYS)

    def test_chat_addresses_are_never_printed_by_a_preview(self):
        source = (REPO / "gitlab/opentofu/main.tf").read_text()
        self.assertIn("sensitive(local.chat_hooks[each.value.release])", source)
        self.assertIn("sensitive(local.chat_hooks[each.value.events])", source)
        # Only channel names are in the for_each maps, never an address.
        self.assertNotRegex(source, r"chat_(events|releases)\s*=.*chat_hooks\[")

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

    def test_the_three_places_that_describe_the_repository_say_the_same(self):
        agents = (SKELETON / "AGENTS.md").read_text()
        handbook = (GITLAB.parent / "nextcloud/content/common/Handbook/Repository structure.md").read_text()
        policy = (GITLAB.parent / "documentation/gitlab-operating-policy.md").read_text()
        components = ["backend", "worker", "web", "mobile", "adapter", "shared", "database"]
        for text in (agents, handbook):
            found = re.findall(r"^\| `(\w+)` \| (?:a|the) ", text, re.M)
            self.assertEqual([c for c in found if c in components], components)
            for inside in ("`src/`", "`tests/`", "`db/changelog/`", "`contract/`"):
                self.assertIn(f"| {inside} |", text)
        for text in (agents, handbook, policy):
            self.assertIn("<module>-<component>", text)
            for place in ("docs/specs/", "docs/adr/", "docs/fitness/", "docs/decisions.md", "tests/acceptance/",
                          "tests/architecture/", "flags.yml"):
                self.assertIn(place.rstrip("/"), text, place)
            self.assertNotIn("backend/settlement", text.split("Until 1 January 2027")[0])     # the earlier layout

    def test_a_product_writes_only_below_the_platforms_rules_in_the_agents_file(self):
        agents = (SKELETON / "AGENTS.md").read_text()
        rules, product = agents.split("\n## This product\n")
        self.assertIn('Everything above "This product" is the platform\'s text', rules)
        for heading in ("## Before changing anything", "## Never", "## Where things live", "## Done means"):
            self.assertIn(heading, rules)
        for rule in ("Never push to `main`, `release/*` or `customer/*`", "whose status is `accepted`",
                     "Never choose a tool, a library or a version yourself", "working notes"):
            self.assertIn(rule, rules)
        self.assertTrue(product.strip().startswith("<!--") and product.strip().endswith("-->"))   # nothing of any product

    def test_every_cited_record_and_the_rejected_section_are_asked_for(self):
        guide = (SKELETON / "docs/adr/README.md").read_text()
        for phrase in ("<PRODUCT>-ADR-<number>-<short-name>.md", "**Rejected**", "Every record that is cited is in this folder",
                       "never the origin of a rule here"):
            self.assertIn(phrase, guide)
        example = (SKELETON / "docs/adr/ADR-000-example.md").read_text()
        facts_block = yaml.safe_load(example.split("---")[1])
        self.assertEqual(sorted(facts_block), ["date", "decisionOwner", "id", "narrows", "status", "supersedes", "title"])
        for section in ("## Context", "## Decision", "## Rejected", "## Consequences"):
            self.assertIn(section, example)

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
        self.assertFalse([name for name in labels if name.startswith("ai::")])   # nobody declares who wrote it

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
        self.files, self.deleted, self.contents = {}, [], {}
        self.has_index, self.actions = False, []          # is the roadmap's index already on main; (action, path) of commits
        self.blind_for = 0  # how many more times a member's view of the product is "not found"

    def deny(self, status, method, path):
        if self.enforce:
            raise S.ApiError(status, method, path, "refused")

    def job_status(self, iid, name):
        mr = self.mrs[iid]
        f = C.Facts(source=mr["source_branch"], target="main", title=mr["title"], description=mr["description"],
                    labels=mr["labels"], author=mr["author"], changed=mr["changed"], approvers=mr["approvers"],
                    teams=self.teams, rules=RULES,
                    spec_owners={path: C.spec_owners(None, text) for path, text in self.contents[mr["source_branch"]].items()
                                 if SPEC.is_spec(path) and C.spec_owners(None, text)})
        if name == "build" or not self.enforce:
            return "success"
        if name == S.SPECS:
            return "failed" if self.spec_log(iid)[0] else "success"
        if name == S.REVIEW:
            return "failed" if self.review_log(iid)[0] else "success"
        results = C.check_request(f) if name == S.CHECKS else C.check_approvals(f)
        return "failed" if failures(results) else "success"

    def review_log(self, iid):
        """The real review, with a stand-in that sees a contradiction between "held" and "sent again"."""
        files = self.contents[self.mrs[iid]["source_branch"]]
        lines = []

        def ask(prompt):
            clash = "MUST NOT be retried" in prompt and "MUST be sent again" in prompt
            return "One holds the debit, the other sends it again.\nVERDICT: " + ("CONTRADICTION" if clash else "CONSISTENT")
        changed = {path for path in files if REVIEW.is_spec(path)}
        code = REVIEW.review(REVIEW.read_rules(files), changed, ask, 40, lines.append, clock=lambda: 0)
        return code, "\n".join(lines)

    def job_log(self, job):
        return (self.review_log if job % 10 == 4 else self.spec_log)(job // 10)[1]

    def spec_log(self, iid):
        files = self.contents[self.mrs[iid]["source_branch"]]
        lines = []
        changed = {path for path in files if SPEC.is_spec(path) or SPEC.is_standard(path) or path in (SPEC.INDEX, SPEC.GLOSSARY)}
        # None of the simulation's files is on main: every rule is new. Asked for only where the platform requires it.
        before = {path: None for path in files} if (self.cfg.get("policy") or {}).get("review_record") else None
        waiting = []
        judged, old = SPEC.check_all(files, changed, lambda path: path in files, self.teams, before=before,
                                     previous={path: None for path in files}, agents=(SKELETON / "AGENTS.md").read_text(),
                                     waiting=waiting)
        code = SPEC.report(judged, old, lines.append, waiting)
        return code, "\n".join(lines)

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
                if method == "GET" and path in ("/projects/products%2Fpayments", "/projects/1"):
                    if path == "/projects/1" and lab.blind_for and user != "root":
                        lab.blind_for -= 1
                        return None
                    return {"id": 1}
                if method == "GET" and path == "/projects/customers%2Fbank-b%2Fpayments":
                    if user not in lab.cfg["customers"]["bank-b"]["members"]:
                        lab.deny(404, method, path)
                    return {"id": 2}
                if path == "/projects/1/repository/commits":
                    if body["branch"] == "main" or body["branch"].startswith("release/"):
                        lab.deny(403, method, path)
                    lab.files.setdefault(body["branch"], []).extend(a["file_path"] for a in body["actions"])
                    lab.contents.setdefault(body["branch"], {}).update(
                        {a["file_path"]: a["content"] for a in body["actions"] if a["action"] != "delete"})
                    lab.actions += [(a["action"], a["file_path"]) for a in body["actions"]]
                    return {"id": "sha"}
                if method == "GET" and path.startswith("/projects/1/repository/files/"):
                    return {"file_path": "docs/specs/work-items.yaml"} if lab.has_index else None
                if method == "GET" and path == "/projects/1/repository/branches":
                    return [{"name": name} for name in ["main", *lab.files]]
                if method == "DELETE" and path.startswith("/projects/1/repository/branches/"):
                    lab.deleted.append(urllib.parse.unquote(path.rsplit("/", 1)[1]))
                    return None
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
                    return [{"id": iid * 10 + n, "name": name, "status": lab.job_status(iid, name),
                             "allow_failure": name == S.REVIEW}
                            for n, name in enumerate((S.CHECKS, S.GATE, "build", S.SPECS, S.REVIEW))]
                found = re.match(r"^/projects/1/jobs/(\d+)(/retry)?$", path)
                if found:
                    job = int(found.group(1))
                    name = (S.CHECKS, S.GATE, "build", S.SPECS, S.REVIEW)[job % 10]
                    return {"id": job, "status": lab.job_status(job // 10, name)}
                raise AssertionError(f"unexpected request: {method} {path}")

        return Api()


class SimulationScenarios(unittest.TestCase):
    def run_simulation(self, enforce):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab, lines = FakeLab(cfg, enforce), []
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None,
                           job_log=lambda pid, job: lab.job_log(job))
        return sim, sim.run(), lab, "\n".join(lines)

    def test_a_merge_request_that_names_a_work_package_is_looked_for_in_the_planning_tool(self):
        class Planning:
            def __init__(self, linked):
                self.linked, self.asked = linked, []

            def create(self, subject):
                return 4711

            def shows(self, number, text):
                self.asked.append((number, text))
                return self.linked

        for linked in (True, False):
            cfg = yaml.safe_load(EXAMPLE.read_text())
            lab, lines, planning = FakeLab(cfg, True), [], Planning(linked)
            sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None,
                               planning=planning)
            sim.run(only="pipeline")
            good = next(mr for mr in lab.mrs.values() if mr["merged"])
            self.assertEqual((good["title"], good["source_branch"]), ("OP#4711 A correct change", "feature/WP-4711-good-1"))
            self.assertEqual(planning.asked, [(4711, f"merge_requests/{good['iid']}")])
            self.assertEqual([r[4] for r in sim.results if r[0] == "P15"], [linked])

    def test_the_planning_view_creates_a_work_package_waits_for_gitlabs_note_and_tidies_up(self):
        calls, notes = [], [[], [{"comment": {"raw": "MR opened: http://gitlab/products/payments/-/merge_requests/7"}}]]

        class Api:
            def all(self, path):
                calls.append(("GET", path))
                return [{"id": 1}] if path.endswith("/types") else notes.pop(0)

            def post(self, path, body):
                calls.append(("POST", path, body["subject"], body["_links"]["type"]["href"]))
                return {"id": 55}

            def request(self, method, path):
                calls.append((method, path))

        view = S.PlanningView(Api(), "payments", sleep=lambda s: None)
        number = view.create("Simulation")
        self.assertTrue(view.shows(number, "merge_requests/7"))      # found on the second look
        view.close()
        self.assertEqual(calls, [("GET", "/projects/payments/types"),
                                 ("POST", "/projects/payments/work_packages", "Simulation", "/api/v3/types/1"),
                                 ("GET", "/work_packages/55/activities"), ("GET", "/work_packages/55/activities"),
                                 ("DELETE", "/work_packages/55")])

    def test_every_scenario_passes_against_a_gitlab_that_enforces_the_policy(self):
        sim, code, lab, text = self.run_simulation(enforce=True)
        self.assertEqual(code, 0, text)
        ids = [r[0] for r in sim.results]
        self.assertEqual(ids, [f"A{n}" for n in range(0, 11)] + [f"P{n}" for n in range(1, 15)] + [f"S{n}" for n in range(1, 30)])
        self.assertEqual((sim.owner_team, sim.owner), ("leads", "lee"))
        self.assertEqual([mr["merged"] for mr in lab.mrs.values()].count(True), 1)
        self.assertEqual(sorted(lab.closed), sorted(lab.mrs))
        self.assertEqual(sorted(lab.deleted), sorted(lab.files))  # its work branches are removed; main is not

    def test_the_models_review_is_proven_only_where_a_model_is_configured(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        self.assertEqual(cfg["policy"]["review_model"]["name"], "qwen3.5:4b")      # the lab proves it
        del cfg["policy"]["review_model"]
        lab, lines = FakeLab(cfg, True), []
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None,
                           job_log=lambda pid, job: lab.job_log(job))
        self.assertEqual(sim.run("specs"), 0, "\n".join(lines))
        self.assertEqual([r[0] for r in sim.results], ["A0"] + [f"S{n}" for n in range(1, 12)] + [f"S{n}" for n in range(15, 30)])
        self.assertIn("No local model is configured", "\n".join(lines))

    def test_a_review_that_could_stop_a_merge_request_or_finds_nothing_is_caught(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab, lines = FakeLab(cfg, True), []
        lab.review_log = lambda iid: (0, "0 possible contradiction(s)")
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None,
                           job_log=lambda pid, job: lab.job_log(job))
        self.assertEqual(sim.run("specs"), 1)
        failed = [r[0] for r in sim.results if not r[4]]
        self.assertEqual(failed, ["S13", "S14"])

    def test_a_product_that_has_its_roadmap_index_gets_the_simulations_own_on_the_branch(self):
        for has_index, action in ((False, "create"), (True, "update")):
            cfg = yaml.safe_load(EXAMPLE.read_text())
            lab, lines = FakeLab(cfg), []
            lab.has_index = has_index
            sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None,
                               job_log=lambda pid, job: lab.job_log(job))
            self.assertEqual(sim.run(only="specs"), 0, "\n".join(lines))
            # The same holds for the glossary, which the skeleton seeds on main.
            # The same holds for the other files a product has from its start, and the example is taken away.
            seeded, example = set(S.Simulation.SEEDED) - {"docs/specs/SPEC-000-example.md"}, "docs/specs/SPEC-000-example.md"
            self.assertEqual({a for a, path in lab.actions if path in seeded}, {action})
            self.assertEqual({path for a, path in lab.actions if path in seeded}, seeded)
            self.assertEqual({a for a, path in lab.actions if path == example}, {"delete"} if has_index else set())
            self.assertEqual({a for a, path in lab.actions if path not in seeded and path != example}, {"create"})

    def test_it_waits_while_gitlab_works_out_who_may_see_the_product(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab, lines, naps = FakeLab(cfg), [], []
        lab.blind_for = 3
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=naps.append)
        self.assertEqual(sim.run("access"), 0, "\n".join(lines))
        self.assertTrue(naps)
        self.assertIn("waiting for GitLab to finish working out who may see the product", "\n".join(lines))

    def test_members_who_never_get_access_fail_one_clear_scenario_instead_of_passing_by_accident(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab, lines = FakeLab(cfg), []
        lab.blind_for = 10 ** 6
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id="1", sleep=lambda s: None)
        sim.members_can_open = lambda patience=0, real=sim.members_can_open: real(patience=0)
        self.assertEqual(sim.run("access"), 1)
        self.assertEqual([r[0] for r in sim.results], ["A0"])
        self.assertIn("CANNOT: dana", sim.results[0][3])

    def test_not_found_is_not_accepted_as_a_refusal_of_a_protected_branch(self):
        self.assertNotIn(404, S.NOT_ALLOWED)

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


R = load("matrix_release", GITLAB / "release.py")
PUB = load("matrix_publish_documents", GITLAB / "policy" / "publish_documents.py")
ANN = load("matrix_announce_release", GITLAB / "policy" / "announce_release.py")


class RepoLab:
    """Several repositories with commits, branches, tags and GitLab's rules for protected branches:
    a protected branch can be created through the API only by someone allowed to merge into it,
    and only at a commit that a protected branch already contains."""

    PATHS = ["products/payments", "products/wallet", "customers/bank-a/payments", "customers/bank-a/wallet",
             "customers/bank-b/payments", "platform/platform-config", "customers/bank-a/deployment",
             "customers/bank-b/deployment"]

    def __init__(self, cfg):
        self.cfg = cfg
        self.teams = {team: spec["members"] for team, spec in cfg["teams"].items()}
        self.maintainers = set(self.teams["leads"]) | set(self.teams["release-managers"]) | {"root"}
        self.parent, self.added, self.count = {"c0": None}, {"c0": []}, 0
        self.repos = {i + 1: {"path": path, "branches": {"main": "c0"}, "tags": {}, "files": {},
                              "releases": [], "settings": {"description": None, "default_branch": "main"}}
                      for i, path in enumerate(self.PATHS)}
        self.mrs, self.closed, self.mirrored = {}, [], []
        self.tag_pipelines, self.documents = [], set()
        self.chat = []  # (channel, message)

    def tag_published(self, project_path, tag):
        """A tag starts a pipeline; its publish job follows the real publishing rules."""
        pid = next(i for i, r in self.repos.items() if r["path"] == project_path)
        self.tag_pipelines.append((pid, tag))
        where = PUB.destination(project_path, tag)
        if where:
            kind, path, _ = where
            names = ["Published.md", "Support/services.md", "CHANGELOG.md"] if kind == "product" else ["Delivery.md"]
            self.documents.update(f"{path}/{name}" for name in names)
        text = ANN.message({"CI_COMMIT_TAG": tag, "CI_PROJECT_PATH": project_path})
        if text:
            channel = "releases" if project_path.startswith("products/") else "cust-" + project_path.split("/")[1]
            self.chat.append((channel, text))

    def rules(self, pid):
        if self.repos[pid]["path"].startswith("products/"):
            return {"main": ("none", "maintainer"), "release/": ("none", "maintainer")}
        return {"main": ("none", "maintainer"), "release/": ("maintainer", "none"), "customer/": ("none", "maintainer")}

    def rule(self, pid, branch):
        for pattern, rule in self.rules(pid).items():
            if branch == pattern or (pattern.endswith("/") and branch.startswith(pattern)):
                return rule
        return None

    def may(self, user, level):
        return level != "none" and (level == "developer" or user in self.maintainers)

    def ancestors(self, sha):
        out = []
        while sha:
            out.append(sha)
            sha = self.parent[sha]
        return out

    def resolve(self, pid, ref):
        repo = self.repos[pid]
        return repo["branches"].get(ref) or repo["tags"].get(ref)

    def deny(self, status, path):
        raise S.ApiError(status, "X", path, "refused")

    def mirror(self, product_path, fork_path, line):
        source = next(r for r in self.repos.values() if r["path"] == product_path)
        target = next(r for r in self.repos.values() if r["path"] == fork_path)
        target["branches"][f"release/{line}"] = source["branches"][f"release/{line}"]
        target["tags"].update({n: s for n, s in source["tags"].items() if n.startswith(f"v{line}.")})
        self.mirrored.append((fork_path, line))

    def job_status(self, key, name):
        mr = self.mrs[key]
        pid = key[0]
        source = self.repos[pid]["branches"].get(mr["source_branch"], mr.get("merged_sha"))
        base = set(self.ancestors(self.repos[pid]["branches"][mr["target_branch"]])) if not mr["merged"] else set()
        changed = [f for sha in self.ancestors(source) if sha not in base for f in self.added[sha]] if not mr["merged"] else mr["changed"]
        mr["changed"] = changed
        f = C.Facts(source=mr["source_branch"], target=mr["target_branch"], title=mr["title"],
                    description=mr["description"], labels=mr["labels"], author=mr["author"], changed=changed,
                    approvers=mr["approvers"], teams=self.teams, rules=RULES)
        if name == "build":
            return "success"
        return "failed" if failures(C.check_request(f) if name == S.CHECKS else C.check_approvals(f)) else "success"

    def api(self, user):
        lab = self

        class Api:
            def get(self, path, params=None):
                return self.request("GET", path, params)

            find = list = get

            def request(self, method, path, body=None):
                body = body or {}
                if "impersonation_tokens" in path or path == "/users":
                    return [{"id": 5}] if path == "/users" else {"id": 1, "token": "never-printed"}
                found = re.match(r"^/projects/([^/]+)(/.*)?$", path)
                ref = urllib.parse.unquote(found.group(1))
                pid = int(ref) if ref.isdigit() else next((i for i, r in lab.repos.items() if r["path"] == ref), None)
                if pid is None:
                    if method == "GET":
                        return None
                    lab.deny(404, path)
                repo, rest = lab.repos[pid], found.group(2) or ""
                if not rest:
                    if method == "PUT":
                        repo["settings"].update(body)
                    return {"id": pid, "path_with_namespace": repo["path"], **repo["settings"]}
                if rest == "/releases" and method == "GET":
                    return [{"tag_name": name} for name in repo["releases"]]
                if rest == "/repository/tags" and method == "GET":
                    return [{"name": n, "commit": {"id": s}} for n, s in repo["tags"].items()]
                if rest in ("/repository/tags", "/releases"):
                    if user not in lab.maintainers:
                        lab.deny(403, path)
                    if "ref" in body:
                        repo["tags"][body["tag_name"]] = lab.resolve(pid, body["ref"])
                    assert body["tag_name"] in repo["tags"], "a release needs its tag"
                    if rest == "/releases":
                        repo["releases"].append(body["tag_name"])
                    lab.tag_published(repo["path"], body["tag_name"])
                    return {}
                if rest == "/pipelines":
                    return [{"id": 5000 + lab.tag_pipelines.index((pid, body["ref"])), "status": "success"}] \
                        if (pid, body["ref"]) in lab.tag_pipelines else []
                if rest == "/repository/branches" and method == "GET":
                    return [{"name": name} for name in repo["branches"]]
                if rest.startswith("/repository/branches/") and method == "DELETE":
                    del repo["branches"][urllib.parse.unquote(rest.split("/", 3)[3])]
                    return None
                if rest == "/repository/branches":
                    sha, rule = lab.resolve(pid, body["ref"]), lab.rule(pid, body["branch"])
                    if rule and not lab.may(user, rule[0]):
                        contained = any(sha in lab.ancestors(tip) for name, tip in repo["branches"].items()
                                        if lab.rule(pid, name))
                        if not (lab.may(user, rule[1]) and contained):
                            lab.deny(400, path)
                    repo["branches"][body["branch"]] = sha
                    return {}
                if rest.startswith("/repository/branches/"):
                    name = urllib.parse.unquote(rest.split("/", 3)[3])
                    return {"commit": {"id": repo["branches"][name]}} if name in repo["branches"] else None
                if rest == "/repository/commits":
                    rule = lab.rule(pid, body["branch"])
                    if rule and not (lab.may(user, rule[0]) and user != "root"):
                        lab.deny(403, path)
                    lab.count += 1
                    sha = f"c{lab.count}"
                    lab.parent[sha] = repo["branches"].get(body["branch"]) or lab.resolve(pid, body["start_branch"])
                    lab.added[sha] = [a["file_path"] for a in body["actions"]]
                    repo["branches"][body["branch"]] = sha
                    return {"id": sha}
                if rest.startswith("/repository/files/"):
                    name = urllib.parse.unquote(rest.split("/", 3)[3])
                    if method == "GET":
                        if name not in repo["files"]:
                            lab.deny(404, path)
                        return {"content": base64.b64encode(repo["files"][name].encode()).decode()}
                    repo["files"][name] = body["content"]
                    return {}
                if rest == "/merge_requests" and method == "POST":
                    iid = 1 + sum(1 for key in lab.mrs if key[0] == pid)
                    lab.mrs[(pid, iid)] = dict(body, author=user, approvers=[], merged=False,
                                               labels=[l for l in body["labels"].split(",") if l])
                    return {"iid": iid}
                found = re.match(r"^/merge_requests/(\d+)(/\w+)?$", rest)
                if found:
                    key, action = (pid, int(found.group(1))), found.group(2)
                    mr = lab.mrs[key]
                    if action == "/pipelines":
                        return [{"id": key[1], "status": "failed"}]
                    if action == "/approve":
                        mr["approvers"].append(user)
                        return {}
                    if action == "/merge":
                        if not lab.may(user, lab.rule(pid, mr["target_branch"])[1]):
                            lab.deny(401, path)
                        if not all(lab.job_status(key, job) == "success" for job in (S.CHECKS, S.GATE)):
                            lab.deny(405, path)
                        source = repo["branches"].pop(mr["source_branch"])
                        assert repo["branches"][mr["target_branch"]] in lab.ancestors(source), "not a fast-forward"
                        repo["branches"][mr["target_branch"]] = source
                        mr.update(merged=True, merged_sha=source)
                        return {}
                    lab.closed.append(key)
                    return {}
                found = re.match(r"^/pipelines/(\d+)/jobs$", rest)
                if found and int(found.group(1)) >= 5000:
                    return [{"name": "build", "status": "success"}, {"name": "publish-documents", "status": "success"},
                            {"name": "announce-release", "status": "success"}]
                if found:
                    iid = int(found.group(1))
                    return [{"id": iid * 10 + n, "name": name, "status": lab.job_status((pid, iid), name)}
                            for n, name in enumerate((S.CHECKS, S.GATE, "build"))]
                found = re.match(r"^/jobs/(\d+)(/retry)?$", rest)
                if found:
                    job = int(found.group(1))
                    return {"id": job, "status": lab.job_status((pid, job // 10), (S.CHECKS, S.GATE, "build")[job % 10])}
                raise AssertionError(f"unexpected request: {method} {path}")

        return Api()


class ReleaseStory(unittest.TestCase):
    def play(self, lab, cfg, run_id):
        lines = []
        tool = R.Releases(lab.api("root"), cfg, lab.mirror, out=lines.append)
        sim = S.Simulation(lab.api("root"), cfg, lab.api, out=lines.append, run_id=run_id,
                           sleep=lambda s: None, releases=tool, documents=lambda path: path in lab.documents,
                           chat=lambda channel, text: any(c == channel and text in m for c, m in lab.chat))
        return sim, sim.run("release"), "\n".join(lines)

    def test_release_fix_patch_and_inventory(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab = RepoLab(cfg)
        sim, code, text = self.play(lab, cfg, "1")
        self.assertEqual(code, 0, text)
        self.assertEqual([r[0] for r in sim.results],
                         ["A0", "R1", "R2", "R3", "R4", "R5", "R6a", "R6b", "R7", "R8", "R9a", "R9b", "R10", "R11",
                          "R12", "R13", "R14", "R15", "R16", "R17", "R18"])
        self.assertIn(("releases", "#### payments 2.3.1 is published"), lab.chat)
        self.assertIn(("cust-bank-a", "#### payments 2.3.1+bank-a.1 was delivered to bank-a"), lab.chat)
        self.assertFalse([c for c, _ in lab.chat if c == "cust-bank-b"])  # the other customer hears nothing
        self.assertIn("Products/payments/v2.3/2.3.0/Published.md", lab.documents)      # every version keeps its folder
        self.assertIn("Products/payments/v2.3/2.3.1/Support/services.md", lab.documents)
        self.assertIn("Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1/Delivery.md", lab.documents)
        self.assertFalse([d for d in lab.documents if d.startswith("Customers/bank-b")])  # nothing was delivered there
        self.assertEqual(lab.repos[3]["settings"], {
            "description": "In production at bank-a: 2.3.1+bank-a.1 (release line 2.3).", "default_branch": "customer/2.3"})
        self.assertEqual(lab.repos[5]["settings"]["description"],
                         "In production at bank-b: 2.3.0 (as released; no customer build tagged) (release line 2.3).")
        self.assertEqual(lab.repos[4]["settings"], {
            "description": "In production at bank-a: not installed (release line 1.8).", "default_branch": "main"})
        self.assertEqual(lab.repos[1]["settings"]["description"], "Latest version: 2.3.1. Supported release lines: 2.3.")
        self.assertEqual(lab.repos[2]["settings"]["description"], "Not released yet. Supported release lines: 1.8.")
        self.assertEqual(lab.repos[3]["releases"], ["v2.3.1+bank-a.1"])
        self.assertEqual(sorted(lab.repos[1]["branches"]), ["main", "release/2.3"])  # work branches tidied away
        self.assertEqual(sorted(lab.repos[3]["branches"]), ["customer/2.3", "main", "release/2.3"])
        product, fork, other = lab.repos[1], lab.repos[3], lab.repos[5]
        self.assertEqual(sorted(product["tags"]), ["v2.3.0", "v2.3.1"])
        self.assertEqual(fork["branches"]["customer/2.3"], product["tags"]["v2.3.1"])
        self.assertEqual(fork["tags"]["v2.3.1+bank-a.1"], product["tags"]["v2.3.1"])
        self.assertEqual(other["branches"]["customer/2.3"], product["tags"]["v2.3.0"])  # bank-b has not taken the patch
        inventory = lab.repos[6]["files"]["INVENTORY.md"]
        self.assertIn("| bank-a | payments | 2.3 | active | 2.3.1+bank-a.1 | up to date |", inventory)
        self.assertIn("| bank-b | payments | 2.3 | active | 2.3.0 (as released; no customer build tagged) | 2.3.1 is available |", inventory)
        self.assertIn("| bank-a | wallet | 1.8 | active | not installed | — |", inventory)
        self.assertIn("| payments | 2.3 | 2.3.1 | 2.3.0, 2.3.1 |", inventory)
        self.assertIn("| wallet | 1.8 | not released yet | none |", inventory)
        self.assertEqual(lab.repos[7]["files"], {})  # no deployment project was asked for
        with_deployment = copy.deepcopy(cfg)
        with_deployment["customers"]["bank-a"]["deployment"] = True
        R.Releases(lab.api("root"), with_deployment, lab.mirror, out=lambda line: None).publish(apply=True)
        installed = lab.repos[7]["files"]["INSTALLED.md"]
        self.assertIn("| payments | 2.3 | active | 2.3.1+bank-a.1 | up to date |", installed)
        self.assertNotIn("bank-b", installed)
        self.assertEqual(lab.repos[8]["files"], {})

        # A second run delivers the next patch on top of the first.
        sim, code, text = self.play(lab, cfg, "2")
        self.assertEqual(code, 0, text)
        self.assertEqual(fork["tags"]["v2.3.2+bank-a.1"], product["tags"]["v2.3.2"])
        self.assertIn("| bank-a | payments | 2.3 | active | 2.3.2+bank-a.1 | up to date |", lab.repos[6]["files"]["INVENTORY.md"])

    def test_a_customer_branch_can_only_open_at_a_commit_a_protected_branch_contains(self):
        """Why the product's release line is copied into the customer repository first."""
        lab = RepoLab(yaml.safe_load(EXAMPLE.read_text()))
        rita = lab.api("rita")
        rita.request("POST", "/projects/1/repository/branches", {"branch": "release/2.3", "ref": "main"})
        lab.api("dana").request("POST", "/projects/1/repository/commits",
                                {"branch": "fix/WP-1-x", "start_branch": "release/2.3", "actions": [{"file_path": "a"}]})
        lab.repos[1]["branches"]["release/2.3"] = lab.repos[1]["branches"]["fix/WP-1-x"]
        rita.request("POST", "/projects/1/releases", {"tag_name": "v2.3.0", "ref": "release/2.3"})
        lab.repos[3]["tags"]["v2.3.0"] = lab.repos[1]["tags"]["v2.3.0"]  # the tag alone, without the branch
        with self.assertRaises(S.ApiError):
            lab.api("root").request("POST", "/projects/3/repository/branches", {"branch": "customer/2.3", "ref": "v2.3.0"})
        lab.mirror("products/payments", "customers/bank-a/payments", "2.3")
        lab.api("root").request("POST", "/projects/3/repository/branches", {"branch": "customer/2.3", "ref": "v2.3.0"})

    def test_plan_changes_nothing_and_sync_is_repeatable(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab = RepoLab(cfg)
        rita = lab.api("rita")
        rita.request("POST", "/projects/1/repository/branches", {"branch": "release/2.3", "ref": "main"})
        rita.request("POST", "/projects/1/releases", {"tag_name": "v2.3.0", "ref": "release/2.3"})
        tool = R.Releases(lab.api("root"), cfg, lab.mirror, out=lambda line: None)
        tool.sync(apply=False)
        tool.publish(apply=False)
        self.assertEqual(lab.mirrored, [])
        self.assertNotIn("customer/2.3", lab.repos[3]["branches"])
        self.assertIn("customers/bank-a/payments: bring in v2.3.0 from products/payments", tool.changes)
        self.assertIn("customers/bank-a/payments: open customer/2.3 at v2.3.0", tool.changes)
        self.assertTrue(any("wallet has no release/1.8 yet" in note for note in tool.notes))
        tool.sync(apply=True)
        tool.publish(apply=True)
        again = R.Releases(lab.api("root"), cfg, lab.mirror, out=lambda line: None)
        again.sync(apply=True)
        again.publish(apply=True)
        self.assertEqual(again.changes, [])


class ReleaseTool(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(R.version("v2.3.10"), (2, 3, 10))
        self.assertIsNone(R.version("v2.3.1+bank-a.1"))
        self.assertIsNone(R.version("2.3.1"))
        self.assertTrue(R.CUSTOMER_TAG.match("v2.3.1+bank-a.12"))
        self.assertEqual(R.refspecs("2.3"), ["refs/heads/release/2.3:refs/heads/release/2.3",
                                             "refs/tags/v2.3.*:refs/tags/v2.3.*"])

    def test_the_token_reaches_git_through_the_environment_only(self):
        env = R.git_environment("s3cret-token", "/etc/ca.crt")
        self.assertEqual(env["GIT_SSL_CAINFO"], "/etc/ca.crt")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn("s3cret-token", " ".join(f"{k}={v}" for k, v in env.items()
                                                  if k.startswith("GIT_") and k != "GIT_CONFIG_VALUE_0"))
        self.assertEqual(base64.b64decode(env["GIT_CONFIG_VALUE_0"].split()[-1]).decode(), "oauth2:s3cret-token")
        source = (GITLAB / "release.py").read_text()
        self.assertNotIn("token}@", source)  # never in a URL

    def test_mirroring_with_real_git(self):
        import shutil
        import subprocess
        import tempfile
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as d:
            def git(*args, cwd=None):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                               cwd=cwd, check=True, capture_output=True)
            work = Path(d) / "work"
            for name in ("products/payments.git", "customers/bank-a/payments.git"):
                git("init", "--bare", "--initial-branch=main", str(Path(d) / name))
            git("init", "--initial-branch=main", str(work))
            (work / "a").write_text("1")
            git("add", "a", cwd=work)
            git("commit", "-m", "one", cwd=work)
            git("branch", "release/2.3", cwd=work)
            git("tag", "v2.3.0", cwd=work)
            git("tag", "v2.4.0", cwd=work)
            git("push", str(Path(d) / "products/payments.git"), "main", "release/2.3", "v2.3.0", "v2.4.0", cwd=work)
            mirror = R.git_mirror("file://" + d, "unused", None)
            mirror("products/payments", "customers/bank-a/payments", "2.3")
            mirror("products/payments", "customers/bank-a/payments", "2.3")  # repeatable
            refs = subprocess.run(["git", "for-each-ref", "--format=%(refname)"], capture_output=True, text=True,
                                  cwd=Path(d) / "customers/bank-a/payments.git").stdout.split()
            self.assertEqual(refs, ["refs/heads/release/2.3", "refs/tags/v2.3.0"])


class RunnerCheck(unittest.TestCase):
    def setUp(self):
        self.rc = load("matrix_runner_check", GITLAB / "runner_check.py")

    def run_check(self, status, log="", pipelines=True):
        calls, lines = [], []

        class Api:
            def request(self, method, path, body=None):
                calls.append((method, path))
                return {"id": 9, "path_with_namespace": "root/x", "default_branch": "main"} if path == "/projects" else None

            def get(self, path, params=None):
                if path.endswith("/pipelines"):
                    return [{"id": 4, "status": status}] if pipelines else []
                return [{"id": 6}]

        code = self.rc.check(Api(), "python:3.12-alpine", out=lines.append, sleep=lambda s: None, timeout=0 if not pipelines else 60,
                             name="x", read_trace=lambda api, project, job: log)
        return code, calls, "\n".join(lines)

    def test_success_reports_the_three_proofs_and_removes_the_project(self):
        stamp = "2026-12-02T11:37:01.123456Z 01O "  # GitLab prefixes every log line
        log = (stamp + "\x1b[32;1m$ echo \"1. the runner started the job\"\x1b[0;m\n"
               + stamp + "1. the runner started the job and pulled python:3.12-alpine\n"
               + stamp + "2. PyYAML installed\n"
               + stamp + "3. the job reached GitLab's API and trusts its certificate (job 12 )\n")
        code, calls, text = self.run_check("success", log)
        self.assertEqual(code, 0)
        self.assertEqual([l for l in text.splitlines() if l.startswith("  ")],
                         ["  1. the runner started the job and pulled python:3.12-alpine", "  2. PyYAML installed",
                          "  3. the job reached GitLab's API and trusts its certificate (job 12 )"])
        self.assertIn("PASSED", text)
        self.assertEqual(calls[-1], ("DELETE", "/projects/9"))

    def test_failure_shows_the_end_of_the_log_and_still_cleans_up(self):
        code, calls, text = self.run_check("failed", "pulling\nERROR: could not resolve host\n")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: could not resolve host", text)
        self.assertEqual(calls[-1], ("DELETE", "/projects/9"))

    def test_no_runner_is_explained(self):
        code, calls, text = self.run_check("pending", pipelines=False)
        self.assertEqual(code, 1)
        self.assertIn("Is a runner online", text)
        self.assertEqual(calls[-1], ("DELETE", "/projects/9"))

    def test_the_job_does_what_the_policy_jobs_need(self):
        pipeline = yaml.safe_load(self.rc.PIPELINE.format(image="python:3.12-alpine"))
        script = "\n".join(pipeline["check"]["script"])
        for needed in ("pip install", "pyyaml", "CI_SERVER_TLS_CA_FILE", "CI_API_V4_URL", "JOB-TOKEN"):
            self.assertIn(needed, script)
        policy = (GITLAB / "policy" / "pipeline.gitlab-ci.yml.tftpl").read_text()
        self.assertIn("pip install --quiet --disable-pip-version-check --root-user-action=ignore pyyaml", policy)

    def test_the_token_script_never_prints_the_token(self):
        script = (REPO / "scripts" / "gitlab" / "create-admin-token.sh").read_text()
        for line in script.splitlines():
            if line.strip().startswith("echo"):
                self.assertNotIn("$token", line)
        self.assertIn("umask 077", script)
        self.assertIn("-H @<(", script)  # the header is passed through a file descriptor, not an argument


class PublishDocuments(unittest.TestCase):
    ENV = {"CI_PROJECT_PATH": "products/payments", "CI_COMMIT_TAG": "v2.3.1", "MATRIX_DOCS_URL": "http://docs.test",
           "MATRIX_DOCS_USER": "gitlab-publisher", "MATRIX_DOCS_PASSWORD": "s3cret-app-password",
           "CI_COMMIT_TIMESTAMP": "2027-01-15T10:00:00+00:00", "GITLAB_USER_NAME": "Rita Release",
           "CI_COMMIT_SHA": "0123456789abcdef", "CI_PIPELINE_URL": "https://gitlab.test/p/1"}

    def test_where_each_kind_of_tag_goes(self):
        d = PUB.destination
        self.assertEqual(d("products/payments", "v2.3.1")[:2], ("product", "Products/payments/v2.3/2.3.1"))
        self.assertEqual(d("customers/bank-a/payments", "v2.3.1+bank-a.1")[:2],
                         ("delivery", "Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1"))
        for project, tag in (("customers/bank-a/payments", "v2.3.1"),          # a product version arriving in a fork
                             ("products/payments", "v2.3.1+bank-a.1"),          # a customer build tagged on the product
                             ("customers/bank-a/payments", "v2.3.1+bank-b.1"),  # another customer's build
                             ("dev/experiment", "v1.0.0"), ("products/payments", "release-1"), ("products/payments", "v2.3")):
            self.assertIsNone(d(project, tag), (project, tag))

    def play(self, env, files):
        import tempfile
        calls, lines = [], []

        class Dav:
            def __init__(self, url, user, password, folder):
                calls.append(("connect", url, user, folder))

            def folder(self, path):
                calls.append(("folder", path))

            def put(self, path, content):
                calls.append(("put", path, content))

        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (Path(d) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / name).write_text(text)
            code = PUB.main(env, Path(d), out=lines.append, make_dav=Dav)
        return code, calls, "\n".join(lines)

    def test_a_product_version_publishes_the_support_pack_and_nothing_else(self):
        code, calls, text = self.play(self.ENV, {
            "docs/support/services.md": "s", "docs/support/guides/collect.md": "c", "docs/support/.draft.md": "x",
            "CHANGELOG.md": "changes", "docs/specs/SPEC-001.md": "internal", "src/secret.py": "code"})
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], ("connect", "http://docs.test", "gitlab-publisher", "Engineering"))
        base = "Products/payments/v2.3/2.3.1"
        self.assertEqual([c[1] for c in calls if c[0] == "put"],
                         [f"{base}/CHANGELOG.md", f"{base}/Published.md", f"{base}/Support/guides/collect.md",
                          f"{base}/Support/services.md"])
        self.assertIn(("folder", f"{base}/Support/guides"), calls)
        record = next(c[2] for c in calls if c[0] == "put" and c[1].endswith("Published.md")).decode()
        self.assertIn("**Product version:** 2.3.1", record)
        self.assertIn("**By:** Rita Release", record)
        self.assertNotIn("s3cret-app-password", text + record)

    def test_a_customer_build_records_the_delivery(self):
        env = dict(self.ENV, CI_PROJECT_PATH="customers/bank-a/payments", CI_COMMIT_TAG="v2.3.1+bank-a.2")
        code, calls, _ = self.play(env, {"docs/support/services.md": "s"})
        puts = [c for c in calls if c[0] == "put"]
        self.assertEqual([c[1] for c in puts], ["Customers/bank-a/Deliverables/payments-2.3.1+bank-a.2/Delivery.md"])
        self.assertIn("**Build for this customer:** 2", puts[0][2].decode())

    def test_nothing_to_publish_and_missing_account(self):
        arriving = dict(self.ENV, CI_PROJECT_PATH="customers/bank-a/payments")
        code, calls, text = self.play(arriving, {})
        self.assertEqual((code, calls), (0, []))
        self.assertIn("Nothing to publish", text)
        code, calls, text = self.play(dict(self.ENV, MATRIX_DOCS_PASSWORD=""), {})
        self.assertEqual((code, calls), (1, []))
        self.assertIn("MATRIX_DOCS_PASSWORD", text)

    def test_it_speaks_webdav_to_a_real_server(self):
        import http.server
        import threading
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path, self.headers.get("Authorization"), self.rfile.read(length)))
                made = self.command == "MKCOL" and sum(1 for s in seen if s[:2] == (self.command, self.path)) > 1
                self.send_response(405 if made else 201)
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_MKCOL = do_PUT = handle_any

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            dav = PUB.Dav(f"http://127.0.0.1:{server.server_port}", "gitlab-publisher", "pw", "Engineering")
            dav.folder("Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1")
            dav.folder("Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1")   # already there: fine
            dav.put("Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1/Delivery.md", b"x")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen[0][:2], ("MKCOL", "/remote.php/dav/files/gitlab-publisher/Engineering/Customers"))
        self.assertEqual(seen[-1][1], "/remote.php/dav/files/gitlab-publisher/Engineering/Customers/bank-a/Deliverables/"
                                      "payments-2.3.1%2Bbank-a.1/Delivery.md")
        self.assertTrue(seen[0][2].startswith("Basic "))


class Announce(unittest.TestCase):
    ENV = {"CI_PROJECT_URL": "https://gitlab.example.internal/products/payments", "GITLAB_USER_NAME": "Rita Release",
           "MATRIX_DOCS_URL": "https://cloud.example.com/", "MATRIX_DOCS_FOLDER": "Engineering",
           "MATRIX_CHAT_URL": "https://chat.example.com/hooks/s3cr3t"}

    def play(self, env, status=200):
        lines, sent = [], []
        code = ANN.main(env, out=lines.append, send=lambda url, text: sent.append((url, text)) or status)
        return code, sent, "\n".join(lines)

    def test_a_product_version_is_announced_with_links_to_the_tag_and_the_support_pack(self):
        code, sent, text = self.play({**self.ENV, "CI_PROJECT_PATH": "products/payments", "CI_COMMIT_TAG": "v2.3.1"})
        self.assertEqual(code, 0, text)
        (url, message), = sent
        self.assertEqual(url, self.ENV["MATRIX_CHAT_URL"])
        self.assertEqual(message.splitlines(), [
            "#### payments 2.3.1 is published",
            "[Tag in GitLab](https://gitlab.example.internal/products/payments/-/tags/v2.3.1) | [Support pack and change log]"
            "(https://cloud.example.com/apps/files/?dir=/Engineering/Products/payments/v2.3/2.3.1)",
            "Published by Rita Release."])

    def test_a_customer_build_is_announced_as_a_delivery(self):
        env = {**self.ENV, "CI_PROJECT_PATH": "customers/bank-a/payments", "CI_COMMIT_TAG": "v2.3.1+bank-a.1",
               "CI_PROJECT_URL": "https://gitlab.example.internal/customers/bank-a/payments"}
        code, sent, _ = self.play(env)
        message = sent[0][1]
        self.assertIn("#### payments 2.3.1+bank-a.1 was delivered to bank-a", message)
        self.assertIn("/-/tags/v2.3.1%2Bbank-a.1)", message)
        self.assertIn("dir=/Engineering/Customers/bank-a/Deliverables/payments-2.3.1%2Bbank-a.1)", message)

    def test_it_agrees_with_the_publish_job_about_what_a_tag_is(self):
        for path, tag in (("products/payments", "v2.3.1"), ("customers/bank-a/payments", "v2.3.1+bank-a.1"),
                          ("customers/bank-a/payments", "v2.3.1"), ("customers/bank-a/payments", "v2.3.1+bank-b.1"),
                          ("products/payments", "v2.3.1+bank-a.1"), ("dev/pocs", "v1.0.0"), ("products/payments", "v2.3")):
            published = PUB.destination(path, tag)
            announced = ANN.message({"CI_PROJECT_PATH": path, "CI_COMMIT_TAG": tag, "MATRIX_DOCS_URL": "https://d"})
            self.assertEqual(published is None, announced is None, (path, tag))
            if published:
                self.assertIn(urllib.parse.quote("/Engineering/" + published[1]), announced)

    def test_nothing_to_announce_is_not_a_failure_and_the_address_is_never_shown(self):
        code, sent, text = self.play({**self.ENV, "CI_PROJECT_PATH": "customers/bank-a/payments", "CI_COMMIT_TAG": "v2.3.1"})
        self.assertEqual((code, sent), (0, []))
        for status, words in ((403, "answered HTTP 403"), (0, "did not answer")):
            code, _, text = self.play({**self.ENV, "CI_PROJECT_PATH": "products/payments", "CI_COMMIT_TAG": "v2.3.1"}, status)
            self.assertEqual(code, 1)
            self.assertIn(words, text)
            self.assertNotIn("s3cr3t", text)
        code, sent, text = self.play({"CI_PROJECT_PATH": "products/payments", "CI_COMMIT_TAG": "v2.3.1"})
        self.assertEqual((code, sent), (1, []))
        self.assertIn("MATRIX_CHAT_URL is not available", text)

    def test_posting_reports_the_status_and_survives_a_chat_that_is_down(self):
        class Answer:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
        seen = []
        self.assertEqual(ANN.post("https://chat/hooks/x", "hello", opener=lambda req, timeout: seen.append(req) or Answer()), 200)
        self.assertEqual(json.loads(seen[0].data), {"text": "hello", "username": "GitLab"})
        def down(req, timeout): raise OSError("refused")
        self.assertEqual(ANN.post("https://chat/hooks/x", "hello", opener=down), 0)


class Manual(unittest.TestCase):
    """The GitLab manual describes the checks by the names the pipeline prints."""

    def setUp(self):
        self.text = (REPO / "nextcloud" / "content" / "common" / "Handbook" / "GitLab manual.md").read_text()

    def test_every_check_a_person_can_meet_is_explained(self):
        results = C.check_request(facts(description="no block"))
        results += C.check_request(facts(source="x", title="y", labels=[], author="agent-coder",
                                         changed=["db/changelog/1.xml", "web/x"], pipeline_keys=["approval-gate"],
                                         description=description(type="fix", allowed_paths=["a/**"])))
        results += C.check_request(facts(description=description(type="fix", signal="gap"), labels=["type::fix"]))
        results += C.check_approvals(facts())
        for name in {n for n, _, _ in results}:
            if name.startswith(("label ", "block: ")):
                name = name.split("::")[0].split(": ")[0]
            self.assertTrue(name in self.text, name)
        self.assertIn("carries its record", self.text)
        self.assertIn("approved by <team>", self.text)

    def test_it_names_the_real_folders_templates_and_jobs(self):
        for rule in RULES:
            for path in rule["paths"]:
                self.assertTrue(path.removeprefix("**/").split("/**")[0].rstrip("/") in self.text, path)
        for word in ("merge-request-checks", "approval-gate", "publish-documents", "announce-release", "release.py sync",
                     "Guardrail-change", "Customer-change", "Patch", "v2.3.1+bank-a.1", "WP-123", "OP#123"):
            self.assertIn(word, self.text, word)
        for signal in C.SIGNALS:
            self.assertIn(f"`{signal}`", self.text)

    def test_it_carries_no_real_names(self):
        self.assertIn("gitlab.example.internal", self.text)
        self.assertNotIn("matrix-dev", self.text)
        self.assertNotIn("matrixlab.internal", self.text)


class StatusAndStore(unittest.TestCase):
    def test_status_reports_unmanaged_projects_and_invitations(self):
        status = load("matrix_status", GITLAB / "status.py")
        cfg = yaml.safe_load((GITLAB / "platform.starter.yml").read_text())

        class Api:
            def get(self, path, params=None):
                if path == "/application/settings":
                    return {"signup_enabled": False, "default_projects_limit": 0}
                return {"visibility": "private", "project_creation_level": "developer",
                        "shared_with_groups": [{"group_full_path": "teams/leads", "group_access_level": 40}]}

            def list(self, path, params=None):
                if path == "/groups":
                    return [{"full_path": "dev"}, {"full_path": "legacy"}, {"full_path": "teams/leads"}]
                if path == "/projects":
                    return [{"path_with_namespace": "dev/pocs", "ci_config_path": None,
                             "last_activity_at": "2026-11-25T07:18:00Z", "default_branch": "main"}]
                return [{"username": "jane", "state": "active", "projects_limit": 5, "can_create_group": True}]

        text = "\n".join(status.report(Api(), cfg))
        self.assertIn("  signup_enabled: False", text)
        self.assertIn("  legacy   (not in the file)", text)
        self.assertIn("      invited: teams/leads as maintainer", text)
        self.assertIn("      pipeline file: default, last activity: 2026-11-25T07:18, opens on: main", text)
        self.assertIn("  jane: active", text)

    def test_store_keeps_the_platform_file_with_the_administrators(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        lab = RepoLab(cfg)
        tool = R.Releases(lab.api("root"), cfg, lab.mirror, out=lambda line: None)
        tool.store(EXAMPLE)
        self.assertEqual(lab.repos[6]["files"]["platform.yml"], EXAMPLE.read_text())
        tool.store(EXAMPLE)
        self.assertEqual(tool.changes, ["platform/platform-config: add platform.yml"])  # unchanged the second time

    def test_the_rollout_runbook_names_commands_that_exist(self):
        runbook = (REPO / "documentation" / "runbooks" / "gitlab-operating-policy-rollout.md").read_text()
        for path in set(re.findall(r"(?:gitlab|scripts)/[\w./-]+\.(?:py|sh|yml)", runbook)):
            self.assertTrue((REPO / path).exists(), path)
        for command in ("adopt", "plan", "apply"):
            self.assertIn(f"run.sh {command}", runbook)
        for word in ("release.py store", "status.py", "0 to destroy", "Rollback"):
            self.assertIn(word, runbook)
        self.assertNotIn("gitlab-runner list", runbook.replace("do\nnot use `gitlab-runner list`", ""))


if __name__ == "__main__":
    unittest.main()
