# Runbook: writing a product's glossary

How the glossary of a product is written, by a person or by a model, and how it is kept. The
glossary is one file in the product's repository, `docs/specs/glossary.yaml`. What the
pipeline does with it is in `gitlab/README.md`; the form is in the product's own
`docs/specs/README.md`, "The glossary".

Section 6 is a brief that can be handed, as it stands, to whoever writes the glossary.

## 1. What the glossary is for

Two rules can be compared only when they use the same word for the same thing. A product
whose specifications say "held", "parked" and "pending" for one state, or "rejected" for two
different things, cannot be checked for contradictions by a person or by a model.

The glossary gives each term **one meaning** and lists the **words to avoid** for it. It is
read by the people who write and approve specifications, by whichever model drafts them, by
coding agents (`AGENTS.md`), and by the `spec-review` job, which gives the model the meaning
of each term two rules use before it compares them.

Measured on the lab on 28 December 2026 with `qwen3.5:4b`: on 22 pairs of rules with a known
answer, the model raised 2 false alarms without a glossary and 1 with a glossary of four
terms, and missed no contradiction either way. The false alarm that went away was the model
reading "rejected" as a kind of "no answer"; the definition says a rejection is an answer.
Those four definitions were written knowing which pairs had failed, so this shows that the
mechanism works, not how much any glossary will help.

It is not a dictionary of the business. A term belongs in it when a rule depends on its exact
meaning.

## 2. The file

```yaml
terms:
  - term: held debit
    means: A debit that got no answer from the partner in time and waits for reconciliation. It has not been sent again.
    avoid: [pending debit, stuck debit]
    see: [no answer, reconciliation]
  - term: no answer
    means: The partner sent nothing at all before the time limit passed. A rejection is an answer, not the lack of one.
    avoid: [timeout]
  - term: reconciliation
    means: Comparing our records with the partner's at the end of the day, and settling each difference.
```

| Field | What it holds |
|---|---|
| `term` | The word or phrase to use. Lower case unless it is a name |
| `means` | What it means in this product, in one or two sentences |
| `avoid` | Other words for the same thing. Optional |
| `see` | Related terms of this glossary. Optional |

There are no other fields. The pipeline refuses a glossary in which:

- a term is defined twice (spelling, case and spacing do not make two terms);
- a term has no meaning;
- a word to avoid is itself a term;
- one word is to be avoided for two different terms;
- `see` names something that is not a term of the glossary.

A rule that uses a word to avoid is not refused. It gets a note in the job's log naming the
word and the term to use, and a person reads it: a word search cannot tell "client" the
customer from "client certificate".

## 3. Finding the terms

Work from the product's own texts, in this order: the rule statements, the invariants, the
acceptance tests, then the user stories. A term that only appears in prose around the rules
rarely needs an entry.

1. **List what the rules rely on.** States a thing can be in (held, rejected, settled), the
   things themselves (debit, transfer, mandate), who acts (partner, operations officer,
   customer), events (no answer, cut-off), and amounts and limits that have a name.
2. **Find the words that mean the same.** Wherever two or more words are used for one thing,
   that is one entry: one becomes the term, the others go under `avoid`.
3. **Find the words that mean two things.** Wherever one word is used for two different
   things, that is two entries with two different terms. Say in each meaning how it differs
   from the other. This is where contradictions hide, so it matters more than step 2.
4. **Leave out what nobody could confuse.** Thirty to eighty terms is a normal start for a
   product. A glossary nobody can read in one sitting is not read.

Choosing the term among several words: take the one a regulation, a scheme or a contract
uses, if any does; otherwise the one the rules use most; otherwise the one the business says
aloud.

## 4. Writing a meaning

- **Say what sets it apart from its neighbours.** "A rejection is an answer, not the lack of
  one" does more than a sentence that could describe both.
- **Say where it starts and ends**, when a rule could turn on it: from which moment a debit is
  "held", and what ends it.
- **A meaning obliges nobody.** No MUST, MUST NOT or MAY. What must happen to a held debit
  is a rule, with an owner and a test; what "held" means is the glossary's.
- **Do not define a word by itself**, and use another term of the glossary only if it is
  listed under `see`.
- **A term from a regulation, a scheme or a contract keeps the meaning it has there.** Say
  where it comes from in the meaning. Do not improve it.
- One or two sentences. If it needs more, it is probably two terms.

## 5. Choosing the words to avoid

A word under `avoid` produces a note on every rule that uses it, so each one should earn its
place:

- list a word when it was really used for the same thing, in the specifications or by people;
- do not list an ordinary word that has other honest uses ("pending", "client", "open") unless
  it is listed as a phrase that removes the doubt ("pending debit");
- a word that is itself a term cannot be avoided: if "timeout" is a thing of its own in this
  product, give it an entry and a meaning that says how it differs;
- a word can be avoided for one term only, so the note can say which term to use.

## 6. A brief for whoever writes the glossary

Hand this over together with the product's specifications (`docs/specs/`). It is written for
a model; a person can follow it as well.

> You are writing the glossary of a software product from its specifications. The glossary
> fixes one meaning for each term the rules depend on and lists the words to avoid for it.
>
> **Read** every rule statement, invariant and acceptance test first, then the user stories.
>
> **Find** (1) things, states, actors and events the rules rely on; (2) groups of words used
> for the same thing; (3) single words used for two different things. Give (3) the most care.
>
> **Write** one entry per term, in exactly this form and no other fields:
>
> ```yaml
> terms:
>   - term: <the word or phrase to use, lower case unless a name>
>     means: <one or two sentences: what it is, and what sets it apart from its neighbours>
>     avoid: [<other words really used for the same thing>]
>     see: [<related terms that are in this glossary>]
> ```
>
> **Hold to these rules.** A meaning contains no MUST, MUST NOT or MAY. A term from a
> regulation, a scheme or a contract keeps the meaning it has there, and the meaning says
> where it is from. No term twice. A word to avoid is never itself a term, and is listed
> under one term only. Do not list an ordinary word with other honest uses as a word to
> avoid; list the phrase. Every `see` names a term of this glossary. Sort the terms by
> alphabet. Thirty to eighty terms; leave out what nobody could confuse.
>
> **Do not decide the business's meaning silently.** Wherever you chose between two possible
> meanings, or between two words for the term, or split one word into two terms, list it
> after the file under "Decisions for the owner": the term, what you chose, what the other
> choice was, and which rules it affects (by ID).
>
> **Then list**, under "Rules that use a word to avoid": each rule ID, the word, and the term.
> Do not rewrite the rules; that is a separate change.
>
> **Return** the YAML file, then the two lists. Nothing else.

## 7. Bringing it into the repository

1. The glossary goes in by a merge request that adds `docs/specs/glossary.yaml`. It is under
   `docs/specs/`, so it needs the same approvals as a specification. A product starts without
   the file: it is not part of the skeleton.
2. Whoever owns the product's vocabulary reads the "Decisions for the owner" list and settles
   each one before approving. A model proposes a meaning; a person decides it.
3. `spec-checks` judges the glossary in that merge request and names anything wrong with it.
4. The rules that use a word to avoid are put right in later merge requests, feature by
   feature. Existing specifications are only judged when a merge request changes them, so
   nothing is flagged in bulk; the list from the brief is the worklist.

## 8. Keeping it

- **Add a term before a rule needs it**, in the same merge request or an earlier one.
- **Changing a meaning changes every rule that uses the term.** Treat it as a change to those
  rules: name them in the merge request, and their owners approve.
- **A term that is replaced** is not deleted and forgotten: its replacement gets an entry, and
  the old word moves under the replacement's `avoid`, so the rules that still use it are told.
- **A word that keeps producing notes that are not faults** was the wrong word to avoid. Take
  it out or replace it by a phrase.
- When the list has settled for a product, the note for a word to avoid can become a refusal
  (`documentation/backlog.md`).
