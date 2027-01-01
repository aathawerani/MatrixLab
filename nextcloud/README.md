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

A team marked `gitlab: false` under `teams` (project managers) is a group here like any other
and its people get no GitLab account. They read what everybody reads and write where `edit`
says; with `Projects: {edit: all}` that is where their project work goes. To let one of them
see an isolated customer, list the person under that customer's `members`.

```
Engineering
  Handbook      how we work: access, the GitLab manual, repository structure, writing specifications
  Policies      approved policies: planning and tracking work, branching and releases
  Products/<product>/Overview, Roadmap, v2.3
  Customers/<customer>/Profile, Deliverables, Evidence, Support
  Projects      <customer>-<project>-<year>
  Support       knowledge base, known issues
  Templates
  Archive
```

## Templates, examples and published releases

- `nextcloud/content/common/` holds templates (root-cause report, release notes, project
  status report, customer profile, document header). Every instance gets them.
- `nextcloud/content/example/` holds worked examples for the fictional company. They are added
  only when the file says `documents.samples: true`.
- `documents.publish` creates the account release pipelines write with. It can write only under
  `Products` and under each customer's `Deliverables`. Its app password is kept in a root-only
  file and reaches GitLab as a protected variable; see "Publishing a release" in
  `gitlab/README.md`. Each product version then gets
  `Products/<product>/v<line>/<version>/Support/`, written by the pipeline.

## What lives where

| In GitLab | In Nextcloud |
|---|---|
| Specifications, decision records, anything that changes with the code | What is published with a release: manuals, release notes, training |
| The inventory: who runs which version | Customer deliverables, sign-offs, deployment confirmations |
| Pipeline and policy configuration | Project plans, status reports, meeting notes |

Nextcloud refers to GitLab's inventory; it does not keep its own copy.

## Rules it follows

- **It never deletes** a folder, a file, a group or an account. Removing something from the
  file leaves it in Nextcloud; the tool reports members and permission rules it finds that
  the file does not name.
- **A document that exists is left as it is**, because people may have edited it in
  Nextcloud. When the handbook, a policy, a template or an area's Readme is no longer the
  repository's wording, the run says so (`differs`) and lists them at the end; that is not a
  change and not a warning. A missing last line break, other line endings and spaces at the
  end of a line do not count: Nextcloud's editor removes the last line break when it saves. To take the repository's text, name the document:

  ```
  sudo python3 nextcloud/configure.py plan  --config <file> --replace "Handbook/GitLab manual.md"
  sudo python3 nextcloud/configure.py apply --config <file> --replace "Handbook/GitLab manual.md"
  ```

  The name is the path below the Team folder, as the run prints it; give the option once per
  document. Only what is named is replaced, and what stood in Nextcloud for it is gone: open
  the document there first if somebody may have edited it. A name that is not one of the
  tool's documents stops the run before anything is written.
- **Accounts.** A member who already has a Nextcloud account is added to the group. A member
  listed under `users` is created with a random password that is never shown; set one in
  Nextcloud. Anyone else is reported and skipped. Where a person's Nextcloud username differs
  from their GitLab username, map it under `documents.usernames`.
- **Permissions** use the app's advanced permissions. Every team can do everything in the
  Team folder, and rules take rights away where the file says so: read-only for teams not
  named under `edit`, hidden for an isolated customer. A person in two teams gets the more
  generous of the two. Nextcloud only does that between teams that both have a rule at the
  folder, so wherever one team is restricted the tool also writes out the rights of the
  teams that keep them.

## Prove it (lab only)

```bash
sudo python3 nextcloud/simulate.py --config gitlab/platform.example.yml
```

Signs in as the example developer, lead, release manager, security reviewer, the developer
assigned to the isolated customer and two project managers who have no GitLab account, through the same door a person's computer uses (WebDAV),
and tries what each should and should not be able to do. Prints PASS or FAIL per scenario.
To sign in it replaces the passwords of the example accounts it uses with random ones, never
shown and replaced again at the end (Nextcloud does not issue an app password without the
account's own password). Set a password again to sign in by hand afterwards. It removes the
few files it writes. It runs only when the file says
`simulation: {enabled: true}`, and needs `documents.url`.

## Other settings

- `documents.readme_files: false` and `documents.templates: false` give folders only: no
  `Readme.md` in the areas and nothing in `Templates`. Switch them on later and apply again;
  a file that exists is not overwritten unless it is named with `--replace`.
- Without a `documents.publish` section no account is created for release pipelines.

- `documents.empty_home_for_new_accounts: true` stops Nextcloud from filling every new
  person's home with its sample files. It affects accounts created afterwards.
- `documents.run` is how to reach Nextcloud's command line; the default suits the Docker
  deployment of this repository.

## Replacing the publisher's app password

Do this whenever the app password may have been seen (a log, a screen share, a chat), and at
any time as routine. Removing the account removes every app password it had; the next apply
creates the account again with a new one. Nothing published is lost: the files belong to the
Team folder, not to the account.

```bash
# where Nextcloud runs
sudo docker exec -u www-data nextcloud-app-1 php occ user:delete gitlab-publisher
sudo rm -f /etc/matrix-platform/nextcloud-publisher-token
sudo python3 nextcloud/configure.py apply --config <your file>
```

Then carry the new token file to the GitLab machine (same path, root only, never on screen)
and apply `gitlab/opentofu` there. Previews and applies show the password as
`(sensitive value)`; the other three publishing variables are shown the same way.

## Status

Tested against a stand-in (`tests/test_nextcloud_structure.py`) and exercised on the local lab.
Still to come: a read-only account for a support assistant, when that assistant is built.
