# Chat in Mattermost, from the same file as GitLab and Nextcloud

`mattermost/configure.py` builds the chat structure in Mattermost from the platform file
(`gitlab/platform.example.yml`, or your private copy of `gitlab/platform.starter.yml`). Teams,
products and customers are written once and mean the same thing in all three systems.

```bash
sudo python3 mattermost/configure.py plan  --config <file>    # show, change nothing
sudo python3 mattermost/configure.py apply --config <file>
```

Run it on the machine where Mattermost runs.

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

## Rules it follows

- It never deletes a channel, a team or an account, and never removes anybody from a channel.
  Somebody in a private channel who is not in the file is reported as a warning.
- It never turns a private channel into a public one (that would show its history to
  everybody) or the reverse; a difference is reported.
- The server is kept closed: nobody joins without an account made for them.
- Accounts under `users` are created with a random password nobody knows. In a lab the
  simulation sets passwords; on a real server an administrator sets a first password or the
  person uses "forgot password" once outgoing email works.

## Secrets it keeps

Both are root-only files under `/etc/matrix-platform`, and neither is ever printed.

| File | What it is |
|---|---|
| `mattermost-tools-password` | Password of `matrix-tools`, the administrator account the tools use. The first run creates the account through Mattermost's local mode (`chat.run`), so no password has to be typed. |
| `mattermost-webhooks.json` | Channel to webhook address. An address lets anybody who has it post to that channel, so it is treated as a password. `gitlab/opentofu` will hand these to release pipelines. |

Where local mode is not available, create a personal access token for an administrator, put
it in a root-only file and name it as `chat.token_file`. The tool then uses that account and
creates none.

## What the edition does not offer

The open-source Team Edition keeps the full message history but has no single sign-on, cannot
force two-factor authentication on (people can still switch it on for themselves), and cannot
make a channel read-only for some members. "Only leads post in announcements" is therefore an
agreement, not a rule the server enforces.

## Status

Proven on the lab: installation (`configuration/roles/mattermost`, Team Edition). The structure
tool is tested against a stand-in for Mattermost (`tests/test_mattermost_structure.py`); its
first run against a real server is the next step. Posting from GitLab and the simulation follow.
