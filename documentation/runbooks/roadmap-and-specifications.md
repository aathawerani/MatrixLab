# Bringing a product's roadmap and specifications in

From an empty platform to a product whose roadmap is in OpenProject and whose specifications
enter GitLab through checked merge requests. Every step is a preview first, then an apply.

Proven on the lab on 14 December 2026 with the example product `payments`: the roadmap loaded
and re-run with nothing to change, and the specification scenarios S1 to S11 of
`gitlab/simulate.py`.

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
sudo python3 openproject/roadmap.py apply --config <platform file> --roadmap <roadmap.json> --index work-items.yaml
sudo python3 openproject/roadmap.py plan  --config <platform file> --roadmap <roadmap.json>
```

The second preview must say `0 to create, 0 to bring back`. If it does not, stop and find out
why before going on: something the roadmap owns is not being saved.

What the tool owns and what people own is in `openproject/README.md`. No mail is sent.

## 4. The index goes into the repository

`work-items.yaml` lists, for every roadmap item, the number OpenProject gave it, its type, its
parent and the file the roadmap places it in. It holds no secret. Add it to the product's
repository as `docs/specs/work-items.yaml` through a merge request; an architect approves it,
as for anything under `docs/specs/`.

When the roadmap changes, load it again (step 3) and replace the file the same way. The check
then holds every existing specification to the new index and names the ones that no longer fit.

## 5. Specifications enter

One merge request per feature, or a few related ones. For each feature specification:

- `work_item: OP#<number>` in its facts, and `(OP#<number>)` on each user story's heading,
  both taken from the index;
- every `[NEEDS CLARIFICATION ...]` marker carries the number of its entry in
  `docs/decisions.md`;
- every rule says MUST, MUST NOT or MAY.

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

- Product owner and project managers: the roadmap is loaded from the file. Change status,
  assignee and dates in OpenProject; change subjects, hierarchy and releases in the file.
- Whoever writes specifications: the roadmap item first, then the specification, with the
  work package numbers from `docs/specs/work-items.yaml`.
- Developers: a branch and a merge request name a **task's** work package; tests carry the
  acceptance test's ID.

## If something goes wrong

| What you see | What it means |
|---|---|
| `OpenProject has no project ...` | Steps 1 and 2 are not done for this product |
| `OpenProject has no work package type ...` | The type does not exist at all; an administrator creates it. The three the roadmap uses exist in a standard OpenProject |
| `... back to the roadmap` on every run | A field is sent that this OpenProject does not keep; nothing is harmed, but report it |
| `docs/specs/work-items.yaml is not in the repository` | Step 4 is not done; the roadmap comes first |
| `OP#n is not the work package of ...` | The specification carries another item's number, or the roadmap was loaded again since |
