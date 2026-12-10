# Adding a person

One command per machine adds a person to all four tools and sets a first password.
`scripts/onboard.py` finds out by itself which tools live on the machine it runs on.

**Order matters:** the machine with Nextcloud, Mattermost and OpenProject first, the GitLab
machine last. GitLab picks up what the other tools create.

## Before you start

- Choose the username (the same on every tool), the name as it should be shown, the email
  address and the team or teams (`developers`, `leads`, ...; several separated by commas).
- Make a first password on your own computer and keep it out of any chat:
  `openssl rand -base64 15`
- On each machine: `cd ~/matrixlab && git pull`

## 1. On the machine with Nextcloud, Mattermost and OpenProject

```bash
cd ~/matrixlab && sudo python3 scripts/onboard.py add jdoe "Jane Doe" jane@example.com developers
```

## 2. On the GitLab machine

```bash
cd ~/matrixlab && sudo python3 scripts/onboard.py add jdoe "Jane Doe" jane@example.com developers
```

## What it asks you

| Question | What to check before answering `yes` |
|---|---|
| Write this to the platform file? | Only this person's lines differ: one under `users`, one per team. |
| Apply this to nextcloud / mattermost / openproject? | Every line names this person. Lines that do not are listed again under `NOTE`. |
| GitLab: `Apply these changes?` | The summary above it ended with `0 to destroy` and "the checks pass". |
| First password (hidden), twice | The password you made; the same one on both machines. |

The script stops by itself, before GitLab is touched, when the GitLab preview would destroy
or replace anything, touches `dev/pocs` or `dev/demos`, or changes something that is not
about this person.

## Afterwards

- Give the person the username and the first password outside any chat.
- GitLab and OpenProject make them choose a new password at the first sign-in. Nextcloud
  and Mattermost cannot: ask them to change it there themselves.
- Two-factor authentication: enforced by GitLab, Nextcloud and OpenProject. Mattermost
  (Team Edition) can only report who has not switched it on: the Mattermost preview prints a
  warning per person until they have.

## Only a new first password

For somebody who already has the accounts (a forgotten password while no email is sent):

```bash
cd ~/matrixlab && sudo python3 scripts/onboard.py password jdoe
```

Run it on both machines. With `--password-stdin` it reads the password from standard input
instead of asking, so a wrapper of your own can send one password to both machines over
SSH. If one tool refuses, the script says so and prints the command to
do that one by hand; the other tools are still done.

## What it never does

It never deletes or removes anything, never shows a password, never puts one on a command
line and never writes one to a file. A copy of the platform file as it was is kept next to
it as `platform.yml.before-<username>`. Running it again for the same person is safe.
