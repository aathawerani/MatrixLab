"""Tests for the specification check that runs on every merge request."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
POLICY = REPO / "gitlab" / "policy"
SKELETON = REPO / "gitlab" / "skeleton"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


K = load("matrix_spec_check_tests", POLICY / "spec_check.py")
TEAMS = {"architects": ["ari"], "security": ["sam"], "leads": ["lee"]}
BODY = ("## What must be true\n1. A retried request never moves money twice.\n\n"
        "## Within what bounds\nEvery payment request that carries a key.\n")
PATH = "docs/specs/SPEC-017-idempotency.md"


def spec(body=BODY, **facts):
    block = {"id": "SPEC-017", "title": "Payment idempotency", "type": "rule", "status": "accepted",
             "authority": "scheme", "origin": "Scheme rules, section 4", "owner": "security", "scope": "product",
             "work_item": "OP#42", **facts}
    block = {key: value for key, value in block.items() if value is not None}
    return "---\n" + yaml.safe_dump(block, sort_keys=False) + "---\n\n" + body


def judge(files, changed=None, exists=lambda path: False, teams=TEAMS, deleted=frozenset()):
    return K.check_all(files, set(files) if changed is None else set(changed), exists, teams, deleted)


def missing(text, path=PATH, **more):
    judged, _ = judge({path: text}, **more)
    return judged[0][1]


def notes(text, path=PATH):
    judged, _ = judge({path: text})
    return judged[0][2]


class RequiredFacts(unittest.TestCase):
    def test_a_complete_specification_passes_and_says_what_is_not_filled(self):
        self.assertEqual(missing(spec()), [])
        self.assertEqual(notes(spec()), ["not filled: subject, bounds, depends_on, value, cost_of_delay, evidence, review"])
        full = spec(subject="payments.idempotency", bounds="none", depends_on=[], value="x", cost_of_delay="x",
                    evidence="x", review={"owner": "lee"})
        self.assertEqual(notes(full), ["not filled: depends_on"])

    def test_every_required_fact_is_named_when_it_is_missing_or_empty(self):
        for field in K.REQUIRED:
            for value in (None, "", "   "):
                found = missing(spec(**{field: value}))
                self.assertTrue(any(line.startswith(field + ":") for line in found), (field, value, found))

    def test_values_outside_the_lists_are_refused_with_the_list(self):
        self.assertIn("type: is 'requirement'; use one of invariant, rule, feature, quality", missing(spec(type="requirement")))
        self.assertIn("authority: is 'law'; use one of regulation, scheme, contract, product, customer",
                      missing(spec(authority="law")))
        self.assertTrue(any(line.startswith("status: is 'done'") for line in missing(spec(status="done"))))
        self.assertTrue(any(line.startswith("work_item: is 42") for line in missing(spec(work_item=42))))

    def test_the_id_matches_the_file_and_is_used_once(self):
        self.assertIn("id: the file is named SPEC-017-idempotency.md but says id: SPEC-018", missing(spec(id="SPEC-018")))
        self.assertTrue(any(line.startswith("file name:") for line in missing(spec(), path="docs/specs/Idempotency.md")))
        files = {PATH: spec(), "docs/specs/SPEC-017-again.md": spec()}
        judged, _ = judge(files, changed=["docs/specs/SPEC-017-again.md"])
        self.assertEqual(judged[0][1], [f"id: SPEC-017 is already the id of {PATH}"])

    def test_the_owner_is_a_team_or_a_person_of_the_platform_file(self):
        self.assertEqual(missing(spec(owner="sam")), [])
        self.assertTrue(any(line.startswith("owner: 'nobody' is neither a team nor a person")
                            for line in missing(spec(owner="nobody"))))
        self.assertEqual(missing(spec(owner="nobody"), teams={}), [])      # no teams given: not judged

    def test_a_file_without_a_block_of_facts_or_with_a_broken_one_says_so(self):
        self.assertEqual(missing("# SPEC-017\n\nProse only.\n"),
                         ["the file does not start with a block of facts between two --- lines"])
        self.assertTrue(missing("---\nid: [SPEC-017\n---\n")[0].startswith("the block of facts is not valid YAML"))
        self.assertEqual(missing("---\n\n---\n"), ["the block of facts is empty"])


class ByKind(unittest.TestCase):
    def test_an_invariant_names_a_test_that_exists_and_its_consequence(self):
        found = missing(spec(type="invariant"))
        self.assertIn("verified_by: an invariant names the test file that fails when it is broken", found)
        self.assertTrue(any("Violation consequence" in line for line in found))
        body = BODY + "\n## Violation consequence\nA customer is charged twice.\n"
        test = "tests/acceptance/test_spec_017.py"
        self.assertEqual(missing(spec(body, type="invariant", verified_by=[test])),
                         [f"verified_by: '{test}' is not a file in this repository"])
        self.assertEqual(missing(spec(body, type="invariant", verified_by=[test]), exists=lambda path: path == test), [])
        self.assertEqual(missing(spec(body, type="invariant", verified_by=test), exists=lambda path: path == test), [])

    def test_a_rule_is_replaced_only_by_naming_it(self):
        self.assertIn("supersedes: 'SPEC-003' is not a specification in this repository", missing(spec(supersedes=["SPEC-003"])))
        self.assertIn("supersedes: SPEC-017 names itself", missing(spec(supersedes=["SPEC-017"])))
        files = {PATH: spec(supersedes=["SPEC-003"]),
                 "docs/specs/SPEC-003-old.md": spec(id="SPEC-003", status="superseded")}
        self.assertEqual(judge(files)[0][0][1], [])

    def test_a_customers_delta_says_what_it_does_to_the_product(self):
        path = "customer/specs/deltas/DELTA-001-limits.md"
        delta = dict(id="DELTA-001", scope="customer", authority="customer", customer="bank-a", product_version="1.8")
        found = missing(spec(**{**delta, "customer": None, "product_version": None}), path=path)
        self.assertEqual([line.split(":")[0] for line in found], ["customer", "product_version", "delta"])
        files = {PATH: spec(bounds="the retry window, 1 to 24 hours"),
                 path: spec(**delta, delta={"changes": ["SPEC-017"], "adds": ["a daily limit per branch"]})}
        self.assertEqual(judge(files, changed=[path])[0][0][1], [])
        files[path] = spec(**delta, delta={"removes": ["SPEC-099"], "replaces": ["SPEC-017"]})
        self.assertEqual(judge(files, changed=[path])[0][0][1], [
            "delta: only adds, changes and removes are understood, not replaces",
            "delta.removes: 'SPEC-099' is not a product specification in this repository"])
        # Each kind in its own place and with its own kind of number.
        self.assertTrue(any(line.startswith("scope: customer, but the file is in docs/specs/")
                            for line in missing(spec(scope="customer"))))
        self.assertTrue(any(line.startswith("id: SPEC-017 in customer/specs/deltas/")
                            for line in missing(spec(**{**delta, "id": "SPEC-017"}), path="customer/specs/deltas/SPEC-017-x.md")))
        self.assertIn("scope: a delta belongs to one customer; write scope: customer",
                      missing(spec(**{**delta, "scope": "product"}, delta={"adds": ["x"]}), path=path))


class Relations(unittest.TestCase):
    OLD = "docs/specs/SPEC-003-old.md"

    def both(self, new=None, old=None, **more):
        files = {PATH: spec(**(new or {})), self.OLD: spec(**{"id": "SPEC-003", **(old or {})})}
        return {path: lines for path, lines, _ in judge(files, **more)[0]}, files

    def test_replacing_a_rule_marks_the_old_one_in_the_same_merge_request(self):
        found, _ = self.both(new={"supersedes": ["SPEC-003"]})
        self.assertEqual(found[PATH], ["supersedes: SPEC-003 is still accepted. Two rules would be in force; "
                                       "mark SPEC-003 as superseded in the same merge request"])
        found, _ = self.both(new={"supersedes": ["SPEC-003"]}, old={"status": "superseded"})
        self.assertEqual((found[PATH], found[self.OLD]), ([], []))
        # A draft may name what it will replace: the old rule stays in force until the draft is accepted.
        found, _ = self.both(new={"supersedes": ["SPEC-003"], "status": "draft"})
        self.assertEqual(found[PATH], [])
        # Superseded by nothing, or by a rule that was itself retired, is not a state.
        found, _ = self.both(old={"status": "superseded"})
        self.assertTrue(found[self.OLD][0].startswith("status: superseded, but no specification in force names it"))
        found, _ = self.both(new={"supersedes": ["SPEC-003"], "status": "retired"}, old={"status": "superseded"})
        self.assertEqual(len(found[self.OLD]), 1)

    def test_replacing_a_rule_of_higher_authority_is_pointed_out_to_its_owner(self):
        files = {PATH: spec(authority="product", supersedes=["SPEC-003"]),
                 self.OLD: spec(id="SPEC-003", authority="regulation", status="superseded")}
        judged = {path: (lines, more) for path, lines, more in judge(files)[0]}
        self.assertEqual(judged[PATH][0], [])
        self.assertIn("supersedes: SPEC-003 has the higher authority (regulation over product); "
                      "its owner decides whether it can be replaced", judged[PATH][1])

    def test_an_extension_builds_on_a_rule_in_force_and_both_stay(self):
        found, _ = self.both(new={"extends": ["SPEC-003"]})
        self.assertEqual((found[PATH], found[self.OLD]), ([], []))
        found, _ = self.both(new={"extends": ["SPEC-003"]}, old={"status": "retired"})
        self.assertEqual(found[PATH], ["extends: SPEC-003 is retired; extend the rule that is in force"])
        found, _ = self.both(new={"depends_on": ["SPEC-003"]}, old={"status": "retired"})
        self.assertEqual(found[PATH], ["depends_on: SPEC-003 is retired; depend on the rule that is in force"])
        self.assertEqual(missing(spec(extends=["SPEC-099"])), ["extends: 'SPEC-099' is not a specification in this repository"])
        self.assertEqual(missing(spec(extends=["SPEC-017"])), ["extends: SPEC-017 names itself"])

    def test_links_do_not_run_in_a_circle(self):
        found, _ = self.both(new={"extends": ["SPEC-003"]}, old={"depends_on": ["SPEC-017"]})
        self.assertEqual(found[PATH], ["a circle of links: SPEC-017 -> SPEC-003 -> SPEC-017"])
        self.assertEqual(found[self.OLD], ["a circle of links: SPEC-003 -> SPEC-017 -> SPEC-003"])
        third = "docs/specs/SPEC-020-more.md"
        files = {PATH: spec(extends=["SPEC-003"]), self.OLD: spec(id="SPEC-003", extends=["SPEC-020"]),
                 third: spec(id="SPEC-020", depends_on=["SPEC-017"])}
        judged = {path: lines for path, lines, _ in judge(files, changed=[third])[0]}
        self.assertEqual(judged[third], ["a circle of links: SPEC-020 -> SPEC-017 -> SPEC-003 -> SPEC-020"])
        self.assertEqual(sorted(judged), sorted(files))        # the two it closes the circle with are named as well

    def test_the_same_subject_is_not_a_conflict_but_an_undeclared_relation_is_asked_about(self):
        subject = {"subject": "payments.idempotency"}
        note = ("subject: SPEC-003 is accepted on the same subject (payments.idempotency) and no relation is declared. "
                "Does this extend it, replace it, or stand beside it? Their owners decide")
        files = {PATH: spec(**subject), self.OLD: spec(id="SPEC-003", **subject)}
        judged = {path: (lines, more) for path, lines, more in judge(files)[0]}
        self.assertEqual(judged[PATH][0], [])                               # never refused for it
        self.assertIn(note, judged[PATH][1])
        for relation in ({"extends": ["SPEC-003"]}, {"depends_on": ["SPEC-003"]}):
            files[PATH] = spec(**subject, **relation)
            judged = {path: more for path, _, more in judge(files)[0]}
            self.assertFalse(any(line.startswith("subject:") for line in judged[PATH] + judged[self.OLD]))
        for other in ({"status": "draft"}, {"subject": "payments.limits"}):
            files = {PATH: spec(**subject), self.OLD: spec(**{"id": "SPEC-003", **subject, **other})}
            self.assertFalse(any(line.startswith("subject:") for line in judge(files, changed=[PATH])[0][0][2]))

    def test_a_delta_changes_only_what_the_product_lets_vary_and_never_an_invariant(self):
        path = "customer/specs/deltas/DELTA-001-limits.md"
        delta = dict(id="DELTA-001", scope="customer", authority="customer", customer="bank-a", product_version="1.8")
        body = BODY + "\n## Violation consequence\nA customer is charged twice.\n"
        product = {
            "no bounds": spec(),
            "invariant": spec(body, type="invariant", verified_by=["tests/t.py"], bounds="retry window"),
            "retired": spec(status="retired", bounds="retry window"),
        }
        expected = {
            "no bounds": "delta.changes: SPEC-017 declares no bounds, so nothing in it may vary by customer. "
                         "Its owner (security) adds bounds to SPEC-017 first",
            "invariant": "delta.changes: SPEC-017 is an invariant; no customer's delta may change it. "
                         "Raise it with its owner (security)",
            "retired": "delta.changes: SPEC-017 is retired; a delta refers to the rule in force",
        }
        for kind, text in product.items():
            files = {PATH: text, path: spec(**delta, delta={"changes": ["SPEC-017"]})}
            self.assertEqual(judge(files, changed=[path], exists=lambda p: True)[0][0][1], [expected[kind]], kind)
        files = {PATH: product["invariant"], path: spec(**delta, delta={"removes": ["SPEC-017"]})}
        self.assertEqual(judge(files, changed=[path], exists=lambda p: True)[0][0][1],
                         ["delta.removes: SPEC-017 is an invariant; no customer's delta may remove it. "
                          "Raise it with its owner (security)"])
        files = {PATH: product["no bounds"], path: spec(**delta, delta={"removes": ["SPEC-017"]})}
        self.assertEqual(judge(files, changed=[path])[0][0][1], [])          # a customer may do without a plain rule

    def test_a_merge_request_is_held_to_what_it_breaks_in_specifications_it_does_not_touch(self):
        body = BODY + "\n## Violation consequence\nA customer is charged twice.\n"
        test = "tests/acceptance/test_spec_017.py"
        files = {PATH: spec(body, type="invariant", verified_by=[test])}
        # The test of an invariant is deleted; the specification itself is not part of the merge request.
        judged, old = judge(files, changed=[], exists=lambda p: False, deleted={test})
        self.assertEqual(judged, [(PATH, ["(not changed here, but this merge request breaks it) verified_by: "
                                          f"{test} is not in this repository any more; the invariant SPEC-017 has lost its test"], [])])
        lines = []
        self.assertEqual(K.report(judged, old, lines.append), 1)
        # The same hole, already there before this merge request, is not this merge request's doing.
        judged, old = judge(files, changed=[], exists=lambda p: False)
        self.assertEqual((judged, old), ([], [(PATH, 1)]))
        # A specification is deleted while another still extends it.
        files = {PATH: spec(extends=["SPEC-003"])}
        judged, _ = judge(files, changed=[], deleted={self.OLD})
        self.assertEqual(judged[0][1], ["(not changed here, but this merge request breaks it) "
                                        "extends: 'SPEC-003' is not a specification in this repository"])
        # A rule is retired in this merge request while another, untouched, still depends on it.
        files = {PATH: spec(depends_on=["SPEC-003"]), self.OLD: spec(id="SPEC-003", status="retired")}
        judged = {path: lines for path, lines, _ in judge(files, changed=[self.OLD])[0]}
        self.assertEqual(judged[PATH], ["(not changed here, but this merge request breaks it) "
                                        "depends_on: SPEC-003 is retired; depend on the rule that is in force"])


class Sections(unittest.TestCase):
    def test_the_rule_and_its_bounds_are_sections_and_the_rule_is_numbered(self):
        found = missing(spec("Some prose.\n"))
        self.assertEqual(len([line for line in found if line.startswith("section '## ")]), 2)
        found = missing(spec("## What must be true\nMoney never moves twice.\n\n## Within what bounds\nAll payments.\n"))
        self.assertEqual(len(found), 1)
        self.assertIn("numbered statements", found[0])
        self.assertEqual(missing(spec("## what must be true\n1) Once.\n\n##   Within What Bounds  \nAll.\n")), [])

    def test_wording_no_test_can_fail_is_a_note_not_a_refusal(self):
        body = "## What must be true\n1. Transfers are fast and the screen is user-friendly.\n2. A breakfast is served.\n\n" \
               "## Within what bounds\nAll.\n"
        self.assertEqual(missing(spec(body)), [])
        self.assertIn("statement 1 says 'fast', 'user-friendly': could a test fail it?", notes(spec(body)))
        self.assertFalse(any(line.startswith("statement 2") for line in notes(spec(body))))    # "breakfast" is not "fast"

    def test_a_mistyped_fact_is_pointed_out(self):
        self.assertIn("not understood and ignored: ownr (a typing mistake?)", notes(spec(ownr="security")))


class WholeRepository(unittest.TestCase):
    def test_only_what_the_merge_request_touches_is_judged(self):
        files = {PATH: spec(), "docs/specs/SPEC-000-example.md": "# old form\n", "docs/specs/README.md": "# Specifications\n",
                 "docs/adr/ADR-001.md": "x"}
        judged, old = judge(files, changed=[PATH, "docs/adr/ADR-001.md"])
        self.assertEqual([path for path, _, _ in judged], [PATH])
        self.assertEqual(old, [("docs/specs/SPEC-000-example.md", 1)])
        lines = []
        self.assertEqual(K.report(judged, old, lines.append), 0)
        self.assertIn("note  docs/specs/SPEC-000-example.md is already in the repository with 1 thing(s) missing; "
                      "it is judged when a merge request changes it", lines)

    def test_the_report_names_each_missing_thing_and_fails(self):
        lines = []
        code = K.report(*judge({PATH: spec(owner=None, origin=None)}), lines.append)
        text = "\n".join(lines)
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  {PATH}", text)
        self.assertIn("      missing  owner: who decides", text)
        self.assertIn("2 thing(s) missing or wrong in 1 specification(s).", text)
        lines = []
        self.assertEqual(K.report([], [], lines.append), 0)
        self.assertEqual(lines[0], "No specification is added, changed or broken by this merge request.")

    def test_the_skeletons_example_and_guide_agree_with_the_check(self):
        files = K.read_specs(SKELETON)
        self.assertEqual(sorted(files), ["docs/specs/README.md", "docs/specs/SPEC-000-example.md"])
        judged, old = judge(files, teams={"architects": ["ari"]})
        self.assertEqual([(path, lines) for path, lines, _ in judged], [("docs/specs/SPEC-000-example.md", [])])
        guide = files["docs/specs/README.md"]
        for word in (*K.REQUIRED, *K.OPTIONAL, *K.TYPES, *K.STATUSES, *K.AUTHORITIES, "verified_by", "supersedes", "extends",
                     "product_version", "customer/specs/deltas/"):
            self.assertIn(f"`{word}`" if word not in ("customer/specs/deltas/",) else word, guide, word)


class InsideTheJob(unittest.TestCase):
    ENV = {"CI_API_V4_URL": "https://gitlab.test/api/v4", "CI_JOB_TOKEN": "job", "MATRIX_GATE_TOKEN": "gate"}

    def test_the_changed_files_come_from_gitlab_and_the_job_reads_the_checkout(self):
        calls = []

        def get(base, path, header, ctx):
            calls.append((path.split("?")[0], header[0]))
            if path == "/job":
                return {"pipeline": {"project_id": 7, "ref": "refs/merge-requests/12/head", "sha": "abc"}}
            return [{"new_path": PATH}, {"new_path": "docs/specs/SPEC-001-gone.md", "old_path": "docs/specs/SPEC-001-gone.md",
                                         "deleted_file": True},
                    {"new_path": "src/Main.java"}]

        self.assertEqual(K.changed_paths(self.ENV, get), ({PATH, "src/Main.java"}, {"docs/specs/SPEC-001-gone.md"}))
        self.assertEqual(calls, [("/job", "JOB-TOKEN"), ("/projects/7/merge_requests/12/diffs", "PRIVATE-TOKEN")])
        original, K.changed_paths = K.changed_paths, lambda env: ({PATH, "src/Main.java"}, set())
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "docs/specs").mkdir(parents=True)
                (root / "tests").mkdir()
                (root / "tests/test_017.py").write_text("")
                body = BODY + "\n## Violation consequence\nA customer is charged twice.\n"
                (root / PATH).write_text(spec(body, type="invariant", verified_by=["tests/test_017.py"]))
                lines = []
                self.assertEqual(K.main({**self.ENV, "MATRIX_TEAMS": '{"security": ["sam"]}'}, root, lines.append), 0)
                (root / PATH).write_text(spec(body, type="invariant", verified_by=["../outside.py"]))
                self.assertEqual(K.main(self.ENV, root, lines.append), 1)
        finally:
            K.changed_paths = original

    def test_outside_a_merge_request_or_without_the_token_it_says_why(self):
        with self.assertRaises(SystemExit) as stop:
            K.changed_paths({"CI_API_V4_URL": "x", "CI_JOB_TOKEN": "job"})
        self.assertIn("MATRIX_GATE_TOKEN is missing", str(stop.exception))
        with self.assertRaises(SystemExit) as stop:
            K.changed_paths(self.ENV, lambda base, path, header, ctx: {"pipeline": {"project_id": 7, "ref": "main", "sha": "a"}})
        self.assertIn("not for a merge request", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
