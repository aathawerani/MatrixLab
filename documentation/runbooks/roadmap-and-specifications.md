# Bringing a product's roadmap and specifications in

From an empty platform to a product whose roadmap is in OpenProject and whose specifications
enter GitLab through checked merge requests. Every step is a preview first, then an apply.

Proven on the lab on 14 December 2026 with the example product `payments`: the roadmap loaded
and re-run with nothing to change, and the specification scenarios S1 to S11 of
`gitlab/simulate.py`.

How the roadmap file and the specifications are written in the first place, by a model that
checks its own work before handing it over: `starting-a-products-specifications.md`.

## The order, and why

| # | Step | Tool | Why here |
|---|---|---|---|
| 1 | Add the product to the platform file | the platform file on each machine | Its project, repository, folders and channel are made from it |
| 2 | Apply the structure tools | `nextcloud/`, `mattermost/`, `openproject/configure.py`, then `gitlab/opentofu/run.sh` | The roadmap needs the OpenProject project; the specifications need the repository |
| 3 | Load the roadmap | `openproject/roadmap.py` | A specification is written for a roadmap item, so the items come first |
| 4 | Put the roadmap's index into the repository | a merge request adding `docs/specs/work-items.yaml` | The specification check holds every specification to it |
| 5 | Specifications enter | merge requests under `docs/specs/` | Checked by `spec-checks`, approved by architects and decision owners |
| 6 | Code | merge requests naming a task's work package | As described in `documentation/gitlab-operating-policy.md` |

## Before you start

- The roadmap as one JSON file in the format of `openproject/roadmap.example.json`. It is the
  product's own; it is not kept in this repository.
- The product's short name (`payments`), which becomes the GitLab project, the OpenProject
  project and the roadmap's `openproject_project`. The prefix of its IDs (`PAY`) is only in
  the roadmap and the specifications.
- On each machine: `cd ~/matrixlab && git pull`

## What a roadmap file must look like

Whoever writes the file, a person or a model, these are the rules the tools hold it to.
`openproject/roadmap.example.json` is a complete small example.

| Rule | Why |
|---|---|
| Epics, features and user stories have IDs of the form `PAY-EP-01`, `PAY-F-01.02`, `PAY-US-01.02.03` (the product's prefix, then `EP`, `F` or `US`, then numbers joined by dots) | The ID is stored in the compulsory field "Roadmap ID", which accepts only this form |
| The ID says where the item stands: `PAY-US-01.02.03` belongs to `PAY-F-01.02`, which belongs to `PAY-EP-01`. `parent_id` names that same parent | Items made in the browser are placed by their ID; a file that disagrees with its own IDs is moved |
| A user story is under a feature, a feature under an epic. Nothing else is under an epic or a feature | The index reports a story that is not under a feature, and no specification can be written for it |
| A task or a bug is under a **user story**, never under a feature or an epic | Its compulsory field "Belongs to" must name a user story |
| Every `subject` starts with the item's ID and a space | That is how an item is found again on a later load |
| An ID is never changed and never given to another item. A dropped item keeps its ID, unused: its work package is given the status **Rejected**, never deleted | Specifications, the index and merge requests name items by ID |
| Parents come before their children in the file; every `version` is in the file's `versions`, every `type` in its `types` | The file is refused otherwise |
| An epic is a lasting part of the product, not a phase or a milestone. Releases are `versions` | "What is left for 1.0" is read by version across all epics |
| `status` is used only when an item is created. Assignee, dates and progress are not in the file | Once loaded, those belong to the people who work in OpenProject |

A second file for the same product **adds**: new IDs are created, and where an existing item's
title, description, version or parent differs, OpenProject is kept and the difference listed.
So a new release is written as new items with new IDs, not as a rewrite of the old ones.
An item missing from a later file is not removed from OpenProject.

**Loading into a project that already holds a roadmap.** Load in place. Do not empty the
project first: the loader finds every item again by its ID, creates only the IDs that are new
and never makes a second copy, while emptying a project deletes every work package and changes
every number that specifications and merge requests name. Preview with `plan`, and read the
list of items that differ from the file. Use `--take-file` only when that list is exactly what
the new file meant to change; otherwise somebody's work in the browser would be overwritten.

**Dropping an item.** The loader lists every item of the roadmap that the file no longer has
("looks like a roadmap item but is not in the file") and leaves it as it is. Where the item
was dropped on purpose, give it the status **Rejected** in OpenProject (whoever keeps the roadmap may give it;
the work package table can change several selected items at once). Nothing is deleted:
the number, the ID and the history stay, and so does everything under it. The index then
leaves the item and whatever is under it out of `items` and lists them under `rejected`, and
`spec-checks` refuses a specification for them, saying why. An item that is wanted again gets
another status and is an item again at the next index. Closed is not Rejected: a closed item
was delivered, and its specification stays in force.

## 1 and 2. The product exists

Add the product under `products:` in the platform file, then preview and apply each tool as
its README says, the documents, chat and planning tools first and GitLab last. A new product
repository starts with the skeleton, which includes `docs/specs/README.md`: the form
specifications are written in.

## 3. Load the roadmap

On the machine where OpenProject runs:

```bash
sudo python3 openproject/roadmap.py plan  --config <platform file> --roadmap <roadmap.json>
```

Read the preview. Expect: the work package types Epic, Feature and User story switched on for
the project, one version per release, and the number of work packages to create by type. A
warning that an item `requires` something "not in OpenProject yet" means it names an item of
another product whose roadmap is not loaded; it is linked on a later run.

```bash
sudo python3 openproject/roadmap.py apply --config <platform file> --roadmap <roadmap.json>
sudo python3 openproject/roadmap.py plan  --config <platform file> --roadmap <roadmap.json>
```

The second preview must say `0 to create, 0 to update, 0 that differ`. If it does not, stop
and find out why before going on: something the load sends is not being saved.

From here on **OpenProject is where the roadmap lives**. The product owner and whoever keeps
the board change it in the browser. A file is used again only to bring many items in at once
(a new release, another product): it adds what is missing and leaves what exists as it is,
listing where the two differ. No mail is sent. Details are in `openproject/README.md`.

If the platform file has `planning.tracking`, the products' projects have two compulsory
fields: a task or bug names the user story it belongs to ("Belongs to": the story's number),
and an epic, feature or user story carries its roadmap ID. If `planning.roles` hands out the
roles by responsibility (Developer, Scrum master, ...), only a product owner, a scrum master
or a lead can rewrite a work package or rearrange the roadmap; `openproject/README.md` has
the table. Both are set by `openproject/configure.py` (preview, apply, preview again).

**Before the roadmap is opened to developers**, apply both, and run the roadmap load once
more so that every loaded item carries its fields.

Run this after people have created tasks, bugs or roadmap items, to put them where they
belong and to see what could not be placed:

```bash
sudo python3 openproject/roadmap.py link --config <platform file>
```

## 4. The index goes into the repository

```bash
sudo python3 openproject/roadmap.py index --config <platform file> --project <product> --index work-items.yaml
```

`work-items.yaml` lists every epic, feature and user story as OpenProject has it now: its
roadmap ID, the number OpenProject gave it, its type, parent and version, and the file its
specification belongs in. Read the warnings it prints: an ID used twice, an item without an
ID, or a story that is not under a feature is a fault in the roadmap, to be put right there.

The file holds no secret. Add it to the product's repository as `docs/specs/work-items.yaml`
through a merge request; an architect approves it, as for anything under `docs/specs/`.
Nobody edits it by hand. It may arrive in the same merge request as the specifications that
need it: the check reads the index from the branch, so a product's first load is one merge
request, not two.

When the roadmap has changed, in the browser or by a file, write the index again and replace
the file the same way. The check then holds every existing specification to the new index and
names the ones that no longer fit. Until this is automated, it is a step somebody does after
roadmap changes that specifications depend on (a new feature or story, a moved story).

## 5. Specifications enter

One merge request per feature, or a few related ones. For each feature specification:

- `work_item: OP#<number>` in its facts, and `(OP#<number>)` on each user story's heading,
  both taken from the index;
- every `[NEEDS CLARIFICATION ...]` marker carries the number of its entry in
  `docs/decisions.md`;
- every rule says MUST, MUST NOT or MAY;
- the rules use the product's terms. The glossary (`docs/specs/glossary.yaml`) is written
  from the specifications and goes in by a merge request of its own, before or with the
  first of them: `documentation/runbooks/product-glossary.md`.

The `spec-checks` job lists by name whatever is missing; nothing merges until the list is
empty. `approval-gate` then needs an architect, the file's decision owner, the owner of each
rule the change touches, and somebody who is not the author. While owners are `unassigned`,
the architect's approval stands in; a rule cannot become `accepted` without a named owner.

Where the only architect is also the one who writes the specifications, nobody is left to
approve. The platform file can name that person for `docs/specs/**` (`policy.own_approval`, in
`gitlab/platform.example.yml`); apply GitLab's configuration afterwards. Their own approval
then counts for merge requests that change nothing else.

The root specifications go in first: features name the invariants they depend on.

People who write specifications find the same rules, in plainer words, in the documents
system: Handbook, "Writing specifications", and Templates, "Feature specification".

## What to tell the people involved

- Product owner and whoever keeps the board: the roadmap lives in OpenProject. A new epic,
  feature or user story carries its roadmap ID and sits under its parent; a specification can
  be written for it once the index in the repository has been written again.
- Everybody who creates a task or a bug: "Belongs to" is the number of the user story.
- Whoever writes specifications: the roadmap item first, then the specification, with the
  work package numbers from `docs/specs/work-items.yaml`.
- Developers: a branch and a merge request name a **task's** work package; tests carry the
  acceptance test's ID.

## If something goes wrong

| What you see | What it means |
|---|---|
| `OpenProject has no project ...` | Steps 1 and 2 are not done for this product |
| `OpenProject has no work package type ...` | The type does not exist at all; an administrator creates it. The three the roadmap uses exist in a standard OpenProject |
| `differs from the file, left as it is` | Somebody changed the item in OpenProject since the file was written. Nothing is wrong; `--take-file` makes the file win if that is wanted |
| `... filled in` or `... taken from the file` on every run | A field is sent that this OpenProject does not keep; nothing is harmed, but report it |
| `cannot place: ...` from `link` | A task or bug names a number that is no user story of the product; the person named corrects "Belongs to" |
| `docs/specs/work-items.yaml is not in the repository` | Step 4 is not done; the roadmap comes first |
| `OP#n is not the work package of ...` | The specification carries another item's number, or the roadmap was loaded again since |
