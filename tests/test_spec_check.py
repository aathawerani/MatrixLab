"""Tests for the specification check that runs on every merge request."""
import copy
import importlib.util
import json
import re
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
FEATURE = "docs/specs/PAY-EP-01/PAY-F-01.01.md"
OTHER = "docs/specs/PAY-EP-01/PAY-F-01.02.md"
EPIC = "docs/specs/PAY-EP-01/README.md"
ROOT = "docs/specs/root/PAY-ROOT-01-architecture.md"
DELTA = "customer/specs/deltas/PAY-DELTA-01-limits.md"
INDEX = {
    "PAY-EP-01": {"work_item": 51, "type": "Epic", "spec": EPIC},
    "PAY-F-01.01": {"work_item": 52, "type": "Feature", "parent": "PAY-EP-01", "spec": FEATURE},
    "PAY-US-01.01.01": {"work_item": 53, "type": "User story", "parent": "PAY-F-01.01", "spec": FEATURE + "#PAY-US-01.01.01"},
    "PAY-TK-01.01.01.01": {"work_item": 54, "type": "Task", "parent": "PAY-US-01.01.01"},
    "PAY-F-01.02": {"work_item": 56, "type": "Feature", "parent": "PAY-EP-01", "spec": OTHER},
    "PAY-US-01.02.01": {"work_item": 57, "type": "User story", "parent": "PAY-F-01.02", "spec": OTHER + "#PAY-US-01.02.01"},
}


def rule(**facts):
    entry = {"id": "PAY-FR-0001", "statement": "A debit that receives no answer MUST be held. It MUST NOT be retried.",
             "status": "proposed", "partOf": "PAY-F-01.01", "authority": "product-default", "origin": ["PAY-ADR-003"],
             "decisionOwner": "security", "scope": "product", "validatedBy": ["PAY-AT-0001"], **facts}
    return {key: value for key, value in entry.items() if value is not None}


def page(facts, body=""):
    return "---\n" + yaml.safe_dump({k: v for k, v in facts.items() if v is not None}, sort_keys=False) + "---\n\n" + body


def feature(rules=None, stories=None, fid="PAY-F-01.01", extra="", **facts):
    head = {"id": fid, "title": "Hold a debit that gets no answer", "type": "feature", "partOf": "PAY-EP-01",
            "release": "1.0", "status": "proposed", "decisionOwner": "architects",
            "work_item": f"OP#{INDEX[fid]['work_item']}" if fid in INDEX else None, **facts}
    if stories is None:
        stories = [("PAY-US-01.01.01", 53, ["PAY-AT-0001"])] if fid == "PAY-F-01.01" else []
    body = f"# {fid}\n\n## User stories and acceptance tests\n\n"
    for name, number, tests in stories:
        body += f"### {name}{f' (OP#{number})' if number else ''}\n\nAs somebody, I want something.\n\n"
        for test in tests:
            body += f"**{test}**\n\n- GIVEN a debit\n- WHEN no answer arrives\n- THEN it is held\n\n"
    rules = [rule()] if rules is None else rules
    if rules:
        body += "## Rules\n\n```yaml\n" + yaml.safe_dump({"rules": rules}, sort_keys=False) + "```\n"
    return page(head, body + extra)


def root(invariants=None):
    invariants = [{"id": "PAY-INV-001", "statement": "Money MUST NOT move twice for one request.",
                   "authority": "product-invariant", "origin": ["PAY-ADR-001"], "validatedBy": ["PAY-GR-01"]}] \
        if invariants is None else invariants
    return page({"id": "PAY-ROOT-01", "title": "Architecture", "type": "root", "status": "proposed", "decisionOwner": "architects"},
                "# Architecture\n\n```yaml\n" + yaml.safe_dump({"invariants": invariants}, sort_keys=False) + "```\n")


def repo(**files):
    """A repository: the index, a root with one invariant, and whatever the test names."""
    base = {K.INDEX: yaml.safe_dump({"product": "Payments", "project": "payments", "items": copy.deepcopy(INDEX)}),
            ROOT: root(), K.DECISIONS: "| # | Decision |\n|---|---|\n| D-01 | Owners | \n| D-02 | Limits |\n"}
    base.update({path: text for path, text in files.items() if text is not None})
    return base


def judge(files, changed=None, teams=TEAMS, deleted=frozenset()):
    changed = {p for p in files if K.is_spec(p)} if changed is None else set(changed)
    return K.check_all(files, changed, lambda path: False, teams, deleted)


def missing(files, path=FEATURE, **more):
    return next(lines for found, lines, _ in judge(files, **more)[0] if found == path)


def notes(files, path=FEATURE, **more):
    return next(lines for found, _, lines in judge(files, **more)[0] if found == path)


def glossary(*entries):
    return yaml.safe_dump({"terms": list(entries)}, sort_keys=False)


HELD = {"term": "held debit", "means": "A debit that got no answer in time and waits for reconciliation.",
        "avoid": ["pending debit", "stuck debit"], "see": ["reconciliation"]}
RECON = {"term": "reconciliation", "means": "Comparing our records with the partner's at the end of the day."}


class TheGlossary(unittest.TestCase):
    """The product's words: one meaning each, and the words to avoid for them."""

    def judged(self, text, changed=True, **more):
        files = repo(**{K.GLOSSARY: text, **more})
        return K.check_all(files, {K.GLOSSARY} if changed else set(), lambda path: False, TEAMS)

    def test_a_sound_glossary_passes_and_none_at_all_is_no_fault(self):
        self.assertEqual(self.judged(glossary(HELD, RECON)), ([(K.GLOSSARY, [], [])], []))
        self.assertEqual(self.judged("terms: []\n"), ([(K.GLOSSARY, [], [])], []))
        self.assertEqual(judge(repo(**{FEATURE: feature()}))[0][0][1], [])

    def test_what_is_wrong_with_it_is_named_and_stops_the_merge_request(self):
        found = self.judged(glossary(
            HELD, RECON,
            {"term": "Held  Debit", "means": "Something else."},                       # the same term, written differently
            {"term": "retry", "avoid": ["reconciliation", "pending debit"]},            # no meaning; a term; taken already
            {"term": "partner", "means": "A bank we send debits to.", "see": ["scheme"], "owner": "ari"},
            {"means": "A meaning without its term."},
            {"term": "limit", "means": "The most a customer may send in a day.", "avoid": "cap"}))[0][0][1]
        self.assertEqual(found, [
            "Held Debit: is defined twice; one meaning for one term",
            "retry: means: what the term means, in a sentence",
            "partner: has owner; an entry is term, means, avoid, see",
            "entry 6: has no term",
            "limit: avoid: is a list of words",
            "retry: avoid: 'reconciliation' is itself a term of the glossary; a word is used or avoided, not both",
            "retry: avoid: 'pending debit' is already to be avoided for 'held debit'; a reader must be told one term to use",
            "partner: see: 'scheme' is not a term of the glossary"])
        lines = []
        self.assertEqual(K.report(*self.judged(glossary(HELD, {"term": "held debit", "means": "Twice."})), out=lines.append), 1)
        self.assertIn(f"FAIL  {K.GLOSSARY}", lines)
        for text in ("terms: [unclosed\n", "- just\n- a list\n", "terms: nothing\n"):
            self.assertEqual(len(self.judged(text)[0][0][1]), 1, text)

    def test_a_faulty_glossary_nobody_touched_is_reported_and_holds_nothing_up(self):
        judged, old = self.judged(glossary(HELD, HELD), changed=False)
        self.assertEqual((judged, old), ([], [(K.GLOSSARY, 2)]))             # twice, and its `see` names no term
        lines = []
        self.assertEqual(K.report(judged, old, out=lines.append), 0)

    def test_a_rule_that_uses_a_word_to_avoid_gets_a_note_not_a_refusal(self):
        words = "A Pending  debit MUST be shown to operations. A stuck debit MUST NOT be retried; pending debits MAY be listed."
        files = repo(**{K.GLOSSARY: glossary(HELD, RECON), FEATURE: feature(rules=[rule(statement=words)])})
        self.assertEqual(missing(files), [])
        self.assertEqual([line for line in notes(files) if "glossary" in line], [
            "PAY-FR-0001: statement: says 'Pending  debit'; the glossary's term is 'held debit' (docs/specs/glossary.yaml)",
            "PAY-FR-0001: statement: says 'stuck debit'; the glossary's term is 'held debit' (docs/specs/glossary.yaml)"])
        # The term itself, a word inside another word and a hyphenated word are not flagged.
        fine = "A held debit MUST be shown. A non-pending debit-list and a pending debited amount MUST be left alone."
        files[FEATURE] = feature(rules=[rule(statement=fine)])
        self.assertEqual([line for line in notes(files) if "glossary" in line], [])

    def test_the_job_judges_a_changed_glossary_and_a_product_starts_without_one(self):
        # Not in the skeleton: the tool cannot add a file to a repository whose main is closed
        # to pushes, so a new skeleton file fails the apply for every product that exists.
        self.assertFalse((REPO / "gitlab/skeleton/docs/specs/glossary.yaml").exists())
        self.assertNotIn("glossary", (REPO / "gitlab/opentofu/main.tf").read_text())
        self.assertEqual(K.read_glossary(None), ([], {}, []))
        self.assertIn("wanted = {p for p in changed if is_spec(p) or is_standard(p) or p in (INDEX, GLOSSARY)}", (REPO / "gitlab/policy/spec_check.py").read_text())
        guide = (REPO / "gitlab/skeleton/docs/specs/README.md").read_text()
        example = yaml.safe_load(guide.split("## The glossary", 1)[1].split("```yaml\n", 1)[1].split("```", 1)[0])
        self.assertEqual(K.read_glossary(yaml.safe_dump(example))[2], ["held debit: see: 'reconciliation' is not a term of the glossary"])


RECORD = FEATURE[:-3] + ".review.yaml"


def finding(**facts):
    return {"rule": "PAY-FR-0001", "situation": "The partner answers one second after the time limit.",
            "decision": "changed", "decidedBy": TEAMS["security"][0], "note": "The rule now says a late answer is ignored.", **facts}


def review(*findings, **facts):
    entry = {"date": "2026-12-29", "covers": ["PAY-FR-0001"],
             "reviewers": [{"by": "claude", "brief": "gaps", "findings": list(findings)},
                           {"by": "chatgpt", "brief": "contradictions", "findings": []}], **facts}
    return {key: value for key, value in entry.items() if value is not None}


def record(*entries):
    return yaml.safe_dump({"reviews": list(entries)}, sort_keys=False)


class TheReviewRecord(unittest.TestCase):
    """Where the platform asks for it, a rule that is added or changed has been reviewed by two,
    and its owner has decided every finding. The pipeline checks the record, not the review."""

    def owed(self, new_record=None, old_spec=None, old_record=None, new_spec=None, teams=TEAMS):
        files = repo(**{FEATURE: new_spec or feature(), RECORD: new_record})
        judged, _ = K.check_all(files, {FEATURE}, lambda path: False, teams, before={FEATURE: old_spec, RECORD: old_record})
        return next(lines for path, lines, _ in judged if path == FEATURE)

    def test_it_is_asked_for_only_where_the_platform_requires_it(self):
        self.assertEqual(missing(repo(**{FEATURE: feature()})), [])                    # no `before`: not asked
        self.assertEqual(len(self.owed()), 1)

    def test_a_new_rule_and_a_changed_one_need_an_entry_added_with_them(self):
        self.assertEqual(self.owed(), [
            f"PAY-FR-0001: review: this merge request adds it, and no entry it adds to {RECORD} covers it. Two reviewers, "
            "one for gaps and one for contradictions, and the owner's decision on each finding "
            '(docs/specs/README.md, "The review record")'])
        self.assertEqual(self.owed(record(review(finding()))), [])
        # The rule was there and says something else now: the earlier review does not cover the change.
        earlier = record(review(finding()))
        before = feature(rules=[rule(statement="A debit that receives no answer MUST be held.")])
        found = self.owed(earlier, old_spec=before, old_record=earlier)
        self.assertEqual(len(found), 1)
        self.assertIn("PAY-FR-0001: review: this merge request changes it", found[0])
        both = record(review(finding()), review(date="2026-12-30"))
        self.assertEqual(self.owed(both, old_spec=before, old_record=earlier), [])
        # What a customer may vary is part of what the rule says.
        varied = feature(rules=[rule(variesBy={"setting": "debit.answer_seconds", "bounds": "10 to 120"})])
        self.assertEqual(len(self.owed(earlier, old_spec=feature(), old_record=earlier, new_spec=varied)), 1)

    def test_a_rule_nobody_touched_owes_nothing(self):
        same = feature()
        self.assertEqual(self.owed(old_spec=same), [])
        # Its owner or its status changed: the approval gate's business, not a new review.
        moved = feature(rules=[rule(status="accepted", decisionOwner="architects")])
        self.assertEqual(self.owed(old_spec=same, new_spec=moved), [])
        # A second rule is added: only that one is owed.
        two = feature(rules=[rule(), rule(id="PAY-FR-0002", statement="A held debit MUST be recorded.")])
        found = self.owed(old_spec=same, new_spec=two)
        self.assertEqual([line.split(":")[0] for line in found], ["PAY-FR-0002"])

    def test_an_earlier_entry_is_not_judged_again_and_cannot_stand_in(self):
        old = record({"date": "2026-01-01", "covers": ["PAY-FR-0001"], "reviewers": []})        # as it was approved then
        self.assertEqual(self.owed(old, old_spec=feature(), old_record=old), [])
        found = self.owed(old, old_record=old)                                                  # the rule is new here
        self.assertEqual(len(found), 1)
        self.assertIn("no entry it adds", found[0])

    def test_two_different_reviewers_with_the_two_briefs(self):
        one = review()
        one["reviewers"] = [{"by": "claude", "brief": "gaps", "findings": []}, {"by": " Claude ", "brief": "gaps", "findings": []}]
        self.assertEqual(self.owed(record(one)), [
            "review of 2026-12-29: reviewers: two different reviewers are needed; 1 named",
            "review of 2026-12-29: reviewers: nobody had the brief 'contradictions' (the two briefs are gaps and contradictions)"])
        odd = review()
        odd["reviewers"][1].update(brief="style", checked="everything")
        del odd["reviewers"][0]["findings"]
        found = self.owed(record(odd))
        self.assertIn("review of 2026-12-29: chatgpt: brief: is 'style'; use gaps or contradictions", found)
        self.assertIn("review of 2026-12-29: chatgpt: has checked; a reviewer is by, brief, findings", found)
        self.assertIn("review of 2026-12-29: claude: findings: a list; write [] when nothing was found", found)

    def test_every_finding_has_a_situation_and_the_owners_decision(self):
        self.assertEqual(self.owed(record(review(finding(), finding(decision="dismissed", note="Out of scope.")))), [])
        bad = finding(rule="PAY-FR-0009", situation=" ", decision="later", note=None, decidedBy="agent-coder", severity="high")
        self.assertEqual(self.owed(record(review(bad))), [
            "review of 2026-12-29: claude: finding 1: rule: names 'PAY-FR-0009', which this review does not cover "
            "(a rule under covers, or PAY-F-01.01 for a finding about the specification as a whole)",
            "review of 2026-12-29: claude: finding 1: situation: the concrete situation in which the rule fails or is unclear",
            "review of 2026-12-29: claude: finding 1: decision: is 'later'; the rule's owner writes changed or dismissed",
            "review of 2026-12-29: claude: finding 1: note: what was changed, or why the finding is dismissed",
            "review of 2026-12-29: claude: finding 1: decidedBy: 'agent-coder' may not decide for PAY-FR-0009; its decision "
            f"owner does ({', '.join(sorted(TEAMS['architects']))})",
            "review of 2026-12-29: claude: finding 1: has severity; a finding is rule, situation, decision, decidedBy, note"])
        # The rule's owner is the team security: an architect may not decide for them, a member may.
        outsider = next(p for p in TEAMS["architects"] if p not in TEAMS["security"])
        found = self.owed(record(review(finding(decidedBy=outsider))))
        self.assertEqual(found, [f"review of 2026-12-29: claude: finding 1: decidedBy: {outsider!r} may not decide for "
                                 f"PAY-FR-0001; its decision owner does ({', '.join(sorted(TEAMS['security']))})"])
        # While nobody owns the rule, an architect decides. Without the platform's teams, nobody is checked.
        unowned = feature(rules=[rule(decisionOwner="unassigned")])
        self.assertEqual(self.owed(record(review(finding(decidedBy=outsider))), new_spec=unowned), [])
        self.assertEqual(self.owed(record(review(finding(decidedBy="anybody"))), teams={}), [])

    def test_a_finding_about_the_file_as_a_whole_names_the_specification_and_its_owner_decides(self):
        # What no single rule says: when the feature's work is finished, what holds across its rules.
        whole = finding(rule="PAY-F-01.01", situation="Nothing says when a held debit is finally closed.",
                        decidedBy=TEAMS["architects"][0])
        self.assertEqual(self.owed(record(review(whole))), [])                 # the file's owner is architects
        found = self.owed(record(review(finding(rule="PAY-F-01.01"))))         # sam owns the rule, not the file
        self.assertIn("may not decide for PAY-F-01.01", found[0])
        self.assertIn("which this review does not cover", self.owed(record(review(finding(rule="PAY-F-01.02"))))[0])

    def test_a_change_of_wording_needs_a_note_and_no_reviewers(self):
        wording = {"date": "2026-12-29", "covers": ["PAY-FR-0001"], "kind": "wording", "note": "A comma."}
        self.assertEqual(self.owed(record(wording)), [])
        self.assertEqual(self.owed(record({**wording, "kind": "typo", "note": ""})), [
            "review of 2026-12-29: kind: is 'typo'; the only kind is wording, for a change that alters no meaning",
            "review of 2026-12-29: note: what was reworded, in a line"])
        self.assertIn("has both kind: wording and reviewers", self.owed(record(review(kind="wording", note="x")))[0])

    def test_what_is_wrong_with_the_record_itself_is_said(self):
        self.assertEqual(self.owed("reviews: [unclosed"), [f"review: {RECORD} is not readable YAML (while parsing a flow sequence)"])
        self.assertIn("has no list of reviews", self.owed("- a list\n")[0])
        found = self.owed(record("words", {"date": "29 December", "covers": "PAY-FR-0001", "by": "claude"},
                                 review(covers=["PAY-FR-0001", "PAY-FR-0007"])))
        self.assertEqual(found, [
            "review entry 1: is not an entry (date, covers, reviewers)",
            "review of 29 December: date: the day of the review, as YYYY-MM-DD",
            "review of 29 December: has by; an entry is date, covers, reviewers (or kind and note)",
            "review of 29 December: covers: the IDs of the rules this review is about, as a list",
            "review of 29 December: reviewers: two reviewers, each with by, brief and findings",
            "review of 2026-12-29: covers: PAY-FR-0007 is not a rule or invariant of this file"])
        # A date written without quotes is a date to YAML, and is one.
        self.assertEqual(self.owed("reviews:\n" + yaml.safe_dump([review()]).replace("'2026-12-29'", "2026-12-29")), [])

    def test_the_job_reads_the_target_branch_and_judges_a_record_changed_on_its_own(self):
        calls = []

        def get(base, path, header, ctx):
            calls.append(path)
            return {"pipeline": {"project_id": 7, "ref": "refs/merge-requests/12/head"}} if path == "/job" else {"target_branch": "release/1.0"}

        def text(base, path, header, ctx):
            calls.append(path)
            return None if path.endswith("review.yaml/raw?ref=release%2F1.0") else "old"
        env = {"CI_API_V4_URL": "https://gitlab.example/api/v4", "CI_JOB_TOKEN": "job", "MATRIX_GATE_TOKEN": "gate"}
        self.assertEqual(K.texts_before(env, {FEATURE, RECORD}, get, text), {FEATURE: "old", RECORD: None})
        quoted = "docs%2Fspecs%2FPAY-EP-01%2FPAY-F-01.01"
        self.assertEqual(calls, ["/job", "/projects/7/merge_requests/12",
                                 f"/projects/7/repository/files/{quoted}.md/raw?ref=release%2F1.0",
                                 f"/projects/7/repository/files/{quoted}.review.yaml/raw?ref=release%2F1.0"])
        self.assertEqual((K.review_path(FEATURE), K.spec_of_review(RECORD), K.spec_of_review("docs/specs/glossary.yaml")),
                         (RECORD, FEATURE, None))
        asked = []
        originals = K.changed_paths, K.texts_before
        K.changed_paths = lambda env: ({RECORD}, set())
        K.texts_before = lambda env, paths: asked.append(paths) or {path: None for path in paths}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                for path, body in repo(**{FEATURE: feature(), RECORD: record(review(finding()))}).items():
                    (Path(tmp) / path).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / path).write_text(body)
                lines = []
                self.assertEqual(K.main({"MATRIX_TEAMS": json.dumps(TEAMS), "MATRIX_REVIEW_RECORD": "required"}, Path(tmp), lines.append), 0)
                self.assertEqual(asked, [{FEATURE, RECORD}])
                (Path(tmp) / RECORD).write_text(record(review(finding(decision=None))))
                lines = []
                self.assertEqual(K.main({"MATRIX_TEAMS": json.dumps(TEAMS), "MATRIX_REVIEW_RECORD": "required"}, Path(tmp), lines.append), 1)
                self.assertIn("decision: is None", "\n".join(lines))
                asked.clear()
                self.assertEqual(K.main({"MATRIX_TEAMS": json.dumps(TEAMS)}, Path(tmp), lambda line: None), 0)     # not asked for
                self.assertEqual(asked, [])
        finally:
            K.changed_paths, K.texts_before = originals


# ------------------------------------------------------------------ the repository standard

AGENTS_TEXT = (SKELETON / "AGENTS.md").read_text()
MODULES = [{"name": "Settlement", "folder": "settlement-backend/", "component": "backend", "dependsOn": ["ledger-shared/"]},
           {"name": "Ledger", "folder": "ledger-shared/", "component": "shared", "dependsOn": []}]


def decision(rid="PAY-ADR-003", status="accepted", sections=K.ADR_SECTIONS, **facts):
    head = {"id": rid, "title": "One ledger", "status": status, "date": "2026-03-02", "decisionOwner": "architects",
            "supersedes": [], "narrows": [], **facts}
    return page(head, f"# {rid}\n\n" + "".join(f"## {name}\n\nText.\n\n" for name in sections))


def adr(rid="PAY-ADR-003", name="one-ledger"):
    return f"docs/adr/{rid}-{name}.md"


def structure(status="accepted", modules=None, invariants=None):
    invariants = [{"id": "PAY-INV-001", "statement": "Money MUST NOT move twice for one request.",
                   "authority": "product-invariant", "origin": ["PAY-ADR-001"], "validatedBy": ["FF-001"]}] \
        if invariants is None else invariants
    blocks = {"invariants": invariants, "modules": MODULES if modules is None else modules}
    return page({"id": "PAY-ROOT-01", "title": "Architecture", "type": "root", "status": status, "decisionOwner": "architects"},
                "# Architecture\n\n```yaml\n" + yaml.safe_dump(blocks, sort_keys=False) + "```\n")


DATA = "docs/specs/root/PAY-ROOT-04-data-model.md"
FITNESS = "docs/fitness/FF-001-one-posting.md"


def product(**files):
    """A repository with everything the standard asks for; a test takes away or spoils one thing."""
    base = repo(**{
        ROOT: structure(),
        DATA: page({"id": "PAY-ROOT-04", "title": "Data model", "type": "root", "status": "accepted",
                    "decisionOwner": "architects", "holds": "data-model"}, "# Data model\n"),
        FEATURE: feature(),
        adr("PAY-ADR-001", "no-double-posting"): decision("PAY-ADR-001"), adr(): decision(),
        FITNESS: "# FF-001: One posting\n", K.GLOSSARY: "terms: []\n",
        "README.md": "# Payments\n\n## What it is\n\nx\n\n## This release\n\nx\n\n## Where to start\n\nx\n",
        "AGENTS.md": AGENTS_TEXT.split("## This product")[0] + "## This product\n\nBuilt with Maven: `mvn verify`.\n"})
    base.update(files)
    return {path: text for path, text in base.items() if text is not None}


class TheRepositoryStandard(unittest.TestCase):
    """Decision records, fitness functions, the module table, the data model, README and AGENTS.md.
    Proposed work is told what stands in its way; nothing becomes accepted until it is in place."""

    def run_on(self, files, changed=None, previous=None, deleted=frozenset(), agents=AGENTS_TEXT):
        waiting = []
        changed = {p for p in files if K.is_spec(p) or K.is_standard(p)} if changed is None else changed
        judged, old = K.check_all(files, changed, lambda p: p in files, TEAMS, deleted, previous=previous, agents=agents,
                                  waiting=waiting)
        return ({path: missing for path, missing, _ in judged}, dict(waiting), {path: notes for path, _, notes in judged})

    def test_a_product_with_everything_in_place_has_nothing_waiting(self):
        missing, waiting, _ = self.run_on(product())
        self.assertEqual(waiting, {})
        self.assertEqual([m for m in missing.values() if m], [])

    def test_a_cited_record_that_is_not_there_waits_and_stops_nothing_while_proposed(self):
        missing, waiting, _ = self.run_on(product(**{adr(): None}))
        self.assertEqual(missing[FEATURE], [])
        self.assertEqual(waiting[FEATURE], ["PAY-FR-0001: origin: PAY-ADR-003 has no record in docs/adr/ "
                                            "(a file whose facts say id: PAY-ADR-003)"])
        other = product(**{FEATURE: feature(rules=[rule(origin=["WAL-ADR-007", "SBP circular 4"])])})
        self.assertIn("WAL-ADR-007 is another product's record", self.run_on(other)[1][FEATURE][0])

    def test_nothing_becomes_accepted_until_what_it_rests_on_is_in_place(self):
        accepted = feature(rules=[rule(status="accepted")], status="accepted")
        before = {FEATURE: feature()}
        self.assertEqual(self.run_on(product(**{FEATURE: accepted}), {FEATURE}, before)[0][FEATURE], [])
        cases = {
            "PAY-FR-0001: origin: PAY-ADR-003 has no record": {adr(): None},
            "PAY-FR-0001: origin: PAY-ADR-003 is proposed; a rule is built on only when its record is accepted":
                {adr(): decision(status="proposed")},
            'PAY-ADR-003: section: has no "## Rejected"': {adr(): decision(sections=("Context", "Decision", "Consequences"))},
            "the root specification PAY-ROOT-01 is proposed; the root specifications are accepted first":
                {ROOT: structure(status="proposed")},
            "no root specification is the data model": {DATA: None},
            "README.md: is still the text GitLab starts a project with": {"README.md": "# p\n\n" + K.GITLAB_README},
            "docs/plan.md: does not belong at the top of docs/": {"docs/plan.md": "# Plan\n"},
        }
        for said, change in cases.items():
            missing = self.run_on(product(**{FEATURE: accepted, **change}), {FEATURE}, before)[0][FEATURE]
            self.assertTrue(any(m.startswith("cannot be accepted yet: ") and said in m for m in missing), (said, missing))
        # One rule set to accepted in a file that stays proposed is held to what that rule rests on.
        one = feature(rules=[rule(status="accepted")])
        missing = self.run_on(product(**{FEATURE: one, adr(): None}), {FEATURE}, before)[0][FEATURE]
        self.assertEqual(len(missing), 1)
        self.assertIn("cannot be accepted yet: PAY-FR-0001: origin: PAY-ADR-003 has no record", missing[0])
        # Work that was accepted before and is only edited is not judged as becoming accepted again.
        same = self.run_on(product(**{FEATURE: accepted, "README.md": None}), {FEATURE}, {FEATURE: accepted})
        self.assertEqual(same[0][FEATURE], [])
        self.assertIn("README.md: is missing", same[1][K.REPOSITORY][0])

    def test_an_invariant_without_a_proof_holds_back_the_rule_it_proves(self):
        waits = structure(invariants=[{"id": "PAY-INV-001", "statement": "Money MUST NOT move twice.", "authority": "product-invariant",
                                       "origin": ["PAY-ADR-001"], "validatedBy": ["to be written with PAY-F-01.01"]}])
        proved = feature(rules=[rule(status="accepted", validatedBy=["PAY-AT-0001", "PAY-INV-001"])], status="accepted")
        files = product(**{ROOT: waits, FEATURE: proved, FITNESS: None})
        missing, waiting, _ = self.run_on(files, {FEATURE}, {FEATURE: feature()})
        self.assertTrue(any("the invariant PAY-INV-001 has no proof yet" in m for m in missing[FEATURE]), missing)
        # Once the feature it waits for is specified, the invariant itself is told to name its proof.
        self.assertIn('PAY-INV-001: validatedBy: says "to be written with PAY-F-01.01", and PAY-F-01.01 is specified now',
                      self.run_on(files)[1][ROOT][0])
        later = structure(invariants=[{"id": "PAY-INV-001", "statement": "Money MUST NOT move twice.", "authority": "product-invariant",
                                       "origin": ["PAY-ADR-001"], "validatedBy": ["to be written with PAY-F-09.09"]}])
        self.assertNotIn(ROOT, self.run_on(product(**{ROOT: later, FITNESS: None}))[1])

    def test_taking_away_what_an_accepted_specification_rests_on_is_refused(self):
        accepted = feature(rules=[rule(status="accepted")], status="accepted")
        files = product(**{FEATURE: accepted, adr(): None})
        missing = self.run_on(files, {"src/Main.java"}, {}, deleted={adr()})[0]
        self.assertEqual(missing[FEATURE], ["(not changed here, but this merge request breaks it) "
                                            "PAY-FR-0001: origin: PAY-ADR-003 has no record in docs/adr/ "
                                            "(a file whose facts say id: PAY-ADR-003)"])
        gone = product(**{FEATURE: accepted, FITNESS: None})
        self.assertIn("FF-001 has no file", self.run_on(gone, {"src/Main.java"}, {}, deleted={FITNESS})[0][ROOT][0])
        # Something that was missing all along is not laid at this merge request's door.
        self.assertEqual(self.run_on(files, {"src/Main.java"}, {})[0], {})

    def test_a_decision_record_has_its_facts_its_sections_and_its_name(self):
        path = adr()
        cases = {
            'section: has no "## Rejected": what else was considered, and why not':
                decision(sections=("Context", "Decision", "Consequences")),
            "date: the day it was decided": decision(date=None),
            "status: is 'draft'; use one of proposed, accepted, superseded": decision(status="draft"),
            "supersedes: 'PAY-ADR-900' has no record in docs/adr/": decision(supersedes=["PAY-ADR-900"]),
            "narrows: docs/adr/SUPERSEDED.md does not list PAY-ADR-001": decision(narrows=["PAY-ADR-001"]),
            "decisionOwner: 'nobody' is neither a team nor a person": decision(decisionOwner="nobody"),
            "the record does not start with a valid block of facts": "# PAY-ADR-003\n",
        }
        for said, text in cases.items():
            waiting = self.run_on(product(**{path: text}))[1]
            self.assertTrue(any(said in line for line in waiting.get(path, [])), (said, waiting))
        named = self.run_on(product(**{path: None, "docs/adr/0003-ledger.md": decision()}))[1]
        self.assertIn("file: the record PAY-ADR-003 is in a file named PAY-ADR-003-<short-name>.md", named["docs/adr/0003-ledger.md"])
        # An existing ID is never renumbered: any series is an ID. Other facts are allowed.
        series = product(**{path: None, adr("PAY-ADR-MVP-01", "ledger"): decision("PAY-ADR-MVP-01", weight="high"),
                            FEATURE: feature(rules=[rule(origin=["PAY-ADR-MVP-01"])])})
        self.assertEqual(self.run_on(series)[1], {})
        listed = product(**{path: decision(narrows=["PAY-ADR-001"]),
                            K.SUPERSEDED: "| Record | Narrowed by | Now |\n|---|---|---|\n| PAY-ADR-001 | PAY-ADR-003 | applies where 003 is silent |\n"})
        self.assertEqual(self.run_on(listed)[1], {})
        # A record set to accepted is refused until it has its form; a proposed one only waits.
        thin = decision(sections=("Context", "Decision"))
        missing = self.run_on(product(**{path: thin}), {path}, {path: decision(status="proposed")})[0]
        self.assertEqual(len(missing[path]), 2)
        self.assertTrue(all(m.startswith("cannot be accepted yet: section:") for m in missing[path]))
        self.assertNotIn(path, self.run_on(product(**{path: decision(status="proposed", sections=("Context",))}), {path}, {path: None})[0])

    def test_the_list_of_changed_records_names_records_that_exist(self):
        table = "| Record | By | Now |\n|---|---|---|\n| PAY-ADR-050 | PAY-ADR-003 | replaced |\n"
        waiting = self.run_on(product(**{K.SUPERSEDED: table}))[1]
        self.assertIn("docs/adr/SUPERSEDED.md: names PAY-ADR-050, which has no record in docs/adr/", waiting[K.REPOSITORY][0])
        never = table.replace("| replaced |", "| never a record of this product: an idea in the first design |")
        self.assertEqual(self.run_on(product(**{K.SUPERSEDED: never}))[1], {})

    def test_the_module_table_names_folders_that_follow_the_standard(self):
        def said(modules):
            result = self.run_on(product(**{ROOT: structure(modules=modules)}))
            return result[1].get(ROOT, []), result[2].get(ROOT, [])

        good = MODULES[1]
        self.assertEqual(said(MODULES), ([], []))
        self.assertIn("module Settlement: folder: 'Settlement_Backend' is not <module>-<component>/ in lower case with hyphens",
                      said([{**MODULES[0], "folder": "Settlement_Backend/"}, good])[0])
        self.assertIn("module Settlement: folder: settlement-service/ does not end in its component, -backend/",
                      said([{**MODULES[0], "folder": "settlement-service/"}, good])[0])
        self.assertIn("module Settlement: component: is 'service'; use one of backend, worker, web, mobile, adapter, shared, database",
                      said([{**MODULES[0], "component": "service"}, good])[0])
        self.assertIn("module Settlement: dependsOn: audit-shared/ is not a folder of the module table",
                      said([{**MODULES[0], "dependsOn": ["audit-shared/"]}, good])[0])
        self.assertIn("modules: 2 modules share the folder ledger-shared/", said([good, {**good, "name": "Books"}])[0])
        circle = said([MODULES[0], {**good, "dependsOn": ["settlement-backend/"]}])[0]
        self.assertEqual(circle, ["modules: a circle of dependencies: ledger-shared/ -> settlement-backend/ -> ledger-shared/"])
        self.assertIn("module Core: folder: core-backend/ says what kind of thing it is, not what it is for",
                      said([{"name": "Core", "folder": "core-backend/", "component": "backend"}])[1])
        none = self.run_on(product(**{ROOT: root()}))[1][K.REPOSITORY]
        self.assertIn("no root specification has the module table (a yaml block `modules:`", none[0])
        two = self.run_on(product(**{DATA: page({"id": "PAY-ROOT-04", "title": "Data model", "type": "root", "status": "accepted",
                                                 "decisionOwner": "architects", "holds": "data-model"},
                                                "```yaml\n" + yaml.safe_dump({"modules": MODULES}) + "```\n")}))[1]
        self.assertTrue(any(line.startswith("the module table is in ") for line in two[K.REPOSITORY]))

    def test_a_fitness_function_that_is_named_exists_and_one_nobody_names_is_noted(self):
        missing, waiting, _ = self.run_on(product(**{FITNESS: None}))
        self.assertEqual(waiting[ROOT], ["PAY-INV-001: validatedBy: FF-001 has no file docs/fitness/FF-001-<short-name>.md"])
        extra = "docs/fitness/FF-002-no-direct-calls.md"
        notes = self.run_on(product(**{extra: "# FF-002\n"}))[2]
        self.assertEqual(notes[extra], ["FF-002: no rule or invariant names it under validatedBy"])

    def test_the_repository_holds_what_it_must_and_nothing_else(self):
        def whole(**change):
            return self.run_on(product(**change))[1].get(K.REPOSITORY, [])

        self.assertEqual(whole(**{"README.md": "# Payments\n\n## What it is\n\nx\n"}),
                         ['README.md: has no heading "## This release", "## Where to start"'])
        self.assertIn("AGENTS.md: is missing", whole(**{"AGENTS.md": None}))
        replaced = "# Rules\n\nDo as you like.\n\n## This product\n\nMaven.\n"
        self.assertIn('AGENTS.md: the text above "## This product" is not the platform\'s', whole(**{"AGENTS.md": replaced})[0])
        self.assertIn('AGENTS.md: "## This product" says nothing yet', whole(**{"AGENTS.md": AGENTS_TEXT})[0])
        self.assertIn('AGENTS.md: has no heading "## This product"', whole(**{"AGENTS.md": "# Rules\n"})[0])
        # An editor's trailing blanks are not a difference; without the platform's text there is nothing to compare with.
        spaced = product()["AGENTS.md"].replace("\n## Never\n", "  \n## Never\n")
        self.assertEqual(whole(**{"AGENTS.md": spaced}), [])
        self.assertEqual(self.run_on(product(**{"AGENTS.md": replaced}), agents=None)[1], {})
        self.assertEqual(whole(**{K.GLOSSARY: None}), ["docs/specs/glossary.yaml: is missing"])
        for kind, path in K.EXAMPLES.items():
            self.assertEqual(whole(**{path: "# Example\n"}), [f"{path}: the example is still there beside a real {kind}; delete it"])
        self.assertIn("docs/notes/: does not belong at the top of docs/", whole(**{"docs/notes/": ""})[0].replace("docs/notes:", "docs/notes/:"))
        for allowed in ("docs/architecture/", "docs/support/", "docs/guides/"):
            self.assertEqual(whole(**{allowed: ""}), [])
        index = "docs/specs/settings.yaml"
        self.assertEqual(whole(**{index: "# Generated from the specifications. Do not edit.\nsettings: []\n"}),
                         [f"{index}: says it is generated, and nothing in the platform generates it (today only {K.INDEX})"])
        self.assertEqual(whole(**{K.INDEX: "# Generated by openproject/roadmap.py\n" + product()[K.INDEX]}), [])

    def test_a_whole_folder_lists_what_stands_in_the_way_and_hands_over_all_the_same(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = product(**{adr(): None, "docs/plan.md": "# Plan\n", "README.md": None})
            for path, text in files.items():
                if not path.endswith("/"):
                    (Path(tmp) / path).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / path).write_text(text)
            (Path(tmp) / "platform.md").write_text(AGENTS_TEXT)
            lines = []
            self.assertEqual(K.check_folder(["--all", tmp, "--agents", str(Path(tmp) / "platform.md")], lines.append), 0)
            said = "\n".join(lines)
            self.assertIn("Before this can be accepted (3):", said)
            self.assertIn("      before   PAY-FR-0001: origin: PAY-ADR-003 has no record in docs/adr/", said)
            self.assertIn(f"  {K.REPOSITORY}\n      before   README.md: is missing", said)
            self.assertIn("      before   docs/plan.md: does not belong at the top of docs/", said)
            self.assertIn("These stop nothing while the work is proposed.", said)
            self.assertNotIn("was not compared", said)
            lines = []
            K.check_folder(["--all", tmp], lines.append)
            self.assertIn("The platform's part of AGENTS.md was not compared (--agents", "\n".join(lines))

    def test_the_job_asks_how_a_file_was_only_when_it_says_accepted(self):
        asked = []

        def before(env, paths):
            asked.append(set(paths))
            return {path: None for path in paths}

        original = (K.changed_paths, K.texts_before)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                files = product(**{FEATURE: feature(rules=[rule(status="accepted")], status="accepted"), adr(): None})
                for path, text in files.items():
                    (Path(tmp) / path).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / path).write_text(text)
                (Path(tmp) / "platform.md").write_text(AGENTS_TEXT)
                env = {"MATRIX_TEAMS": json.dumps(TEAMS), "MATRIX_AGENTS_FILE": str(Path(tmp) / "platform.md")}
                K.changed_paths, K.texts_before = (lambda env: ({FEATURE, adr("PAY-ADR-001", "no-double-posting")}, set())), before
                lines = []
                self.assertEqual(K.main(env, Path(tmp), lines.append), 1)
                self.assertEqual(asked, [{FEATURE, adr("PAY-ADR-001", "no-double-posting")}])
                self.assertIn("      missing  cannot be accepted yet: PAY-FR-0001: origin: PAY-ADR-003 has no record", "\n".join(lines))
                (Path(tmp) / FEATURE).write_text(feature())
                K.changed_paths = lambda env: ({FEATURE}, set())
                asked.clear()
                lines = []
                self.assertEqual(K.main(env, Path(tmp), lines.append), 0)
                self.assertEqual(asked, [])
                self.assertIn("Before this can be accepted (1):", "\n".join(lines))
        finally:
            K.changed_paths, K.texts_before = original

    def test_the_guides_say_what_the_check_asks(self):
        guide = (SKELETON / "docs/specs/README.md").read_text()
        for phrase in ("modules:", "holds: data-model", "cannot be accepted yet", "Before this can be accepted"):
            self.assertIn(phrase, guide, phrase)
        block = yaml.safe_load(guide.split("**The module table**", 1)[1].split("```yaml\n", 1)[1].split("```", 1)[0])
        self.assertEqual(K.check_modules(K.Spec(ROOT, page({"id": "PAY-ROOT-01", "type": "root"},
                                                           "```yaml\n" + yaml.safe_dump(block) + "```\n"))), ([], []))
        self.assertIn(K.NEVER_A_RECORD, (SKELETON / "docs/adr/README.md").read_text())
        runbook = (REPO / "documentation/runbooks/starting-a-products-specifications.md").read_text()
        for heading in K.README_HEADINGS:
            self.assertIn(f"`## {heading}`", runbook)
        self.assertIn("--agents", runbook)
        handbook = (REPO / "nextcloud/content/common/Handbook/Repository structure.md").read_text()
        self.assertIn("refuses the change of status", handbook)
        self.assertEqual(list(K.COMPONENTS), re.findall(r"^\| `(\w+)` \| (?:a|the) ", AGENTS_TEXT, re.M)[:7])


class AFolderOutsideAPipeline(unittest.TestCase):
    """--all: whoever writes specifications checks them before handing them over, with no GitLab."""

    ROADMAP = json.dumps({"format": "matrixlab-roadmap/1", "items": [
        {"id": "PAY-EP-01", "type": "Epic", "parent_id": "", "spec": EPIC},
        {"id": "PAY-F-01.01", "type": "Feature", "parent_id": "PAY-EP-01", "spec": FEATURE},
        {"id": "PAY-US-01.01.01", "type": "User story", "parent_id": "PAY-F-01.01", "spec": FEATURE + "#PAY-US-01.01.01"},
        {"id": "PAY-TK-01.01.01.01", "type": "Task", "parent_id": "PAY-US-01.01.01", "spec": ""}]})

    def run_on(self, files, *words, roadmap=None):
        with tempfile.TemporaryDirectory() as tmp:
            for path, body in files.items():
                (Path(tmp) / path).parent.mkdir(parents=True, exist_ok=True)
                (Path(tmp) / path).write_text(body)
            if roadmap:
                (Path(tmp) / "roadmap.json").write_text(roadmap)
                words = (*words, "--roadmap", str(Path(tmp) / "roadmap.json"))
            lines = []
            return K.check_folder(["--all", tmp, *words], lines.append), "\n".join(lines)

    def test_with_the_index_everything_is_judged_and_no_gitlab_is_asked(self):
        code, said = self.run_on(repo(**{FEATURE: feature()}))
        self.assertEqual(code, 0, said)
        self.assertIn(f"PASS  {FEATURE}", said)
        self.assertIn("Review records were not asked for", said)
        code, said = self.run_on(repo(**{FEATURE: feature(rules=[rule(statement="A debit is held.")])}))
        self.assertEqual(code, 1)
        self.assertIn("MUST", said)

    def test_before_the_roadmap_is_loaded_the_roadmap_file_stands_in_and_numbers_wait(self):
        files = repo(**{FEATURE: feature(work_item=None, stories=[("PAY-US-01.01.01", None, ["PAY-AT-0001"])])})
        del files[K.INDEX]
        code, said = self.run_on(dict(files))
        self.assertEqual(code, 1)                                    # no index and no roadmap: the roadmap comes first
        self.assertIn("The roadmap comes first", said)
        code, said = self.run_on(dict(files), roadmap=self.ROADMAP)
        self.assertEqual(code, 0, said)
        self.assertIn("2 work package number(s) are still to be written in", said)
        stray = feature(work_item=None, stories=[("PAY-US-01.01.09", None, ["PAY-AT-0001"])])
        code, said = self.run_on({**files, FEATURE: stray}, roadmap=self.ROADMAP)
        self.assertEqual(code, 1)                                    # a story the roadmap does not have is still refused
        self.assertIn("PAY-US-01.01.09: is not an item of the roadmap", said)
        with self.assertRaises(SystemExit):
            self.run_on(dict(files), roadmap="[]")

    def test_review_asks_a_record_for_every_rule(self):
        code, said = self.run_on(repo(**{FEATURE: feature()}), "--review")
        self.assertEqual(code, 1)
        self.assertIn("PAY-FR-0001: review:", said)
        code, said = self.run_on(repo(**{FEATURE: feature(), RECORD: record(review(finding()))}), "--review")
        self.assertIn(f"PASS  {FEATURE}", said)
        self.assertIn("PAY-INV-001: review:", said)                  # the root's invariant owes one too
        self.assertEqual(code, 1)

    def test_a_folder_without_specifications_is_said_so(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit) as stopped:
            K.check_folder(["--all", tmp])
        self.assertIn("is not a folder", str(stopped.exception))


class TheWritingRunbook(unittest.TestCase):
    def test_it_names_files_and_commands_that_exist(self):
        text = (REPO / "documentation/runbooks/starting-a-products-specifications.md").read_text()
        for path in set(re.findall(r"`((?:gitlab|openproject|documentation)/[\w./-]+\.(?:py|md|json))`", text)):
            self.assertTrue((REPO / path).is_file(), path)
        for name in set(re.findall(r"`([a-z-]+\.md)`", text)):
            self.assertTrue((REPO / "documentation/runbooks" / name).is_file(), name)
        source = (POLICY / "spec_check.py").read_text()
        for flag in set(re.findall(r"spec_check\.py[^\n]*?(--[a-z]+)", text)) | {"--review", "--roadmap", "--all"}:
            self.assertIn(f'"{flag}"', source)
        self.assertIn("What a roadmap file must look like", (REPO / "documentation/runbooks/roadmap-and-specifications.md").read_text())
        self.assertIn("## Ready for implementation", (REPO / "gitlab/skeleton/docs/specs/README.md").read_text())


class TheReviewRunbook(unittest.TestCase):
    def test_its_examples_are_records_the_pipeline_accepts_and_the_guide_shows_the_same_form(self):
        text = (REPO / "documentation/runbooks/reviewing-a-specification.md").read_text()
        part = text.split("## 5. The record", 1)[1].split("## 6.", 1)[0]
        full, wording = (block.split("```", 1)[0] for block in part.split("```yaml\n")[1:3])
        guide = (REPO / "gitlab/skeleton/docs/specs/README.md").read_text().split("## The review record", 1)[1]
        teams = {**TEAMS, "security": ["ari"]}
        two = feature(rules=[rule(), rule(id="PAY-FR-0002", statement="A held debit MUST be recorded.")])
        for example in (full, "reviews:\n" + wording, guide.split("```yaml\n", 1)[1].split("```", 1)[0]):
            files = repo(**{FEATURE: two, RECORD: example})
            judged, _ = K.check_all(files, {FEATURE}, lambda path: False, teams, before={FEATURE: None, RECORD: None})
            owed = [line for line in judged[0][1] if "review" in line and "PAY-FR-0002: review: this merge request adds" not in line]
            self.assertEqual(owed, [], example)
        # Each brief asks for exactly what a reviewer writes into the record.
        for brief in K.BRIEFS:
            asked = text.split(f"> brief: {brief}", 1)[0].rsplit("```yaml", 1)[1] + text.split(f"> brief: {brief}", 1)[1].split("```", 1)[0]
            self.assertIn("> by: <", asked)
            self.assertIn(">       - rule: <ID>\n>         situation: <", asked)
            self.assertIn("> specifications:\n>   - id: <", asked)       # one answer for a whole pack
            self.assertIn("> notReviewed: []", asked)
        self.assertIn("policy.review_record: true", text)
        # A reviewer sent here with "do the gaps part" finds, before anything else, what that means.
        sent = text.split("## If you were sent here to do a review", 1)[1].split("## In short", 1)[0]
        for brief, number in (("gaps", 3), ("contradictions", 4)):
            self.assertIn(f"**The {brief} part** is section {number}.", sent)
            self.assertIn(f"## {number}. The brief for the", text)
            self.assertTrue(text.split(f"## {number}. The brief for the", 1)[1].split("\n", 1)[0].endswith(f": {brief}"))
        self.assertIn("ask no questions", sent)
        # Both briefs carry the inventory before the review and the check of the answer after it.
        for words in ("**Before you begin.**", "**Before you hand back, check your own answer.**", "as a file to\n> download"):
            self.assertEqual(text.count(words), 2, words)
        # An agent given one epic's folder is also given the invariants, which hold for every feature.
        self.assertEqual(text.count("`REVIEW.md`, `context/` and `specs/root/`"), 2)
        # A reviewer that cannot start agents is not let off: both briefs tell it to work in rounds.
        self.assertEqual(text.count("**If you cannot start other agents, you do the same work yourself, in rounds.**"), 2)
        self.assertIn('types "continue" until nothing is left under `notReviewed`', sent)
        self.assertIn("documentation/runbooks/reviewing-a-specification.md, and do the contradictions part", text)


class TheGlossaryRunbook(unittest.TestCase):
    def test_its_example_is_a_glossary_the_pipeline_accepts_and_its_brief_asks_for_the_same_form(self):
        text = (REPO / "documentation/runbooks/product-glossary.md").read_text()
        example = text.split("## 2. The file", 1)[1].split("```yaml\n", 1)[1].split("```", 1)[0]
        terms, avoid, wrong = K.read_glossary(example)
        self.assertEqual((wrong, len(terms), avoid["timeout"]), ([], 3, "no answer"))
        brief = text.split("## 6. A brief", 1)[1].split("## 7.", 1)[0]
        for field in K.GLOSSARY_KEYS:
            self.assertRegex(brief, rf"(?m)^>   (- |  ){field}: [<\\[]")
        self.assertIn("docs/specs/glossary.yaml", text)


class FactsOnAFile(unittest.TestCase):
    def test_a_complete_feature_passes(self):
        files = repo(**{FEATURE: feature()})
        self.assertEqual(missing(files), [])
        self.assertEqual(notes(files), [])
        self.assertEqual(missing(files, ROOT), [])

    def test_every_fact_a_file_must_carry_is_named(self):
        for field in (*K.FILE_FACTS, *K.FEATURE_FACTS):
            found = missing(repo(**{FEATURE: feature(**{field: None})}))
            self.assertTrue(any(line.startswith(field + ":") for line in found), (field, found))
        self.assertIn("type: is 'story'; use one of root, epic, feature, delta", missing(repo(**{FEATURE: feature(type="story")})))
        self.assertTrue(any(line.startswith("status: is 'done'") for line in missing(repo(**{FEATURE: feature(status="done")}))))

    def test_a_file_is_where_its_id_says(self):
        self.assertIn("file: the feature PAY-F-01.03 is specified in a file named PAY-F-01.03.md",
                      missing(repo(**{FEATURE: feature(id="PAY-F-01.03")})))
        self.assertIn("file: PAY-F-01.01 is part of PAY-EP-02, so it lives in docs/specs/PAY-EP-02/",
                      missing(repo(**{FEATURE: feature(partOf="PAY-EP-02")})))
        self.assertIn("id: 'PAY-US-01.01' is not the ID of a feature (<PRODUCT>-F-...)",
                      missing(repo(**{FEATURE: feature(id="PAY-US-01.01")})))
        epic = page({"id": "PAY-EP-01", "title": "Debits", "type": "epic", "status": "proposed",
                     "decisionOwner": "architects", "work_item": "OP#51"})
        self.assertEqual(missing(repo(**{EPIC: epic}), EPIC), [])
        self.assertIn("file: an epic is specified in docs/specs/PAY-EP-01/README.md",
                      missing(repo(**{"docs/specs/PAY-EP-02/README.md": epic}), "docs/specs/PAY-EP-02/README.md"))
        # Only the three levels are specifications; the guide, the index and stray files are not judged.
        for path in ("docs/specs/README.md", "docs/specs/SPEC-000-example.md", K.INDEX, "docs/adr/ADR-001.md"):
            self.assertFalse(K.is_spec(path), path)

    def test_the_owner_is_a_team_or_a_person_and_unassigned_only_while_proposed(self):
        self.assertEqual(missing(repo(**{FEATURE: feature(decisionOwner="unassigned")})), [])
        self.assertIn("decisionOwner: is unassigned, and the status is accepted. Somebody accepted it: name them",
                      missing(repo(**{FEATURE: feature(decisionOwner="unassigned", status="accepted")})))
        self.assertTrue(any(line.startswith("decisionOwner: 'Product owner' is neither a team nor a person")
                            for line in missing(repo(**{FEATURE: feature(decisionOwner="Product owner")}))))
        self.assertEqual(missing(repo(**{FEATURE: feature(decisionOwner="sam")})), [])

    def test_a_file_without_facts_says_so(self):
        self.assertEqual(missing(repo(**{FEATURE: "# PAY-F-01.01\n\nProse only.\n"})),
                         ["the file does not start with a block of facts between two --- lines"])
        self.assertTrue(missing(repo(**{FEATURE: "---\nid: [PAY\n---\n"}))[0].startswith("the block of facts is not valid YAML"))

    def test_an_open_point_names_its_entry_in_the_decisions_file(self):
        text = feature(extra="\n`[NEEDS CLARIFICATION D-02: the largest limit]`\n")
        self.assertEqual(missing(repo(**{FEATURE: text})), [])
        found = missing(repo(**{FEATURE: feature(extra="\n[NEEDS CLARIFICATION: the largest limit]\n")}))
        self.assertEqual(len(found), 1)
        self.assertIn("names no entry of docs/decisions.md", found[0])
        self.assertEqual(missing(repo(**{FEATURE: feature(extra="\n[NEEDS CLARIFICATION D-09: x]\n")})),
                         ["[NEEDS CLARIFICATION D-09]: docs/decisions.md has no entry D-09"])


class HeldToTheRoadmap(unittest.TestCase):
    def test_without_the_index_there_is_no_specification(self):
        files = repo(**{FEATURE: feature()})
        del files[K.INDEX]
        found = missing(files)
        self.assertEqual(len(found), 1)
        self.assertIn("docs/specs/work-items.yaml is not in the repository. The roadmap comes first", found[0])
        files[K.INDEX] = "just: text\n"
        self.assertEqual(missing(files), ["docs/specs/work-items.yaml is not a roadmap index (it is written by openproject/roadmap.py)"])

    def test_the_number_is_that_features_and_no_other(self):
        self.assertEqual(missing(repo(**{FEATURE: feature(work_item=None)})),
                         ["work_item: the work package of this feature, as OP#<number> (the roadmap says OP#52)"])
        # A real number, of another item: a number alone is not enough.
        self.assertEqual(missing(repo(**{FEATURE: feature(work_item="OP#56")})),
                         ["work_item: OP#56 is not the work package of PAY-F-01.01; the roadmap says OP#52"])
        other = "docs/specs/PAY-EP-01/PAY-F-01.09.md"
        found = missing(repo(**{other: feature(fid="PAY-F-01.09", work_item="OP#52", rules=[])}), other)
        self.assertTrue(any(line.startswith("roadmap: PAY-F-01.09 is not an item of the roadmap") for line in found))

    def test_an_item_dropped_from_the_roadmap_gets_no_specification_and_is_told_why(self):
        index = copy.deepcopy(INDEX)
        gone = {"PAY-F-01.01": index.pop("PAY-F-01.01"), "PAY-US-01.01.01": {**index.pop("PAY-US-01.01.01"), "under": "PAY-F-01.01"}}
        files = repo(**{FEATURE: feature()})
        files[K.INDEX] = yaml.safe_dump({"items": index, "rejected": gone})
        self.assertEqual(missing(files), [
            "roadmap: PAY-F-01.01 was dropped from the roadmap (OP#52): it is Rejected in OpenProject. No specification "
            "is written for it. Take it out of this change, or have its status changed in OpenProject and the index written again"])
        # Only a story was dropped: the feature stands, and the story is named with what dropped it.
        index = copy.deepcopy(INDEX)
        story = {**index.pop("PAY-US-01.01.01"), "under": "PAY-EP-01"}
        files[K.INDEX] = yaml.safe_dump({"items": index, "rejected": {"PAY-US-01.01.01": story}})
        self.assertEqual([line for line in missing(files) if line.startswith("PAY-US-01.01.01")], [
            "PAY-US-01.01.01: was dropped from the roadmap (OP#53): it is Rejected in OpenProject, because PAY-EP-01 was. "
            "No specification is written for it. Take it out of this change, or have its status changed in OpenProject "
            "and the index written again"])
        # An index written before this existed has no such list, and reads as before.
        self.assertEqual(missing(repo(**{FEATURE: feature()})), [])

    def test_the_roadmap_and_the_file_agree_on_where_the_feature_is(self):
        index = copy.deepcopy(INDEX)
        index["PAY-F-01.01"].update(parent="PAY-EP-02", spec="docs/specs/PAY-EP-02/PAY-F-01.01.md", type="Epic")
        files = repo(**{FEATURE: feature()})
        files[K.INDEX] = yaml.safe_dump({"items": index})
        found = missing(files)
        self.assertIn("roadmap: PAY-F-01.01 is a Epic in the roadmap, and this file is a feature", found)
        self.assertIn("roadmap: the roadmap places PAY-F-01.01 in docs/specs/PAY-EP-02/PAY-F-01.01.md, not in this file", found)
        self.assertIn("partOf: is PAY-EP-01, but in the roadmap PAY-F-01.01 belongs to PAY-EP-02", found)

    def test_a_user_story_belongs_to_the_feature_that_specifies_it(self):
        def stories(*entries):
            return missing(repo(**{FEATURE: feature(stories=list(entries))}))
        self.assertEqual(stories(("PAY-US-01.01.01", None, ["PAY-AT-0001"])),
                         ["PAY-US-01.01.01: its heading names no work package; write ### PAY-US-01.01.01 (OP#53)"])
        self.assertEqual(stories(("PAY-US-01.01.01", 57, ["PAY-AT-0001"])),
                         ["PAY-US-01.01.01: OP#57 is not its work package; the roadmap says OP#53"])
        # A story of the other feature, with its own right number, still does not belong here.
        found = stories(("PAY-US-01.01.01", 53, ["PAY-AT-0001"]), ("PAY-US-01.02.01", 57, ["PAY-AT-0002"]))
        self.assertEqual([line for line in found if line.startswith("PAY-US-01.02.01")],
                         ["PAY-US-01.02.01: belongs to PAY-F-01.02 in the roadmap, not to PAY-F-01.01; "
                          "it is specified in that feature's file"])
        found = stories(("PAY-US-01.01.01", 53, ["PAY-AT-0001"]), ("PAY-US-01.01.09", 99, ["PAY-AT-0002"]))
        self.assertIn("PAY-US-01.01.09: is not an item of the roadmap; a user story is added to the roadmap first", found)
        # A task is not a story: its heading is not read as one.
        self.assertEqual(missing(repo(**{FEATURE: feature(stories=[("PAY-TK-01.01.01.01", 54, [])], rules=[])})), [])
        self.assertIn("PAY-US-01.01.01: has no acceptance test (**<PRODUCT>-AT-<number>** with GIVEN, WHEN, THEN)",
                      stories(("PAY-US-01.01.01", 53, [])))

    def test_stories_the_roadmap_has_and_the_file_not_yet_are_a_note(self):
        files = repo(**{FEATURE: feature(stories=[], rules=[])})
        self.assertEqual(missing(files), [])
        self.assertIn("the roadmap has user stories of PAY-F-01.01 that this file does not specify yet: PAY-US-01.01.01", notes(files))

    def test_when_the_roadmap_moves_untouched_specifications_are_held_to_it(self):
        index = copy.deepcopy(INDEX)
        index["PAY-F-01.01"]["work_item"] = 152                       # loaded into another OpenProject
        files = repo(**{FEATURE: feature()})
        files[K.INDEX] = yaml.safe_dump({"items": index})
        judged, old = judge(files, changed=[K.INDEX])
        self.assertEqual(judged, [(FEATURE, ["(not changed here, but this merge request breaks it) work_item: OP#52 is not "
                                             "the work package of PAY-F-01.01; the roadmap says OP#152"], [])])
        judged, old = judge(files, changed=[ROOT])                    # the same, not caused by this merge request
        self.assertEqual(([p for p, _, _ in judged], old), ([ROOT], [(FEATURE, 1)]))


class FactsOnARule(unittest.TestCase):
    def one(self, **facts):
        return missing(repo(**{FEATURE: feature(rules=[rule(**facts)])}))

    def test_every_fact_a_rule_must_carry_is_named_with_the_rule(self):
        for field in K.RULE_FACTS:
            if field == "id":
                continue
            found = self.one(**{field: None})
            self.assertTrue(any(line.startswith(f"PAY-FR-0001: {field}:") for line in found), (field, found))
        self.assertTrue(self.one(id=None)[0].startswith("a rule without an id: id:"))
        self.assertIn("PAY-FR-0001: authority: is 'law'; use one of regulation, scheme, contract, product-invariant, "
                      "product-default, customer", self.one(authority="law"))
        self.assertIn("PAY-FR-0001: partOf: is PAY-F-01.02, but the rule is written in the specification of PAY-F-01.01",
                      self.one(partOf="PAY-F-01.02"))
        self.assertIn("PAY-INV-009: id: is not the ID of a rule (<PRODUCT>-FR-<number>)", self.one(id="PAY-INV-009"))

    def test_a_statement_that_obliges_nobody_is_refused(self):
        self.assertEqual(self.one(statement="After a challenge succeeds, the payment continues."),
                         ["PAY-FR-0001: statement: says no MUST, MUST NOT or MAY, so it describes and obliges nobody"])
        self.assertEqual(self.one(statement="The bank MAY set a lower limit."), [])
        files = repo(**{FEATURE: feature(rules=[rule(statement="It MUST be fast, MUST be logged and MUST NOT fail.")])})
        self.assertEqual(missing(files), [])
        self.assertEqual(notes(files), ["PAY-FR-0001: statement: carries 3 obligations; one rule each is easier to test and to own",
                                        "PAY-FR-0001: statement: says 'fast': could a test fail it?"])

    def test_what_proves_a_rule_exists(self):
        self.assertEqual(self.one(validatedBy=["PAY-AT-0009"]),
                         ["PAY-FR-0001: validatedBy: no specification defines the acceptance test PAY-AT-0009"])
        self.assertEqual(self.one(validatedBy=["PAY-AT-0001", "PAY-INV-001", "PAY-GR-07"]), [])
        self.assertEqual(self.one(validatedBy=["PAY-AT-0001", "PAY-INV-404"]),
                         ["PAY-FR-0001: validatedBy: PAY-INV-404 is not an invariant of this product"])
        files = repo(**{FEATURE: feature(rules=[rule(validatedBy=["PAY-GR-94 to be written"])])})
        self.assertEqual(missing(files), [])
        self.assertIn("PAY-FR-0001: validatedBy: PAY-GR-94 to be written", notes(files))
        self.assertIn("PAY-AT-0001: no rule names it under validatedBy", notes(files))

    def test_ids_are_used_once_in_the_whole_product(self):
        files = repo(**{FEATURE: feature(), OTHER: feature(fid="PAY-F-01.02", stories=[("PAY-US-01.02.01", 57, ["PAY-AT-0001"])],
                                                           rules=[rule(partOf="PAY-F-01.02")])})
        found = missing(files, OTHER, changed=[OTHER])
        self.assertIn(f"PAY-FR-0001: id: is used 2 times ({FEATURE}, {OTHER})", found)
        self.assertIn("PAY-AT-0001: is the name of two acceptance tests", found)

    def test_what_only_an_owner_can_judge_is_a_note(self):
        varies = {"setting": "debit.answer_seconds", "bounds": "10 to 120"}
        files = repo(**{FEATURE: feature(rules=[rule(authority="regulation", variesBy=varies, ownr="x",
                                                     conflictsWith=[{"id": "the demonstration", "resolution": "this rule prevails",
                                                                     "decidedBy": "unassigned"}])]),
                        K.SUPERSEDED: "| Earlier record | Subject | Status |\n|---|---|---|\n"
                                      "| PAY-ADR-003 | Retries | Narrowed for release 1.0 by PAY-ADR-MVP-01 |\n"})
        self.assertEqual(missing(files), [])
        found = notes(files)
        self.assertTrue(any("variesBy: the rule's authority is regulation, and it varies by debit.answer_seconds" in n for n in found))
        self.assertIn("PAY-FR-0001: origin: PAY-ADR-003 was changed by a later decision (Narrowed for release 1.0 by "
                      "PAY-ADR-MVP-01); cite the later record as well", found)
        self.assertIn("PAY-FR-0001: conflictsWith: the conflict with 'the demonstration' is resolved by nobody yet (decidedBy)", found)
        self.assertIn("PAY-FR-0001: not understood and ignored: ownr (a typing mistake?)", found)
        self.assertEqual(self.one(variesBy={"setting": "x"}),
                         ["PAY-FR-0001: variesBy: names the setting a customer may vary and its bounds (setting: ..., bounds: ...)"])
        self.assertEqual(self.one(conflictsWith=[{"id": "x"}]),
                         ["PAY-FR-0001: conflictsWith: each known conflict names what it is with (id) and how it was resolved (resolution)"])

    def test_invariants_live_in_a_root_and_rules_in_a_feature(self):
        bad = root([{"id": "PAY-INV-001", "statement": "Money never moves twice.", "authority": "product-invariant",
                     "origin": ["PAY-ADR-001"]}])
        found = missing(repo(**{ROOT: bad}), ROOT)
        self.assertEqual(found, ["PAY-INV-001: validatedBy: the acceptance tests, invariants or fitness rules that prove it",
                                 "PAY-INV-001: statement: says no MUST, MUST NOT or MAY, so it describes and obliges nobody"])
        text = feature() + "\n```yaml\ninvariants:\n  - id: PAY-INV-002\n```\n"
        self.assertIn("invariants belong in a root specification", missing(repo(**{FEATURE: text})))


class RulesAmongEachOther(unittest.TestCase):
    def two(self, new=None, old=None, **more):
        rules = [rule(**(new or {})), rule(**{"id": "PAY-FR-0002", **(old or {})})]
        return missing(repo(**{FEATURE: feature(rules=rules)}), **more)

    def test_replacing_a_rule_marks_the_old_one_in_the_same_merge_request(self):
        accepted = {"status": "accepted"}
        self.assertEqual(self.two({**accepted, "supersedes": ["PAY-FR-0002"]}, accepted),
                         ["PAY-FR-0001: supersedes: PAY-FR-0002 is still accepted. Two rules would be in force; "
                          "mark PAY-FR-0002 as superseded in the same merge request"])
        self.assertEqual(self.two({**accepted, "supersedes": ["PAY-FR-0002"]}, {"status": "superseded"}), [])
        self.assertEqual(self.two({"supersedes": ["PAY-FR-0002"]}, accepted), [])        # proposed: the old one stays in force
        self.assertTrue(self.two(old={"status": "superseded"})[0].startswith(
            "PAY-FR-0002: status: superseded, but no rule in force names it under supersedes"))
        self.assertEqual(self.two({"supersedes": ["PAY-FR-0001"]}), ["PAY-FR-0001: supersedes: names itself"])
        self.assertEqual(self.two({"supersedes": ["PAY-FR-0404"]}),
                         ["PAY-FR-0001: supersedes: 'PAY-FR-0404' is not a rule or invariant of this product"])
        self.assertTrue(self.two({"supersedes": ["PAY-INV-001"]})[0].startswith("PAY-FR-0001: supersedes: PAY-INV-001 is an invariant"))

    def test_replacing_a_higher_authority_is_pointed_out_to_its_owner(self):
        rules = [rule(supersedes=["PAY-FR-0002"]), rule(id="PAY-FR-0002", authority="regulation")]
        files = repo(**{FEATURE: feature(rules=rules)})
        self.assertEqual(missing(files), [])
        self.assertIn("PAY-FR-0001: supersedes: PAY-FR-0002 has the higher authority (regulation over product-default); "
                      "its owner decides whether it can be replaced", notes(files))

    def test_a_rule_relies_on_what_is_in_force_and_links_do_not_circle(self):
        self.assertEqual(self.two({"dependsOn": ["PAY-FR-0002", "PAY-INV-001"]}), [])
        self.assertEqual(self.two({"dependsOn": ["PAY-FR-0002"]}, {"status": "retired"}),
                         ["PAY-FR-0001: dependsOn: PAY-FR-0002 is retired; depend on the rule that is in force"])
        self.assertEqual(self.two({"dependsOn": ["PAY-FR-0002"]}, {"dependsOn": ["PAY-FR-0001"]}),
                         ["PAY-FR-0001: a circle of links: PAY-FR-0001 -> PAY-FR-0002 -> PAY-FR-0001",
                          "PAY-FR-0002: a circle of links: PAY-FR-0002 -> PAY-FR-0001 -> PAY-FR-0002"])

    def test_a_merge_request_is_held_to_what_it_breaks_in_files_it_does_not_touch(self):
        # The other feature's rule relies on a rule of this one; this merge request retires it.
        files = repo(**{
            FEATURE: feature(rules=[rule(status="retired")]),
            OTHER: feature(fid="PAY-F-01.02", stories=[("PAY-US-01.02.01", 57, ["PAY-AT-0002"])],
                           rules=[rule(id="PAY-FR-0002", partOf="PAY-F-01.02", validatedBy=["PAY-AT-0002"],
                                       dependsOn=["PAY-FR-0001"])])})
        judged = {path: lines for path, lines, _ in judge(files, changed=[FEATURE])[0]}
        self.assertEqual(judged[OTHER], ["(not changed here, but this merge request breaks it) PAY-FR-0002: dependsOn: "
                                         "PAY-FR-0001 is retired; depend on the rule that is in force"])
        # A feature file is deleted while another still names its acceptance test.
        files = repo(**{OTHER: feature(fid="PAY-F-01.02", stories=[("PAY-US-01.02.01", 57, ["PAY-AT-0002"])],
                                       rules=[rule(id="PAY-FR-0002", partOf="PAY-F-01.02", validatedBy=["PAY-AT-0001"])])})
        judged, old = judge(files, changed=[], deleted={FEATURE})
        self.assertEqual(judged[0][1], ["(not changed here, but this merge request breaks it) PAY-FR-0002: validatedBy: "
                                        "no specification defines the acceptance test PAY-AT-0001"])
        judged, old = judge(files, changed=[])                       # the same hole, older than this merge request
        self.assertEqual((judged, old), ([], [(OTHER, 1)]))
        lines = []
        self.assertEqual(K.report(judged, old, lines.append), 0)
        self.assertIn(f"note  {OTHER} is already in the repository with 1 thing(s) missing; "
                      "it is judged when a merge request changes it", lines)


class CustomerDeltas(unittest.TestCase):
    def delta(self, product_rule, **changes):
        head = {"id": "PAY-DELTA-01", "title": "Limits for bank-a", "type": "delta", "status": "proposed",
                "decisionOwner": "leads", "customer": "bank-a", "release": "1.0", "delta": changes}
        files = repo(**{FEATURE: feature(rules=[product_rule]), DELTA: page(head, "# Limits\n")})
        return missing(files, DELTA, changed=[DELTA])

    def test_a_delta_changes_only_what_a_rule_lets_vary(self):
        varies = {"setting": "debit.answer_seconds", "bounds": "10 to 120"}
        self.assertEqual(self.delta(rule(variesBy=varies), modifies=["PAY-FR-0001"], adds=["a limit per branch"]), [])
        self.assertEqual(self.delta(rule(), modifies=["PAY-FR-0001"]),
                         ["delta.modifies: PAY-FR-0001 names nothing a customer may vary (no variesBy). Its owner (security) "
                          "decides whether it may, and adds the bounds to the rule first"])
        self.assertEqual(self.delta(rule(), removes=["PAY-FR-0001"]), [])            # a customer may do without a default
        self.assertEqual(self.delta(rule(authority="regulation"), removes=["PAY-FR-0001"]),
                         ["delta.removes: the authority of PAY-FR-0001 is regulation; a customer cannot do without it. "
                          "Raise it with its owner (security)"])
        self.assertEqual(self.delta(rule(), modifies=["PAY-INV-001"]),
                         ["delta.modifies: PAY-INV-001 is an invariant; no customer's delta may modify it. "
                          "Raise it with its owner (architects)"])
        self.assertEqual(self.delta(rule(status="retired", variesBy=varies), modifies=["PAY-FR-0001"]),
                         ["delta.modifies: PAY-FR-0001 is retired; a delta refers to the rule in force"])
        self.assertEqual(self.delta(rule(), replaces=["PAY-FR-0001"]),
                         ["delta: what it does to the product's rules: adds, modifies or removes (a list of each)",
                          "delta: only adds, modifies and removes are understood, not replaces"])

    def test_a_delta_names_its_customer_and_release_and_lives_with_the_customer(self):
        head = {"id": "PAY-DELTA-01", "title": "Limits", "type": "delta", "status": "proposed", "decisionOwner": "leads",
                "delta": {"adds": ["x"]}}
        found = missing(repo(**{DELTA: page(head)}), DELTA)
        self.assertEqual([line.split(":")[0] for line in found], ["customer", "release"])
        wrong = "docs/specs/PAY-EP-01/PAY-DELTA-01.md"
        self.assertIn("type: a delta lives in customer/specs/deltas/ of the customer's repository, and only deltas do",
                      missing(repo(**{wrong: page({**head, "customer": "bank-a", "release": "1.0"})}), wrong))


class TheGuideAndTheJob(unittest.TestCase):
    ENV = {"CI_API_V4_URL": "https://gitlab.test/api/v4", "CI_JOB_TOKEN": "job", "MATRIX_GATE_TOKEN": "gate"}

    def test_the_example_in_the_skeletons_guide_passes_the_check_it_describes(self):
        guide = (SKELETON / "docs/specs/README.md").read_text()
        example = re.search(r"````markdown\n(.*?)````", guide, re.S).group(1)
        files = repo(**{FEATURE: example})
        self.assertEqual(missing(files), [])
        self.assertEqual(notes(files), ["PAY-FR-0001: variesBy: the rule's authority is product-invariant, and it varies by "
                                        "debit.answer_seconds. Say in the statement what is fixed and what may vary; its owner decides"])
        for word in (*K.FILE_FACTS, *K.FEATURE_FACTS, *K.RULE_FACTS, *K.RULE_OPTIONAL, *K.AUTHORITIES, *K.STATUSES,
                     "work_item", "work-items.yaml", "customer/specs/deltas/", "modifies", "NEEDS CLARIFICATION D-"):
            self.assertIn(word, guide, word)
        # Nothing in the skeleton is judged as a specification until a real one is added.
        self.assertEqual(K.check_all(K.read_files(SKELETON), set(), lambda p: False, {}), ([], []))
        self.assertRegex((SKELETON / "docs/decisions.md").read_text(), r"\| # \|")

    def test_the_handbook_people_read_says_what_the_check_enforces(self):
        handbook = (REPO / "nextcloud/content/common/Handbook/Writing specifications.md").read_text()
        example = re.search(r"````markdown\n(.*?)````", handbook, re.S).group(1)
        self.assertEqual(missing(repo(**{FEATURE: example})), [])
        for word in (*K.AUTHORITIES, "decisionOwner", "validatedBy", "variesBy", "supersedes", "conflictsWith",
                     "NEEDS CLARIFICATION D-", "modifies", "removes"):
            self.assertIn(word, handbook, word)
        self.assertIn("### Ready for implementation", handbook)
        self.assertEqual(len(re.findall(r"^\| \d+ \|", handbook, re.M)), 13)        # the checklist, numbered
        self.assertIn("## Ready for implementation", (SKELETON / "docs/specs/README.md").read_text())
        template = (REPO / "nextcloud/content/common/Templates/Feature specification.md").read_text()
        for word in (*K.FILE_FACTS, *K.FEATURE_FACTS, *K.RULE_FACTS, "work_item", "GIVEN", "WHEN", "THEN"):
            self.assertIn(word, template, word)

    def test_the_changed_files_come_from_gitlab_and_the_job_reads_the_checkout(self):
        calls = []

        def get(base, path, header, ctx):
            calls.append((path.split("?")[0], header[0]))
            if path == "/job":
                return {"pipeline": {"project_id": 7, "ref": "refs/merge-requests/12/head", "sha": "abc"}}
            return [{"new_path": FEATURE}, {"new_path": OTHER, "old_path": OTHER, "deleted_file": True},
                    {"new_path": "src/Main.java"}]

        self.assertEqual(K.changed_paths(self.ENV, get), ({FEATURE, "src/Main.java"}, {OTHER}))
        self.assertEqual(calls, [("/job", "JOB-TOKEN"), ("/projects/7/merge_requests/12/diffs", "PRIVATE-TOKEN")])
        original, K.changed_paths = K.changed_paths, lambda env: ({FEATURE, "src/Main.java"}, set())
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root_dir = Path(tmp)
                for path, text in repo(**{FEATURE: feature()}).items():
                    (root_dir / path).parent.mkdir(parents=True, exist_ok=True)
                    (root_dir / path).write_text(text)
                lines = []
                self.assertEqual(K.main({**self.ENV, "MATRIX_TEAMS": json.dumps(TEAMS)}, root_dir, lines.append), 0)
                self.assertIn(f"PASS  {FEATURE}", lines)
                (root_dir / FEATURE).write_text(feature(rules=[rule(decisionOwner=None)]))
                lines = []
                self.assertEqual(K.main({**self.ENV, "MATRIX_TEAMS": json.dumps(TEAMS)}, root_dir, lines.append), 1)
                text = "\n".join(lines)
                self.assertIn(f"FAIL  {FEATURE}", text)
                self.assertIn("      missing  PAY-FR-0001: decisionOwner: who decides", text)
                self.assertIn("1 thing(s) missing or wrong in 1 file(s).", text)
        finally:
            K.changed_paths = original
        lines = []
        self.assertEqual(K.report([], [], lines.append), 0)
        self.assertEqual(lines[0], "No specification is added, changed or broken by this merge request.")

    def test_outside_a_merge_request_or_without_the_token_it_says_why(self):
        with self.assertRaises(SystemExit) as stop:
            K.changed_paths({"CI_API_V4_URL": "x", "CI_JOB_TOKEN": "job"})
        self.assertIn("MATRIX_GATE_TOKEN is missing", str(stop.exception))
        with self.assertRaises(SystemExit) as stop:
            K.changed_paths(self.ENV, lambda base, path, header, ctx: {"pipeline": {"project_id": 7, "ref": "main", "sha": "a"}})
        self.assertIn("not for a merge request", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
