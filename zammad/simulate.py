#!/usr/bin/env python3
"""Prove the support desk by using Zammad as the example people. LAB ONLY.

    sudo python3 zammad/simulate.py --config gitlab/platform.example.yml

Signs in as two support agents (one assigned to the isolated customer, one not), a lead, and
as made-up people of two customers and of no customer, and tries what each should and should
not be able to do: open a ticket, see it land in the customer's queue, read and answer it,
keep an internal note internal, and stay out of another customer's tickets. Prints PASS or
FAIL per scenario; exits 1 on any failure.

It works through Zammad's own API. To act as a person it creates an access token for them
from inside the server (passwords are left alone) and removes it at the end. The customers'
people it needs ("sim-...") are created once and switched off again at the end; the tickets
it opens are deleted.

Refuses to run unless the file says `simulation: {enabled: true}`.
"""
from __future__ import annotations

import argparse
import email
import email.header
import email.message
import imaplib
import importlib.util
import smtplib
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402  (gitlab/configure.py: the shared loader)

_spec = importlib.util.spec_from_file_location("matrix_zammad_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(structure)

REFUSED = {401, 403, 404, 422}
DONE = {200, 201}


def call(api, method: str, path: str, body=None):
    """(status, answer) instead of an exception: a refusal is a result here, not an error."""
    try:
        return 200, api.request(method, path, body)
    except structure.ApiError as exc:
        return exc.status, None


class View:
    """What one signed-in person can do."""

    def __init__(self, api, server, user_id: int):
        self.api, self.server, self.user_id = api, server, user_id

    def open_ticket(self, title: str, queue: str | None = None) -> tuple[int, int | None]:
        """Open a ticket as oneself. Without a queue it starts where the desk puts new tickets."""
        status, made = call(self.api, "POST", "/tickets", {
            "title": title, "group_id": self.server.queue_id(queue or self.server.intake), "customer_id": self.user_id,
            "article": {"subject": title, "body": f"{title}: please help.", "type": "note", "internal": False}})
        if made:
            self.server.tickets.append(made["id"])
        return status, (made or {}).get("id")

    def see(self, ticket: int) -> int:
        return call(self.api, "GET", f"/tickets/{ticket}")[0]

    def queue_of(self, ticket: int) -> str | None:
        status, found = call(self.api, "GET", f"/tickets/{ticket}")
        return self.server.queue_name(found["group_id"]) if found else None

    def queues_listed(self) -> set[str]:
        """The queues of every ticket this person is shown."""
        return {self.server.queue_name(t["group_id"]) for t in self.api.all("/tickets")}

    def say(self, ticket: int, text: str, internal: bool) -> int:
        return call(self.api, "POST", "/ticket_articles", {
            "ticket_id": ticket, "body": text, "type": "note", "internal": internal, "content_type": "text/plain"})[0]

    def reads(self, ticket: int) -> list[str]:
        status, articles = call(self.api, "GET", f"/ticket_articles/by_ticket/{ticket}")
        return [a.get("body") or "" for a in articles or []]

    def send_to_developers(self, ticket: int) -> int:
        """What the button "Send to developers" does: the tag, and an internal note with it
        (Zammad runs its rules when a message is added, not when only a tag is)."""
        status = call(self.api, "POST", "/tags/add", {"object": "Ticket", "o_id": ticket, "item": self.server.tag})[0]
        return status if status not in DONE else self.say(ticket, "Sent to the developers.", True)

    def tags(self, ticket: int) -> list[str]:
        status, found = call(self.api, "GET", f"/tags?object=Ticket&o_id={ticket}")
        return (found or {}).get("tags") or []

    def answer_by_email(self, ticket: int, to: str, text: str) -> int:
        return call(self.api, "POST", "/ticket_articles", {
            "ticket_id": ticket, "type": "email", "to": to, "subject": "Re: your request", "body": text,
            "internal": False, "content_type": "text/plain"})[0]

    def find(self, title: str) -> int | None:
        """The ticket with this title, among those this person is shown. It is noted for tidying up."""
        found = next((t["id"] for t in self.api.all("/tickets") if t.get("title") == title), None)
        if found and found not in self.server.tickets:
            self.server.tickets.append(found)
        return found

    def move(self, ticket: int, queue: str) -> int:
        return call(self.api, "PUT", f"/tickets/{ticket}", {"group_id": self.server.queue_id(queue)})[0]


class Server:
    """The real Zammad, reached as the tools' administrator and, per person, with a token of theirs."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        desk = cfg["tickets"]
        self.url = desk.get("url", "http://localhost:8087")
        self.local = structure.Local(desk["run"] if "run" in desk else structure.DEFAULT_RUN)
        self.tool = structure.Structure(cfg, structure.Api(self.url), self.local, apply=False, out=lambda line: None)
        self.tool.sign_in()
        if not self.tool.signed_in:
            raise ConfigError("cannot sign in to Zammad: run zammad/configure.py apply first")
        self.api = self.tool.api
        self.intake = self.tool.intake
        self.tool.read()
        self.tickets: list[int] = []
        self.token_ids: list[int] = []
        self.contacts: list[int] = []
        self.views: dict[str, View] = {}
        self.tag = ((desk.get("developers") or {}).get("tag", "to-developers"))
        self.packages: list[int] = []

    def queue_id(self, name: str) -> int:
        return self.tool.groups[name]["id"]

    def queue_name(self, group_id: int) -> str:
        return next((name for name, g in self.tool.groups.items() if g["id"] == group_id), f"queue {group_id}")

    def prepare_contacts(self, contacts: dict[str, str | None]) -> None:
        """The customers' own people the scenarios need: login -> customer (None: of no customer)."""
        customer_role = self.tool.roles["Customer"]
        for login, customer in contacts.items():
            organization = self.tool.organizations[customer]["id"] if customer else None
            body = {"active": True, "organization_id": organization, "role_ids": [customer_role]}
            found = self.tool.users.get(login)
            if found:
                made = self.api.put(f"/users/{found['id']}", body)
            else:
                made = self.api.post("/users", {**body, "login": login, "email": login, "firstname": "Sim",
                                                "lastname": login.split("@")[0], "password": structure.strong_password()})
            self.tool.users[login] = made
            self.contacts.append(made["id"])

    def sign_in_all(self, logins: list[str]) -> None:
        """One visit inside the server for everybody's token."""
        answer = self.local.server_side({"tokens_for": logins})
        if answer.get("errors"):
            raise ConfigError("; ".join(answer["errors"]) + ": run zammad/configure.py apply first")
        for login, token in answer["tokens"].items():
            self.token_ids.append(token["id"])
            self.views[login] = View(self.api.as_user(token["value"]), self, self.tool.users[login]["id"])

    def sign_in(self, login: str) -> View:
        return self.views[login]

    def has_account(self, login: str) -> bool:
        return login in self.tool.users

    def grant(self, login: str, queue: str, access: list[str]) -> None:
        """Give or take a queue by hand, as an administrator could in Zammad."""
        user = self.api.get(f"/users/{self.tool.users[login]['id']}")
        groups = {str(k): v for k, v in (user.get("group_ids") or {}).items()}
        groups[str(self.queue_id(queue))] = access
        if not access:
            del groups[str(self.queue_id(queue))]
        self.api.put(f"/users/{user['id']}", {"group_ids": groups})

    def chat_holds(self, channel: str, text: str) -> bool | None:
        """Whether a chat channel holds a message with this text; None if chat notices are not set up."""
        if "chat" not in self.__dict__:
            self.chat = None
            if (self.cfg["tickets"].get("chat") and self.cfg.get("chat")):
                spec = importlib.util.spec_from_file_location(
                    "matrix_gitlab_simulate", Path(__file__).resolve().parent.parent / "gitlab" / "simulate.py")
                gitlab_simulate = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(gitlab_simulate)
                self.chat = gitlab_simulate.chat_view(self.cfg)
        return self.chat(channel, text) if self.chat else None

    def mail(self) -> dict | None:
        """The email settings, if this is a lab whose mail server lets anybody send and read."""
        mail = self.cfg["tickets"].get("email") or {}
        return mail if mail.get("test_server") else None

    def send_mail(self, sender: str, subject: str, text: str) -> None:
        """A person writes to the support address, as from their own mail program."""
        mail = self.mail()
        message = email.message.EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, mail["address"], subject
        message.set_content(text)
        with smtplib.SMTP(mail["outbound"]["host"], int(mail["outbound"]["port"]), timeout=30) as smtp:
            smtp.send_message(message)

    def mailbox(self, address: str) -> list[tuple[str, str]]:
        """(subject, text) of everything in a person's mailbox."""
        mail = self.mail()
        found = []
        box = imaplib.IMAP4(mail["inbound"]["host"], int(mail["inbound"]["port"]))
        try:
            box.login(address, "any")
            box.select("INBOX", readonly=True)
            for number in box.search(None, "ALL")[1][0].split():
                message = email.message_from_bytes(box.fetch(number, "(RFC822)")[1][0][1])
                part = message.get_body(("plain", "html")) if hasattr(message, "get_body") else None
                body = ""
                for piece in message.walk():
                    if piece.get_content_maintype() == "text":
                        body += (piece.get_payload(decode=True) or b"").decode(piece.get_content_charset() or "utf-8", "replace")
                found.append((str(email.header.make_header(email.header.decode_header(message.get("Subject", "")))), body))
        finally:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass
        return found

    def forget_strangers(self, addresses: list[str]) -> None:
        """Zammad makes an account for whoever writes in. Note the ones the simulation caused,
        so that tidying up switches them off."""
        users = {u.get("email"): u for u in self.api.all("/users")}
        self.contacts += [users[a]["id"] for a in addresses if a in users]

    def planning(self):
        """OpenProject's API as its tools' administrator; None if the hand-over is not set up."""
        if "planning_api" not in self.__dict__:
            self.planning_api = None
            plan = self.cfg.get("planning") or {}
            if self.cfg["tickets"].get("developers") and plan.get("zammad") is not None:
                spec = importlib.util.spec_from_file_location(
                    "matrix_openproject_configure", Path(__file__).resolve().parent.parent / "openproject" / "configure.py")
                openproject = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(openproject)
                tool = openproject.Structure(self.cfg, openproject.Api(plan.get("url", "http://localhost:8085")), None,
                                             apply=False, out=lambda line: None)
                if tool.sign_in():
                    self.planning_api = tool.api
        return self.planning_api

    def work_package_in(self, text: str) -> str | None:
        """The planning project that holds a work package with this text in its subject.
        None: there is none; "": the hand-over is not set up here."""
        api = self.planning()
        if api is None:
            return ""
        prefix = (self.cfg.get("planning") or {}).get("customer_prefix", "cust-")
        for customer in sorted(self.cfg.get("customers") or {}):
            for package in api.all(f"/projects/{prefix}{customer}/work_packages"):
                if text in (package.get("subject") or ""):
                    if package["id"] not in self.packages:
                        self.packages.append(package["id"])
                    return prefix + customer
        return None

    def run_tool(self) -> list[str]:
        """The structure tool's preview of agents and queues; returns its warnings."""
        tool = structure.Structure(self.cfg, structure.Api(self.url), self.local, apply=False, out=lambda line: None)
        tool.sign_in()
        tool.read()
        tool.ensure_agents()
        return tool.warnings

    def close(self) -> int:
        """Tidy up; returns how many tickets could not be deleted."""
        left = sum(1 for ticket in self.tickets if call(self.api, "DELETE", f"/tickets/{ticket}")[0] not in DONE)
        for user_id in self.contacts:
            call(self.api, "PUT", f"/users/{user_id}", {"active": False})
        for package in self.packages:
            try:
                self.planning_api.request("DELETE", f"/work_packages/{package}")
            except Exception:  # noqa: BLE001  tidying up must not hide the result
                pass
        if self.token_ids:
            try:
                self.local.server_side({"revoke": self.token_ids})
            except structure.SupportError:
                pass
        return left


class Simulation:
    def __init__(self, cfg: dict, server, out=print, run_id: str | None = None, sleep=time.sleep):
        self.cfg, self.server, self.out, self.sleep = cfg, server, out, sleep
        self.run_id = run_id or time.strftime("%m%d%H%M%S")
        self.results: list[tuple[str, str, str, str, bool]] = []
        tool = structure.Structure(cfg, None, None, apply=False, out=lambda line: None)
        self.tool = tool
        customers = cfg.get("customers") or {}
        isolated = sorted(c for c, e in customers.items() if (e or {}).get("isolated"))
        opened = sorted(c for c in customers if c not in isolated)
        if not isolated or not opened:
            raise ConfigError("the simulation needs a customer that is isolated and one that is not")
        self.open_customer, self.secret = opened[0], isolated[0]
        self.open_queue, self.secret_queue = tool.queue(self.open_customer), tool.queue(self.secret)
        agents = tool.agents()
        inside = [a for a in agents if self.secret_queue in tool.queues_of(a)]
        sees_all = {u for t in (cfg.get("access") or {}).get("customers") or {} if t in tool.teams for u in tool.members(t)}
        try:
            self.agent = next(a for a in agents if a not in inside)                       # sid
            self.assigned = next(a for a in inside if a not in sees_all)                  # sue
            self.lead = next(a for a in inside if a in sees_all)                          # lee
        except StopIteration:
            raise ConfigError("the simulation needs an agent who does not see the isolated customer, one who is "
                              "listed under it, and one from a team that sees every customer") from None
        default_team = cfg.get("customer_default_team")
        self.developer = next((tool.desk_user(u) for u in (cfg["teams"].get(default_team) or {}).get("members") or []
                               if tool.desk_user(u) not in agents), None)
        # The customers' own people. They are not in the platform file; these exist for the simulation.
        self.ann = f"sim-ann@{self.open_customer}.example"
        self.amy = f"sim-amy@{self.open_customer}.example"
        self.ben = f"sim-ben@{self.secret}.example"
        self.walk_in = "sim-walk-in@nowhere.example"
        self.contacts = {self.ann: self.open_customer, self.amy: self.open_customer, self.ben: self.secret, self.walk_in: None}

    def record(self, sid: str, text: str, expected: str, observed: str, ok: bool) -> bool:
        self.results.append((sid, text, expected, observed, ok))
        self.out(f"  {'PASS' if ok else 'FAIL'}  {sid}  {text}\n        expected: {expected}; observed: {observed}")
        return ok

    def does(self, sid: str, text: str, status: int, allowed: bool) -> bool:
        ok = status in (DONE if allowed else REFUSED)
        return self.record(sid, text, "allowed" if allowed else "refused",
                           f"{'allowed' if status in DONE else 'refused'} (HTTP {status})", ok)

    def lands(self, sid: str, text: str, ticket: int | None, queue: str) -> None:
        """The rule works right after the ticket is made; look until it has, for a short while."""
        seen = None
        for _ in range(6):
            seen = self.server.sign_in(self.lead).queue_of(ticket) if ticket else None
            if seen == queue:
                break
            self.sleep(5)
        self.record(sid, text, queue, str(seen), seen == queue)

    def told(self, sid: str, text: str, channel: str, title: str) -> None:
        """Zammad posts a moment after the ticket is made: look until it is there, for a while."""
        seen = False
        for _ in range(12):
            seen = bool(self.server.chat_holds(channel, title))
            if seen:
                break
            self.sleep(5)
        self.record(sid, text, f"in {channel}", f"in {channel}" if seen else "NOT there", seen)

    def wait(self, look, tries: int = 24):
        """Look until there is something to see: mail is fetched and sent on Zammad's own schedule."""
        for _ in range(tries):
            seen = look()
            if seen:
                return seen
            self.sleep(5)
        return None

    def packaged(self, sid: str, text: str, title: str, project: str) -> None:
        """OpenProject is asked a moment after the tag is set: look until the work package is there."""
        where = None
        for _ in range(12):
            where = self.server.work_package_in(title)
            if where:
                break
            self.sleep(5)
        self.record(sid, text, f"in {project}", f"in {where}" if where else "NOT there", where == project)

    def run(self) -> int:
        s, rid = self.server, self.run_id
        self.out(f"Simulation run {rid} as {self.agent} (support), {self.assigned} (support, assigned to {self.secret}), "
                 f"{self.lead} (lead), and as people of {self.open_customer}, of {self.secret} and of no customer")
        self.out("        preparing the customers' people and signing in as everybody (about a minute) ...")
        s.prepare_contacts(self.contacts)
        s.sign_in_all([self.agent, self.assigned, self.lead, *self.contacts])
        agent, assigned, lead = (s.sign_in(u) for u in (self.agent, self.assigned, self.lead))
        ann, amy, ben, walk_in = (s.sign_in(u) for u in (self.ann, self.amy, self.ben, self.walk_in))

        self.out("\nA customer opens a ticket")
        status, open_ticket = ann.open_ticket(f"sim-{rid} payment report is empty")
        self.does("T1", f"{self.ann}, of {self.open_customer}, opens a ticket", status, True)
        self.lands("T2", f"it goes to the queue of {self.open_customer} by itself", open_ticket, self.open_queue)
        status, secret_ticket = ben.open_ticket(f"sim-{rid} settlement file rejected")
        self.does("T3", f"{self.ben}, of {self.secret}, opens a ticket", status, True)
        self.lands("T4", f"it goes to the queue of {self.secret} by itself", secret_ticket, self.secret_queue)
        status, sneaky = ann.open_ticket(f"sim-{rid} wrong queue", queue=self.secret_queue)
        landed = lead.queue_of(sneaky) if sneaky else None
        self.record("T5", f"{self.ann} opens a ticket and names the queue of {self.secret} for it",
                    f"refused, or not in {self.secret_queue}",
                    f"refused (HTTP {status})" if not sneaky else f"in {landed}", not sneaky or landed != self.secret_queue)

        self.out("\nWho may read it")
        self.does("T6", f"{self.agent} (support) opens the ticket of {self.open_customer}", agent.see(open_ticket), True)
        self.does("T7", f"{self.agent}, who is not assigned to {self.secret}, opens its ticket", agent.see(secret_ticket), False)
        self.does("T8", f"{self.assigned}, who is assigned to {self.secret}, opens its ticket", assigned.see(secret_ticket), True)
        self.does("T9", f"{self.lead} (leads see every customer) opens the ticket of {self.secret}", lead.see(secret_ticket), True)
        listed = agent.queues_listed()
        self.record("T10", f"the tickets {self.agent} is shown come only from the queues the file gives them",
                    f"nothing from {self.secret_queue}", ", ".join(sorted(listed)) or "none",
                    listed <= set(self.tool.queues_of(self.agent)))
        self.does("T11", f"{self.ann}, of {self.open_customer}, opens the ticket of {self.secret}", ann.see(secret_ticket), False)
        self.does("T12", f"{self.amy}, a colleague of {self.ann} at {self.open_customer}, opens her ticket",
                  amy.see(open_ticket), True)
        self.does("T13", f"{self.ben}, of {self.secret}, opens the ticket of {self.open_customer}", ben.see(open_ticket), False)

        self.out("\nAnswering")
        answer, note = f"sim-{rid} answer: we are looking into it", f"sim-{rid} internal: ask the developers"
        self.does("T14", f"{self.agent} answers the ticket of {self.open_customer}", agent.say(open_ticket, answer, False), True)
        agent.say(open_ticket, note, True)
        seen = ann.reads(open_ticket)
        self.record("T15", f"{self.ann} reads the answer", "shown", "shown" if answer in seen else "NOT shown", answer in seen)
        self.record("T16", f"{self.ann} does not see the agent's internal note", "hidden",
                    "hidden" if note not in seen else "SHOWN", note not in seen)
        self.does("T17", f"{self.agent} writes on the ticket of {self.secret}", agent.say(secret_ticket, "hello", False), False)

        self.out("\nSomebody the desk does not know")
        status, unknown = walk_in.open_ticket(f"sim-{rid} who do I talk to")
        self.does("T18", f"{self.walk_in}, of no customer, opens a ticket", status, True)
        self.lands("T19", "it waits in the intake queue", unknown, s.intake)
        self.does("T20", f"{self.agent} opens it there (every agent sees intake)", agent.see(unknown), True)
        self.does("T21", f"{self.assigned} moves it to the queue of {self.secret}", assigned.move(unknown, self.secret_queue), True)
        self.does("T22", f"after that {self.agent} opens it", agent.see(unknown), False)

        self.out("\nWho has no place here")
        if self.developer:
            has = s.has_account(self.developer)
            self.record("T23", f"{self.developer}, a developer, has an account in the support desk", "no account",
                        "an account" if has else "no account", not has)

        self.out("\nWhat an administrator could do by hand")
        s.grant(self.agent, self.secret_queue, ["full"])
        try:
            warnings = s.run_tool()
        finally:
            s.grant(self.agent, self.secret_queue, [])
        wanted = f"agent {self.agent} works in queue {self.secret_queue} but the file gives them no place there"
        self.record("T24", f"{self.agent} is given the queue of {self.secret} by hand: the structure tool must report it",
                    "reported", "reported" if wanted in warnings else "NOT reported", wanted in warnings)

        prefix = ((self.cfg.get("chat") or {}).get("customer_channels") or {}).get("prefix", "cust-")
        notices = self.cfg["tickets"].get("chat") or {}
        open_title, secret_title, unknown_title = (f"sim-{rid} payment report is empty", f"sim-{rid} settlement file rejected",
                                                   f"sim-{rid} who do I talk to")
        if s.chat_holds(prefix + self.open_customer, open_title) is not None:
            self.out("\nChat is told about new tickets")
            self.told("T25", f"the ticket of {self.open_customer} is named in its chat channel", prefix + self.open_customer, open_title)
            self.told("T26", f"the ticket of {self.secret} is named in its chat channel", prefix + self.secret, secret_title)
            elsewhere = [c for c in (prefix + self.open_customer, notices.get("unknown_sender")) if c and s.chat_holds(c, secret_title)]
            self.record("T27", f"the ticket of {self.secret} is named in no other channel", "nowhere else",
                        ", ".join(elsewhere) or "nowhere else", not elsewhere)
            if notices.get("unknown_sender"):
                self.told("T28", "the ticket of the unknown sender is named where the file says", notices["unknown_sender"], unknown_title)

        if s.work_package_in(f"sim-{rid} nothing has this subject") != "":
            self.out("\nFrom a ticket to the developers")
            planning_prefix = (self.cfg.get("planning") or {}).get("customer_prefix", "cust-")
            self.does("T29", f"{self.assigned} sends the ticket of {self.secret} to the developers",
                      assigned.send_to_developers(secret_ticket), True)
            self.packaged("T30", f"a work package for it appears in the planning project of {self.secret}, and only there",
                          secret_title, planning_prefix + self.secret)
            note = any("work package was asked for" in text for text in assigned.reads(secret_ticket))
            hidden = not any("work package was asked for" in text for text in ben.reads(secret_ticket))
            gone = s.tag not in assigned.tags(secret_ticket)
            self.record("T31", "the ticket says so in a note only agents see, and will not be sent twice",
                        "internal note, tag taken off", f"{'internal note' if note and hidden else 'NO internal note'}, "
                        f"{'tag taken off' if gone else 'tag STILL ON'}", note and hidden and gone)
            self.does("T32", f"{self.agent} sends the ticket of {self.open_customer} to the developers",
                      agent.send_to_developers(open_ticket), True)
            self.packaged("T33", f"its work package appears in the planning project of {self.open_customer}",
                          open_title, planning_prefix + self.open_customer)

        if s.mail():
            self.out("\nBy email (Zammad looks for new mail every half minute)")
            address = self.cfg["tickets"]["email"]["address"]
            title = f"sim-{rid} our statement export stopped"
            s.send_mail(self.ann, title, "Since this morning the statement export produces no file.")
            mailed = self.wait(lambda: lead.find(title))
            self.record("T34", f"{self.ann} writes an email to {address}: it becomes a ticket in the queue of {self.open_customer}",
                        f"a ticket in {self.open_queue}", f"a ticket in {lead.queue_of(mailed)}" if mailed else "NO ticket",
                        bool(mailed) and lead.queue_of(mailed) == self.open_queue)
            reply = f"sim-{rid} mailed answer: the export job is running again"
            self.does("T35", f"{self.agent} answers it by email", agent.answer_by_email(mailed, self.ann, reply) if mailed else 0, True)
            arrived = self.wait(lambda: any(reply in text for _, text in s.mailbox(self.ann)))
            self.record("T36", f"the answer arrives in the mailbox of {self.ann}", "arrived", "arrived" if arrived else "NOT arrived",
                        bool(arrived))
            newcomer, new_title = f"sim-new-{rid}@{self.secret}.example", f"sim-{rid} first mail from a new colleague"
            s.send_mail(newcomer, new_title, "I have just joined; where do I report a failed batch?")
            new_ticket = self.wait(lambda: lead.find(new_title))
            landed = lead.queue_of(new_ticket) if new_ticket else None
            hidden = bool(new_ticket) and agent.see(new_ticket) in REFUSED
            self.record("T37", f"somebody new writes from the mail domain of {self.secret}: the ticket goes to its queue, "
                               f"where {self.agent} cannot see it",
                        f"in {self.secret_queue}, hidden from {self.agent}",
                        f"in {landed}, {'hidden from' if hidden else 'VISIBLE to'} {self.agent}" if new_ticket else "NO ticket",
                        landed == self.secret_queue and hidden)
            stranger, stranger_title = f"sim-stranger-{rid}@elsewhere.example", f"sim-{rid} a question from outside"
            s.send_mail(stranger, stranger_title, "Do you offer a trial?")
            stranger_ticket = self.wait(lambda: lead.find(stranger_title))
            landed = lead.queue_of(stranger_ticket) if stranger_ticket else None
            self.record("T38", "somebody from no customer's domain writes: the ticket waits in the intake queue",
                        f"in {s.intake}", f"in {landed}" if stranger_ticket else "NO ticket", landed == s.intake)
            s.forget_strangers([newcomer, stranger])

        failed = [r for r in self.results if not r[4]]
        self.out(f"\n{len(self.results) - len(failed)} of {len(self.results)} scenarios went as the structure says.")
        return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    server = None
    try:
        cfg = load_config(args.config)
        if not (cfg.get("simulation") or {}).get("enabled"):
            raise ConfigError("simulation.enabled is not true in this file. The simulation opens test tickets "
                              "and is meant for a lab; it will not run against this configuration.")
        if not cfg.get("tickets"):
            raise ConfigError("the file has no `tickets` section")
        server = Server(cfg)
        return Simulation(cfg, server).run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (smtplib.SMTPException, imaplib.IMAP4.error, OSError) as exc:
        if isinstance(exc, (FileNotFoundError, urllib.error.URLError)):
            print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        else:
            print(f"\nThe simulation stopped: the mail server of tickets.email cannot be reached ({exc}). "
                  "On a lab, scripts/lab/build.sh starts it.", file=sys.stderr)
        return 1
    except structure.SupportError as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            left = server.close()
            if left:
                print(f"{left} test ticket(s) could not be deleted; they are named sim-... and can be closed by hand.")


if __name__ == "__main__":
    sys.exit(main())
