# Support desk (Zammad)

`configure.py` sets up Zammad from the same platform file as GitLab, the documents, chat and
planning, so a team or a customer has one name everywhere.

```bash
sudo python3 zammad/configure.py plan  --config gitlab/platform.example.yml   # preview
sudo python3 zammad/configure.py apply --config gitlab/platform.example.yml
```

Run it on the machine where Zammad runs.

## What it makes

| From the file | In Zammad |
|---|---|
| always | The first administrators, which closes the setup wizard a fresh Zammad shows to whoever opens it: `matrix-tools` for the tool and `admin` for a person |
| always | Nobody registers by themselves |
| `customers` | An organisation per customer, for the customer's own people |
| `customers` | A queue per customer (`cust-bank-a`; Zammad calls a queue a group), and a queue `Support` for tickets whose customer is not known yet |
| `customers` | A rule per customer: a new ticket from somebody in that organisation goes straight into the customer's queue |
| `tickets.sla` | Response promises (SLAs): how soon a ticket gets its first answer and its solution, in working hours, by priority |
| `tickets.chat` | A notice in Mattermost for every new ticket and every ticket that runs late |
| `tickets.developers` | A macro **Send to developers** that creates a work package in the customer's project in OpenProject |
| `tickets.teams` | Their people are agents, each working in the queues of the customers they see everywhere else |
| `tickets.require_two_factor` | Administrators and agents cannot sign in without two-factor authentication |

## Who sees which tickets

The same rule as in GitLab, the documents, chat and planning. Teams that GitLab invites into
the customers group (leads) work in every customer's queue. The other teams named under
`tickets.teams` (support) work in the queue of every customer that is not isolated. An
isolated customer's queue is otherwise open only to the people listed under that customer:
in the example `sue` answers `bank-b`, `sid` does not see its tickets.

Only the people of `tickets.teams` get an account. Developers and project managers work on
what a ticket leads to, in OpenProject and GitLab, not in Zammad.

A customer who opens a ticket cannot choose a queue: it starts in `Support` and the
customer's rule moves it at once. A ticket from somebody Zammad does not know stays in
`Support`, which every agent sees, until an agent assigns it to a customer.

## Notices in chat

With `tickets.chat` in the file, Zammad tells Mattermost about two things:

| Event | Where it is named |
|---|---|
| A new ticket of a customer | That customer's channel (`cust-bank-a`) |
| A new ticket of somebody the desk does not know | `tickets.chat.unknown_sender` (`support`) |
| A ticket that has run past its promised time | The same channel, and `tickets.chat.late_tickets` (`escalations`, the leads) |

A notice is one line: the ticket's number and title, who opened it, its priority, a link. The
customer's own words stay in the support desk. Because a customer's tickets are named only in
that customer's channel, an isolated customer's tickets are named only to the people who may
see them. Replies are not announced; a late ticket is announced at most once a day.

The posting addresses are the ones `mattermost/configure.py` keeps in its root-only file, so
apply Mattermost first: a channel needs `post: true` under `chat` to have one. Zammad stores
the address with the notice; only Zammad's administrators can read it there.

## Email

With `tickets.email` in the file, Zammad reads one mailbox (IMAP) and answers through one
mail server (SMTP):

```yaml
tickets:
  email:
    address: support@acme.example
    name: Acme Support
    inbound:  {host: imap.acme.example, port: 993, security: tls, user: support@acme.example}
    outbound: {host: smtp.acme.example, port: 587, security: starttls, user: support@acme.example}
    password_file: /etc/matrix-platform/zammad-mail-password
    customer_domains: {bank-a: bank-a.example}
```

- Mail to the address becomes a ticket in the intake queue, and the customer's rule moves it
  to the customer's queue, exactly as for a ticket opened in the browser. Zammad looks for
  new mail every half minute and removes what it has fetched from the mailbox.
- Every queue answers as the same address; an agent's answer of type email goes to the
  customer's mailbox, and the customer's reply is added to the same ticket.
- Zammad's own notices (a password link, a note to an agent) go out through the same server.
- `customer_domains`: somebody new who writes from a customer's domain belongs to that
  customer at once, so even their first mail goes to the right queue. Without it, mail from
  somebody unknown waits in intake until an agent sets their organisation.
- The password is read from the file and never shown; the tool compares a fingerprint of it,
  so a changed password is taken over on the next run. Without the file, email is left out
  with a warning. `security` is `none`, `starttls` or `tls`.

**On a lab** the mail server is the `testmail` application (GreenMail): it accepts any
address and any password and delivers nothing outside the lab, which is what lets the
simulation play a customer. `test_server: true` in the example file says so; the simulation
sends and reads mail only then. In real use, point `tickets.email` at a shared mailbox of the
mail service you already have, and leave `test_server` out.

## What is not in the file

The customers' own people. Add them in Zammad by hand, with their organisation, or let them
appear when they first write in (with `customer_domains`, already in their organisation).

## Tickets and developer work

A ticket is support's own unit of work. When it needs a developer, the agent uses the macro
**Send to developers** on the ticket (with `tickets.developers` in the file). Zammad then asks
OpenProject for a work package in that customer's project (`cust-bank-a`): its subject is the
ticket's title and number, its description links back to the ticket, and the customer's own
words stay in the ticket. The ticket gets an internal note saying so. A lead decides whether
the work belongs on a product's roadmap and moves or links it there. From there the chain is
the one already in place: `OP#<number>` in the merge request, the release, the announcement.

How it works: the macro puts the tag `to-developers` on the ticket and adds an internal note
(Zammad runs its rules when a ticket or its messages change, not when only a tag does). A rule
per customer sees the tag, calls OpenProject, and takes the tag off again, so a ticket is sent once per use
of the macro. OpenProject is called with the account `openproject/configure.py` makes for
this (`planning.zammad`), which may add work packages in customers' projects and nothing else;
so apply OpenProject first. Zammad keeps that account's token with the call, where only
Zammad's administrators can reach it.

What it does not do: Zammad does not read OpenProject's answer, so the work package's number
is not written onto the ticket. Find it in OpenProject by the ticket's number. A ticket of
somebody the desk does not know belongs to no customer and is not sent: give it a customer first.

## Rules it follows

- It creates accounts only for people under `users` in the file; anybody else must have an
  account already, and is reported if not.
- It never deletes anything and never takes a queue away from anybody. An agent who works in
  a customer's queue without a place there according to the file is reported as a warning.
- The sample customer, organisation and group Zammad creates at its first start are left alone.

## Secrets it keeps

| File (root only) | What |
|---|---|
| `/etc/matrix-platform/zammad-tools-token` | Access token of `matrix-tools`. No password of that account is kept anywhere. |

The account `admin` is created with a random password that is kept nowhere. Set one at a
hidden prompt before signing in:

```bash
read -rsp 'New password for the Zammad admin (10 or more characters, upper and lower case, a digit): ' P && echo && sudo docker exec -e P="$P" zammad-zammad-railsserver-1 bundle exec rails r 'UserInfo.current_user_id = 1; u = User.find_by(login: "admin"); u.password = ENV["P"]; puts(u.save ? "password set" : u.errors.full_messages.join("; "))' 2>/dev/null | tail -1; unset P
```

## Example tickets for a lab

```bash
sudo python3 zammad/demo.py --config gitlab/platform.example.yml            # add them
sudo python3 zammad/demo.py --config gitlab/platform.example.yml --remove   # take them away
```

Adds a few made-up people of each customer and seven tickets in different states, with
answers, an internal note, owners and priorities, so that somebody new can sign in and see a
desk in use. It then asks at a hidden prompt for one password and sets it for those made-up
people and the example agents. Lab only: it refuses a file without `simulation: {enabled: true}`.

## How a customer's own people use it

They open the same address as the agents and sign in with their email address. They see only
the customer side: **My tickets**, their organisation's tickets, the state of each one, every
answer (never an internal note), and a button for a new ticket. Agents see the full desk.

Their account is made by an agent or administrator (**Manage → Users**, with the organisation
set), or appears when they first write in by email. Without outgoing mail Zammad cannot send
them a link to choose a password, so on a lab an administrator sets it.

## Proving it

```bash
sudo python3 zammad/simulate.py --config gitlab/platform.example.yml     # lab only
```

Signs in as two support agents (one assigned to the isolated customer, one not), a lead, and
as made-up people of each customer and of none, and checks 38 things: a customer's ticket
goes to that customer's queue by itself, and a customer cannot send one to another queue;
agents read and answer only the queues the file gives them; a customer's people see their
own organisation's tickets and nobody else's; an internal note stays internal; a ticket from
somebody unknown waits in intake until an agent moves it; a developer has no account; a
queue given by hand is reported; and each new ticket is named in its own customer's chat
channel and in no other; a ticket sent to the developers becomes a work package in its
own customer's project, once; and, on a lab with the test mail server, an email to the
support address becomes a ticket in the customer's queue, the agent's answer arrives in the
customer's mailbox, a newcomer from an isolated customer's domain lands in that customer's
queue, and a stranger's mail waits in intake. (That a late ticket is announced is not part of it: Zammad looks for
late tickets on its own schedule.) The made-up people are switched off again and the tickets
deleted at the end.

## Things worth knowing before you wonder

- **The account `admin` sees no tickets.** It administers Zammad and is deliberately not an
  agent, so it works in no queue. A ticket link in a chat notice opens the ticket for an
  agent; for `admin` it lands somewhere else. Sign in as an agent to look at tickets.
- **A tag alone does not run Zammad's rules.** Rules run when a ticket changes or a message
  is added to it; a tag is stored beside the ticket. That is why **Send to developers** also
  adds an internal note.
- **Zammad tries rules and SLAs in alphabetical order of their names.** The names here are
  chosen with that in mind: "High priority" is tried before "Standard".
- **The first run closes the setup wizard.** Until `configure.py apply` has run, a fresh
  Zammad offers whoever opens it the chance to become its administrator.
- **Working hours for SLAs are Zammad's default calendar.** Set its hours and time zone in
  Zammad (Manage, Calendars) before relying on escalation times.

## Status

Proven against a stand-in server in `tests/test_zammad_structure.py`, and on the lab (Hyper-V,
11 December 2026):

| What | How it was proven |
|---|---|
| Structure, SLAs, notices, hand-over | Applied; a second run changes nothing |
| Who sees which ticket; routing; notices of new tickets; ticket to work package | `simulate.py`, T1 to T33 |
| Email in and out (T34 to T38) | `simulate.py`, 38 of 38 on 12 December 2026, with the lab's test mail server: mail became tickets in the right queues and the agent's answer arrived in the customer's mailbox |
| Notice of a late ticket | Seen by hand: one ticket marked late, the line appeared in the customer's channel and in `escalations` |
| The macro **Send to developers** in the browser | Clicked by hand: internal notes on the ticket, work package in the customer's project |

Not rolled out anywhere else. Not there yet: email (in and out), which is how most tickets
arrive in real use; and writing the work package's number back onto the ticket.
