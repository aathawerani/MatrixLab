# Planning structure (OpenProject)

`configure.py` sets up OpenProject from the same platform file as GitLab, the documents and
chat, so a team, a product or a customer has one name everywhere.

```bash
sudo python3 openproject/configure.py plan  --config gitlab/platform.example.yml   # preview
sudo python3 openproject/configure.py apply --config gitlab/platform.example.yml
```

Run it on the machine where OpenProject runs. A run takes a minute or two: OpenProject is slow
to open from the inside, which the tool does once per run to look at the settings.

## What it makes

| From the file | In OpenProject |
|---|---|
| `planning.teams` | One group per team, with the team's members |
| `products` | A project per product, inside a project `Products`. Its **versions** are the roadmap. |
| `customers` | A project per customer (`cust-bank-a`), inside a project `Customers` |
| `planning.roles` | Each team's role in every product and in every customer: Reader, Member or Project admin |
| `planning.require_two_factor` | Nobody signs in without two-factor authentication |
| `planning.gitlab` | An account `gitlab-link` for GitLab to report merge requests with: Reader in every project above, so it can read and comment on work packages and nothing more |
| `planning.zammad` | An account `zammad-link` for the support desk to create work packages with: Member in customers' projects, absent from products |
| always | Nobody registers by themselves; every new project has the GitLab tab, and every role the file hands out may see it |

```
Products
  payments            versions 2.3, 2.4, ...: the roadmap
  wallet
Customers
  cust-bank-a         who may see this customer
    (created by hand) payments 2.3 and wallet 1.8 implementation
    (created by hand) upgrade to 2.4 and data migration
  cust-bank-b         isolated: only the people listed under it, and the teams that see every customer
```

## Engagement projects

The tool creates the customer; the projects inside it are created in the browser, by whoever
is Project admin in that customer (project managers and leads in the example), with
**+ Project** and the customer as parent. Nobody can create a project anywhere else.

OpenProject does not hand a project's members down to the projects inside it. The person who
creates one is its only member until the tool runs again: `apply` gives every project inside a
customer the same people, with the same roles, as the customer itself.

Work that belongs on a product's roadmap is created in the product's project, in a version.
A customer project that depends on it links to it with a relation (**Relations** on the work
package: "requires", "relates to"); work package numbers are the same everywhere, so the link
crosses projects.

## The link from GitLab

A merge request that names a work package, `OP#123` in its title or description, appears on
that work package: a comment when it is opened, merged or closed, and its state and pipeline
on the work package's **GitLab** tab. The same number works in a product's repository and in
a customer's.

`openproject/configure.py` makes the account GitLab reports with and its access token;
`gitlab/opentofu` then gives every product and customer repository a webhook to
`planning.publish_url`. So apply OpenProject first, GitLab second. The token travels in a
request header, which GitLab does not show again once saved, not even to a project's maintainers.
Where GitLab and OpenProject are on different machines, the token file has to be carried
across once, as for the chat's addresses.

## Rules it follows

- An isolated customer is open to the same people as in GitLab, the documents and chat: the
  teams GitLab invites into the customers group, and the people listed under the customer.
  Each of those gets the role their team has for customers (`pam`, a project manager, becomes
  Project admin of `cust-bank-b`; `pete` does not see it).
- A team marked `gitlab: false` (project managers) is a team like any other here.
- It creates accounts only for people under `users` in the file; anybody else must have an
  account already, and is reported if not.
- It never deletes or archives a project, group or account, never removes a member and never
  makes a project public or private. Somebody who is a member of a project but has no place
  there according to the file is reported as a warning. A Project admin can add anybody to
  their project; this is how that is seen.
- The two example projects OpenProject creates at its first start are left alone.

## Secrets it keeps

| File (root only) | What |
|---|---|
| `/etc/matrix-platform/openproject-tools-token` | Access token of `matrix-tools`, the administrator account the tool makes for itself on its first run. No password of that account is kept anywhere. |
| `/etc/matrix-platform/openproject-gitlab-token` | Access token of `gitlab-link`. `gitlab/opentofu` puts it into the webhook of each repository. If the file is lost, the next run makes a new token. |
| `/etc/matrix-platform/openproject-zammad-token` | Access token of `zammad-link`. `zammad/configure.py` puts it into the calls Zammad makes. If the file is lost, the next run makes a new token; apply Zammad again after that. |

## Proving it

```bash
sudo python3 openproject/simulate.py --config gitlab/platform.example.yml     # lab only
```

Signs in as the example developer, the developer assigned to the isolated customer, a lead, a
security reviewer and two project managers, and checks 21 things: who sees which product and
customer; who may add work to a product and who keeps its roadmap; that only a customer's
Project admins create projects inside it, and nobody creates one anywhere else; that a
customer's work package links to a roadmap item; that a project created by hand gets the
customer's people once the tool has run; and that somebody added by hand is reported. What it
creates is deleted at the end. It takes about three minutes.

## The roadmap

**OpenProject is where the roadmap lives.** The product owner and whoever keeps the board
maintain it there, in the browser. `roadmap.py` does three things around that:

```bash
# bring many items in at once from a file: a new product, a new release
sudo python3 openproject/roadmap.py plan  --config gitlab/platform.example.yml --roadmap openproject/roadmap.example.json
sudo python3 openproject/roadmap.py apply --config gitlab/platform.example.yml --roadmap openproject/roadmap.example.json

# put tasks and bugs under the user story they name
sudo python3 openproject/roadmap.py link  --config gitlab/platform.example.yml

# write the list GitLab holds specifications to, from the roadmap as it is now
sudo python3 openproject/roadmap.py index --config gitlab/platform.example.yml --project payments --index work-items.yaml
```

`roadmap.example.json` shows the file's format with a made-up product.

- **The roadmap comes first.** A specification is written against a roadmap item, and a merge
  request names a task's work package, so the items have to exist before either.
- **Epics are modules, versions are releases.** An epic is a lasting part of the product and
  never closes. Every item belongs to a version; progress and "what is left for 1.0" are read
  per version, across all epics.
- **Every roadmap item has an ID of its own** (`PAY-US-01.01.01`): in its compulsory Roadmap
  ID field, and for loaded items also the first word of the subject. The ID is the same in
  every OpenProject; the work package number is not.
- **A file adds; it does not overwrite.** A load creates what OpenProject does not have yet.
  Where an existing item differs from the file, because somebody renamed it or moved it to
  another release in the browser, the difference is listed and the item is left as it is.
  `--take-file` makes the file win for subject, description, type, parent, version and
  priority, when that is what is wanted. **People own** status, assignee, dates, progress and
  comments; no run touches those. Nothing is deleted: an item gone from the file is reported.
- **`requires`** becomes OpenProject's relation of that name. It may name an item of another
  product; the relation is made once that product's roadmap is loaded (run again).
- **The version is set where this OpenProject keeps it**: `targetVersions` from OpenProject 17
  on, `version` before. The tool asks, because OpenProject drops a field it does not know
  without saying so.
- **No mail** is sent for a bulk load.
- **The index is written from OpenProject**, not from the file, so an item made or changed in
  the browser reaches GitLab the same way a loaded one does. For every epic, feature and user
  story it gives the ID, the work package number, the type, parent and version, and the file
  its specification belongs in. It also says what is wrong with the roadmap itself, with who
  made the item: an ID used twice, an item without an ID, a story that is not under a feature.
  It holds no secret and belongs in the product's repository as `docs/specs/work-items.yaml`,
  where the specification check holds each specification to the roadmap item it names.
  Nobody edits that file by hand; it is written again whenever the roadmap has changed.

### Who may do what

OpenProject's own roles (Reader, Member, Project admin) let everybody who may work also
rewrite the roadmap. The platform file can hand out roles by responsibility instead; the tool
creates them and keeps them as `configure.py` defines them (a box ticked by hand is unticked
on the next run):

| Role | May | May give a work package the status |
|---|---|---|
| Product owner | create, rewrite and arrange everything; versions | anything on an epic or feature; Confirmed, Closed, Rejected on a user story |
| Scrum master | create, rewrite and arrange; sprints, boards | Scheduled, In progress, On hold; a task through to Closed |
| Developer | create tasks and bugs, comment, log time | In progress and Developed on tasks, bugs and user stories |
| Tester | create bugs, comment | In testing, Tested, Test failed on user stories and bugs |
| Reviewer | read, comment | In specification, Specified |
| Release manager | versions | Closed |

- **Nobody among them may delete.** An OpenProject administrator can.
- **The line is "edit work packages".** OpenProject has no "edit only your own", so a
  Developer creates work and moves it through its statuses but cannot rewrite any work
  package afterwards, the roadmap's included. A slip in a task's text or its "Belongs to" is
  corrected by a scrum master or a lead.
- **What roles cannot do**: limit a *type* to a role (a Developer can still choose "Epic" when
  creating), or make a parent compulsory. The compulsory fields below, `roadmap.py link` and
  the warnings of `roadmap.py index` cover that: such an item cannot be moved by its maker,
  gets no specification, and is listed with their name.

In the example, leads keep OpenProject's Project admin until there is a product owner.

What people need to know of all this is written for them in the documents:
`Policies/Planning and tracking work.md` (`nextcloud/content/common/Policies/`), put there by
`nextcloud/configure.py`. A test keeps its table of roles and statuses the same as `ROLES` here.

### Tasks and bugs made by hand

OpenProject cannot make a parent compulsory, and it cannot limit a work package type to a
role. It can make a field compulsory on chosen types, and `planning.tracking` in the platform
file uses that in the products' projects:

- A **task** or a **bug** is not saved without **Belongs to**: the number of the user story
  it belongs to. Whoever creates it says where it belongs, and is the one to ask when it is
  wrong.
- An **epic**, **feature** or **user story** is not saved without its **Roadmap ID**
  (`PAY-F-01.02`), in that form.

`roadmap.py link` then puts every task and bug under the story it names, and every user story
and feature under the feature and epic its ID names (`PAY-US-01.01.02` under `PAY-F-01.01`
under `PAY-EP-01`). It lists what it cannot place (a number that is no user story of that
product, an ID whose feature does not exist) with who made it. It moves
nothing on a guess and deletes nothing. `--preview` shows what it would do. A roadmap load
fills both fields for what it creates.

Customers' projects have neither field: the support desk files work there from tickets.

The project must exist (add the product to the platform file and run `configure.py`). A new
project uses only some of OpenProject's work package types (Task, Milestone, Summary task);
the tool switches on the others the roadmap needs. A type OpenProject does not have at all is
for an administrator to create, and the tool says so.

## Status

Proven against a stand-in server in `tests/test_openproject_structure.py`, and on the lab
(Hyper-V, 9 December 2026): structure applied, a second run changes nothing, the simulation
passes 21 of 21. Rolled out on GCP the same day. `gitlab/simulate.py` proves the link (scenario P15: a merge request that names a real
work package shows up on it).
