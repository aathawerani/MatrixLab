# Runbook: reviewing a specification before it is proposed

Every rule that is added or changed is challenged by two reviewers before its owner accepts
it, and what they found is recorded beside the specification. Where the platform file says
`policy.review_record: true`, the pipeline refuses a merge request whose changed rules have no
complete record.

The reviews are done outside the pipeline, today by two different models, started by hand.
The pipeline checks that the record is there and complete. **It cannot check that a review
was good**: two reviewers who both write "nothing found" pass. The record makes the review
visible and names who decided; the quality is for the rule's owner to judge.

Sections 3 and 4 are briefs to hand, as they stand, to the two reviewers. Section 6 is a brief
for whoever prepares the review and puts the record together, which is usually the model
that wrote the specifications.

The steps, and who does each:

| Step | Who | Section |
|---|---|---|
| Make one packet for each specification and each brief | The preparer | 2, 6 |
| Review one packet, in a chat that has seen nothing else | Each reviewer | 3, 4 |
| Put the two answers into a draft record and suggest a decision for each finding | The preparer | 6 |
| Decide every finding | The rule's decision owner, a person | 5 |
| Change the specifications as decided and make the record final | The preparer | 6 |
| Check that the record is complete | The pipeline | 7 |

## 1. Why two reviewers with different briefs

A specification can be complete in form and still be wrong in two different ways. It can
leave something out: a case nobody thought of, a word nobody defined. Or it can say
something that defeats itself: two rules that cannot both be obeyed, or a rule that can be
satisfied to the letter while its purpose is missed. One reviewer asked to find "problems"
finds the first kind and stops. So there are two briefs, **gaps** and **contradictions**.

The two reviewers must not see each other's findings, nor the author's reasoning: a reviewer
who has read the other's list agrees with it. Two different models are better than one model
asked twice, which shares its blind spots with itself.

A reviewer proposes; it decides nothing. Only the rule's decision owner changes a rule or
dismisses a finding.

## 2. What each reviewer is given

One **packet**: a single file that holds everything below, the brief first. One packet for
each specification and each brief, so a specification has two. A reviewer gets one packet in
a **new chat** and nothing else. A reviewer handed a whole folder, or several specifications
at once, writes an essay about all of them and not findings about each rule.

- the specification file under review, as it would be merged;
- the product's glossary (`docs/specs/glossary.yaml`), if there is one;
- the root specifications (the invariants hold for every feature);
- the rules the changed rules depend on, and other rules of the same feature;
- its brief (section 3 or 4), and nothing else: not the other reviewer's output, not the
  conversation in which the specification was written.

## 3. The brief for the first reviewer: gaps

> You are reviewing a product specification before it is accepted. Your brief is **gaps**:
> what the rules leave open. You are not asked whether the rules contradict each other;
> somebody else is.
>
> For each rule listed under "Rules to review", look for:
>
> - a situation the rule does not decide: a boundary value (exactly at a limit), an empty or
>   repeated input, something arriving late, twice or out of order, a restart in the middle;
> - a word the rule depends on that the glossary does not define, or uses differently;
> - an actor, a state or a time that is not named ("the system", "after a while");
> - a rule that no test could fail, because it does not say what must be observed;
> - an acceptance test that would pass although the rule was broken.
>
> **Report only what you can show.** Every finding names one rule by its ID and one concrete
> situation, in a sentence a tester could act on: who does what, with which values, and what
> the rule fails to say about it. No general advice, no style remarks, no praise.
>
> A finding about the specification as a whole, which no single rule could answer (what
> ends the feature's work, what must hold across its rules), names the specification's own
> ID in place of a rule's.
>
> Do not rewrite the rules and do not propose wording. Finding nothing is an acceptable
> result: then return an empty list.
>
> Return exactly this, and nothing else: no introduction, no summary, no table, no advice
> about the review itself. An answer in any other form cannot be used.
>
> ```yaml
> by: <your name or model>
> brief: gaps
> findings:
>   - rule: <ID>
>     situation: <one concrete situation>
> ```

## 4. The brief for the second reviewer: contradictions

> You are reviewing a product specification before it is accepted. Your brief is
> **contradictions**: what the rules say that cannot hold. You are not asked what they leave
> out; somebody else is.
>
> For each rule listed under "Rules to review", look for:
>
> - another rule or invariant that cannot be obeyed together with it in one situation. Read
>   the root specifications and the rules it depends on, not only its own file;
> - a way to satisfy the rule's words while defeating its purpose;
> - a rule that is always true or can never apply, and so obliges nobody;
> - a customer setting whose permitted range lets the rule break an invariant;
> - an acceptance test that contradicts the rule it is named for.
>
> Two rules contradict only if there is one situation in which obeying one forces breaking the
> other. A rule that adds a separate duty is not a contradiction; rules for scopes that never
> meet do not contradict. Use the glossary's meaning of every term.
>
> **Report only what you can show.** Every finding names one rule by its ID (the one under
> review) and one concrete situation, with the other rule's ID in it where there is one. No
> general advice, no style remarks, no praise.
>
> A finding about the specification as a whole, which no single rule could answer (two
> parts of the feature that cannot both happen, an ending no rule allows), names the
> specification's own ID in place of a rule's.
>
> Do not rewrite the rules and do not propose wording. Finding nothing is an acceptable
> result: then return an empty list.
>
> Return exactly this, and nothing else: no introduction, no summary, no table, no advice
> about the review itself. An answer in any other form cannot be used.
>
> ```yaml
> by: <your name or model>
> brief: contradictions
> findings:
>   - rule: <ID>
>     situation: <one concrete situation>
> ```

## 5. The record

The two answers are put together in `<specification>.review.yaml`, beside the specification
(`PAY-F-01.01.md` has `PAY-F-01.01.review.yaml`). One entry per review; earlier entries stay.

```yaml
reviews:
  - date: 2026-12-29
    covers: [PAY-FR-0001, PAY-FR-0002]
    reviewers:
      - by: claude
        brief: gaps
        findings:
          - rule: PAY-FR-0001
            situation: The partner answers one second after the time limit.
            decision: changed
            decidedBy: ari
            note: The rule now says a late answer is ignored.
      - by: chatgpt
        brief: contradictions
        findings: []
```

The reviewers write `by`, `brief`, and for each finding `rule` and `situation`. The rule's
**decision owner** then adds to every finding:

| Field | What it holds |
|---|---|
| `decision` | `changed` (the specification was changed because of it: the rule, its test, a setting, the text around it, the glossary or a root specification) or `dismissed` |
| `decidedBy` | Who decided: a member of the team that owns the rule, or the person who does. While a rule's owner is `unassigned`, an architect |
| `note` | What was changed, or why the finding is dismissed |

A rule that was changed because of a finding is a changed rule. If the change is more than
the finding asked for, it is reviewed again; the new entry says so. A change that reaches
into another file (a root invariant, a rule of another feature) changes a rule there, and that
file's record owes an entry for it.

A finding about the specification as a whole names the specification's own ID under `rule`,
and the file's decision owner decides it.

More than two reviewers may be listed. A third opinion (another model, a colleague) goes in as
a further reviewer with one of the two briefs, once its points are written as findings.

**A change of wording only.** A correction that alters no meaning (a typing mistake, a
comma, a term replaced by the glossary's term for the same thing) needs no reviewers:

```yaml
  - date: 2026-12-30
    covers: [PAY-FR-0001]
    kind: wording
    note: The words pending debit were replaced by the glossary's term, held debit.
```

Whether a change is wording only is the decision owner's call when approving. The pipeline
takes the record's word for it.

## 6. A brief for whoever prepares the review and puts the record together

Hand this to the preparer together with sections 2 to 5.

> You prepare the review of specifications and put its record together. You do not review
> and you do not decide: the reviewers find, the decision owner decides, and you keep their
> words apart from your own.
>
> **Before the review.** For each specification make two packets, one per brief, each a
> single file: the brief exactly as written, then "Rules to review" (the IDs of the rules and
> invariants that were added or changed), the specification, the glossary, the root
> specifications, and any rule in another file that these rules depend on. Make a record
> template with those IDs under `covers`. Say which files you left out and why. Tell the
> person to give each packet to a reviewer in a new chat, one packet per chat, and to use two
> different reviewers.
>
> **When the answers come back.** Check each one before using it:
>
> - It is in the form: `by`, `brief`, `findings`, and on each finding `rule` and `situation`.
>   An essay, a table or a list of general concerns is not an answer. Do not turn it into
>   findings yourself: that would make you the reviewer. Say that it cannot go into the
>   record, and ask for the same reviewer to return it in the form, or for the packet to be
>   run again. You may list its points for the decision owner, clearly apart from the record.
> - The two reviewers have different names. If both answers carry the same name, stop and
>   say so: one brief has to be run again by a different reviewer. Do not rename one.
> - Every finding names a rule the review covers (or the specification's own ID) and one
>   concrete situation. Report a finding that does not; do not repair it.
>
> **The draft record.** Copy the findings in exactly as returned: do not reword, merge, drop
> or reorder them, even where two say the same thing. Mark the file as a draft. Leave
> `decidedBy` as a placeholder that cannot be mistaken for a name.
>
> **Suggested decisions.** You may suggest a decision and a note for each finding, on a
> separate sheet: number the findings, and give for each the rule, the brief, what was found,
> your suggestion (`changed` or `dismissed`), what a change would touch (rule, test, setting,
> text, glossary, root specification), and the note you would write. Then:
>
> - say at the top that the suggestions are yours and decide nothing;
> - mark every finding whose answer is a choice of the business or of a regulation's
>   meaning, and put those first: they are the owner's to make, not yours to recommend past;
> - where two findings are one matter, say so and name both numbers;
> - where a suggestion would change a root specification or another feature's rule, say so;
> - never suggest `dismissed` because a finding is inconvenient. Dismiss only with a reason
>   that names a decision already made, or shows the situation cannot occur.
>
> **After the owner has decided.** Change the specifications as decided, in the same merge
> request as the record. Then write each note as what was done ("The rule now says ..."), not
> what would be done. `changed` is true only if the change is in that merge request. Put the
> owner's GitLab username under `decidedBy`, as the platform's team list writes it; never
> your own name or a reviewer's. If a change went further than its finding asked, list the
> rule for a second review.
>
> **Report** in this order: what blocks the record from being merged, what you need from the
> owner, then the counts. Do not change a specification before the owner has decided.

## 7. How much to review, and in what order

A review produces a great deal. The first one done this way, on one group of nine related
specifications with 45 rules, returned 98 findings, about two a rule, and nearly all of them
named a real situation the rules did not settle. Every finding needs a person's decision.

- **Only added and changed rules need a review.** Specifications that are already in the
  repository are not held up, and nothing obliges anybody to review them all. Reviewing what
  exists is a choice, to be made where it pays.
- **Start where a mistake costs most:** money that moves, limits a regulator sets, who may see
  what. Leave screens and reports for later, or for when they change.
- **Review a group of related specifications together**, one packet each, in the same week.
  Many findings are the same matter seen from two files, and are decided once.
- **Decide before reviewing more.** Go through one group's findings before the next group is
  sent out; the decisions change the rules the next reviewer reads.
- **Expect fewer findings the second time.** A group that was just rewritten is at its worst.

## 8. What the pipeline checks

Only for rules and invariants that the merge request adds or changes (their statement, or
what a customer may vary). A rule nobody touched needs no record, so the specifications
already in a repository are not held up; a change of owner or status is not a change to the
rule. A customer's delta is not covered yet.

| Checked | Refused when |
|---|---|
| Every added or changed rule is listed under `covers` of an entry that this merge request adds | A rule is not covered, or only by an entry that was already there |
| Two reviewers with different names | One, or the same name twice |
| One reviewer has the brief `gaps`, one `contradictions` | A brief is missing or is something else |
| Every finding has `rule` (one the review covers, or the specification's own ID), `situation`, `decision`, `decidedBy`, `note` | Any is missing; `decision` is not `changed` or `dismissed` |
| `decidedBy` may decide for that rule | It is somebody outside the owning team, or an agent |
| The file has no other fields | A field that is not part of the form |

An entry that was approved earlier is not judged again.

## 9. Switching it on

`policy.review_record: true` in the platform file, then apply GitLab's configuration. From
that moment every merge request that adds or changes a rule needs its record. Tell the people
who write specifications before switching it on, and give them this runbook: the first merge
request after the switch is otherwise refused for a reason nobody was told about.

## 10. Where this comes from

The two reviewers with separate briefs, and the adversaries that try to break a result after
it is built, are from PDD Kit (Proof-Driven Development Kit, a research prototype from
Microsoft Research and GitHub Next, MIT licence, `github.com/githubnext/pdd-kit`, read at
commit `b5f39dd`). There the reviewers are sub-agents of one coding agent and their result is
not kept. Here they are run by hand, may be two different models, and their findings and the
owner's decisions are recorded with the specification and checked by the pipeline. Reviewing
a result after code exists (the adversaries) is not built.
