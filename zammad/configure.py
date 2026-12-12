#!/usr/bin/env python3
"""Set up the support desk in Zammad from the platform file.

    sudo python3 zammad/configure.py plan  --config gitlab/platform.example.yml
    sudo python3 zammad/configure.py apply --config gitlab/platform.example.yml

It reads the same file as the GitLab, Nextcloud, Mattermost and OpenProject tools, so a team
or a customer has one name everywhere. From the `tickets` section, the teams and the customers
it makes:

  - the first administrator, so the setup wizard a fresh Zammad shows to whoever opens it is
    closed: an account for the tools (only its access token is kept) and one for a person;
  - the settings the platform relies on: nobody registers by themselves, and two-factor
    authentication is required of administrators and agents if the file says so;
  - one organisation per customer, for the customer's own people;
  - one queue (Zammad calls it a group) per customer and one intake queue, and a rule per
    customer that puts a ticket from that customer's people straight into its queue;
  - the response promises (SLAs) under `tickets.sla`;
  - if `tickets.chat` is there, a short notice in Mattermost for every new ticket and every
    ticket that runs late: in the customer's own channel, so an isolated customer's tickets are
    named only to the people who may see them;
  - if `tickets.email` is there, the mailbox Zammad reads customers' mail from and answers
    through, and which customer a sender's address belongs to;
  - if `tickets.developers` is there, a button "Send to developers" on every ticket, which
    creates a work package in that customer's project in OpenProject;
  - the people of the teams under `tickets.teams` as agents, each with the queues of the
    customers they see everywhere else: an isolated customer's queue is open only to the
    teams that see every customer and to the people listed under that customer.

Run it on the machine where Zammad runs. It works through Zammad's API with the tools' access
token, plus one visit inside the server per run for the settings (`tickets.run`), which takes
about half a minute. It never deletes anything and never takes access away: what is in Zammad
but not in the file is reported as a warning. The customers' own people are not in the file;
they are added in Zammad by hand or appear when they first write in.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402

DEFAULT_RUN = ["docker", "exec", "-i", "zammad-zammad-railsserver-1"]
DEFAULT_TOOLS = {"login": "matrix-tools", "email": "matrix-tools@localhost.invalid",
                 "token_file": "/etc/matrix-platform/zammad-tools-token"}
DEFAULT_ADMIN = {"login": "admin", "email": "admin@localhost.invalid"}
MARK = "MATRIX-RESULT "
RULE = "MatrixLab: tickets of {customer} go to its queue"
NOTICE = "MatrixLab: {kind} ticket of {whose} is told in chat"
HOOK = "MatrixLab: {kind} ticket to {channel}"
MACRO = "Send to developers"
HANDOVER = "MatrixLab: ticket of {customer} goes to the developers"
PACKAGE_HOOK = "MatrixLab: work package for {customer}"
UNKNOWN = "an unknown sender"
LINK = "[Ticket##{ticket.number}](#{config.http_type}://#{config.fqdn}/#ticket/zoom/#{ticket.id})"
# What chat is told. One line and no message text: a customer's words stay in the support desk.
MESSAGES = {
    "new": f"**New ticket** {LINK}: #{{ticket.title}}\n"
           "From #{ticket.customer.fullname} · priority #{ticket.priority.name}",
    "late": f":warning: **Late ticket** {LINK}: #{{ticket.title}}\n"
            "The promised time has passed · queue #{ticket.group.name} · owner #{ticket.owner.fullname} · "
            "priority #{ticket.priority.name}",
}

# Runs inside Zammad. It receives what to do as JSON and answers with one line of JSON.
# Accounts with a token and settings are done here: before the first administrator exists
# there is nobody to ask through the API.
SERVER_SIDE = r'''
require "json"
require "securerandom"
input = JSON.parse("%s".unpack1("m"))
out = { "errors" => [], "tokens" => {}, "created" => [] }
begin
  UserInfo.current_user_id = 1
  (input["accounts"] || []).each do |a|
    begin
      u = User.find_by(login: a["login"])
      if u.nil?
        u = User.create!(login: a["login"], firstname: a["firstname"], lastname: a["lastname"], email: a["email"],
                         password: SecureRandom.urlsafe_base64(24) + "abAB12!", active: true,
                         roles: Role.where(name: a["roles"]))
        out["created"] << a["login"]
      end
      if a["token_name"]
        t = Token.create!(action: "api", name: a["token_name"], user_id: u.id, persistent: true,
                          preferences: { permission: a["permissions"] })
        out["tokens"][a["login"]] = { "id" => t.id, "value" => t.token }
      end
    rescue StandardError => e
      out["errors"] << "account #{a["login"]}: #{e.message[0, 200]}"
    end
  end
  (input["tokens_for"] || []).each do |login|
    u = User.find_by(login: login)
    if u.nil?
      out["errors"] << "account #{login}: does not exist"
      next
    end
    t = Token.create!(action: "api", name: "MatrixLab simulation", user_id: u.id, persistent: true,
                      preferences: { permission: u.permissions.map(&:name) & ["ticket.agent", "ticket.customer"] })
    out["tokens"][login] = { "id" => t.id, "value" => t.token }
  end
  (input["set"] || {}).each do |name, value|
    begin
      Setting.set(name, value)
    rescue StandardError => e
      out["errors"] << "setting #{name}: #{e.message[0, 200]}"
    end
  end
  Token.where(id: input["revoke"]).destroy_all if input["revoke"]
  if (m = input["mail"])
    begin
      group = Group.find_by!(name: m["queue"])
      address = EmailAddress.find_by(email: m["address"])
      channel = address&.channel
      if channel.nil?
        Service::Channel::Email::Create.execute(
          inbound_configuration: m["inbound"], outbound_configuration: m["outbound"], group: group,
          email_address: m["address"], email_realname: m["name"], group_email_address: false
        )
        address = EmailAddress.find_by!(email: m["address"])
      else
        channel.update!(options: { inbound: m["inbound"], outbound: m["outbound"] }, group_id: group.id,
                        active: true, status_in: "ok", status_out: "ok")
        address.update!(name: m["name"]) if address.name != m["name"]
      end
      Group.where(name: m["queues"]).each { |g| g.update!(email_address_id: address.id) if g.email_address_id != address.id }
      Channel.where(area: "Email::Notification").each do |n|
        if n.options.to_h.with_indifferent_access.dig(:outbound, :adapter).to_s == "smtp"
          n.update!(options: { outbound: m["outbound"] }, active: true)
        elsif n.active
          n.update!(active: false)
        end
      end
      Setting.set("notification_sender", m["sender"])
    rescue StandardError => e
      out["errors"] << "email: #{e.message[0, 200]}"
    end
  end
  if input["read_mail"]
    address = EmailAddress.find_by(email: input["read_mail"])
    channel = address&.channel
    options = (channel&.options || {}).to_h.with_indifferent_access
    side = lambda do |name|
      o = (options.dig(name, :options) || {}).to_h.with_indifferent_access
      { "host" => o[:host], "port" => o[:port].to_i, "user" => o[:user].to_s, "ssl" => o[:ssl].to_s,
        "starttls" => o[:enable_starttls_auto] ? true : false }
    end
    passwords = [options.dig(:inbound, :options, :password), options.dig(:outbound, :options, :password)].map(&:to_s).join("|")
    notice = Channel.where(area: "Email::Notification", active: true).first
    out["mail"] = {
      "exists" => !channel.nil?, "active" => channel&.active ? true : false, "name" => address&.name,
      "queue" => channel&.group&.name, "inbound" => side.call(:inbound), "outbound" => side.call(:outbound),
      "key" => Digest::SHA256.hexdigest(passwords)[0, 12],
      "queues" => address ? Group.where(email_address_id: address.id).pluck(:name).sort : [],
      "notices_host" => notice ? notice.options.to_h.with_indifferent_access.dig(:outbound, :options, :host) : nil,
      "sender" => Setting.get("notification_sender")
    }
  end
  out["settings"] = (input["read"] || []).to_h { |name| [name, Setting.get(name)] }
rescue StandardError => e
  out["errors"] << "#{e.class}: #{e.message[0, 200]}"
end
puts "MATRIX-RESULT " + JSON.generate(out)
'''


class SupportError(Exception):
    pass


class ApiError(SupportError):
    def __init__(self, status: int, method: str, path: str, body: str):
        self.status = status
        try:
            parsed = json.loads(body)
            body = parsed.get("error_human") or parsed.get("error") or body
        except (ValueError, AttributeError):
            pass
        super().__init__(f"{method} {path.split('?')[0]}: HTTP {status} {str(body)[:300]}")


class Api:
    """Zammad's REST API (v1), with an access token."""

    def __init__(self, url: str, token: str | None = None):
        self.url, self.token = url.rstrip("/") + "/api/v1", token

    def request(self, method: str, path: str, body=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode())
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Token token={self.token}")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode()
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, method, path, exc.read().decode(errors="replace")) from None
        except urllib.error.URLError as exc:
            raise SupportError(f"Zammad does not answer at {self.url}: {exc.reason}") from None
        return json.loads(text) if text else {}

    def get(self, path: str):
        return self.request("GET", path)

    def all(self, path: str) -> list[dict]:
        """Every element of a list, however many pages it has."""
        found: list[dict] = []
        page = 1
        while True:
            batch = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            found += batch
            if len(batch) < 100:
                return found
            page += 1

    def post(self, path: str, body):
        return self.request("POST", path, body)

    def put(self, path: str, body):
        return self.request("PUT", path, body)

    def as_user(self, token: str) -> "Api":
        return Api(self.url[:-len("/api/v1")], token)


class Local:
    """Inside Zammad, from where the server runs: for the first accounts, tokens and settings."""

    def __init__(self, run: list[str]):
        self.run = list(run)

    def server_side(self, request: dict) -> dict:
        script = SERVER_SIDE % base64.b64encode(json.dumps(request).encode()).decode()
        try:
            done = subprocess.run(self.run + ["bundle", "exec", "rails", "r", "-"], input=script,
                                  capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise SupportError(f"cannot run {self.run[0]}: {exc}") from None
        for line in done.stdout.splitlines():
            if line.startswith(MARK):
                return json.loads(line[len(MARK):])
        # Never echo standard output: it may hold a token.
        raise SupportError(f"could not work inside Zammad ({' '.join(self.run)}): {done.stderr.strip()[-300:]}")


def strong_password() -> str:
    return secrets.token_urlsafe(24) + "abAB12!"


def read_secret(path: Path) -> str | None:
    try:
        text = path.read_text().strip()
    except (FileNotFoundError, PermissionError):
        return None
    return text or None


def write_secret(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(text)


def planning_types_from_openproject(url: str, token: str) -> dict[str, str]:
    """The kinds of work package OpenProject has: name -> its address in OpenProject's API."""
    req = urllib.request.Request(url.rstrip("/") + "/api/v3/types")
    req.add_header("Authorization", "Basic " + base64.b64encode(f"apikey:{token}".encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            found = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise SupportError(f"OpenProject did not accept the support desk's account (HTTP {exc.code}): "
                           "run openproject/configure.py apply") from None
    except urllib.error.URLError as exc:
        raise SupportError(f"OpenProject does not answer at {url}: {exc.reason}") from None
    return {t["name"]: f"/api/v3/types/{t['id']}" for t in (found.get("_embedded") or {}).get("elements") or []}


def same(a, b) -> bool:
    """Zammad stores numbers in rules sometimes as text, sometimes not: compare what they mean."""
    def plain(value):
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return sorted(plain(v) for v in value)
        return str(value)
    return plain(a) == plain(b)


class Structure:
    def __init__(self, cfg: dict, api, local, apply: bool, out=print, planning_types=None):
        self.cfg, self.api, self.local, self.apply, self.out = cfg, api, local, apply, out
        self.planning_types = planning_types or planning_types_from_openproject
        self.desk = cfg.get("tickets")
        if not self.desk:
            raise ConfigError("the file has no `tickets` section; see gitlab/platform.example.yml")
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.teams = list(self.desk.get("teams") or [])
        self.usernames = self.desk.get("usernames") or {}
        self.tools = {**DEFAULT_TOOLS, **(self.desk.get("tools_account") or {})}
        self.admin = {**DEFAULT_ADMIN, **(self.desk.get("admin_account") or {})}
        self.intake = self.desk.get("intake_queue", "Support")
        self.prefix = self.desk.get("customer_prefix", "cust-")
        self.signed_in = False
        self.users: dict[str, dict] = {}
        self.groups: dict[str, dict] = {}
        self.organizations: dict[str, dict] = {}
        self.roles: dict[str, int] = {}
        self.settings: dict = {}
        errors = [f"tickets.teams: no such team {t!r}" for t in self.teams if t not in cfg["teams"]]
        if not self.teams:
            errors.append("tickets.teams: name at least one team whose people answer tickets")
        if self.intake in {self.queue(c) for c in cfg.get("customers") or {}}:
            errors.append(f"tickets.intake_queue: {self.intake!r} is also the queue of a customer")
        if errors:
            raise ConfigError("\n".join(errors))

    # ------------------------------------------------------------ reporting

    def change(self, message: str) -> None:
        self.changes.append(message)
        self.out(f"  {'changed ' if self.apply else 'would   '} {message}")

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        self.out(f"  WARNING   {message}")

    # ------------------------------------------------------------ what the file asks for

    def desk_user(self, username: str) -> str:
        return self.usernames.get(username, username)

    def members(self, team: str) -> list[str]:
        return [self.desk_user(u) for u in (self.cfg["teams"][team] or {}).get("members") or []]

    def agents(self) -> list[str]:
        return sorted({u for team in self.teams for u in self.members(team)})

    def queue(self, customer: str) -> str:
        return self.prefix + customer

    def customers(self) -> list[str]:
        return sorted(self.cfg.get("customers") or {})

    def queues_of(self, agent: str) -> list[str]:
        """The queues an agent works in: intake, and the customers they see everywhere else.

        Teams GitLab invites into the customers group see every customer. Other teams see
        every customer that is not isolated. An isolated customer is otherwise open only to
        the people listed under it.
        """
        sees_all = [t for t in (self.cfg.get("access") or {}).get("customers") or {} if t in self.teams]
        everything = any(agent in self.members(t) for t in sees_all)
        found = [self.intake]
        for customer, entry in sorted((self.cfg.get("customers") or {}).items()):
            entry = entry or {}
            listed = agent in [self.desk_user(u) for u in entry.get("members") or []]
            if everything or not entry.get("isolated") or listed:
                found.append(self.queue(customer))
        return found

    def wanted_settings(self) -> dict:
        wanted: dict = {"system_init_done": True, "user_create_account": False}
        if self.desk.get("require_two_factor"):
            wanted["two_factor_authentication_method_authenticator_app"] = True
            wanted["two_factor_authentication_enforce_role_ids"] = sorted(
                self.roles[name] for name in ("Admin", "Agent") if name in self.roles) or None
        # A customer who opens a ticket does not choose a queue: it starts in intake and the
        # customer's rule moves it. (None: not known until the queue exists.)
        intake = (self.groups.get(self.intake) or {}).get("id")
        wanted["customer_ticket_create_group_ids"] = [intake] if intake else None
        return wanted

    # ------------------------------------------------------------ signing in

    def first_accounts(self) -> list[dict]:
        return [
            {"login": self.tools["login"], "email": self.tools["email"], "firstname": "Matrix", "lastname": "Tools",
             "roles": ["Admin"], "token_name": "matrix-tools", "permissions": ["admin"]},
            {"login": self.admin["login"], "email": self.admin["email"], "firstname": "Zammad", "lastname": "Administrator",
             "roles": ["Admin"]},
        ]

    def sign_in(self) -> None:
        """Use the tools' access token; make the tools' account and the administrator if there is none."""
        self.out("Administrator accounts")
        token_file = Path(self.tools["token_file"])
        token = os.environ.get("ZAMMAD_TOKEN") or read_secret(token_file)
        if token:
            self.api.token = token
            try:
                me = self.api.get("/users/me")
                self.signed_in = True
            except ApiError as exc:
                if exc.status not in (401, 403):
                    raise
                me = None
            if me:
                return
        self.change(f"account {self.tools['login']}: create as administrator, access token kept in {token_file} (root only)")
        self.change(f"account {self.admin['login']}: create as administrator, for a person (random password; "
                    "set one before signing in)")
        if not self.apply:
            return
        answer = self.local.server_side({"accounts": self.first_accounts(), "set": {"system_init_done": True}})
        made = (answer.get("tokens") or {}).get(self.tools["login"])
        if not made:
            raise SupportError("the tools' account could not be made: " + "; ".join(answer.get("errors") or ["no reason given"]))
        for error in answer.get("errors") or []:
            self.warn(f"inside Zammad: {error}")
        write_secret(token_file, made["value"] + "\n")
        self.api.token = made["value"]
        self.signed_in = True

    # ------------------------------------------------------------ doing it

    def read(self) -> None:
        if not self.signed_in:
            return
        self.roles = {r["name"]: r["id"] for r in self.api.all("/roles")}
        self.users = {u["login"]: u for u in self.api.all("/users") if u.get("login")}
        self.groups = {g["name"]: g for g in self.api.all("/groups")}
        self.organizations = {o["name"]: o for o in self.api.all("/organizations")}

    def ensure_named(self, kind: str, path: str, have: dict[str, dict], name: str, body: dict) -> None:
        found = have.get(name)
        if found:
            if not found.get("active", True):
                self.warn(f"{kind} {name} is switched off in Zammad but is in the file")
            return
        self.change(f"{kind} {name}: create")
        have[name] = self.api.post(path, {"name": name, "active": True, **body}) if self.apply else {"id": None, "name": name}

    def ensure_queues(self) -> None:
        self.out("Queues")
        self.ensure_named("queue", "/groups", self.groups, self.intake,
                          {"note": "Tickets whose customer is not known yet. Managed by MatrixLab."})
        for customer in self.customers():
            self.ensure_named("queue", "/groups", self.groups, self.queue(customer),
                              {"note": f"Tickets of {customer}. Managed by MatrixLab."})

    def ensure_organizations(self) -> None:
        self.out("Customers")
        for customer in self.customers():
            self.ensure_named("organisation", "/organizations", self.organizations, customer,
                              {"shared": bool(self.desk.get("customers_share_tickets", True)),
                               "note": "Managed by MatrixLab."})

    def of_customer(self, customer: str | None) -> dict | None:
        """The part of a rule that says whose ticket it is; None while that customer is only planned."""
        if customer is None:
            return {"operator": "is", "pre_condition": "not_set", "value": []}
        organization = (self.organizations.get(customer) or {}).get("id")
        return {"operator": "is", "pre_condition": "specific", "value": [str(organization)]} if organization else None

    def ensure_rule(self, label: str, name: str, condition: dict | None, perform: dict | None, activator: str = "action",
                    mode: str = "selective") -> None:
        if "rules" not in self.__dict__:
            self.rules = {t["name"]: t for t in self.api.all("/triggers")} if self.signed_in else {}
        found = self.rules.get(name)
        if condition is None or perform is None or any(v is None for v in condition.values()):
            if found is None:
                self.change(f"{label}: create")       # what it refers to is itself only planned
            return
        body = {"name": name, "active": True, "activator": activator, "execution_condition_mode": mode,
                "condition": condition, "perform": perform, "note": "Managed by MatrixLab."}
        if found is None:
            self.change(f"{label}: create")
            if self.apply:
                self.rules[name] = self.api.post("/triggers", body)
        elif not (same(found.get("condition"), condition) and same(found.get("perform"), perform)
                  and found.get("active") and found.get("activator", activator) == activator
                  and found.get("execution_condition_mode", mode) == mode):
            self.change(f"{label}: set back to what the file says")
            if self.apply:
                self.rules[name] = self.api.put(f"/triggers/{found['id']}", body)

    def ensure_rules(self) -> None:
        self.out("Rules that put a customer's tickets into its queue")
        for customer in self.customers():
            queue = (self.groups.get(self.queue(customer)) or {}).get("id")
            self.ensure_rule(f"rule for {customer}", RULE.format(customer=customer),
                             {"ticket.action": {"operator": "is", "value": "create"},
                              "ticket.organization_id": self.of_customer(customer)},
                             {"ticket.group_id": {"value": str(queue)}} if queue else None)

    # ------------------------------------------------------------ notices in chat

    def chat_addresses(self) -> dict[str, str]:
        """Channel -> posting address, as mattermost/configure.py left them (root only)."""
        chat = self.cfg.get("chat") or {}
        path = Path(chat.get("webhook_file", "/etc/matrix-platform/mattermost-webhooks.json"))
        try:
            return json.loads(read_secret(path) or "{}")
        except ValueError:
            raise SupportError(f"{path} is not what mattermost/configure.py writes") from None

    def ensure_hook(self, kind: str, channel: str, addresses: dict[str, str]) -> str | None:
        """Zammad's way to post one kind of notice into one channel; returns its number as text."""
        if "hooks" not in self.__dict__:
            self.hooks = {h["name"]: h for h in self.api.all("/webhooks")} if self.signed_in else {}
        name = HOOK.format(kind=kind, channel=channel)
        address = addresses.get(channel)
        if address is None:
            if channel not in self.silent:
                self.silent.add(channel)
                self.warn(f"chat channel {channel} has no posting address yet: give it `post: true` under `chat` "
                          "and run mattermost/configure.py apply first")
            return None
        payload = json.dumps({"username": "Zammad", "text": MESSAGES[kind]})
        body = {"name": name, "endpoint": address, "http_method": "post", "ssl_verify": address.startswith("https://"),
                "active": True, "customized_payload": True, "custom_payload": payload, "note": "Managed by MatrixLab."}
        found = self.hooks.get(name)
        if found is None:
            self.change(f"notice to chat channel {channel} ({kind} tickets): create")       # never the address
            if not self.apply:
                return None
            found = self.hooks[name] = self.api.post("/webhooks", body)
        elif (found.get("endpoint") != address or not found.get("active")
              or not same(json.loads(found.get("custom_payload") or "{}"), json.loads(payload))):
            self.change(f"notice to chat channel {channel} ({kind} tickets): set back to what the file says")
            if self.apply:
                found = self.hooks[name] = self.api.put(f"/webhooks/{found['id']}", body)
        return str(found["id"])

    def ensure_notices(self) -> None:
        notices = self.desk.get("chat")
        if not notices:
            return
        self.out("Notices in chat")
        self.silent: set[str] = set()
        addresses = self.chat_addresses()
        prefix = ((self.cfg.get("chat") or {}).get("customer_channels") or {}).get("prefix", "cust-")
        everything_late = notices.get("late_tickets")            # a channel that hears of every late ticket
        for customer in [*self.customers(), None]:
            channel = prefix + customer if customer else notices.get("unknown_sender")
            if not channel:
                continue
            whose = customer or UNKNOWN
            for kind, activator, event in (("new", "action", {"ticket.action": {"operator": "is", "value": "create"}}),
                                           ("late", "time", {"ticket.escalation_at": {"operator": "has reached"}})):
                channels = [channel, everything_late] if kind == "late" and everything_late else [channel]
                hooks = [self.ensure_hook(kind, c, addresses) for c in channels]
                self.ensure_rule(f"notice of a {kind} ticket of {whose}", NOTICE.format(kind=kind, whose=whose),
                                 {**event, "ticket.organization_id": self.of_customer(customer)},
                                 {"notification.webhook": {"webhook_id": hooks}} if all(hooks) else None, activator)

    # ------------------------------------------------------------ from a ticket to the developers

    def ensure_handover(self) -> None:
        """"Send to developers": a button on the ticket that asks OpenProject for a work package.

        The button puts a tag on the ticket and adds an internal note. The note matters: Zammad
        runs its rules when a ticket or its messages change, not when only a tag does. A rule
        per customer then sees the tag, asks
        OpenProject for a work package in that customer's project, takes the tag off again
        (so it happens once) and leaves an internal note. OpenProject is asked with the account
        openproject/configure.py made for this, which works in customers' projects only.
        """
        handover = self.desk.get("developers")
        if not handover:
            return
        self.out("Sending a ticket to the developers")
        plan = self.cfg.get("planning") or {}
        link = plan.get("zammad")
        reach = (plan.get("publish_url") or plan.get("url") or "").rstrip("/")
        if link is None or not reach:
            self.warn("tickets.developers needs `planning.zammad` and `planning.publish_url` in the file; left out")
            return
        token = read_secret(Path(link.get("token_file", "/etc/matrix-platform/openproject-zammad-token")))
        tag = handover.get("tag", "to-developers")
        if self.signed_in or self.apply:
            if "macros" not in self.__dict__:
                self.macros = {m["name"]: m for m in self.api.all("/macros")} if self.signed_in else {}
        else:
            self.macros = {}
        macro = {"name": MACRO, "ux_flow_next_up": "none",
                 "perform": {"ticket.tags": {"operator": "add", "value": tag},
                             "article.note": {"subject": "Send to developers", "internal": "true",
                                              "body": "Sent to the developers."}},
                 "active": True, "note": "Asks OpenProject for a work package in the customer's project. Managed by MatrixLab."}
        found = self.macros.get(MACRO)
        if found is None:
            self.change(f"button \"{MACRO}\" on tickets: create")
            if self.apply:
                self.api.post("/macros", macro)
        elif not (same(found.get("perform"), macro["perform"]) and found.get("active")):
            self.change(f"button \"{MACRO}\" on tickets: set back to what the file says")
            if self.apply:
                self.api.put(f"/macros/{found['id']}", macro)
        if not token:
            self.warn("OpenProject has no account for the support desk yet: run openproject/configure.py apply, "
                      "then this again")
            return
        types = self.planning_types(plan.get("url") or reach, token)
        kind = handover.get("type", "Task")
        if kind not in types:
            raise SupportError(f"tickets.developers.type: OpenProject has no work package type {kind!r} "
                               f"(it has: {', '.join(sorted(types))})")
        fingerprint = hashlib.sha256(token.encode()).hexdigest()[:12]      # shows a replaced token, never the token
        if "hooks" not in self.__dict__:
            self.hooks = {h["name"]: h for h in self.api.all("/webhooks")} if self.signed_in else {}
        prefix = plan.get("customer_prefix", "cust-")
        for customer in self.customers():
            project = prefix + customer
            payload = json.dumps({
                "subject": "#{ticket.title} (Ticket##{ticket.number})",
                "description": {"format": "markdown", "raw": (
                    f"Raised from support ticket {LINK}.\n\n"
                    "Customer: #{ticket.organization.name} · priority in support: #{ticket.priority.name}\n\n"
                    "What the customer wrote is in the ticket.")},
                "_links": {"type": {"href": types[kind]}}})
            body = {"name": PACKAGE_HOOK.format(customer=customer), "endpoint": f"{reach}/api/v3/projects/{project}/work_packages",
                    "http_method": "post", "ssl_verify": reach.startswith("https://"), "active": True,
                    "basic_auth_username": "apikey", "basic_auth_password": token,
                    "customized_payload": True, "custom_payload": payload, "note": f"Managed by MatrixLab. Key {fingerprint}."}
            found = self.hooks.get(body["name"])
            hook = str(found["id"]) if found else None
            if found is None:
                self.change(f"work packages for {customer}: ask OpenProject, project {project}")
                if self.apply:
                    hook = str(self.api.post("/webhooks", body)["id"])
            elif (found.get("endpoint") != body["endpoint"] or found.get("note") != body["note"] or not found.get("active")
                  or not same(json.loads(found.get("custom_payload") or "{}"), json.loads(payload))):
                self.change(f"work packages for {customer}: set back to what the file says")
                if self.apply:
                    self.api.put(f"/webhooks/{found['id']}", body)
            self.ensure_rule(f"rule that sends a ticket of {customer} to the developers", HANDOVER.format(customer=customer),
                             {"ticket.tags": {"operator": "contains all", "value": tag},
                              "ticket.organization_id": self.of_customer(customer)},
                             {"notification.webhook": {"webhook_id": [hook]},
                              "ticket.tags": {"operator": "remove", "value": tag},
                              "article.note": {"subject": "Sent to the developers", "internal": "true", "body": (
                                  f"A work package was asked for in OpenProject, in project {project}. "
                                  "Its subject ends with this ticket's number.")}} if hook else None,
                             mode="always")

    # ------------------------------------------------------------ email

    def ensure_mail(self) -> None:
        """The mailbox customers write to, and Zammad answering through it.

        Zammad reads one mailbox (IMAP) and sends through one server (SMTP). New mail becomes
        a ticket in the intake queue and the customer's rule moves it, exactly as for a ticket
        opened in the browser. Every queue answers as the same address. Zammad's own notices
        (a password link, a note to an agent) go out through the same server.
        """
        mail = self.desk.get("email")
        if not mail:
            return
        self.out("Email")
        address = mail["address"].lower()
        for customer, domain in sorted((mail.get("customer_domains") or {}).items()):
            found = self.organizations.get(customer)
            if found is None:
                self.warn(f"tickets.email.customer_domains: {customer} is not a customer in the file; skipped")
            elif not (found.get("domain") == domain and found.get("domain_assignment")):
                self.change(f"organisation {customer}: somebody new who writes from {domain} belongs to it")
                if self.apply and found.get("id"):
                    self.organizations[customer] = self.api.put(f"/organizations/{found['id']}", {
                        "domain": domain, "domain_assignment": True})
        password = read_secret(Path(mail.get("password_file", "/etc/matrix-platform/zammad-mail-password")))
        if password is None:
            self.warn("tickets.email: the mailbox's password file is missing or empty; email is left out")
            return

        def side(spec: dict, default_port: int) -> dict:
            security = str(spec.get("security", "tls"))
            if security not in ("none", "starttls", "tls"):
                raise ConfigError(f"tickets.email: security must be none, starttls or tls, not {security!r}")
            return {"host": spec["host"], "port": int(spec.get("port", default_port)), "user": spec.get("user", ""),
                    "security": security}

        inbound, outbound = side(mail["inbound"], 993), side(mail["outbound"], 587)
        queues = sorted({self.intake, *(self.queue(c) for c in self.customers())})
        key = hashlib.sha256(f"{password}|{password if outbound['user'] else ''}".encode()).hexdigest()[:12]
        wanted = {
            "address": address, "name": mail.get("name", "Support"), "queue": self.intake, "queues": queues,
            "sender": f"{mail.get('name', 'Support')} <{address}>",
            "inbound": {"adapter": "imap", "options": {
                "host": inbound["host"], "port": inbound["port"], "user": inbound["user"], "password": password,
                "ssl": {"none": "off", "starttls": "starttls", "tls": "ssl"}[inbound["security"]],
                "ssl_verify": inbound["security"] != "none", "folder": "INBOX", "keep_on_server": False}},
            "outbound": {"adapter": "smtp", "options": {
                "host": outbound["host"], "port": outbound["port"], "ssl": outbound["security"] == "tls",
                "enable_starttls_auto": outbound["security"] == "starttls", "ssl_verify": outbound["security"] != "none",
                **({"user": outbound["user"], "password": password} if outbound["user"] else {})}},
        }
        reads = f"reads {address} at {inbound['host']}:{inbound['port']} and sends through {outbound['host']}:{outbound['port']}"
        if not self.signed_in:
            self.change(f"email: Zammad {reads}")
            return
        # One visit inside the server for this and for the settings, which are looked at last.
        answer = self.local.server_side({"read_mail": address, "read": sorted(self.wanted_settings())})
        self.inside_settings = answer.get("settings") or {}
        state = answer.get("mail") or {}

        def differs(have: dict, want: dict) -> bool:
            options = want["options"]
            encrypted = str(have.get("ssl", "")).lower()
            if want["adapter"] == "imap":
                security = encrypted != options["ssl"]
            else:
                security = (encrypted == "true") != options["ssl"] or bool(have.get("starttls")) != options["enable_starttls_auto"]
            return (security or have.get("host") != options["host"] or have.get("port") != options["port"]
                    or have.get("user", "") != options.get("user", ""))

        account = (not state.get("exists") or not state.get("active") or state.get("queue") != self.intake
                   or state.get("name") != wanted["name"] or state.get("key") != key
                   or differs(state.get("inbound") or {}, wanted["inbound"])
                   or differs(state.get("outbound") or {}, wanted["outbound"]))
        if account:
            self.change(f"email: Zammad {reads}")
        missing = [q for q in queues if q not in (state.get("queues") or [])]
        if missing:
            self.change(f"email: {', '.join(missing)} answer{'s' if len(missing) == 1 else ''} as {address}")
        notices = state.get("notices_host") != outbound["host"] or state.get("sender") != wanted["sender"]
        if notices:
            self.change("email: Zammad's own notices (a password link, a note to an agent) go out through the same server")
        if (account or missing or notices) and self.apply:
            for error in self.local.server_side({"mail": wanted}).get("errors") or []:
                self.warn(f"inside Zammad: {error}")

    def ensure_promises(self) -> None:
        """The response promises (Zammad: SLAs). Times in the file are working hours."""
        promises = self.desk.get("sla") or {}
        if not promises:
            return
        self.out("Response promises")
        existing = {s["name"]: s for s in self.api.all("/slas")} if self.signed_in else {}
        calendars = self.api.all("/calendars") if self.signed_in else []
        calendar = next((c for c in calendars if c.get("default")), calendars[0] if calendars else {})
        priorities = {p["name"]: p["id"] for p in self.api.all("/ticket_priorities")} if self.signed_in else {}
        for name, promise in sorted(promises.items()):
            promise = promise or {}
            unknown = [p for p in promise.get("priority") or [] if self.signed_in and p not in priorities]
            if unknown:
                raise SupportError(f"tickets.sla.{name}: Zammad has no priority named {', '.join(unknown)} "
                                   f"(it has: {', '.join(sorted(priorities))})")
            body = {"name": name, "calendar_id": calendar.get("id"), "condition": {}}
            for key, field in (("first_response_hours", "first_response_time"), ("update_hours", "update_time"),
                               ("solution_hours", "solution_time")):
                body[field] = int(promise[key] * 60) if promise.get(key) else None
            if promise.get("priority"):
                body["condition"] = {"ticket.priority_id": {
                    "operator": "is", "value": [str(priorities.get(p)) for p in promise["priority"]]}}
            found = existing.get(name)
            if found is None:
                self.change(f"promise {name}: create")
                if self.apply:
                    self.api.post("/slas", body)
            elif any(not same(found.get(k), v) for k, v in body.items() if k not in ("name", "calendar_id")):
                self.change(f"promise {name}: set back to what the file says")
                if self.apply:
                    self.api.put(f"/slas/{found['id']}", body)

    def ensure_agents(self) -> None:
        self.out("Agents and their queues")
        managed = {self.desk_user(u["username"]): u for u in self.cfg.get("users") or []}
        agent_role = self.roles.get("Agent")
        ours = {self.intake, *(self.queue(c) for c in self.customers())}
        names = {str(g["id"]): name for name, g in self.groups.items() if g.get("id")}
        for login in self.agents():
            wanted = self.queues_of(login)
            found = self.users.get(login)
            if found is None:
                source = managed.get(login)
                if source is None:
                    self.warn(f"{login} has no Zammad account and is not under `users`; skipped")
                    continue
                self.change(f"account {login}: create as agent (random password; set one in Zammad or reset it)")
                for queue in wanted:
                    self.change(f"agent {login}: works in queue {queue}")
                if self.apply:
                    first, _, last = source["name"].partition(" ")
                    self.users[login] = self.api.post("/users", {
                        "login": login, "firstname": first, "lastname": last or first, "email": source["email"],
                        "password": strong_password(), "active": True, "role_ids": [agent_role],
                        "group_ids": {str(self.groups[q]["id"]): ["full"] for q in wanted}})
                continue
            if not found.get("active", True):
                self.warn(f"account {login} is switched off in Zammad but is in the file")
                continue
            update: dict = {}
            if agent_role and agent_role not in (found.get("role_ids") or []):
                self.change(f"account {login}: becomes an agent")
                update["role_ids"] = [*(found.get("role_ids") or []), agent_role]
            access = {str(k): list(v) for k, v in (found.get("group_ids") or {}).items()}
            for queue in wanted:
                group_id = str((self.groups.get(queue) or {}).get("id"))
                if "full" not in access.get(group_id, []):
                    self.change(f"agent {login}: works in queue {queue}")
                    access[group_id] = ["full"]
                    update["group_ids"] = access
            for group_id in sorted(access, key=lambda g: names.get(g, "")):
                queue = names.get(group_id)
                if queue in ours and queue not in wanted and access[group_id]:
                    self.warn(f"agent {login} works in queue {queue} but the file gives them no place there")
            if update and self.apply:
                self.users[login] = self.api.put(f"/users/{found['id']}", update)
        # Somebody who is not in the file at all and can work in one of our queues.
        expected = set(self.agents()) | {self.tools["login"], self.admin["login"]}
        for login, user in sorted(self.users.items()):
            if login in expected or not user.get("active", True):
                continue
            for group_id, access in sorted((user.get("group_ids") or {}).items(), key=lambda item: names.get(str(item[0]), "")):
                if names.get(str(group_id)) in ours and access:
                    self.warn(f"agent {login} works in queue {names[str(group_id)]} but is not in the file")

    def ensure_settings(self) -> None:
        self.out("Settings")
        wanted = self.wanted_settings()
        try:
            if "inside_settings" in self.__dict__:         # the email step has just looked
                current = self.inside_settings
            else:
                current = (self.local.server_side({"read": sorted(wanted)}).get("settings") or {}) if self.signed_in else {}
        except SupportError as exc:
            self.warn(f"the settings could not be read: {exc}")
            return
        to_set = {}
        for name, value in sorted(wanted.items()):
            if value is None:
                self.change(f"setting {name}: set once the queues and roles exist")
            elif not self.signed_in or not same(current.get(name), value):
                self.change(f"setting {name}: {json.dumps(value)}")
                to_set[name] = value
        if to_set and self.apply:
            for error in self.local.server_side({"set": to_set}).get("errors") or []:
                self.warn(f"inside Zammad: {error}")

    def run(self) -> None:
        self.sign_in()
        self.read()
        self.ensure_queues()
        self.ensure_organizations()
        self.ensure_rules()
        self.ensure_promises()
        self.ensure_notices()
        self.ensure_handover()
        self.ensure_mail()
        self.ensure_agents()
        self.ensure_settings()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply"])
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    apply = args.command == "apply"
    try:
        cfg = load_config(args.config)
        desk = cfg.get("tickets") or {}
        structure = Structure(cfg, Api(desk.get("url", "http://localhost:8087")),
                              Local(desk["run"] if "run" in desk else DEFAULT_RUN), apply)
        structure.run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (SupportError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print(f"\n{len(structure.changes)} {'changed' if apply else 'to change'}, {len(structure.warnings)} warning(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
