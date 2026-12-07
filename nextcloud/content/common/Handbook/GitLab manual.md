# GitLab manual

How we work in GitLab, task by task. Each task is shown twice: in the browser, and as
commands. Use whichever you prefer; the result is the same.

Replace `gitlab.example.internal` with your GitLab's address, and `payments`, `bank-a` and the
numbers with your own.

**Contents**

1. The picture in one page
2. Before your first day
3. Developers: one change from start to merge
4. What the two policy jobs check, and how to fix each failure
5. Files that need a particular person's approval
6. Fixing a defect
7. Working with a coding assistant
8. Leads: approving and merging
9. Release managers: releasing a product
10. Release managers: delivering to a customer
11. Where to look things up
12. When something goes wrong

---

## 1. The picture in one page

**Where things are**

| Group | What is in it |
|---|---|
| `products/` | One repository per product. This is where products are developed. |
| `customers/<customer>/` | That customer's copy of each product they run. Customer-specific work happens here and never goes back into the product. |
| `dev/` | The sandbox. Experiments, demos, proofs of concept. No rules. |
| `teams/` | No code. The lists of who is a developer, a lead, an architect and so on. |
| `platform/` | Administrators only: the configuration, and the inventory of who runs what. |

**Branches in a product**

| Branch | What it is | Who changes it |
|---|---|---|
| `main` | The next version | Nobody directly; only through a merge request that a lead merges |
| `feature/WP-123-short-name`, `fix/…`, `chore/…` | Your work on one work package | You |
| `release/2.3` | A version line that customers run | Nobody directly; fixes arrive by merge request |

**Versions** are `MAJOR.MINOR.PATCH`: `2.3.0` is the first release of line 2.3, `2.3.1` its
first fix. A build delivered to a customer adds the customer and a build number:
`2.3.1+bank-a.1`.

**The rules in five lines**

1. Every change belongs to a work package and names it: `WP-123` in the branch, `OP#123` in the title.
2. Nobody pushes to `main`, `release/*` or `customer/*`. Everything arrives by merge request.
3. Someone other than the author approves. A coding assistant's approval does not count.
4. Some folders need a particular team's approval (section 5).
5. A pipeline checks all of this. A merge request cannot merge until it is green.

---

## 2. Before your first day

You need: a GitLab account in the right team, two-factor sign-in set up, and an SSH key in
GitLab. How to reach GitLab from your computer depends on your network; your administrator
gives you that page separately.

**Add your SSH key**

*In the browser:* your picture (top left) > **Edit profile** > **SSH Keys** > **Add new key**.
Paste the contents of your public key file (it ends in `.pub`).

*With commands:*
```bash
ssh-keygen -t ed25519 -C "your.name@example.com"     # accept the defaults; set a passphrase
cat ~/.ssh/id_ed25519.pub                            # copy this line into GitLab, as above
ssh -T git@gitlab.example.internal                   # should greet you by name
```

**Get a product onto your computer**

*In the browser:* open the product, **Code** (blue button) > copy the address under
**Clone with SSH**. In Sourcetree or your editor, choose Clone and paste it.

*With commands:*
```bash
git clone git@gitlab.example.internal:products/payments.git
cd payments
```

Read `AGENTS.md` and the `Readme.md` files under `docs/` once. They are short.

---

## 3. Developers: one change from start to merge

You have work package 123 in the project tool: "Hold timed-out debits".

### 3.1 Start a branch

The name is `<kind>/WP-<number>-<short-name>`: lowercase, words joined by hyphens.
Kinds: `feature`, `fix`, `chore`.

*In the browser:* **Code > Branches > New branch**. Name: `feature/WP-123-hold-debits`.
Create from: `main`.

*With commands:*
```bash
git switch main && git pull
git switch -c feature/WP-123-hold-debits
```

### 3.2 Make the change, commit, push

Change the code, and in the same branch whatever describes it: tests, and if behaviour or
structure changed, the specification, the decision record, or the support pack
(`docs/support/`) when a service or a log was added.

*In Sourcetree or your editor:* stage the files, write a message, **Commit**, then **Push**.

*With commands:*
```bash
git add -A
git commit -m "Hold a debit that receives no answer within 30 seconds"
git push -u origin feature/WP-123-hold-debits
```

### 3.3 Open the merge request

*In the browser:* after a push GitLab shows a **Create merge request** button on the project
page. Otherwise **Code > Merge requests > New merge request**.

- **Title:** `OP#123 Hold timed-out debits`. It must start with `OP#` and the number.
- **Description:** it opens with a template. Keep the block at the top and make it true:

  ````
  ```yaml
  work_item: OP#123
  type: feature
  risk: low            # low | medium | high
  db: none             # none | additive | transformational | destructive
  specs: []
  ai_assisted: false
  ```
  ````
- **Labels:** one of each, saying the same as the block: `type::feature`, `risk::low`, `db::none`.
- **Target branch:** `main`.

Other templates are in the **Description** drop-down: *Fix*, *Guardrail-change*, and in customer
repositories *Patch* and *Customer-change*.

*With commands,* in one go when you push:
```bash
git push -u origin feature/WP-123-hold-debits \
  -o merge_request.create \
  -o merge_request.target=main \
  -o merge_request.title="OP#123 Hold timed-out debits" \
  -o merge_request.label="type::feature" -o merge_request.label="risk::low" -o merge_request.label="db::none"
```
Then open the merge request once in the browser to fill in the description block.

### 3.4 Watch the pipeline

Open the merge request; the pipeline is shown near the top. It has your product's own jobs
(build, tests) and two policy jobs:

- **merge-request-checks** looks at the merge request itself. It should be green straight away.
- **approval-gate** looks at who approved. It is **red until someone approves**; that is normal.

Click a job to read why it failed. Each line says `PASS` or `FAIL`, and a failure says what to
change. Section 4 lists them all.

After you correct the title, the description or a label, run the job again: open the job >
**Retry** (top right). After you push a new commit, a new pipeline starts by itself.

### 3.5 Get it approved

Ask a colleague, or a lead, to review. They open the merge request and press **Approve**.
Then **run approval-gate again** (open the job > **Retry**): it only looks when it runs.

If your change touches a protected folder (section 5), the approval must come from a member of
the team that owns it.

### 3.6 Merge

Only leads and release managers can merge. When everything is green a lead presses **Merge**.
Your branch is deleted automatically.

If GitLab says the branch must be rebased (someone else merged first):

*In the browser:* press **Rebase** on the merge request.

*With commands:*
```bash
git fetch origin
git rebase origin/main
git push --force-with-lease
```

Afterwards, on your computer:
```bash
git switch main && git pull
git branch -d feature/WP-123-hold-debits
```

---

## 4. What the two policy jobs check, and how to fix each failure

### merge-request-checks

| It says | What to do |
|---|---|
| `branch names its work item` | Rename the branch to `<kind>/WP-<number>-<short-name>`, lowercase with hyphens. Easiest: create a new branch with the right name from yours and open the merge request from that. |
| `title starts with the work item` | Edit the title to start with `OP#<number>` and a space. |
| `branch and title name the same work item` | The number in the branch and in the title differ. Correct the title. |
| `merge request block is present` | The description must begin with the ```` ```yaml ```` block from the template. Edit the description and put it back. |
| `block: type` / `block: risk` / `block: db` | That line has a value that is not allowed. The message lists the allowed ones. |
| `label type::…` / `label risk::…` / `label db::…` | The label is missing, or says something different from the block, or there are two. Set exactly one that matches. |
| `block names the same work item` | `work_item:` in the block differs from the title. |
| `fix is classified` | For `type: fix` or `hotfix`, add `signal:` to the block (section 6). |
| `label signal::…` | Add the matching `signal::` label. |
| `agent work is declared` | The author is a coding assistant's account: set `ai_assisted: true`. |
| `label ai::assisted matches the block` | Add the `ai::assisted` label if the block says `true`; remove it if `false`. |
| `agent task names its allowed paths` | Add `allowed_paths:` to the block, listing the folders the task may change. |
| `changes stay within the allowed paths` | A file outside `allowed_paths` changed. Take that change out, or widen the list if the task really includes it. |
| `database change is declared` | Something under `db/changelog/` changed but the block says `db: none`. Say what kind of change it is, and set the matching label. |
| `change to … carries its record` | You changed a guardrail (`docs/fitness/` or `tests/architecture/`) without the decision that allows it. Add or change a file under `docs/adr/` in the same merge request. |
| `pipeline file leaves the policy jobs alone` | `.gitlab-ci.yml` defines a job with a name that belongs to the policy pipeline. Rename your job. |

### approval-gate

| It says | What to do |
|---|---|
| `approved by a person who is not the author` | Nobody else has approved yet. Your own approval and a coding assistant's do not count. Ask a colleague, then run the job again. |
| `<folder> approved by <team>` | A protected folder changed and nobody from the owning team has approved. Ask a member of that team (section 5), then run the job again. |

If a job fails with a message about a missing token or about not reaching GitLab, that is not
about your merge request. Tell an administrator.

---

## 5. Files that need a particular person's approval

A merge request that changes one of these needs an approval from a member of the named team,
in addition to the normal approval. The list is the file `.gitlab/protected-paths.yml` in each
repository.

| Folder | Who must approve | Why |
|---|---|---|
| `docs/specs/`, and `customer/specs/deltas/` in a customer repository | architects | A specification change is a decision |
| `docs/adr/`, `docs/architecture/` | architects | Architecture memory |
| `docs/fitness/`, `tests/architecture/` | architects, **and** a change under `docs/adr/` in the same merge request | A guardrail is relaxed only with a recorded reason |
| `tests/acceptance/` | architects or leads | Tests are never changed to make code pass |
| `docs/support/` | leads | This folder is published to support with every release |
| `db/changelog/` | leads | Database changes only go forwards |
| `.gitlab-ci.yml`, `.gitlab/` | leads | The pipeline is the control |

To find who is in a team: **Groups > teams > (the team) > Manage > Members**.

For a guardrail change, use the *Guardrail-change* template.

---

## 6. Fixing a defect

A fix is made on the version line the customer runs, not on `main`.

1. Find the line: the inventory says which version the customer runs (section 11). For
   `2.3.1+bank-a.1` the line is `release/2.3`.
2. Branch from that line: `fix/WP-456-short-name`, created from `release/2.3`.
3. Open the merge request with the **Fix** template and **target `release/2.3`**.
4. In the block set `type: fix` and classify the cause:

   | `signal:` | Meaning |
   |---|---|
   | `defect` | The code broke a rule the specification states |
   | `gap` | The specification was silent |
   | `wrong-rule` | The specification was wrong |
   | `hidden-dependency` | Something outside the stated boundary was relied on |

5. Labels: `type::fix`, `risk::…`, `db::…`, and the matching `signal::…`.
6. Include the test that fails without the fix.

*With commands:*
```bash
git fetch origin
git switch -c fix/WP-456-reversal-rounding origin/release/2.3
# change, commit
git push -u origin fix/WP-456-reversal-rounding -o merge_request.create -o merge_request.target=release/2.3 \
  -o merge_request.title="OP#456 Round reversals the same way as debits"
```

The same fix is then made on `main` (and on any other line that has the defect) as its own
merge request, so that the next version does not bring the defect back. Say in `backport_to:`
which lines need it.

---

## 7. Working with a coding assistant

An assistant is a tool you direct. You remain the author's supervisor and the reviewer remains
a person.

- The assistant reads `AGENTS.md` in the repository first. Keep that file true.
- Give it one work package and say which folders it may change.
- In the merge request block set `ai_assisted: true` and list those folders:

  ```yaml
  ai_assisted: true
  allowed_paths: ["backend/settlement/**", "tests/unit/settlement/**"]
  ```
  and add the label `ai::assisted`. The pipeline fails the merge request if a file outside
  those folders changed.
- An assistant never changes a protected test to make it pass, and never approves or merges.
  If it has its own GitLab account, its approval is ignored by the gate.
- If it had to assume something, the assumption goes into `docs/decisions.md` and into the
  merge request, for a person to confirm.

---

## 8. Leads: approving and merging

**Review** the change and the block: is the risk honest, is the database line right, does a
behaviour change come with its specification and its support-pack update?

**Approve:** open the merge request > **Approve**. Then ask the author to run `approval-gate`
again, or do it yourself (open the job > **Retry**).

**Merge:** when the pipeline is green and every discussion is resolved, **Merge**. Merging is
fast-forward only, so the history stays a straight line; if GitLab asks for a rebase, press
**Rebase** and merge when the new pipeline is green.

You cannot merge while a policy job is red. That is intended; fix the cause, do not look for a
way around it.

*With commands* (the `glab` tool, if you use it):
```bash
glab mr approve 42
glab mr merge 42
```

---

## 9. Release managers: releasing a product

### 9.1 Open a version line (once per MAJOR.MINOR)

*In the browser:* open the product > **Code > Branches > New branch**.
Name: `release/2.3`. Create from: `main`.

Only leads and release managers can do this, and only from the browser or the API, not by
pushing.

### 9.2 Publish a version

Before publishing, move the notes under "Unreleased" in `CHANGELOG.md` to a heading for the
new version, by merge request into the release line.

*In the browser:* **Deploy > Releases > New release**.

- **Tag name:** type `v2.3.0` and choose *Create tag*. **Create from:** `release/2.3`.
- **Release title:** `payments 2.3.0`.
- **Release notes:** what changed, for the people who install and support it.
- **Create release.**

The next fix on that line is `v2.3.1`, then `v2.3.2`.

*With commands:*
```bash
glab release create v2.3.0 --ref release/2.3 --name "payments 2.3.0" --notes "First release of line 2.3."
```

### 9.3 What happens by itself

Creating the tag starts a pipeline. Near its end, **publish-documents** copies the support
pack (`docs/support/`) and the change log to the documents system, and **announce-release**
then tells the `releases` channel in the chat, with links to the tag and to those documents:

```
Engineering/Products/payments/v2.3/2.3.0/
  Support/        the support pack as it was at this version
  CHANGELOG.md
  Published.md    who published it, when, from which pipeline
```

Check that the job is green: **Build > Pipelines**, the pipeline for the tag.

### 9.4 Send it to the customers' repositories

A customer's repository does not follow the product by itself. An administrator runs, on the
GitLab server:

```bash
sudo python3 gitlab/release.py plan --config <platform file>     # shows what it would do
sudo python3 gitlab/release.py sync --config <platform file>
```

This copies the version line and its tags into each customer repository that runs that line,
opens `customer/2.3` where a customer starts on it, and refreshes the inventory.

---

## 10. Release managers: delivering to a customer

`customer/2.3` in a customer's repository is **what is in production at that customer**. It
changes only after a deployment succeeded.

### 10.1 Deliver a fix (a patch)

Product version 2.3.1 exists and has been sent to the customer's repository (9.4).

1. In `customers/bank-a/payments`: **Code > Branches > New branch**.
   Name: `patch/WP-456`. Create from: the tag `v2.3.1`.
2. Open a merge request from `patch/WP-456` into `customer/2.3`, with the **Patch** template.
   Title `OP#456 Patch 2.3.1 for bank-a`; block `type: fix` with its `signal:`; matching labels.
3. Get it approved; the pipeline goes green.
4. **Deploy** that build to the customer's acceptance environment, then to production.
5. **After production succeeded, merge.** A deployment that was rejected is never merged.
6. Tag the deployed build: **Code > Tags > New tag**. Name `v2.3.1+bank-a.1`, from
   `customer/2.3`. A second build of the same version for that customer would be `.2`.

*With commands:*
```bash
git clone git@gitlab.example.internal:customers/bank-a/payments.git && cd payments
git switch -c patch/WP-456 v2.3.1
git push -u origin patch/WP-456 -o merge_request.create -o merge_request.target=customer/2.3 \
  -o merge_request.title="OP#456 Patch 2.3.1 for bank-a"
# after approval, deployment and merge:
git fetch origin && git tag v2.3.1+bank-a.1 origin/customer/2.3 && git push origin v2.3.1+bank-a.1
```

Where the customer's repository has changes of its own, the patch branch is `customer/2.3`
plus the product fix merged in; do that merge on your computer and resolve it there.

### 10.2 What happens by itself

The tag starts a pipeline whose **publish-documents** job writes the delivery record, and
whose **announce-release** job tells that customer's private channel in the chat:

```
Engineering/Customers/bank-a/Deliverables/payments-2.3.1+bank-a.1/Delivery.md
```

After the next `release.py sync` (9.4), the inventory and the description of the customer's
repository show `2.3.1+bank-a.1`.

### 10.3 Customer-specific changes

Work that only one customer needs is done in that customer's repository, on a branch
`change/WP-<number>-<short-name>`, with the **Customer-change** template, and merged into
`customer/2.3` after deployment like a patch. It never goes back into the product. If two
customers need it, it is a product feature: raise it there.

---

## 11. Where to look things up

| Question | Where |
|---|---|
| Which versions of a product exist? | The product > **Deploy > Releases** |
| Which version does a customer run? | **Groups > customers > (customer)**: each repository's description says it. Or `INVENTORY.md` in `platform/platform-config` (administrators). |
| What is in production at a customer, as code? | Their repository opens on `customer/<line>`; that is it. |
| What does support need to know about a version? | Documents system: `Engineering/Products/<product>/v<line>/<version>/Support/` |
| What was delivered to a customer, and when? | Documents system: `Engineering/Customers/<customer>/Deliverables/` |
| Who is in a team? | **Groups > teams > (team) > Manage > Members** |
| Which folders need whose approval? | `.gitlab/protected-paths.yml` in the repository, and section 5 |

---

## 12. When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| "You are not allowed to push into this branch" | You pushed to `main`, a release line or a customer branch | Push to your own branch and open a merge request |
| The **Merge** button is missing or grey | You are not a lead or release manager, or the pipeline is not green, or a discussion is open | Read the line under the button; it says which |
| `approval-gate` is still red after an approval | The job has not run since the approval | Open the job > **Retry** |
| "Merge blocked: the source branch must be rebased" | Someone merged before you | **Rebase** (3.6) |
| No pipeline appears on the merge request | The repository's `.gitlab-ci.yml` has no job that runs for merge requests | Keep at least one normal job in it |
| You cannot see a customer's repository | That customer is restricted to its own team | Ask a lead whether you should be on that team |
| A policy job fails with a message about a token or about reaching GitLab | A platform problem, not yours | Tell an administrator |
| `publish-documents` is red on a release | The documents system was not reachable, or its account is not set up | Tell an administrator; run the job again afterwards. Nothing is lost. |
| `announce-release` shows a warning on a release | The chat was not reachable | Nothing to repair: the release is complete. Tell the channel yourself, and tell an administrator if it happens again. |

When a rule seems wrong for your case, say so to a lead. The rules live in files
(`.gitlab/protected-paths.yml`, the platform file) and are changed by merge request like
everything else, not worked around.
