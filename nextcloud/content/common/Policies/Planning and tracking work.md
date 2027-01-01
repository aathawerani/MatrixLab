# Planning and tracking work

| | |
|---|---|
| **Owner** | the leads |
| **Status** | Approved |
| **Classification** | Internal |
| **Last reviewed** | 2027-01-01 |

**Policy.** Applies to everybody who works in OpenProject on a product. Kept by the leads; it
changes only when this page changes.

The examples use a product with the prefix `PAY`. Read your own product's prefix instead.

The rules below are not only written here: OpenProject itself enforces most of them, and the
rest are checked and reported with the name of whoever made the item. Where OpenProject stops
you, this page says why and whom to ask.

## 1. What is tracked, and where

| Item | What it is | Who creates it |
|---|---|---|
| **Epic** | A lasting part of the product (a module). It stays open as long as the product has that part | Product owner |
| **Feature** | One capability inside an epic, planned for a release | Product owner |
| **User story** | One thing a user can do, inside a feature. It has a specification and acceptance tests | Product owner, scrum master |
| **Task** | A piece of work for a user story. Roughly one merge request | Scrum master, lead, developer |
| **Bug** | Something that does not work as its user story says | Anybody who works on the product |

Releases are OpenProject **versions**. Every feature, story and task belongs to one; "what is
left for 1.0" is read per version, across all epics.

The roadmap (epics, features, user stories) lives in OpenProject. Nobody keeps another list.

## 2. Two fields you must fill in

OpenProject does not save the item without them. You find both under **Other** on the form.

| On | Field | What to enter |
|---|---|---|
| Task, Bug | **Belongs to** | The **number** of the user story it is for, for example `53`. You see the number next to the story's title (`#53`) |
| Epic, Feature, User story | **Roadmap ID** | Its ID, for example `PAY-US-01.01.02`. The ID says where it stands: that story belongs to feature `PAY-F-01.01`, which belongs to epic `PAY-EP-01`. An ID is never changed and never reused |

- A task or bug is then placed under the story you named. You do not set the parent yourself.
- A story or feature is placed under the feature or epic its ID names.
- **A bug always belongs to a user story.** If you cannot tell which, ask a lead; do not pick
  one at random. A bug under the wrong story is harder to find than no bug.
- If the number you entered is not a user story of this product, the item is not placed. It
  is listed, with your name, for whoever keeps the board, who will ask you to put it right.

## 3. Who may do what

| Role | Who | May |
|---|---|---|
| **Product owner** | Owns what the product must do | Create, rewrite and arrange epics, features and user stories; set priorities and versions; accept or reject a story |
| **Scrum master** | Keeps the board and the sprints | Create, rewrite and arrange stories and tasks; assign work; create, start and complete sprints |
| **Developer** | Builds | Create tasks and bugs; move their work through its statuses; comment; log time |
| **Tester** | Tests stories | Create bugs; move stories and bugs through testing; comment |
| **Reviewer** | Reviews specifications | Read and comment; mark a feature or story as specified |
| **Release manager** | Releases | Create and close versions; close what was released |
| **Lead** | Runs a team | Keeps the roadmap where there is no product owner yet; otherwise as the scrum master |
| **Reader** | Follows | Read |

**Nobody deletes work packages.** Something made in error is set to Rejected by the product
owner. If it truly must go, an OpenProject administrator removes it.

**After you have saved a task or a bug, you cannot change its text, its "Belongs to" or its
assignee** unless you are a product owner, scrum master or lead. OpenProject has no "edit only
your own": the right to edit is the right to edit everything, the roadmap included, so it is
given only to those who answer for the roadmap. Add a comment for a small correction; ask the
scrum master or a lead to change the item or to assign it to you.

**Epics, features and user stories are created by whoever keeps the roadmap** (section 1).
OpenProject cannot stop anybody else from saving one, so this is checked afterwards: an item
whose ID does not fit the roadmap is not placed, gets no specification, and is listed with
the name of whoever made it. If you see something missing from the roadmap, tell the product
owner; do not add it yourself.

## 4. Statuses

| Item | The path |
|---|---|
| Epic, Feature | New → In specification → Specified → Confirmed → Scheduled → In progress → Closed |
| User story | New → Specified → Confirmed → Scheduled → In progress → Developed → In testing → Tested (or Test failed, back to In progress) → Closed |
| Task | New → In progress → Developed → Closed |
| Bug | New → Confirmed → In progress → Developed → In testing → Tested (or Test failed) → Closed |

The product owner and the scrum master can put any item On hold; a developer, a task. Only
the product owner sets Rejected.

A task has no testing step of its own: its check is the merge request (pipeline, gates,
review). Testing happens on the user story, where the acceptance tests are.

What each status means:

| Status | Means | Set by |
|---|---|---|
| Specified | Its specification is merged in GitLab | Reviewer, product owner |
| Confirmed | Ready to be worked on; for a bug: it is a real defect | Product owner; for a bug also the scrum master |
| Scheduled | It is in a sprint | Scrum master |
| In progress | Somebody is working on it | Developer |
| Developed | The code is merged | Developer |
| In testing, Tested, Test failed | Its acceptance tests are being run, pass, or fail | Tester |
| Closed | Accepted, or released | Product owner, release manager; a task: scrum master, release manager |

### Which status each role may give

OpenProject offers you only these. "all" means every status of that item's path.

| Role | Epic | Feature | User story | Task | Bug |
|---|---|---|---|---|---|
| Product owner | all | all | New, Specified, Confirmed, Closed, On hold, Rejected | On hold, Rejected | Confirmed, Closed, On hold, Rejected |
| Scrum master | Scheduled, In progress, On hold | Scheduled, In progress, On hold | Scheduled, In progress, On hold | New, In progress, Developed, Closed, On hold | Confirmed, On hold |
| Developer | none | none | In progress, Developed | In progress, Developed, On hold | In progress, Developed |
| Tester | none | none | In testing, Tested, Test failed | none | In testing, Tested, Test failed |
| Reviewer | In specification, Specified | In specification, Specified | Specified | none | none |
| Release manager | Closed | Closed | Closed | Closed | Closed |

Leads hold OpenProject's own "Project admin" role, which this policy does not narrow.

## 5. From a work package to code

- You work on a **task** (or a bug). Its number goes into the branch and the merge request:
  branch `feature/WP-123-short-name`, title `OP#123 Short description`. The merge request
  then appears on the work package by itself.
- The specification of the feature names the feature's and each story's work package. It is
  written before the code. How: Handbook, "Writing specifications".
- Day-to-day steps in GitLab: Handbook, "GitLab manual".

## 6. Bulk changes to the roadmap

A new product or a new release may be brought in from a file by an administrator. A file
**adds** what is missing. It never touches status, assignee, dates or comments. Where a title,
description, version or place in the roadmap differs between the file and OpenProject,
OpenProject is kept and the difference is listed; the file wins only when the product owner
says so.

## 7. If something looks wrong

| You see | Do |
|---|---|
| "Belongs to can't be blank" / "Roadmap ID can't be blank" | Fill the field under **Other** (section 2) |
| "Roadmap ID is invalid" | Use the form `PAY-EP-01`, `PAY-F-01.02`, `PAY-US-01.02.03` with your product's prefix |
| You cannot edit an item you created | Section 3: comment on it, or ask the scrum master or a lead |
| The status you want is not offered | It is not yours to give (section 4). Ask the role that gives it |
| Your task or bug is not under its story | It is placed when the board is next tidied; if it stays loose, your "Belongs to" names something that is not a user story |
