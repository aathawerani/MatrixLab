# Runbook: writing a product's first roadmap and specifications

How a product's roadmap, specifications and glossary are written by a model, checked by the
model itself, reviewed, and handed over ready to go in. It is written so that the second
product takes fewer steps than the first.

This runbook covers the writing. Bringing the result into OpenProject and GitLab is
`roadmap-and-specifications.md`; the glossary's own rules are `product-glossary.md`; the
review is `reviewing-a-specification.md`.

## 1. What the person does

| Step | What you do | What comes back |
|---|---|---|
| 1 | Open a chat with the model that will write. Attach the source material. Type the line below | Questions about the inputs, once, if any are missing |
| 2 | Answer them | One zip: the roadmap file, the specifications, the glossary, the open decisions, the check's result (nothing missing) and the review pack |
| 3 | Two reviews, each one step (`reviewing-a-specification.md`, "In short") | `gaps.answer.yaml`, `contradictions.answer.yaml` |
| 4 | Give both answers back to the writing chat | Draft records and a sheet of suggested decisions for each epic |
| 5 | Decide the findings, epic by epic, and give the decisions back | The changed specifications and the final records |
| 6 | Load the roadmap (`roadmap-and-specifications.md`, steps 1 to 4) and give the writing chat the index it writes, `work-items.yaml` | The specifications with their work package numbers filled in, checked again |
| 7 | Propose the specifications in GitLab | The pipeline finds nothing missing |

The line for step 1:

> Read `documentation/runbooks/starting-a-products-specifications.md` in the repository
> `github.com/aathawerani/MatrixLab` and do what section 3 says. Product: `<short name>`,
> ID prefix `<PREFIX>`. The source material is attached.

Steps 5 and 6 may come in either order. A later change to the product is the same path with
a small delivery: only the files the change touches (section 5).

## 2. What the writing model needs

From this repository, and nothing else from it:

| File | What it gives |
|---|---|
| `gitlab/skeleton/docs/specs/README.md` | The form of every specification: levels, identifiers, the facts on a file and on a rule, "Ready for implementation", the glossary, the review record |
| `documentation/runbooks/roadmap-and-specifications.md`, "What a roadmap file must look like" | The rules for the roadmap file |
| `openproject/roadmap.example.json` | A complete small roadmap file |
| `documentation/runbooks/product-glossary.md`, section 6 | The brief for the glossary |
| `documentation/runbooks/reviewing-a-specification.md`, sections 2 and 6 | The review pack and the records |
| `gitlab/policy/spec_check.py` | The check the pipeline runs, to run before handing over. Needs Python 3 and PyYAML |
| `gitlab/skeleton/AGENTS.md` | What every product's repository starts with: the platform's rules, and under "Where things live" the layout of a repository and how a module's folder is named |
| `gitlab/skeleton/docs/adr/README.md`, `gitlab/skeleton/docs/fitness/README.md` | The form of a decision record and of a fitness function, and when each is needed |

A model that cannot fetch them asks the person for these files once.

The last two rows are there because a delivery is more than specifications. The first
products were delivered as a pack of `docs/` written from memory of the form, and lacked
what the form says beside the specifications: the decision records that rules cite, the
module table with the folders code goes into, the fitness functions, a README. Work from
these files, one by one, and add to what a repository starts with; do not replace it.

From the person: the source material; the product's short name and ID prefix; the releases
and what belongs in the first one; the teams that own decisions, if they are known.

## 3. The brief for the writing model

> You write a product's roadmap, specifications and glossary from the material you are given.
> Read the files of section 2 first; they are the form, and the form is checked by a
> program, not by taste.
>
> **Ask once, then work.** If the product's short name, its ID prefix, the releases or the
> source material is missing, ask for all of them in one message. Ask nothing that those
> files or this brief answer. Everything else you are unsure of is an open point (below),
> not a question.
>
> **The order.**
>
> 1. The root specifications: what the product is and is not, its structure, and the
>    invariants. Features name the invariants they depend on, so these come first. Two
>    things are always among them ("What the root specifications always hold" in the guide):
>    the **module table**, a yaml block `modules:` with each module's name, folder
>    `<module>-<component>/`, component and `dependsOn`, and the **data model**, as a root
>    specification of its own with the fact `holds: data-model`.
> 2. The roadmap file: epics, features and user stories with their IDs, in the form of
>    `roadmap.example.json`. An epic is a lasting part of the product, never a phase.
> 3. One page for each epic and one file for each feature, at the paths the roadmap gives.
> 4. The glossary, from the finished specifications, by its own brief. Then read the rules
>    again and replace every word the glossary says to avoid.
> 5. `docs/decisions.md`: one numbered entry for each open point.
> 6. The decision records, in `docs/adr/`: one for every decision a rule names as its
>    `origin`, in the form of that folder's guide, with what was rejected. A decision the
>    material brings from an earlier design is written as a short record with its present
>    status. Never cite a record you do not deliver.
> 7. The fitness functions, in `docs/fitness/`: one for each rule that is about how the
>    code is put together and that no behaviour can show (what a module may depend on, the
>    one place something may be done from). The rule names it under `validatedBy`.
> 8. `README.md` with three headings, `## What it is`, `## This release` and
>    `## Where to start`, and the text for "This product" in `AGENTS.md`: the
>    build tool, the commands to build and test, where versions are recorded, the root
>    specification that has the module table, and the product's own rules. The rest of
>    `AGENTS.md` is the platform's and is delivered word for word as the skeleton has it.
>
> **Rules of the content.**
>
> - A rule says one thing, with MUST, MUST NOT or MAY, and names what proves it. A feature is
>   ready when somebody who has never seen the product could write its tests from the file
>   alone ("Ready for implementation" in the guide).
> - Do not invent. What the material does not say and a rule needs is marked
>   `[NEEDS CLARIFICATION D-<number>: ...]`, with the default you assumed in
>   `docs/decisions.md` under that number.
> - Every file and every rule is `proposed`. `decisionOwner` is a team the person named, or
>   `architects`; `unassigned` only where nobody could say.
> - An ID is never changed and never used twice. Number rules, tests and stories in one
>   series for the product, and keep a list of the last number used of each kind.
> - Leave `work_item` and the `(OP#...)` on user stories out. The numbers exist only once the
>   roadmap is loaded; you fill them in from `work-items.yaml` when the person brings it.
> - Nothing of a real customer, person or system the person did not put in the material.
> - Nothing that is not the product: no plan, no list waiting for approval, no record of
>   this conversation. A decision is a decision record; an open point is an entry in
>   `docs/decisions.md`. No index produced by a script of your own either: what is
>   generated is generated by the platform.
> - A tool, a library or a version is named only where a decision record decides it.
>
> **Check before you hand over.** Put the files in a folder as they will lie in the
> repository and run:
>
> ```bash
> python3 spec_check.py --all <folder> --roadmap <folder>/roadmap.json --agents <the platform's AGENTS.md>
> ```
>
> Put right everything it lists as missing and run it again, until it lists nothing. Then
> bring the list "Before this can be accepted" to nothing as well: it names every decision
> record, fitness function and file the delivery still lacks. That list does not fail the
> check, so that proposed work can be handed over; whatever you leave on it, name in your
> report with the reason. Read
> the notes; change what a note is right about. Do not hand over specifications that the
> check refuses, and do not edit the check. If you cannot run a program, say so plainly in
> your report: the delivery is then unchecked.
>
> **Hand over** one zip (section 4) and a short report, in this order: what the check said
> (its last lines, as printed); the counts (epics, features, user stories, rules,
> invariants, glossary terms, open points); the open points that most change the product;
> anything in the material you left out, and why. Then give the two lines for the reviews.
>
> **Afterwards** you are the preparer of the review (`reviewing-a-specification.md`, section
> 6): you make the draft records and the sheets of suggestions from the reviewers' answers,
> change the specifications as the owner decides, and run the check again with `--review`.
> When the person brings `work-items.yaml`, put it at `docs/specs/work-items.yaml`, write the
> work package numbers into the specifications from it, and run the check without
> `--roadmap`.

## 4. What is handed over

```text
<product>-specifications.zip
  roadmap.json                       for openproject/roadmap.py; not kept in the repository
  README.md                          what the product is, the first release, where to start
  AGENTS.md                          the skeleton's text, with "This product" filled in
  docs/decisions.md                  the open points and their defaults
  docs/adr/<PREFIX>-ADR-001-<short-name>.md                   every record a rule cites
  docs/fitness/FF-001-<short-name>.md                         every structural rule
  docs/specs/root/<PREFIX>-ROOT-0n-data-model.md
  docs/specs/glossary.yaml
  docs/specs/root/<PREFIX>-ROOT-01-<name>.md
  docs/specs/<PREFIX>-EP-01/README.md
  docs/specs/<PREFIX>-EP-01/<PREFIX>-F-01.01.md
  docs/specs/<PREFIX>-EP-01/<PREFIX>-F-01.01.review.yaml     after the review
  CHECK.txt                          what spec_check.py printed, unedited
<product>-review-pack.zip            reviewing-a-specification.md, section 2
```

Everything but `roadmap.json` and `CHECK.txt` goes into the product's repository as it is,
and the same merge request deletes the example files the repository started with
(`SPEC-000-example.md`, `ADR-000-example.md`, `FF-000-example.md`). No module folder and no
code is delivered: the module table says where code will go. `docs/specs/work-items.yaml`
is not in the delivery: `openproject/roadmap.py index` writes it once the roadmap is loaded.

## 5. A change afterwards

The same brief, with a smaller delivery. The writing model is given the product's current
`docs/` folder, or works in a checkout of the repository, and hands over only the files it
added or changed, checked together with the rest:

```bash
python3 spec_check.py --all <folder>
```

New roadmap items are added in OpenProject, or by a second roadmap file that holds only the
new IDs, and the index is written again before the specifications for them go in. The
review pack then holds the changed specifications, and its `REVIEW.md` lists only the rules
added or changed.

## 6. What the check outside a pipeline does and does not do

`--all` judges every specification in the folder as if it were new, with the same code the
pipeline runs. It needs no GitLab.

| | In the pipeline | With `--all` |
|---|---|---|
| Facts on files and rules, relations between rules, the glossary | Checked | Checked |
| Held to the roadmap | By the index | By the index if it is in the folder; otherwise by `--roadmap`, without the numbers |
| Work package numbers | Checked | Checked once the index is in the folder |
| Decision owners are teams or people of the platform | Checked | Not checked: the platform's teams are not known there |
| Review records | Where the company asks for them, for added and changed rules | With `--review`, for every rule |
| Who decided a finding may decide it | Checked | Not checked |
| Decision records, fitness functions, the module table, the data model, README, `AGENTS.md`, what lies in `docs/` | Listed under "Before this can be accepted". Refused only when a merge request sets something to `accepted`, or takes away what accepted work rests on | Listed the same way, and never refused: nothing is known to change status there |
| The platform's part of `AGENTS.md` | Compared with the platform's own text | Compared when `--agents` names that text |
| Approvals | `approval-gate` | Not there |

So a delivery that passes `--all` can still be refused in the pipeline for an owner nobody
is, or a decision by somebody who may not decide.
