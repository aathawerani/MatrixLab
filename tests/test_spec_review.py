"""Tests for the advisory review of rule statements by a local model (gitlab/policy/spec_review.py).

No model runs here: a stand-in answers. What a real model gets right is measured on the lab,
with the pairs in tests/spec_review_pairs.yaml."""
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
PAIRS = REPO / "tests" / "spec_review_pairs.yaml"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = load("matrix_spec_review_tests", REPO / "gitlab" / "policy" / "spec_review.py")
FEATURE = "docs/specs/PAY-EP-01/PAY-F-01.01.md"
OTHER = "docs/specs/PAY-EP-01/PAY-F-01.02.md"
ROOT = "docs/specs/root/PAY-ROOT-01-architecture.md"


def rule(name, statement="A debit MUST be held.", **facts):
    return {"id": name, "statement": statement, "status": "proposed", "partOf": "PAY-F-01.01", **facts}


def spec(kind="feature", rules=(), invariants=()):
    block = {}
    if rules:
        block["rules"] = list(rules)
    if invariants:
        block["invariants"] = list(invariants)
    return f"---\nid: X\ntype: {kind}\n---\n\n# X\n\n```yaml\n{yaml.safe_dump(block, sort_keys=False)}```\n"


def stand_in(contradicting=()):
    """Answers the way a model is asked to. Says CONTRADICTION when both IDs of a pair in
    `contradicting` are in the question."""
    asked = []

    def ask(prompt):
        asked.append(prompt)
        hit = any(a in prompt and b in prompt for a, b in contradicting)
        return "Both rules are about the same debit. One system " + ("cannot" if hit else "can") + \
               " obey both.\nVERDICT: " + ("CONTRADICTION" if hit else "CONSISTENT")
    ask.asked = asked
    return ask


def run(files, changed, ask, limit=40):
    lines = []
    code = R.review(R.read_rules(files), changed, ask, limit, lines.append, clock=lambda: 0)
    return code, "\n".join(lines)


class WhichRulesAreCompared(unittest.TestCase):
    def pairs(self, files, changed=None):
        return {tuple(sorted((a["id"], b["id"]))): why for a, b, why in R.pairs_for(R.read_rules(files), changed)}

    def test_rules_of_one_feature_are_compared_once(self):
        files = {FEATURE: spec(rules=[rule("PAY-FR-0001"), rule("PAY-FR-0002"), rule("PAY-FR-0003")])}
        self.assertEqual(set(self.pairs(files)), {("PAY-FR-0001", "PAY-FR-0002"), ("PAY-FR-0001", "PAY-FR-0003"),
                                                  ("PAY-FR-0002", "PAY-FR-0003")})

    def test_rules_of_different_features_are_not_compared_without_a_link(self):
        files = {FEATURE: spec(rules=[rule("PAY-FR-0001")]),
                 OTHER: spec(rules=[rule("PAY-FR-0002", partOf="PAY-F-01.02")])}
        self.assertEqual(self.pairs(files), {})

    def test_a_dependency_and_a_shared_setting_link_rules_across_features(self):
        files = {FEATURE: spec(rules=[rule("PAY-FR-0001", variesBy={"setting": "debit.answer_seconds", "bounds": "10 to 120"})]),
                 OTHER: spec(rules=[rule("PAY-FR-0002", partOf="PAY-F-01.02", dependsOn=["PAY-FR-0001"]),
                                    rule("PAY-FR-0003", partOf="PAY-F-01.03", variesBy={"setting": "debit.answer_seconds"})])}
        found = self.pairs(files)
        self.assertEqual(found[("PAY-FR-0001", "PAY-FR-0002")], "one depends on the other")
        self.assertEqual(found[("PAY-FR-0001", "PAY-FR-0003")], "both vary by debit.answer_seconds")

    def test_every_invariant_is_compared_with_a_changed_rule(self):
        files = {ROOT: spec("root", invariants=[{"id": "PAY-INV-001", "statement": "Money MUST NOT be sent twice."}]),
                 FEATURE: spec(rules=[rule("PAY-FR-0001")])}
        self.assertEqual(self.pairs(files, {FEATURE}), {("PAY-FR-0001", "PAY-INV-001"): "an invariant holds for every feature"})

    def test_only_rules_in_changed_files_start_a_comparison(self):
        files = {FEATURE: spec(rules=[rule("PAY-FR-0001"), rule("PAY-FR-0002")]),
                 OTHER: spec(rules=[rule("PAY-FR-0003", partOf="PAY-F-01.02"), rule("PAY-FR-0004", partOf="PAY-F-01.02")])}
        self.assertEqual(set(self.pairs(files, {OTHER})), {("PAY-FR-0003", "PAY-FR-0004")})
        self.assertEqual(self.pairs(files, {"README.md"}), {})

    def test_replaced_recorded_and_ended_rules_are_left_out(self):
        files = {FEATURE: spec(rules=[
            rule("PAY-FR-0001", status="superseded"),
            rule("PAY-FR-0002", supersedes="PAY-FR-0001"),
            rule("PAY-FR-0003", conflictsWith=[{"id": "PAY-FR-0002", "resolution": "0003 wins", "decidedBy": "ari"}]),
            rule("PAY-FR-0004", status="retired"),
            rule("PAY-FR-0005", supersedes=["PAY-FR-0002"]),
        ])}
        self.assertEqual(set(self.pairs(files)), {("PAY-FR-0003", "PAY-FR-0005")})

    def test_a_file_that_cannot_be_read_is_left_to_the_specification_check(self):
        files = {FEATURE: "no facts here\n```yaml\nrules: [\n```\n", OTHER: "---\nid: X\n---\n```yaml\nrules: [unclosed\n```\n"}
        self.assertEqual(R.read_rules(files), [])


class TheQuestionAndTheAnswer(unittest.TestCase):
    def test_the_question_names_both_rules_and_asks_for_the_verdict_last(self):
        a = {"id": "PAY-FR-0001", "statement": "A debit MUST be held.", "facts": {"scope": "mobile channel"}}
        b = {"id": "PAY-FR-0002", "statement": "A debit MUST be sent again.", "facts": {}}
        text = R.question(a, b)
        self.assertIn("Rule PAY-FR-0001 (scope: mobile channel): A debit MUST be held.", text)
        self.assertIn("Rule PAY-FR-0002: A debit MUST be sent again.", text)
        self.assertLess(text.index("First,"), text.index("VERDICT: CONTRADICTION"))

    def test_the_last_verdict_counts_and_none_is_none(self):
        self.assertEqual(R.verdict("They clash.\nVERDICT: CONTRADICTION"), "contradiction")
        self.assertEqual(R.verdict("**VERDICT:** consistent"), "consistent")
        self.assertEqual(R.verdict("VERDICT: CONTRADICTION ... no.\nVERDICT: CONSISTENT"), "consistent")
        self.assertIsNone(R.verdict("CONTRADICTION because the label came first"))
        self.assertEqual(R.reason("One holds.  The other\nsends again.\nVERDICT: CONTRADICTION"), "One holds. The other sends again.")


class TheProductsWords(unittest.TestCase):
    TERMS = R.read_terms("""terms:
  - term: no answer
    means: The partner sent nothing before the time limit. A rejection is an answer.
    avoid: [timeout]
  - term: held
    means: Kept without being sent again.
  - {term: broken}
  - just a word
""")

    def test_the_model_is_told_what_the_words_of_both_rules_mean_here(self):
        a = {"id": "PAY-FR-0001", "statement": "A debit with no  answer MUST be Held.", "facts": {}}
        b = {"id": "PAY-FR-0002", "statement": "A debit the partner rejects MUST be reported.", "facts": {}}
        text = R.question(a, b, self.TERMS)
        self.assertIn("Words as this product uses them:\n"
                      "- no answer: The partner sent nothing before the time limit. A rejection is an answer.\n"
                      "- held: Kept without being sent again.\n\nRule PAY-FR-0001:", text)
        # A word to avoid is explained by the term it stands for; a term nobody used is not sent.
        b["statement"] = "After a timeout the debit MUST be reported."
        a["statement"] = "A withheld debit MUST be listed."
        text = R.question(a, b, self.TERMS)
        self.assertIn("- timeout (the product's term is no answer): The partner sent nothing", text)
        self.assertNotIn("- held:", text)
        self.assertEqual([t["term"] for t in self.TERMS], ["no answer", "held"])        # unreadable entries are left out
        self.assertEqual(R.read_terms("terms: [unclosed"), [])

    def test_without_a_glossary_the_question_is_as_before(self):
        a = {"id": "A-FR-1", "statement": "A debit MUST be held.", "facts": {}}
        self.assertNotIn("Words as this product uses them", R.question(a, a))
        self.assertIn("never meet do not contradict.\n\nRule A-FR-1:", R.question(a, a))

    def test_a_review_reads_the_glossary_of_the_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / FEATURE
            path.parent.mkdir(parents=True)
            path.write_text(ReviewOfAMergeRequest.FILES[FEATURE])
            (Path(tmp) / R.GLOSSARY).write_text("terms:\n  - {term: held, means: Kept without being sent again.}\n")
            ask = stand_in()
            R.main(["--all", tmp], {}, lambda line: None, ask=ask)
        self.assertTrue(all("- held: Kept without being sent again." in prompt for prompt in ask.asked if "held" in prompt))
        self.assertTrue(any("Words as this product uses them" in prompt for prompt in ask.asked))


class ReviewOfAMergeRequest(unittest.TestCase):
    FILES = {FEATURE: spec(rules=[rule("PAY-FR-0001", "A debit without an answer MUST be held. It MUST NOT be retried."),
                                  rule("PAY-FR-0002", "A debit without an answer MUST be sent again once."),
                                  rule("PAY-FR-0003", "A held debit MUST be recorded.")])}

    def test_a_possible_contradiction_is_listed_with_both_rules_and_the_reason(self):
        code, log = run(self.FILES, {FEATURE}, stand_in([("PAY-FR-0001", "PAY-FR-0002")]))
        self.assertEqual(code, R.FOUND)
        self.assertIn("WARNING  possible contradiction (both belong to PAY-F-01.01)", log)
        self.assertIn(f"PAY-FR-0002  {FEATURE}", log)
        self.assertIn("the model: Both rules are about the same debit. One system cannot obey both.", log)
        self.assertIn("3 pair(s) of related rules compared in 0 s: 1 possible contradiction(s), 2 consistent.", log)

    def test_nothing_found_ends_with_zero(self):
        code, log = run(self.FILES, {FEATURE}, stand_in())
        self.assertEqual(code, 0)
        self.assertNotIn("WARNING", log)

    def test_a_merge_request_without_specifications_asks_nothing(self):
        ask = stand_in()
        code, log = run(self.FILES, {"src/Main.java"}, ask)
        self.assertEqual((code, ask.asked), (0, []))
        self.assertIn("No rule this merge request touches", log)

    def test_the_limit_is_kept_and_said(self):
        ask = stand_in()
        code, log = run(self.FILES, {FEATURE}, ask, limit=2)
        self.assertEqual((code, len(ask.asked)), (0, 2))
        self.assertIn("1 more pair(s) were not compared: the limit is 2", log)

    def test_a_model_that_does_not_answer_is_reported_and_nothing_is_claimed(self):
        def down(prompt):
            raise R.NoAnswer("the model server did not answer (connection refused)")
        code, log = run(self.FILES, {FEATURE}, down)
        self.assertEqual(code, R.NOT_DONE)
        self.assertIn("The review stopped after 0 of 3 pair(s)", log)
        self.assertNotIn("WARNING", log)

    def test_an_answer_without_a_verdict_is_a_note_not_a_finding(self):
        code, log = run(self.FILES, {FEATURE}, lambda prompt: "Hard to say.")
        self.assertEqual(code, 0)
        self.assertIn("PAY-FR-0001 and PAY-FR-0002: the model gave no verdict", log)
        self.assertIn("3 without a verdict", log)

    def test_without_a_configured_model_the_job_says_so_and_passes(self):
        lines = []
        self.assertEqual(R.main([], {"CI_PROJECT_DIR": "."}, lines.append), 0)
        self.assertIn("No local model is configured", lines[0])

    def test_by_hand_every_rule_of_a_checkout_is_reviewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / FEATURE
            path.parent.mkdir(parents=True)
            path.write_text(self.FILES[FEATURE])
            lines = []
            code = R.main(["--all", tmp], {}, lines.append, ask=stand_in([("PAY-FR-0001", "PAY-FR-0002")]))
        self.assertEqual(code, R.FOUND)
        self.assertIn("3 pair(s) of related rules compared", "\n".join(lines))

    def test_inside_a_pipeline_the_changed_files_are_asked_from_gitlab(self):
        calls = []

        def get(base, path, header, ctx):
            calls.append((path, header[0]))
            if path == "/job":
                return {"pipeline": {"ref": "refs/merge-requests/7/head", "project_id": 12}}
            return [{"new_path": FEATURE}, {"new_path": "gone.md", "deleted_file": True}]
        env = {"CI_API_V4_URL": "https://gitlab.example/api/v4", "CI_JOB_TOKEN": "job", "MATRIX_GATE_TOKEN": "gate"}
        self.assertEqual(R.changed_paths(env, get), {FEATURE})
        self.assertEqual(calls, [("/job", "JOB-TOKEN"), ("/projects/12/merge_requests/7/diffs?per_page=100&page=1", "PRIVATE-TOKEN")])

    def test_outside_a_pipeline_the_review_is_not_done_and_nothing_fails(self):
        lines = []
        code = R.main([], {"MATRIX_MODEL_URL": "http://127.0.0.1:1", "MATRIX_MODEL_NAME": "m"}, lines.append)
        self.assertEqual(code, R.NOT_DONE)
        self.assertIn("CI_API_V4_URL is not set", "\n".join(lines))


class PairsWithAKnownAnswer(unittest.TestCase):
    def setUp(self):
        self.pairs = yaml.safe_load(PAIRS.read_text())["pairs"]

    def test_the_set_is_balanced_and_every_statement_obliges(self):
        expected = [pair["expect"] for pair in self.pairs]
        self.assertEqual(expected.count("contradiction"), expected.count("consistent"))
        self.assertGreaterEqual(len(self.pairs), 20)
        for pair in self.pairs:
            for side in (pair["a"], pair["b"]):
                self.assertRegex(side["id"], r"^PAY-FR-\d{4}$")
                self.assertTrue(re.search(r"\bMUST\b|\bMAY\b", side["statement"]), side["id"])

    def test_the_pairs_carry_a_glossary_and_can_be_asked_without_it(self):
        self.assertEqual([entry["term"] for entry in R.read_terms(PAIRS.read_text())], ["no answer", "rejected", "held", "refused"])
        with_words, plain = stand_in(), stand_in()
        lines = []
        R.measure(PAIRS, with_words, lines.append, clock=lambda: 0)
        self.assertIn("With the meaning of 4 term(s) from the file's own glossary", lines[0])
        R.measure(PAIRS, plain, lambda line: None, clock=lambda: 0, plain=True)
        self.assertTrue(any("Words as this product uses them" in prompt for prompt in with_words.asked))
        self.assertFalse(any("Words as this product uses them" in prompt for prompt in plain.asked))

    def test_a_model_is_measured_against_them(self):
        contradicting = [(p["a"]["id"], p["b"]["id"]) for p in self.pairs if p["expect"] == "contradiction"]
        lines = []
        self.assertEqual(R.measure(PAIRS, stand_in(contradicting), lines.append, clock=lambda: 0), 0)
        self.assertIn(f"{len(self.pairs)} of {len(self.pairs)} right", lines[-1])
        lines = []
        R.measure(PAIRS, stand_in(), lines.append, clock=lambda: 0)
        self.assertIn(f"Contradictions missed: {len(contradicting)}. False alarms: 0.", lines[-1])


if __name__ == "__main__":
    unittest.main()
