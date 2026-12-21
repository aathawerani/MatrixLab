# Chat in Mattermost, from the same file as GitLab and Nextcloud

`mattermost/configure.py` builds the chat structure in Mattermost from the platform file
(`gitlab/platform.example.yml`, or your private copy of `gitlab/platform.starter.yml`). Teams,
products and customers are written once and mean the same thing in all three systems.

```bash
sudo python3 mattermost/configure.py plan  --config <file>    # show, change nothing
sudo python3 mattermost/configure.py apply --config <file>
```

Run it on the machine where Mattermost runs. On a server that is already in use, run
`sudo python3 mattermost/configure.py account --config <file>` once before the first preview:
it creates only the tools' own administrator account, after which a preview can look inside
the server and shows exactly what would change. An existing team is used as it is when
`chat.team.name` names it.

## What it makes

| From the file | In Mattermost |
|---|---|
| `chat.team` | One team, joined by invitation only |
| `chat.teams` and every isolated customer's team | The people who get a place in chat. Each joins the team. |
| `chat.channels` | The named channels. `private: true` and `members: [team, ...]` restrict one. |
| `products` (with `chat.product_channels`) | One public channel per product: `payments-dev` |
| `customers` (with `chat.customer_channels`) | One **private** channel per customer: `cust-bank-a` |
| `post: true`, product and customer channels | An incoming webhook for release pipelines, locked to that channel |
| `chat.settings` | Server settings, as `Section.Key: value` |

A customer's channel holds exactly the people who can see that customer in GitLab: the teams
invited into the `customers` group, plus the customer's own team when it is `isolated`, or
`customer_default_team` when it is not. A developer who is not on an isolated customer's team
does not see that its channel exists.

A team marked `gitlab: false` under `teams` (project managers) has no place in GitLab at all,
so nothing above gives it a customer. Name it under `chat.customer_channels.teams`: its people
join every customer's channel, except an isolated customer's. For that one, list the person
under the customer's `members`; GitLab ignores them there.

## Rules it follows

- It never deletes a channel, a team or an account, and never removes anybody from a channel.
  Somebody in a private channel who is not in the file is reported as a warning.
- It never turns a private channel into a public one (that would show its history to
  everybody) or the reverse; a difference is reported.
- The server is kept closed: nobody joins without an account made for them.
- Accounts under `users` are created with a random password nobody knows. In a lab the
  simulation sets passwords; on a real server an administrator sets a first password or the
  person uses "forgot password" once outgoing email works.

### Somebody renamed themselves in chat

Mattermost lets people change their own username. The tool looks people up by the username in
the file; when that is not found, it looks for the account with the person's email. If there
is one, it is the same person: they keep their place in the team and channels, nothing is
created, and the run says so (`dana is called d.developer in Mattermost ...`). To stop the
note, record the name in the file: `chat.usernames: {dana: d.developer}`.

Nothing else depends on the chat username. GitLab, Nextcloud and OpenProject have accounts of
their own, and GitLab posts to a channel's address, not to a person. Only mentions change:
people type the new name.

If Mattermost refuses to create an account for some other reason, that person is left out of
the run with a warning and everybody else is done as usual.

## Secrets it keeps

Both are root-only files under `/etc/matrix-platform`, and neither is ever printed.

| File | What it is |
|---|---|
| `mattermost-tools-password` | Password of `matrix-tools`, the administrator account the tools use. The first run creates the account through Mattermost's local mode (`chat.run`), so no password has to be typed. |
| `mattermost-webhooks.json` | Channel to webhook address. An address lets anybody who has it post to that channel, so it is treated as a password. `gitlab/opentofu` will hand these to release pipelines. |

Where local mode is not available, create a personal access token for an administrator, put
it in a root-only file and name it as `chat.token_file`. The tool then uses that account and
creates none.

## Two-factor authentication

The open-source edition lets people switch two-factor on but cannot force it. With
`chat.require_two_factor: true`, every preview and apply names the accounts in the file that
have not switched it on:

```
  WARNING  dana has not switched on two-factor authentication
```

Run the preview after giving somebody an account, and from time to time: it is the check that
replaces the lock.

## What the edition does not offer

The open-source Team Edition keeps the full message history but has no single sign-on, cannot
force two-factor authentication on (people can still switch it on for themselves), and cannot
make a channel read-only for some members. "Only leads post in announcements" is therefore an
agreement, not a rule the server enforces.

## What GitLab posts

`gitlab/opentofu` reads the webhook file and connects every product and customer repository:

| In GitLab | Posted to | How |
|---|---|---|
| Merge request opened, merged or closed; a failed pipeline on the main or a protected branch, in a product | `<product>-dev` | GitLab's Mattermost notifications |
| The same, in a customer's repository | `cust-<customer>` | GitLab's Mattermost notifications |
| A product version is tagged (`v2.3.1`) | `releases`, with links to the tag and the support pack in Nextcloud | the `announce-release` job of the central pipeline |
| A customer build is tagged (`v2.3.1+bank-a.1`) | `cust-<customer>`, with links to the tag and the delivery record | the `announce-release` job |

It is one-way. GitLab posts to Mattermost; Mattermost has no access to GitLab or to code. The
announcement runs after `publish-documents`, so its link to the documents already works, and a
chat that is down never fails a release (the job shows a warning).

Order matters on a new installation: `mattermost/configure.py apply` first (it writes the
webhook file), then `gitlab/opentofu`. Where the two run on different machines, carry the file
to the GitLab machine at the same path, root only, without displaying it.

GitLab refuses to send notifications to private addresses. Where the chat is reached by one
(a lab), name it in `instance.allow_local_requests_to`.

## Proving it (lab only)

```bash
sudo python3 mattermost/simulate.py --config gitlab/platform.example.yml
```

Acts as a developer, a developer on an isolated customer's team and a lead, through
Mattermost's own API, and checks 16 things: each finds exactly their channels and can write
there; the isolated customer's channel cannot be found, searched, read, joined or written to
by an outsider, even with its internal id; a stranger cannot register; a member cannot read
the posting addresses; one channel's posting address cannot write into another channel; and a
project manager, who has no GitLab account, is in exactly the channels the file gives them.

One scenario records a limit instead of a rule. In this edition any member of a private
channel can add a colleague to it, and the server cannot be told otherwise. The simulation
does exactly that and then checks that the structure tool's preview reports the outsider. So
run `mattermost/configure.py plan` regularly on a real server: a warning there is how an
unwanted member of a customer channel is noticed.

It acts as people through personal access tokens it creates and removes; passwords are not
touched. Its messages carry `sim-<run>` and are deleted at the end.

Changing an account by hand, where Mattermost runs with local mode on (prefix with
`sudo docker exec -it mattermost-app-1` for the Docker deployment, `sudo -u mattermost` for a
native one):

```bash
mmctl --local user list
mmctl --local user edit email <user> <new address>
mmctl --local user create --email <address> --username <name> --firstname <name> --password "$(openssl rand -base64 18)Aa1!"
mmctl --local user change-password <user>      # asks at a hidden prompt
```

Mattermost allows one account per email address. To keep an administration account apart from
a personal one with a single mailbox, give the administration account a plus-address.

A server installed from Mattermost's package is converted with
`documentation/runbooks/mattermost-team-edition.md`.

## Status

Proven on the lab: installation (Team Edition), the structure tool (a second run changes
nothing), GitLab's notifications and the two release announcements (`gitlab/simulate.py`,
R17 and R18). `mattermost/simulate.py` is tested against a stand-in; `scripts/lab/prove.sh`
runs all of it from clean Ubuntu.
