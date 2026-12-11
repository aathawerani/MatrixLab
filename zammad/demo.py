#!/usr/bin/env python3
"""Fill the lab's support desk with example tickets, so people can see how it works. LAB ONLY.

    sudo python3 zammad/demo.py --config gitlab/platform.example.yml            # add them
    sudo python3 zammad/demo.py --config gitlab/platform.example.yml --remove   # take them away

Adds a few made-up people of each customer (and one of no customer) and a handful of tickets
in different states: new, being worked on, waiting, closed; with answers, an internal note,
owners and priorities. Run it again and it adds only what is missing.

It then asks, at a hidden prompt, for one password and sets it for these made-up people and
for the example agents, so you can sign in as any of them. Press Enter to leave the passwords
alone. The password is not stored or shown.

Refuses to run unless the file says `simulation: {enabled: true}`.
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import importlib.util
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402

_spec = importlib.util.spec_from_file_location("matrix_zammad_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(structure)

MARK = "[demo]"     # every demo ticket's title ends with it: that is how they are found again


def people(open_customer: str, secret: str) -> list[dict]:
    """The customers' own people. `customer: None` is somebody the desk does not know."""
    return [
        {"key": "asha", "first": "Asha", "last": "Karim", "email": f"asha@{open_customer}.example", "customer": open_customer},
        {"key": "omar", "first": "Omar", "last": "Sheikh", "email": f"omar@{open_customer}.example", "customer": open_customer},
        {"key": "bilal", "first": "Bilal", "last": "Raza", "email": f"bilal@{secret}.example", "customer": secret},
        {"key": "nadia", "first": "Nadia", "last": "Haider", "email": "nadia@fintech-startup.example", "customer": None},
    ]


def tickets(open_customer: str, secret: str, agent: str, assigned: str) -> list[dict]:
    """What the desk looks like on an ordinary day. `talk` is (who, text, internal)."""
    return [
        {"title": "Settlement report for yesterday is empty", "by": "asha", "queue": open_customer, "state": "open",
         "priority": "3 high", "owner": agent, "talk": [
             ("asha", "The settlement report we download every morning has only the header row today. "
                      "Yesterday's was fine. Finance needs it before noon.", False),
             (agent, "Thank you, we can reproduce it. The report job ran before the day was closed. "
                     "We are checking why and will send the report by hand within the hour.", False),
             (agent, "Looks like the scheduler change in the last release. Work package raised for the developers; "
                     "report sent to the customer by hand.", True)]},
        {"title": "How do we add a new merchant category?", "by": "omar", "queue": open_customer, "state": "closed",
         "priority": "2 normal", "owner": agent, "talk": [
             ("omar", "We need a category for utility bill payments. Is that something we can do ourselves?", False),
             (agent, "Yes: Administration, Reference data, Merchant categories, New. The operations guide in the "
                     "support pack has a page on it. Tell us if anything is unclear.", False),
             ("omar", "Found it, done. Thank you.", False)]},
        {"title": "Wallet top-up fails for amounts above 50,000", "by": "asha", "queue": open_customer, "state": "new",
         "priority": "2 normal", "owner": None, "talk": [
             ("asha", "Since Monday, top-ups above 50,000 are declined with 'limit exceeded'. "
                      "Our configured limit is 200,000.", False)]},
        {"title": "Request: export transactions as CSV", "by": "omar", "queue": open_customer, "state": "pending reminder",
         "priority": "1 low", "owner": agent, "pending_days": 3, "talk": [
             ("omar", "Our auditors ask for a CSV export of the transaction list. Is that planned?", False),
             (agent, "It is on the roadmap for the next version. We will confirm the date after this week's "
                     "planning and come back to you.", False)]},
        {"title": "Duplicate reference rejected during cut-over rehearsal", "by": "bilal", "queue": secret, "state": "open",
         "priority": "3 high", "owner": assigned, "talk": [
             ("bilal", "In last night's rehearsal about forty payments were rejected as duplicates. "
                       "They were re-sent after the timeout, with the same reference.", False),
             (assigned, "Understood. Re-sending with the same reference should be accepted once and ignored after "
                        "that. Please send us the rejected references and the times.", False)]},
        {"title": "Certificate renewal for the test environment", "by": "bilal", "queue": secret, "state": "new",
         "priority": "2 normal", "owner": None, "talk": [
             ("bilal", "The certificate of our test environment expires on the 28th. What do you need from us?", False)]},
        {"title": "Is there a sandbox we can try?", "by": "nadia", "queue": None, "state": "new",
         "priority": "2 normal", "owner": None, "talk": [
             ("nadia", "We are evaluating payment platforms. Is there a sandbox or a demo we could use?", False)]},
    ]


def post_when_allowed(api, path: str, body: dict, sleep=time.sleep):
    """An agent may write on a ticket only once it is in a queue of theirs; the rule that moves
    it there runs a moment after the ticket is made."""
    for attempt in range(6):
        try:
            return api.post(path, body)
        except structure.ApiError as exc:
            if exc.status != 403 or attempt == 5:
                raise
            sleep(2)


class Demo:
    def __init__(self, cfg: dict, api, local, out=print):
        self.cfg, self.out = cfg, out
        self.tool = structure.Structure(cfg, api, local, apply=False, out=lambda line: None)
        self.tool.sign_in()
        if not self.tool.signed_in:
            raise ConfigError("cannot sign in to Zammad: run zammad/configure.py apply first")
        self.api, self.local = self.tool.api, local
        self.tool.read()
        customers = cfg.get("customers") or {}
        isolated = sorted(c for c, e in customers.items() if (e or {}).get("isolated"))
        opened = sorted(c for c in customers if c not in isolated)
        if not isolated or not opened:
            raise ConfigError("the demo needs a customer that is isolated and one that is not")
        self.open_customer, self.secret = opened[0], isolated[0]
        agents = self.tool.agents()
        secret_queue = self.tool.queue(self.secret)
        sees_all = {u for t in (cfg.get("access") or {}).get("customers") or {} if t in self.tool.teams
                    for u in self.tool.members(t)}
        self.agent = next(a for a in agents if secret_queue not in self.tool.queues_of(a))
        self.assigned = next(a for a in agents if secret_queue in self.tool.queues_of(a) and a not in sees_all)
        self.lead = next(a for a in agents if a in sees_all)
        self.people = people(self.open_customer, self.secret)
        self.token_ids: list[int] = []

    def as_people(self, logins: list[str]) -> dict:
        answer = self.local.server_side({"tokens_for": logins})
        if answer.get("errors"):
            raise ConfigError("; ".join(answer["errors"]))
        self.token_ids += [t["id"] for t in answer["tokens"].values()]
        return {login: self.api.as_user(t["value"]) for login, t in answer["tokens"].items()}

    def ensure_people(self) -> None:
        self.out("The customers' own people")
        role = self.tool.roles["Customer"]
        for person in self.people:
            organization = self.tool.organizations[person["customer"]]["id"] if person["customer"] else None
            found = self.tool.users.get(person["email"])
            if found and found.get("active", True) and found.get("organization_id") == organization:
                continue
            body = {"active": True, "organization_id": organization, "role_ids": [role]}
            if found:
                self.tool.users[person["email"]] = self.api.put(f"/users/{found['id']}", body)
            else:
                self.tool.users[person["email"]] = self.api.post("/users", {
                    **body, "login": person["email"], "email": person["email"], "firstname": person["first"],
                    "lastname": person["last"], "password": structure.strong_password()})
            self.out(f"  added    {person['first']} {person['last']} <{person['email']}>, "
                     f"{'of ' + person['customer'] if person['customer'] else 'of no customer'}")

    def ensure_tickets(self) -> None:
        self.out("Tickets")
        apis = self.as_people([self.agent, self.assigned, self.lead, *(p["email"] for p in self.people)])
        lead = apis[self.lead]                       # sees every queue
        by_key = {p["key"]: p["email"] for p in self.people}
        existing = {t["title"] for t in lead.all("/tickets")}
        states = {s["name"]: s["id"] for s in lead.all("/ticket_states")}
        priorities = {p["name"]: p["id"] for p in lead.all("/ticket_priorities")}
        for ticket in tickets(self.open_customer, self.secret, self.agent, self.assigned):
            title = f"{ticket['title']} {MARK}"
            if title in existing:
                continue
            queue = self.tool.queue(ticket["queue"]) if ticket["queue"] else self.tool.intake
            first_by, first_text, _ = ticket["talk"][0]
            # The customer opens it, as they would in the browser: it starts in intake and the
            # customer's rule moves it.
            made = apis[by_key[first_by]].post("/tickets", {
                "title": title, "group_id": self.tool.groups[self.tool.intake]["id"],
                "customer_id": self.tool.users[by_key[first_by]]["id"],
                "article": {"subject": ticket["title"], "body": first_text, "type": "note", "internal": False}})
            for who, text, internal in ticket["talk"][1:]:
                post_when_allowed(apis[by_key.get(who, who)], "/ticket_articles", {
                    "ticket_id": made["id"], "body": text, "type": "note", "internal": internal, "content_type": "text/plain"})
            update: dict = {"state_id": states[ticket["state"]], "priority_id": priorities[ticket["priority"]]}
            if ticket["owner"]:
                update["owner_id"] = self.tool.users[ticket["owner"]]["id"]
            if ticket.get("pending_days"):
                when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=ticket["pending_days"])
                update["pending_time"] = when.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            lead.put(f"/tickets/{made['id']}", update)
            self.out(f"  added    {ticket['title']} ({ticket['state']}, in {queue}"
                     f"{', owner ' + ticket['owner'] if ticket['owner'] else ''})")

    def set_passwords(self, password: str) -> None:
        self.out("Passwords")
        for login in [*(p["email"] for p in self.people), *self.tool.agents()]:
            try:
                self.api.put(f"/users/{self.tool.users[login]['id']}", {"password": password})
                self.out(f"  set      {login}")
            except structure.ApiError as exc:
                raise ConfigError(f"Zammad did not accept that password: {exc}") from None

    def remove(self) -> None:
        self.out("Removing the demo tickets and switching the made-up people off")
        lead = self.as_people([self.lead])[self.lead]
        for ticket in lead.all("/tickets"):
            if ticket["title"].endswith(MARK):
                self.api.request("DELETE", f"/tickets/{ticket['id']}")
                self.out(f"  removed  {ticket['title']}")
        for person in self.people:
            found = self.tool.users.get(person["email"])
            if found and found.get("active", True):
                self.api.put(f"/users/{found['id']}", {"active": False})
                self.out(f"  off      {person['email']}")

    def close(self) -> None:
        if self.token_ids:
            try:
                self.local.server_side({"revoke": self.token_ids})
            except structure.SupportError:
                pass


def main(argv: list[str] | None = None, ask=getpass.getpass) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--remove", action="store_true", help="take the demo tickets and people away again")
    args = parser.parse_args(argv)
    demo = None
    try:
        cfg = load_config(args.config)
        if not (cfg.get("simulation") or {}).get("enabled"):
            raise ConfigError("simulation.enabled is not true in this file. Demo data is meant for a lab; "
                              "it will not be added with this configuration.")
        desk = cfg.get("tickets") or {}
        demo = Demo(cfg, structure.Api(desk.get("url", "http://localhost:8087")),
                    structure.Local(desk["run"] if "run" in desk else structure.DEFAULT_RUN))
        if args.remove:
            demo.remove()
            return 0
        demo.ensure_people()
        demo.ensure_tickets()
        password = ask("One password for the made-up people and the example agents (Enter: leave passwords alone): ")
        if password:
            demo.set_passwords(password)
        print(f"\nSign in at {desk.get('publish_url') or desk.get('url', 'http://localhost:8087')} as "
              f"{demo.assigned}, {demo.agent} or {demo.lead} (agents), or as {demo.people[0]['email']} or "
              f"{demo.people[2]['email']} (customers).")
        return 0
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (structure.SupportError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        if demo is not None:
            demo.close()


if __name__ == "__main__":
    sys.exit(main())
