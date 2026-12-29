# Runbook: reviewing a specification before it is proposed

Every rule that is added or changed is challenged by two reviewers before its owner accepts
it, and what they found is recorded beside the specification. Where the platform file says
`policy.review_record: true`, the pipeline refuses a merge request whose changed rules have no
complete record.

The reviews are done outside the pipeline, by two different models. The pipeline checks that
the record is there and complete. **It cannot check that a review was good**: two reviewers
who both write "nothing found" pass. The record makes the review visible and names who
decided; the quality is for the rule's owner to judge.

## If you were sent here to do a review

Somebody attached a review pack and asked you to do "the gaps part" or "the contradictions
part" as this runbook says. That is the whole instruction; you have what you need.

- **The gaps part** is section 3. **The contradictions part** is section 4. The pack holds
  the same text as `GAPS.md` and `CONTRADICTIONS.md`. Do the one you were asked for and
  leave the other; somebody else does it.
- What to review is listed in the pack's `REVIEW.md`; the files are under `specs/`, and
  `context/` is to be read first.
- Start at once and ask no questions. A pack may hold a whole product. That is intended:
  if you cannot start other agents you work through it in rounds, as the brief says, and
  the person types "continue" until nothing is left under `notReviewed`.
- If the brief in the pack and the brief in this runbook differ, this runbook is right.
- Return only the answer file the brief describes, as a file to download. No introduction,
  no summary, no essay.
- The brief is complete. You need no longer prompt than the one line you were given, and
  you should not ask for one.
- If more than one pack is attached, review each by itself, one after the other, and
  return one answer file for each, with the pack's name in the file's name. Do not compare
  the packs with each other.
- The rest of this runbook is for the person who decides and the model that prepares the
  records. It is not your work.

## In short: three things to do by hand

Everything to be reviewed travels as **one pack**, a single zip. A review is one step: give
the pack to a model and say which part.

| Step | What the person does | What comes back |
|---|---|---|
| 1 | Asks the chat that wrote the specifications: "Make the review pack for PAY-EP-01, as the review runbook says" | `review-pack-PAY-EP-01.zip` |
| 2 | Opens a new chat with one model, attaches the pack, asks for the gaps part | `gaps.answer.yaml` |
| 3 | Opens a new chat with a **different** model, attaches the same pack, asks for the contradictions part | `contradictions.answer.yaml` |
| 4 | Gives both answers back to the chat that made the pack | A draft record for each specification, and one sheet of suggested decisions |

What to type in steps 2 and 3, with "gaps" or "contradictions":

```text
Read the specification review instructions in the MatrixLab repository, https://github.com/aathawerani/MatrixLab/blob/main/documentation/runbooks/reviewing-a-specification.md, and do the contradictions part on the attached pack.
```

A model that cannot open the address is given the line without it: "Do the contradictions
part on the attached pack, as CONTRADICTIONS.md in it says."

Then the decision owner decides the findings (section 5), the specifications are changed, and
the records go into the merge request with them.

Sections 3 and 4 are the two briefs; they go into the pack as they stand. Section 6 is the
brief for whoever makes the pack and puts the records together.

## Settled, so nobody has to ask

An agent given this runbook starts work. It does not ask the owner any of the following.

| Question | Answer |
|---|---|
| Is a review needed at all? | Only for rules a merge request adds or changes. For specifications already merged and unchanged it is the owner's choice; if the owner asked for a pack, make it |
| How much goes into one pack? | What the owner named. For a product's first specifications that is the whole product, one pack (section 7). For a later change, the specifications the change touches |
| What counts as two different reviewers? | Two different models. Two models of one maker count; two makers are better. The same model twice does not count, whatever names are written. `by` is the model's real name and version |
| Which chat may review? | A new one, given the pack and told which part ("In short"). Never the chat that wrote the specifications, and never one chat for both briefs |
| May a reviewer split the work? | Yes, and for a whole product it must. A reviewer that can start other agents gives each one epic's folder, and returns one answer |
| Must a reviewer be able to start other agents? | No. One that can does a pack in one step. One that cannot works through it in rounds: it returns the answer so far with the rest under `notReviewed`, the person types "continue", and it goes on in the same chat until that list is empty |
| What is the least a round must do? | One whole folder of `specs/` (one epic). A round that reviewed one specification of a large pack is told "continue" like any other |
| What becomes of an earlier review when the same rules are reviewed again? | If it counted as a review, its entry stays in the record and the new one is added. If it did not (one chat for both briefs, the same model twice), it is set aside: its findings are not entered, and the preparer keeps the file in case the owner asks |
| What does `changed` mean? | The specification was changed because of the finding: the rule, its test, a setting, the text around it, the glossary or a root specification |
| Who is `decidedBy`? | Ask the owner once for the GitLab username; until then a placeholder |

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

## 2. The pack

One zip, the same for both reviewers:

| In the pack | What it is |
|---|---|
| `GAPS.md` | Section 3, as it stands |
| `CONTRADICTIONS.md` | Section 4, as it stands |
| `REVIEW.md` | What to read first; then the specifications to review, and under each the IDs of the rules and invariants to review. The folders are in the order of what a mistake would cost: what holds everywhere, then money that moves and limits a regulator sets, then who may see and change what, and reports last. Also what was left out of the pack, and why |
| `specs/` | The specification files to review, as they would be merged, under their own names, one folder for each epic (`specs/PAY-EP-01/`). A root specification that holds invariants is reviewed, so it is here, under `specs/root/`, and not in `context/` |
| `context/` | Read, not reviewed: the glossary; the root specifications that hold no invariants; each epic's own page (`context/epics/PAY-EP-01.md`), because features cite its conditions; and the files holding rules that the reviewed rules name under `dependsOn` |

Every reviewer, and every agent a reviewer starts, reads `context/` and `specs/root/` before
anything else: the invariants hold for every feature, and a reader of one epic's folder
would otherwise never see them.

Nothing else goes in: not the other reviewer's answer, not the conversation in which the
specifications were written, not an earlier review.

## 3. The brief for the first reviewer: gaps

> You are reviewing product specifications before they are accepted. Your brief is **gaps**:
> what the rules leave open. You are not asked whether the rules contradict each other;
> somebody else is, from `CONTRADICTIONS.md`; leave that one.
>
> `REVIEW.md` lists the specifications to review, and for each the rules to review. The
> files are under `specs/`. Read `context/` first: the glossary and the root specifications
> hold for every one of them. So do the invariants in `specs/root/`: read that folder
> first too, whichever folder you then review.
>
> **Before you begin.** Unpack the whole zip with your file tools and list what `REVIEW.md`
> asks for: the specifications in its order, and the rule IDs under each. Judge a
> specification only from its own file, read in full: never from its file name, its title,
> an index, a summary or an earlier conversation. Do not ask for the pack to be split or
> sent in another form.
>
> For each rule listed in `REVIEW.md`, look for:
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
> Do not rewrite the rules and do not propose wording. Do not report what belongs to the
> other brief. Finding nothing in a specification is an acceptable result: then its list is
> empty. Do not make up a finding so that the review looks thorough, and do not stop after
> a sample or after the specifications that look most important.
>
> **Work through the specifications one at a time, in the order of `REVIEW.md`, and give
> each the same attention.** Read each file in full before writing about it. If the pack
> holds more than one folder under `specs/` and you can start other agents, give each agent
> one folder with this brief, `REVIEW.md`, `context/` and `specs/root/`, and collect their findings; an
> agent that has read one folder must not go on to the next. Do not sample, and do not
> write about the pack as a whole.
>
> **If you cannot start other agents, you do the same work yourself, in rounds.** The pack is
> large on purpose; its size is not a reason to stop or to ask. Keep the answer in a file,
> not in your head. For each specification in turn: open that one file, review its rules,
> add its findings to the answer file, then let the file go and open the next. Read
> `context/` and `specs/root/` once at the start, and again only where a rule points into it. Go on like this
> until you reach a real limit of the turn, and finish at least one whole folder of `specs/`
> before you hand anything back. Then return the answer file as it stands, with every
> specification you have not reached listed under `notReviewed`. When you are then told
> "continue", take up the first specification of that list, add to the same file, and
> return the whole file again: everything reviewed so far, and a shorter `notReviewed`.
> Never mark a specification reviewed that you did not read in full.
>
> **Before you hand back, check your own answer.** Every specification of `REVIEW.md` has
> an entry or is under `notReviewed`, in the order of `REVIEW.md`; one with nothing found
> has an entry with an empty list, which is not the same as not reviewed. Every rule listed
> was considered. Every `rule` is an ID listed for that specification, or the
> specification's own ID. The file is valid YAML. Nothing was lost when findings were put
> together. `notReviewed` is empty only if the whole pack is done.
>
> Start at once; ask no questions. Return one file, `gaps.answer.yaml`, as a file to
> download and not as text in the chat, with the pack's name in the file's name if you were
> given more than one pack. `by` is the model you really are; do not guess a version.
> Exactly in this form, and nothing else: no introduction, no summary, no table, no advice about the review
> itself. An answer in any other form cannot be used.
>
> ```yaml
> by: <your model and version>
> brief: gaps
> specifications:
>   - id: <specification ID>
>     findings:
>       - rule: <ID>
>         situation: <one concrete situation>
> notReviewed: []
> ```

## 4. The brief for the second reviewer: contradictions

> You are reviewing product specifications before they are accepted. Your brief is
> **contradictions**: what the rules say that cannot hold. You are not asked what they leave
> out; somebody else is, from `GAPS.md`; leave that one.
>
> `REVIEW.md` lists the specifications to review, and for each the rules to review. The
> files are under `specs/`. Read `context/` first: the glossary and the root specifications
> hold for every one of them. So do the invariants in `specs/root/`: read that folder
> first too, whichever folder you then review.
>
> **Before you begin.** Unpack the whole zip with your file tools and list what `REVIEW.md`
> asks for: the specifications in its order, and the rule IDs under each. Judge a
> specification only from its own file, read in full: never from its file name, its title,
> an index, a summary or an earlier conversation. Do not ask for the pack to be split or
> sent in another form.
>
> For each rule listed in `REVIEW.md`, look for:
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
> Do not rewrite the rules and do not propose wording. Do not report what belongs to the
> other brief. Finding nothing in a specification is an acceptable result: then its list is
> empty. Do not make up a finding so that the review looks thorough, and do not stop after
> a sample or after the specifications that look most important.
>
> **Work through the specifications one at a time, in the order of `REVIEW.md`, and give
> each the same attention.** Read each file in full before writing about it. If the pack
> holds more than one folder under `specs/` and you can start other agents, give each agent
> one folder with this brief, `REVIEW.md`, `context/` and `specs/root/`, and collect their findings; an
> agent that has read one folder must not go on to the next. Do not sample, and do not
> write about the pack as a whole.
>
> **If you cannot start other agents, you do the same work yourself, in rounds.** The pack is
> large on purpose; its size is not a reason to stop or to ask. Keep the answer in a file,
> not in your head. For each specification in turn: open that one file, review its rules,
> add its findings to the answer file, then let the file go and open the next. Read
> `context/` and `specs/root/` once at the start, and again only where a rule points into it. Go on like this
> until you reach a real limit of the turn, and finish at least one whole folder of `specs/`
> before you hand anything back. Then return the answer file as it stands, with every
> specification you have not reached listed under `notReviewed`. When you are then told
> "continue", take up the first specification of that list, add to the same file, and
> return the whole file again: everything reviewed so far, and a shorter `notReviewed`.
> Never mark a specification reviewed that you did not read in full.
>
> **Before you hand back, check your own answer.** Every specification of `REVIEW.md` has
> an entry or is under `notReviewed`, in the order of `REVIEW.md`; one with nothing found
> has an entry with an empty list, which is not the same as not reviewed. Every rule listed
> was considered. Every `rule` is an ID listed for that specification, or the
> specification's own ID. The file is valid YAML. Nothing was lost when findings were put
> together. `notReviewed` is empty only if the whole pack is done.
>
> Start at once; ask no questions. Return one file, `contradictions.answer.yaml`, as a file to
> download and not as text in the chat, with the pack's name in the file's name if you were
> given more than one pack. `by` is the model you really are; do not guess a version.
> Exactly in this form, and nothing else: no introduction, no summary, no table, no advice about the review
> itself. An answer in any other form cannot be used.
>
> ```yaml
> by: <your model and version>
> brief: contradictions
> specifications:
>   - id: <specification ID>
>     findings:
>       - rule: <ID>
>         situation: <one concrete situation>
> notReviewed: []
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
> **Making the pack.** Make one zip as section 2 describes, for the specifications the
> owner named: the whole product the first time, one folder for each epic. Put each
> specification in once and the glossary and root specifications once; a pack that repeats
> them beside every specification is several times too big to read. Copy sections 3 and 4 into `GAPS.md` and `CONTRADICTIONS.md` word for word.
> In `REVIEW.md` list each specification and the IDs of its rules and invariants that are
> added or changed (all of them, for a specification not merged yet). Put the glossary and
> the root specifications into `context/` once. Hand over the zip and what to type, as "In short" gives
> it: one new chat for each part, a different model for each. Do not review the pack
> yourself, in this chat or through agents you start: you wrote what is being reviewed.
>
> **When the answers come back.** Check each one before using it:
>
> - It is in the form: `by`, `brief`, `specifications` (each with `id` and `findings`, each
>   finding with `rule` and `situation`) and `notReviewed`.
>   An essay, a table or a list of general concerns is not an answer. Do not turn it into
>   findings yourself: that would make you the reviewer. Say that it cannot go into the
>   record, and ask for the same reviewer to return it in the form, or for the pack to be
>   run again. You may list its points for the decision owner, clearly apart from the record.
> - The two reviewers have different names. If both answers carry the same name, stop and
>   say so: one brief has to be run again by a different reviewer. Do not rename one.
> - An answer that came in rounds is the last file returned. If the rounds came as separate
>   files, join them: a specification counts as reviewed from the round that answered it.
> - Every specification of the pack is either answered or listed under `notReviewed`. Make
>   no record for one that was not reviewed by both; say which are missing.
> - Every finding names a rule the review covers (or the specification's own ID) and one
>   concrete situation. Report a finding that does not; do not repair it.
>
> **The sheet of suggestions** for a whole product is one sheet for each epic, the epics
> ordered by what a mistake would cost.
>
> **The draft record.** One record for each specification, as section 5 shows, with that
> specification's findings from each answer under its reviewer. Copy the findings in exactly as returned: do not reword, merge, drop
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

## 7. A product's first specifications, and changes afterwards

**The first time, the whole product is reviewed in one pack.** Its roadmap and its
specifications are written together and proposed together, so they are reviewed together:
one pack, two reviews, two steps by hand. Afterwards a pack holds only what a change touches.

What that asks of a reviewer, measured on two real products on 29 December 2026:

| | Specifications | Rules | Text to read, once | Largest epic |
|---|---|---|---|---|
| One product | 143 | 963 | about 420,000 tokens | about 47,000 tokens |
| Another | 59 | 473 | about 160,000 tokens | about 41,000 tokens |

No model reads a whole product of that size in one go and still reads the last file as
well as the first. So the brief tells a reviewer to take one specification at a time and
keep its answer in a file:

- **A reviewer that can start other agents does a whole product in one step.** Every epic
  is read by an agent that has read nothing else. Seen on 29 December 2026: both products
  above, every specification answered, about 1.5 findings a rule.
- **A reviewer that cannot does it in rounds.** It reviews what one turn allows, returns
  the answer so far, and goes on when told "continue". The review is the same; only the
  number of times the person types "continue" differs, and that depends on the model. Seen
  the same day: a chat model without agents answered both products, every specification,
  in three prompts. Its first try, under a brief that let it stop at once, was one
  specification. Its second, in rounds, returned 17 findings. Its third, given a long prompt
  that added an inventory of the pack before the review and a check of its own answer
  after, returned 78. Those additions are now part of both briefs.

The preparer takes the last file a reviewer returned, which holds every round.

What to expect back: the one epic reviewed so far (nine specifications, 45 rules) returned
98 findings, about two a rule, nearly all naming a real situation the rules did not settle.
A product of a thousand rules may return two thousand. Every finding needs a person's
decision, and that, not the reviewing, is the long part:

- **Decide epic by epic**, starting where a mistake costs most: money that moves, limits a
  regulator sets, who may see what. The sheet of suggestions is ordered that way.
- **Merge epic by epic.** An epic whose findings are decided is changed and proposed with
  its records; the others wait. Nothing obliges the whole product to be decided at once.
- **A decision can make later findings stale.** Changing a root invariant or a glossary term
  answers, or reopens, findings in other epics. The preparer marks those on the sheet; a
  rule changed by more than its finding asked is reviewed again, in a small pack.
- **Later changes are small.** The pack then holds the specifications the change touches,
  and `REVIEW.md` lists only the rules added or changed.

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
not kept. Here they may be two different models, and their findings and the
owner's decisions are recorded with the specification and checked by the pipeline. Reviewing
a result after code exists (the adversaries) is not built.
