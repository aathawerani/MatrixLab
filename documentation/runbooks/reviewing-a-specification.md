# Runbook: reviewing a specification before it is proposed

Every rule that is added or changed is challenged by two reviewers before its owner accepts
it, and what they found is recorded beside the specification. Where the platform file says
`policy.review_record: true`, the pipeline refuses a merge request whose changed rules have no
complete record.

The reviews are done outside the pipeline, today by two different models, started by hand.
The pipeline checks that the record is there and complete. **It cannot check that a review
was good**: two reviewers who both write "nothing found" pass. The record makes the review
visible and names who decided; the quality is for the rule's owner to judge.

Sections 3 and 4 are briefs to hand, as they stand, to the two reviewers.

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
> Do not rewrite the rules and do not propose wording. Finding nothing is an acceptable
> result: then return an empty list.
>
> Return exactly this, and nothing else:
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
> Do not rewrite the rules and do not propose wording. Finding nothing is an acceptable
> result: then return an empty list.
>
> Return exactly this, and nothing else:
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
| `decision` | `changed` (the rule was changed because of it) or `dismissed` |
| `decidedBy` | Who decided: a member of the team that owns the rule, or the person who does. While a rule's owner is `unassigned`, an architect |
| `note` | What was changed, or why the finding is dismissed |

A rule that was changed because of a finding is a changed rule. If the change is more than
the finding asked for, it is reviewed again; the new entry says so.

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

## 6. What the pipeline checks

Only for rules and invariants that the merge request adds or changes (their statement, or
what a customer may vary). A rule nobody touched needs no record, so the specifications
already in a repository are not held up; a change of owner or status is not a change to the
rule. A customer's delta is not covered yet.

| Checked | Refused when |
|---|---|
| Every added or changed rule is listed under `covers` of an entry that this merge request adds | A rule is not covered, or only by an entry that was already there |
| Two reviewers with different names | One, or the same name twice |
| One reviewer has the brief `gaps`, one `contradictions` | A brief is missing or is something else |
| Every finding has `rule` (one the review covers), `situation`, `decision`, `decidedBy`, `note` | Any is missing; `decision` is not `changed` or `dismissed` |
| `decidedBy` may decide for that rule | It is somebody outside the owning team, or an agent |
| The file has no other fields | A field that is not part of the form |

An entry that was approved earlier is not judged again.

## 7. Switching it on

`policy.review_record: true` in the platform file, then apply GitLab's configuration. From
that moment every merge request that adds or changes a rule needs its record. Tell the people
who write specifications before switching it on, and give them this runbook: the first merge
request after the switch is otherwise refused for a reason nobody was told about.

## 8. Where this comes from

The two reviewers with separate briefs, and the adversaries that try to break a result after
it is built, are from PDD Kit (Proof-Driven Development Kit, a research prototype from
Microsoft Research and GitHub Next, MIT licence, `github.com/githubnext/pdd-kit`, read at
commit `b5f39dd`). There the reviewers are sub-agents of one coding agent and their result is
not kept. Here they are run by hand, may be two different models, and their findings and the
owner's decisions are recorded with the specification and checked by the pipeline. Reviewing
a result after code exists (the adversaries) is not built.
