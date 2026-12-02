# Documents in Nextcloud, from the same file as GitLab

`nextcloud/configure.py` builds the documentation structure in Nextcloud from the platform
file (`gitlab/platform.example.yml`, or your private copy of `gitlab/platform.starter.yml`).
Teams, products and customers are written once and mean the same thing in both systems.

```bash
sudo python3 nextcloud/configure.py plan  --config <file>    # show, change nothing
sudo python3 nextcloud/configure.py apply --config <file>
```

Run it on the machine where Nextcloud runs. It uses Nextcloud's own `occ` command, so it
needs no Nextcloud password, and it needs the **Team folders** app (`groupfolders`).

## What it makes

| From the file | In Nextcloud |
|---|---|
| `documents.teams` | One group per team, with the team's members |
| Each isolated customer | One group for that customer's team |
| `documents.folder` | One Team folder that all those groups see |
| `documents.areas` | The top-level folders, each with a short `Readme.md` saying what belongs there |
| `products` | `Products/<product>/`, with `documents.product_folders` and one `v<line>` folder per supported release |
| `customers` | `Customers/<customer>/`, with `documents.customer_folders` |
| `areas.<name>.edit` | Who may change that area; everybody else reads it |
| `isolated: true` on a customer | That customer's folder is hidden from teams that GitLab does not invite into `customers/` |

```
Engineering
  Handbook      how we work: access, the GitLab manual, tool guides
  Policies      approved policies
  Products/<product>/Overview, Roadmap, v2.3
  Customers/<customer>/Profile, Deliverables, Evidence, Support
  Projects      <customer>-<project>-<year>
  Support       knowledge base, known issues
  Templates
  Archive
```

## What lives where

| In GitLab | In Nextcloud |
|---|---|
| Specifications, decision records, anything that changes with the code | What is published with a release: manuals, release notes, training |
| The inventory: who runs which version | Customer deliverables, sign-offs, deployment confirmations |
| Pipeline and policy configuration | Project plans, status reports, meeting notes |

Nextcloud refers to GitLab's inventory; it does not keep its own copy.

## Rules it follows

- **It never deletes** a folder, a file, a group or an account, and never changes a file that
  exists. Removing something from the file leaves it in Nextcloud; the tool reports members
  and permission rules it finds that the file does not name.
- **Accounts.** A member who already has a Nextcloud account is added to the group. A member
  listed under `users` is created with a random password that is never shown; set one in
  Nextcloud. Anyone else is reported and skipped. Where a person's Nextcloud username differs
  from their GitLab username, map it under `documents.usernames`.
- **Permissions** use the app's advanced permissions. Every team can do everything in the
  Team folder, and rules take rights away where the file says so: read-only for teams not
  named under `edit`, hidden for an isolated customer. A person in two teams gets the more
  generous of the two.

## Status

Tested against a stand-in (`tests/test_nextcloud_structure.py`). The permission behaviour of a
real Nextcloud, in particular for a person who is in two groups, is being checked on the
local lab; a simulation that signs in as the example users is the next step.
