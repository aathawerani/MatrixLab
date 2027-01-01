# Architecture decision records

One file per decision, `<PRODUCT>-ADR-<number>-<short-name>.md` (`PAY-ADR-012-one-ledger.md`):
one running number for the product, no series. The ID, `PAY-ADR-012`, is what specifications
and other records cite; it is never changed and never reused.

Each record starts with its facts and then has four sections:

```yaml
---
id: PAY-ADR-012
title: One ledger for all channels
status: proposed            # proposed | accepted | superseded
date: 2026-03-02
decisionOwner: architects   # a team or a username
supersedes: []              # records this one replaces entirely
narrows: []                 # records this one limits; they still apply where it is silent
---
```

- **Context**: what forced a decision.
- **Decision**: what was decided, in one or two sentences.
- **Rejected**: what else was considered, and why not. This is the part people look for a
  year later; a record without it is not finished.
- **Consequences**: what becomes easier, what becomes harder, and which fitness function
  holds it (`docs/fitness/`).

A record is never edited to change its meaning; a new record supersedes or narrows it, and
`SUPERSEDED.md` in this folder lists every record that was superseded or narrowed and by
which. Read that list before following any record. Every record a row names is in this
folder; a row about something that was never written as a record here says so in these
words, "never a record", and is then not looked for.

**Every record that is cited is in this folder.** A rule's `origin` names a record of this
product that exists here. A decision inherited from an earlier design is written down as a
short record with its present status, not cited from memory. Another product's record is
never the origin of a rule here: write this product's own record of the decision and name
the other one in it as "see also".

A rule is built on only when its record is `accepted`.

Changes here need approval from the architects team.
