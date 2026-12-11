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

## What is not in the file

The customers' own people. Add them in Zammad by hand, with their organisation, or let them
appear when they first write in and then set their organisation.

## Tickets and developer work

A ticket is support's own unit of work. When it needs a developer, support creates a work
package in the customer's project in OpenProject (`cust-bank-a`) and notes the ticket number
in it, and the work package's link in the ticket. A lead decides whether it belongs on a
product's roadmap and moves or links it there. From there the chain is the one already in
place: `OP#<number>` in the merge request, the release, the announcement.

Zammad and OpenProject have no integration of their own; creating the work package from the
ticket automatically is planned, not built.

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
as made-up people of each customer and of none, and checks 24 things: a customer's ticket
goes to that customer's queue by itself, and a customer cannot send one to another queue;
agents read and answer only the queues the file gives them; a customer's people see their
own organisation's tickets and nobody else's; an internal note stays internal; a ticket from
somebody unknown waits in intake until an agent moves it; a developer has no account; and a
queue given by hand is reported. The made-up people are switched off again and the tickets
deleted at the end.

## Status

Proven against a stand-in server in `tests/test_zammad_structure.py`. On the lab (Hyper-V,
11 December 2026): structure applied, a second run changes nothing. Not rolled out anywhere else.
