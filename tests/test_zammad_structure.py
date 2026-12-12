"""The support desk in Zammad, against a stand-in for Zammad's API."""
from __future__ import annotations

import copy
import hashlib
import json
import importlib.util
import stat
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "gitlab" / "platform.example.yml"
STARTER = REPO / "gitlab" / "platform.starter.yml"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


Z = load("zammad_configure", REPO / "zammad" / "configure.py")
CHAT_CHANNELS = ("cust-bank-a", "cust-bank-b", "support", "escalations", "releases")


class FakeZammad:
    """A fresh Zammad: no administrator, its own sample customer, organisation and group."""

    def __init__(self):
        self.token = None
        self.valid: dict[str, str] = {}
        self.roles = {1: "Admin", 2: "Agent", 3: "Customer"}
        self.users = {2: {"id": 2, "login": "nicole.braun@zammad.org", "active": True, "role_ids": [3], "group_ids": {}}}
        self.groups = {1: {"id": 1, "name": "Users", "active": True}}
        self.organizations = {1: {"id": 1, "name": "Zammad Foundation", "active": True, "shared": True}}
        self.triggers = {1: {"id": 1, "name": "auto reply (on new tickets)", "active": True, "condition": {}, "perform": {}}}
        self.settings = {"system_init_done": False, "user_create_account": True, "customer_ticket_create_group_ids": None,
                         "two_factor_authentication_method_authenticator_app": False,
                         "two_factor_authentication_enforce_role_ids": [2]}
        self.slas: dict[int, dict] = {}
        self.webhooks: dict[int, dict] = {}
        self.macros: dict[int, dict] = {}
        self.mail: dict | None = None         # the email account, as the inside of the server holds it
        self.writes: list[tuple[str, str]] = []
        self.visits: list[dict] = []
        self.next = 10

    def new_id(self) -> int:
        self.next += 1
        return self.next

    def by_login(self, login: str):
        return next((u for u in self.users.values() if u["login"] == login), None)

    # -- the inside of the server
    def server_side(self, request: dict) -> dict:
        self.visits.append(copy.deepcopy(request))
        out = {"errors": [], "tokens": {}, "created": []}
        for account in request.get("accounts") or []:
            user = self.by_login(account["login"])
            if user is None:
                user = {"id": self.new_id(), "login": account["login"], "active": True, "group_ids": {},
                        "role_ids": [i for i, n in self.roles.items() if n in account["roles"]]}
                self.users[user["id"]] = user
                out["created"].append(account["login"])
            if account.get("token_name"):
                value = f"secret-token-{len(self.valid) + 1}"
                self.valid[value] = account["login"]
                out["tokens"][account["login"]] = {"id": len(self.valid), "value": value}
        self.settings.update(request.get("set") or {})
        if request.get("mail"):
            self.mail = copy.deepcopy(request["mail"])
            for group in self.groups.values():
                if group["name"] in self.mail["queues"]:
                    group["email_address_id"] = 77
        if request.get("read_mail"):
            held = self.mail if self.mail and self.mail["address"] == request["read_mail"] else None

            def side(name):
                options = held[name]["options"] if held else {}
                return {"host": options.get("host"), "port": int(options.get("port") or 0), "user": options.get("user", ""),
                        "ssl": str(options.get("ssl", "")), "starttls": bool(options.get("enable_starttls_auto"))}

            passwords = "|".join((held[name]["options"].get("password") or "") for name in ("inbound", "outbound")) if held else "|"
            out["mail"] = {"exists": bool(held), "active": bool(held), "name": held and held["name"],
                           "queue": held and held["queue"], "inbound": side("inbound"), "outbound": side("outbound"),
                           "key": hashlib.sha256(passwords.encode()).hexdigest()[:12],
                           "queues": sorted(g["name"] for g in self.groups.values() if g.get("email_address_id") == 77),
                           "notices_host": held and held["outbound"]["options"]["host"], "sender": held and held["sender"]}
        out["settings"] = {name: copy.deepcopy(self.settings.get(name)) for name in request.get("read") or []}
        return out

    # -- the API
    def check(self) -> None:
        if self.valid.get(self.token) != "matrix-tools":
            raise Z.ApiError(401, "GET", "/", "{}")

    def get(self, path: str):
        self.check()
        assert path == "/users/me", path
        return self.by_login("matrix-tools")

    def table(self, path: str) -> dict:
        return {"/users": self.users, "/groups": self.groups, "/organizations": self.organizations,
                "/triggers": self.triggers, "/slas": self.slas, "/webhooks": self.webhooks, "/macros": self.macros}[path]

    def all(self, path: str) -> list[dict]:
        self.check()
        if path == "/roles":
            return [{"id": i, "name": n} for i, n in self.roles.items()]
        if path == "/calendars":
            return [{"id": 1, "name": "Europe/Berlin", "default": True}]
        if path == "/ticket_priorities":
            return [{"id": 1, "name": "1 low"}, {"id": 2, "name": "2 normal"}, {"id": 3, "name": "3 high"}]
        return copy.deepcopy(list(self.table(path).values()))

    def post(self, path: str, body: dict):
        self.check()
        self.writes.append(("POST", path))
        made = {"id": self.new_id(), "active": True, **copy.deepcopy(body)}
        if path == "/users":
            assert len(made.pop("password")) >= 10 and made["role_ids"] == [2]
        key = "login" if path == "/users" else "name"
        assert not any(row[key] == made[key] for row in self.table(path).values()), f"duplicate {made[key]}"
        self.table(path)[made["id"]] = made
        return copy.deepcopy(made)

    def put(self, path: str, body: dict):
        self.check()
        self.writes.append(("PUT", path))
        kind, number = path.strip("/").split("/")
        row = self.table("/" + kind)[int(number)]
        row.update(copy.deepcopy(body))
        return copy.deepcopy(row)

    # -- for the tests
    def queues(self, login: str) -> list[str]:
        names = {str(g["id"]): g["name"] for g in self.groups.values()}
        return sorted(names[str(g)] for g, access in self.by_login(login)["group_ids"].items() if "full" in access)

    def rule(self, customer: str) -> dict:
        return next(t for t in self.triggers.values() if t["name"] == Z.RULE.format(customer=customer))

    def named(self, table: dict, name: str) -> dict:
        return next(row for row in table.values() if row["name"] == name)


def example(tmp: str, source: Path = EXAMPLE) -> dict:
    cfg = yaml.safe_load(source.read_text())
    cfg["tickets"]["tools_account"] = {"token_file": str(Path(tmp) / "zammad-tools-token")}
    # What mattermost/configure.py leaves behind: a posting address per channel.
    hooks = Path(tmp) / "mattermost-webhooks.json"
    hooks.write_text(json.dumps({c: f"http://chat.test/hooks/secret-{c}" for c in CHAT_CHANNELS}))
    cfg["chat"]["webhook_file"] = str(hooks)
    # What openproject/configure.py leaves behind: the token of the support desk's account there.
    token = Path(tmp) / "openproject-zammad-token"
    token.write_text("planning-secret-token\n")
    cfg["planning"]["zammad"]["token_file"] = str(token)
    if "email" in cfg["tickets"]:
        password = Path(tmp) / "zammad-mail-password"
        password.write_text("mailbox-secret\n")
        cfg["tickets"]["email"]["password_file"] = str(password)
    return cfg


def run(cfg, server, apply):
    lines = []
    structure = Z.Structure(cfg, server, server, apply, out=lines.append,
                            planning_types=lambda url, token: {"Task": "/api/v3/types/1", "Bug": "/api/v3/types/7"})
    structure.run()
    return structure, lines


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = example(self.tmp.name)
        self.server = FakeZammad()


class ExampleCompany(Base):
    def setUp(self):
        super().setUp()
        self.first, self.first_lines = run(self.cfg, self.server, apply=True)

    def test_the_setup_wizard_is_closed_by_making_the_administrators(self):
        self.assertIs(self.server.settings["system_init_done"], True)
        for login in ("matrix-tools", "admin"):
            self.assertEqual(self.server.by_login(login)["role_ids"], [1])
        token_file = Path(self.cfg["tickets"]["tools_account"]["token_file"])
        self.assertEqual(stat.S_IMODE(token_file.stat().st_mode), 0o600)
        kept = token_file.read_text().strip()
        self.assertEqual(self.server.valid[kept], "matrix-tools")
        self.assertEqual(len(self.server.valid), 1)                       # the person's account gets no token
        self.assertFalse(any(kept in line for line in self.first_lines))
        self.assertNotIn(kept, Z.SERVER_SIDE)

    def test_nobody_registers_and_customers_do_not_choose_a_queue(self):
        self.assertIs(self.server.settings["user_create_account"], False)
        intake = self.server.named(self.server.groups, "Support")
        self.assertEqual(self.server.settings["customer_ticket_create_group_ids"], [intake["id"]])
        # The example people are not real: two-factor is left as Zammad had it.
        self.assertIs(self.server.settings["two_factor_authentication_method_authenticator_app"], False)

    def test_an_organisation_a_queue_and_a_rule_per_customer(self):
        self.assertEqual(sorted(g["name"] for g in self.server.groups.values()), ["Support", "Users", "cust-bank-a", "cust-bank-b"])
        self.assertEqual(sorted(o["name"] for o in self.server.organizations.values()), ["Zammad Foundation", "bank-a", "bank-b"])
        for customer in ("bank-a", "bank-b"):
            rule = self.server.rule(customer)
            organization = self.server.named(self.server.organizations, customer)
            queue = self.server.named(self.server.groups, "cust-" + customer)
            self.assertEqual(rule["condition"]["ticket.action"], {"operator": "is", "value": "create"})
            self.assertEqual(rule["condition"]["ticket.organization_id"]["value"], [str(organization["id"])])
            self.assertEqual(rule["perform"], {"ticket.group_id": {"value": str(queue["id"])}})
            self.assertTrue(rule["active"])

    def test_response_promises_are_made_in_working_minutes_and_by_priority(self):
        high = self.server.named(self.server.slas, "High priority")
        standard = self.server.named(self.server.slas, "Standard")
        self.assertEqual((high["first_response_time"], high["solution_time"], high["calendar_id"]), (60, 480, 1))
        self.assertEqual(high["condition"], {"ticket.priority_id": {"operator": "is", "value": ["3"]}})
        self.assertEqual((standard["first_response_time"], standard["solution_time"], standard["condition"]), (240, 1440, {}))
        self.assertLess("High priority", "Standard")          # Zammad tries them in this order

    def notice(self, kind: str, whose: str) -> tuple[dict, list[str]]:
        """A notice rule, and the chat channels it posts to."""
        rule = self.server.named(self.server.triggers, Z.NOTICE.format(kind=kind, whose=whose))
        hooks = {str(h["id"]): h for h in self.server.webhooks.values()}
        return rule, [hooks[i]["endpoint"].rsplit("secret-", 1)[1] for i in rule["perform"]["notification.webhook"]["webhook_id"]]

    def test_a_new_ticket_is_named_in_the_customers_own_chat_channel_and_nowhere_else(self):
        for customer in ("bank-a", "bank-b"):
            rule, channels = self.notice("new", customer)
            self.assertEqual(channels, ["cust-" + customer])
            organization = self.server.named(self.server.organizations, customer)
            self.assertEqual(rule["condition"]["ticket.organization_id"]["value"], [str(organization["id"])])
            self.assertEqual(rule["condition"]["ticket.action"], {"operator": "is", "value": "create"})
            self.assertEqual(rule["activator"], "action")
        rule, channels = self.notice("new", "an unknown sender")
        self.assertEqual(channels, ["support"])
        self.assertEqual(rule["condition"]["ticket.organization_id"]["pre_condition"], "not_set")

    def test_a_late_ticket_is_named_in_the_customers_channel_and_to_the_leads(self):
        for whose, channel in (("bank-a", "cust-bank-a"), ("bank-b", "cust-bank-b"), ("an unknown sender", "support")):
            rule, channels = self.notice("late", whose)
            self.assertEqual(channels, [channel, "escalations"])
            self.assertEqual(rule["condition"]["ticket.escalation_at"], {"operator": "has reached"})
            self.assertEqual(rule["activator"], "time")

    def test_chat_is_told_one_line_without_the_customers_words_and_the_address_is_never_shown(self):
        chat = [h for h in self.server.webhooks.values() if "chat.test" in h["endpoint"]]
        self.assertEqual(len(chat), 7)      # new and late per channel; escalations only hears late
        for hook in chat:
            payload = json.loads(hook["custom_payload"])
            self.assertEqual(payload["username"], "Zammad")
            self.assertIn("#{ticket.title}", payload["text"])
            self.assertIn("/#ticket/zoom/#{ticket.id}", payload["text"])
            self.assertNotIn("article", payload["text"])            # no message text leaves the desk
            self.assertNotIn("body", payload["text"])
            self.assertTrue(hook["customized_payload"])
        self.assertFalse(any("secret-" in line or "chat.test" in line for line in self.first_lines))

    def test_send_to_developers_is_a_button_that_tags_the_ticket_and_notes_it(self):
        macro = self.server.named(self.server.macros, "Send to developers")
        self.assertEqual(macro["perform"]["ticket.tags"], {"operator": "add", "value": "to-developers"})
        # A tag alone does not make Zammad run its rules; a note does, and it is internal.
        self.assertEqual(macro["perform"]["article.note"]["internal"], "true")
        self.assertTrue(macro["active"])

    def test_the_tag_asks_openproject_for_a_work_package_in_that_customers_project_once(self):
        for customer in ("bank-a", "bank-b"):
            hook = self.server.named(self.server.webhooks, Z.PACKAGE_HOOK.format(customer=customer))
            self.assertEqual(hook["endpoint"], f"http://10.250.10.11:8085/api/v3/projects/cust-{customer}/work_packages")
            self.assertEqual((hook["basic_auth_username"], hook["basic_auth_password"]), ("apikey", "planning-secret-token"))
            payload = json.loads(hook["custom_payload"])
            self.assertEqual(payload["subject"], "#{ticket.title} (Ticket##{ticket.number})")
            self.assertEqual(payload["_links"], {"type": {"href": "/api/v3/types/1"}})
            self.assertIn("/#ticket/zoom/#{ticket.id}", payload["description"]["raw"])       # the way back to the ticket
            self.assertNotIn("article", payload["description"]["raw"])                       # not the customer's words
            rule = self.server.named(self.server.triggers, Z.HANDOVER.format(customer=customer))
            organization = self.server.named(self.server.organizations, customer)
            self.assertEqual(rule["condition"], {
                "ticket.tags": {"operator": "contains all", "value": "to-developers"},
                "ticket.organization_id": {"operator": "is", "pre_condition": "specific", "value": [str(organization["id"])]}})
            self.assertEqual(rule["perform"]["notification.webhook"], {"webhook_id": [str(hook["id"])]})
            self.assertEqual(rule["perform"]["ticket.tags"], {"operator": "remove", "value": "to-developers"})   # so: once
            self.assertEqual(rule["perform"]["article.note"]["internal"], "true")
            self.assertIn(f"project cust-{customer}", rule["perform"]["article.note"]["body"])
            self.assertEqual(rule["execution_condition_mode"], "always")
        self.assertFalse(any("planning-secret-token" in line for line in self.first_lines))

    def test_zammad_reads_the_support_mailbox_and_every_queue_answers_as_it(self):
        mail = self.server.mail
        self.assertEqual((mail["address"], mail["name"], mail["queue"]), ("support@acme.example", "Acme Support", "Support"))
        self.assertEqual(mail["queues"], ["Support", "cust-bank-a", "cust-bank-b"])
        inbound, outbound = mail["inbound"], mail["outbound"]
        self.assertEqual((inbound["adapter"], inbound["options"]["host"], inbound["options"]["port"]), ("imap", "10.250.10.11", 3143))
        self.assertEqual((inbound["options"]["ssl"], inbound["options"]["keep_on_server"]), ("off", False))
        self.assertEqual(inbound["options"]["password"], "mailbox-secret")
        self.assertEqual((outbound["adapter"], outbound["options"]["port"], outbound["options"]["ssl"]), ("smtp", 3025, False))
        self.assertNotIn("user", outbound["options"])                 # the lab's server asks for no sign-in to send
        self.assertEqual(mail["sender"], "Acme Support <support@acme.example>")
        self.assertFalse(any("mailbox-secret" in line for line in self.first_lines))

    def test_somebody_new_from_a_customers_domain_belongs_to_that_customer(self):
        for customer in ("bank-a", "bank-b"):
            organization = self.server.named(self.server.organizations, customer)
            self.assertEqual((organization["domain"], organization["domain_assignment"]), (f"{customer}.example", True))

    def test_support_and_leads_are_agents_and_see_the_customers_they_see_everywhere_else(self):
        self.assertEqual(self.server.queues("sid"), ["Support", "cust-bank-a"])                    # not assigned to bank-b
        self.assertEqual(self.server.queues("sue"), ["Support", "cust-bank-a", "cust-bank-b"])     # listed under bank-b
        self.assertEqual(self.server.queues("lee"), ["Support", "cust-bank-a", "cust-bank-b"])     # leads see every customer
        for login in ("sid", "sue", "lee"):
            self.assertEqual(self.server.by_login(login)["role_ids"], [2])
        # Developers, project managers and the others work elsewhere: no account here, not
        # even devi and pam, who are listed under bank-b.
        for login in ("dana", "devi", "pam", "pete", "ari", "sam", "rita", "agent-coder"):
            self.assertIsNone(self.server.by_login(login), login)

    def test_a_second_run_changes_nothing(self):
        before = len(self.server.writes)
        for apply in (False, True):
            again, _ = run(self.cfg, self.server, apply=apply)
            self.assertEqual((again.changes, again.warnings), ([], []))
        self.assertEqual(len(self.server.writes), before)
        self.assertEqual(len(self.server.valid), 1)
        # Only a look: one visit inside the server, for the mailbox and the settings together.
        self.assertEqual(self.server.visits[-1], {"read_mail": "support@acme.example",
                                                  "read": sorted(self.first.wanted_settings())})

    def test_zammads_own_samples_are_left_alone(self):
        self.assertIsNotNone(self.server.by_login("nicole.braun@zammad.org"))
        self.assertEqual(self.server.named(self.server.groups, "Users")["id"], 1)


class Preview(Base):
    def test_a_preview_of_a_fresh_server_lists_everything_and_touches_nothing(self):
        plan, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual((self.server.writes, self.server.visits), ([], []))
        self.assertIs(self.server.settings["system_init_done"], False)
        for expected in ("account admin: create as administrator, for a person (random password; set one before signing in)",
                         "queue Support: create", "queue cust-bank-b: create", "organisation bank-a: create",
                         "rule for bank-b: create", "account sue: create as agent (random password; set one in Zammad or reset it)",
                         "agent sue: works in queue cust-bank-b", "agent sid: works in queue cust-bank-a",
                         "setting user_create_account: false", "setting system_init_done: true"):
            self.assertIn(expected, plan.changes)
        self.assertNotIn("agent sid: works in queue cust-bank-b", plan.changes)
        self.assertEqual(plan.warnings, [])

    def test_two_factor_is_required_of_administrators_and_agents_when_the_file_says_so(self):
        self.cfg["tickets"]["require_two_factor"] = True
        run(self.cfg, self.server, apply=True)
        self.assertIs(self.server.settings["two_factor_authentication_method_authenticator_app"], True)
        self.assertEqual(self.server.settings["two_factor_authentication_enforce_role_ids"], [1, 2])
        again, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual(again.changes, [])


class Drift(Base):
    def setUp(self):
        super().setUp()
        run(self.cfg, self.server, apply=True)

    def test_access_is_added_and_a_broken_rule_set_back(self):
        sue = self.server.by_login("sue")
        bank_b = str(self.server.named(self.server.groups, "cust-bank-b")["id"])
        del sue["group_ids"][bank_b]
        self.server.rule("bank-a")["perform"] = {"ticket.group_id": {"value": "1"}}
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, ["rule for bank-a: set back to what the file says",
                                         "agent sue: works in queue cust-bank-b"])
        self.assertEqual(self.server.queues("sue"), ["Support", "cust-bank-a", "cust-bank-b"])
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])

    def test_a_promise_changed_by_hand_is_set_back_and_an_unknown_priority_stops_the_run(self):
        self.server.named(self.server.slas, "Standard")["solution_time"] = 9999
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, ["promise Standard: set back to what the file says"])
        self.assertEqual(self.server.named(self.server.slas, "Standard")["solution_time"], 1440)
        self.cfg["tickets"]["sla"]["High priority"]["priority"] = ["urgent"]
        with self.assertRaises(Z.SupportError) as ctx:
            run(self.cfg, self.server, apply=True)
        self.assertIn("no priority named urgent", str(ctx.exception))

    def test_a_channel_without_a_posting_address_is_named_once_and_its_notices_wait(self):
        hooks = Path(self.cfg["chat"]["webhook_file"])
        hooks.write_text(json.dumps({c: f"http://chat.test/hooks/secret-{c}" for c in CHAT_CHANNELS if c != "escalations"}))
        server = FakeZammad()
        done, _ = run(self.cfg, server, apply=True)
        self.assertEqual(done.warnings, ["chat channel escalations has no posting address yet: give it `post: true` "
                                         "under `chat` and run mattermost/configure.py apply first"])
        names = {t["name"] for t in server.triggers.values()}
        self.assertIn(Z.NOTICE.format(kind="new", whose="bank-a"), names)          # these do not need it
        self.assertNotIn(Z.NOTICE.format(kind="late", whose="bank-a"), names)      # these wait for it

    def test_a_posting_address_that_changed_is_taken_over(self):
        hooks = Path(self.cfg["chat"]["webhook_file"])
        addresses = json.loads(hooks.read_text())
        addresses["support"] = "http://chat.test/hooks/secret-support-new"
        hooks.write_text(json.dumps(addresses))
        again, lines = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, ["notice to chat channel support (new tickets): set back to what the file says",
                                         "notice to chat channel support (late tickets): set back to what the file says"])
        self.assertFalse(any("secret-" in line for line in lines))
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])

    def test_a_replaced_token_for_openproject_is_taken_over_without_showing_it(self):
        Path(self.cfg["planning"]["zammad"]["token_file"]).write_text("another-token\n")
        again, lines = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, ["work packages for bank-a: set back to what the file says",
                                         "work packages for bank-b: set back to what the file says"])
        hook = self.server.named(self.server.webhooks, Z.PACKAGE_HOOK.format(customer="bank-a"))
        self.assertEqual(hook["basic_auth_password"], "another-token")
        self.assertFalse(any("another-token" in line for line in lines))
        self.assertNotIn("another-token", hook["note"])
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])

    def test_without_the_account_in_openproject_the_button_is_made_and_the_rest_waits(self):
        Path(self.cfg["planning"]["zammad"]["token_file"]).unlink()
        server = FakeZammad()
        done, _ = run(self.cfg, server, apply=True)
        self.assertEqual(done.warnings, ["OpenProject has no account for the support desk yet: run "
                                         "openproject/configure.py apply, then this again"])
        self.assertEqual(len(server.macros), 1)
        self.assertFalse(any("work package" in h["name"] for h in server.webhooks.values()))

    def test_an_unknown_kind_of_work_package_stops_the_run(self):
        self.cfg["tickets"]["developers"]["type"] = "Incident"
        with self.assertRaises(Z.SupportError) as ctx:
            run(self.cfg, self.server, apply=True)
        self.assertIn("no work package type 'Incident' (it has: Bug, Task)", str(ctx.exception))

    def test_a_changed_mailbox_password_or_server_is_taken_over_without_showing_the_password(self):
        Path(self.cfg["tickets"]["email"]["password_file"]).write_text("new-mailbox-secret\n")
        again, lines = run(self.cfg, self.server, apply=True)
        self.assertEqual(len(again.changes), 1)
        self.assertIn("email: Zammad reads support@acme.example at 10.250.10.11:3143", again.changes[0])
        self.assertEqual(self.server.mail["inbound"]["options"]["password"], "new-mailbox-secret")
        self.assertFalse(any("mailbox-secret" in line for line in lines))
        self.cfg["tickets"]["email"]["outbound"] = {"host": "smtp.acme.example", "port": 587, "security": "starttls",
                                                    "user": "support@acme.example"}
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(len(again.changes), 2)                 # the account, and Zammad's own notices follow it
        options = self.server.mail["outbound"]["options"]
        self.assertEqual((options["enable_starttls_auto"], options["ssl"], options["user"]), (True, False, "support@acme.example"))
        self.assertEqual(run(self.cfg, self.server, apply=False)[0].changes, [])

    def test_without_the_mailbox_password_email_is_left_out_and_said_so(self):
        Path(self.cfg["tickets"]["email"]["password_file"]).unlink()
        server = FakeZammad()
        done, _ = run(self.cfg, server, apply=True)
        self.assertIn("tickets.email: the mailbox's password file is missing or empty; email is left out", done.warnings)
        self.assertIsNone(server.mail)

    def test_access_the_file_does_not_give_is_reported_and_never_taken_away(self):
        bank_b = str(self.server.named(self.server.groups, "cust-bank-b")["id"])
        self.server.by_login("sid")["group_ids"][bank_b] = ["full"]                      # added by hand
        self.server.users[99] = {"id": 99, "login": "temp", "active": True, "role_ids": [2], "group_ids": {bank_b: ["read"]}}
        self.cfg["teams"]["support"]["members"].append("sol")                           # no account, not under `users`
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertEqual(again.changes, [])
        self.assertEqual(again.warnings, [
            "agent sid works in queue cust-bank-b but the file gives them no place there",
            "sol has no Zammad account and is not under `users`; skipped",
            "agent temp works in queue cust-bank-b but is not in the file"])
        self.assertEqual(self.server.queues("sid"), ["Support", "cust-bank-a", "cust-bank-b"])

    def test_an_existing_customer_account_that_joins_support_becomes_an_agent_too(self):
        self.server.users[50] = {"id": 50, "login": "sol", "active": True, "role_ids": [3], "group_ids": {}}
        self.cfg["teams"]["support"]["members"].append("sol")
        again, _ = run(self.cfg, self.server, apply=True)
        self.assertIn("account sol: becomes an agent", again.changes)
        self.assertEqual(self.server.by_login("sol")["role_ids"], [3, 2])
        self.assertEqual(self.server.queues("sol"), ["Support", "cust-bank-a"])


class Checks(Base):
    def test_the_file_is_checked_before_anything_happens(self):
        for mutate, message in (
                (lambda c: c["tickets"]["teams"].append("ghosts"), "no such team 'ghosts'"),
                (lambda c: c["tickets"].update(teams=[]), "name at least one team"),
                (lambda c: c["tickets"].update(intake_queue="cust-bank-a"), "also the queue of a customer"),
                (lambda c: c.pop("tickets"), "no `tickets` section")):
            cfg = copy.deepcopy(self.cfg)
            mutate(cfg)
            with self.assertRaises(Z.ConfigError) as ctx:
                Z.Structure(cfg, self.server, self.server, False)
            self.assertIn(message, str(ctx.exception))

    def test_numbers_in_rules_compare_by_meaning(self):
        self.assertTrue(Z.same({"value": ["3"]}, {"value": [3]}))
        self.assertFalse(Z.same({"value": ["3"]}, {"value": ["4"]}))

    def test_the_request_to_the_inside_of_the_server_travels_encoded(self):
        calls = []

        def fake_run(command, input, capture_output, text):
            calls.append((command, input))
            return type("Done", (), {"stdout": 'I, noise\nMATRIX-RESULT {"errors": [], "settings": {}}\n', "stderr": ""})()

        original, Z.subprocess.run = Z.subprocess.run, fake_run
        try:
            Z.Local(Z.DEFAULT_RUN).server_side({"set": {"x": "'; evil"}})
        finally:
            Z.subprocess.run = original
        command, script = calls[0]
        self.assertEqual(command[-5:], ["bundle", "exec", "rails", "r", "-"])
        self.assertNotIn("evil", script + " ".join(command))


class Starter(unittest.TestCase):
    def test_the_starter_file_closes_the_wizard_and_makes_only_the_intake_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, server = example(tmp, STARTER), FakeZammad()
            done, _ = run(cfg, server, apply=True)
            self.assertEqual(sorted(g["name"] for g in server.groups.values()), ["Support", "Users"])
            self.assertEqual(len(server.organizations), 1)
            self.assertEqual({u["login"] for u in server.users.values()}, {"nicole.braun@zammad.org", "matrix-tools", "admin"})
            self.assertEqual(server.settings["two_factor_authentication_enforce_role_ids"], [1, 2])
            self.assertEqual(done.warnings, [])


DEMO = load("zammad_demo", REPO / "zammad" / "demo.py")


class DemoData(unittest.TestCase):
    def test_the_example_tickets_fit_the_structure_and_name_nobody_real(self):
        people = {p["key"]: p for p in DEMO.people("bank-a", "bank-b")}
        tickets = DEMO.tickets("bank-a", "bank-b", "sid", "sue")
        self.assertEqual(len(tickets), 7)
        self.assertEqual({t["state"] for t in tickets}, {"new", "open", "pending reminder", "closed"})
        for ticket in tickets:
            opener = people[ticket["talk"][0][0]]
            self.assertEqual(opener["customer"], ticket["queue"], ticket["title"])     # a customer's ticket, its queue
            self.assertFalse(ticket["talk"][0][2])
            # Only somebody who works in that queue owns it or writes on it: sid never on bank-b.
            staff = {who for who, _, _ in ticket["talk"] if who not in people} | ({ticket["owner"]} - {None})
            self.assertLessEqual(staff, {"sue"} if ticket["queue"] == "bank-b" else {"sid"} if ticket["queue"] else set())
            self.assertEqual(bool(ticket.get("pending_days")), ticket["state"] == "pending reminder")
        self.assertTrue(any(internal for t in tickets for _, _, internal in t["talk"]))
        for person in people.values():
            self.assertTrue(person["email"].endswith(".example"))

    def test_it_refuses_a_file_that_is_not_a_lab_before_asking_for_anything(self):
        asked = []
        self.assertEqual(DEMO.main(["--config", str(STARTER)], ask=asked.append), 1)
        self.assertEqual(asked, [])

    def test_an_agent_waits_for_the_ticket_to_reach_their_queue(self):
        calls = []

        class Api:
            def post(self, path, body):
                calls.append(path)
                if len(calls) < 3:
                    raise DEMO.structure.ApiError(403, "POST", path, "{}")
                return {"id": 1}

        self.assertEqual(DEMO.post_when_allowed(Api(), "/ticket_articles", {}, sleep=lambda s: None), {"id": 1})
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()


SIM = load("zammad_simulate", REPO / "zammad" / "simulate.py")


class FakeDesk:
    """Zammad as the simulation meets it. `rules=False`: tickets stay in intake.
    `open_house=True`: every agent reads every queue."""

    def __init__(self, cfg: dict, rules: bool = True, open_house: bool = False, chat: str = "right", handover: str = "right",
                 mail: str = "right"):
        self.mail_kind, self.boxes = mail, {}            # address -> [(subject, text)]
        self.cfg, self.rules, self.open_house, self.chat = cfg, rules, open_house, chat
        self.told: list[tuple[str, str]] = []            # (chat channel, ticket title)
        self.packages: list[tuple[str, str]] = []        # (planning project, subject)
        self.tag, self.handover = "to-developers", handover
        self.tool = Z.Structure(cfg, None, None, apply=False, out=lambda line: None)
        self.intake = self.tool.intake
        self.contacts: dict[str, str | None] = {}
        self.tickets: dict[int, dict] = {}
        self.extra: dict[str, set[str]] = {}
        self.signed_in: list[str] = []
        self.closed = False

    def mail(self):
        return None if self.mail_kind == "off" else self.cfg["tickets"]["email"]

    def send_mail(self, sender, subject, text):
        """Mail to the support address: a ticket, as Zammad makes one of it."""
        if self.mail_kind == "never fetched":
            return
        domains = {domain: customer for customer, domain in self.cfg["tickets"]["email"]["customer_domains"].items()}
        if sender not in self.contacts:                  # Zammad makes an account for whoever writes
            self.contacts[sender] = None if self.mail_kind == "domains unknown" else domains.get(sender.split("@")[1])
        customer = self.contacts[sender]
        self.tickets[len(self.tickets) + 1] = {"by": sender, "articles": [], "title": subject, "tags": [],
                                               "queue": self.tool.queue(customer) if customer and self.rules else self.intake}

    def mailbox(self, address):
        return list(self.boxes.get(address, []))

    def forget_strangers(self, addresses):
        self.forgotten = list(addresses)

    def prepare_contacts(self, contacts):
        self.contacts = dict(contacts)

    def sign_in_all(self, logins):
        self.signed_in = list(logins)

    def has_account(self, login):
        return login in self.tool.agents() or login in self.contacts

    def queues(self, login) -> set[str]:
        if login in self.contacts:
            return set()
        if self.open_house:
            return {self.intake, *(self.tool.queue(c) for c in self.cfg["customers"])}
        return set(self.tool.queues_of(login)) | self.extra.get(login, set())

    def may_see(self, login, ticket) -> bool:
        if login in self.contacts:
            mine = self.contacts[login]
            return ticket["by"] == login or (mine is not None and self.contacts.get(ticket["by"]) == mine)
        return ticket["queue"] in self.queues(login)

    def sign_in(self, login):
        assert login in self.signed_in, login
        desk = self

        class As:
            def open_ticket(self, title, queue=None):
                if queue not in (None, desk.intake):
                    return 422, None
                customer = desk.contacts[login]
                number = len(desk.tickets) + 1
                desk.tickets[number] = {"by": login, "articles": [], "title": title, "tags": [],
                                        "queue": desk.tool.queue(customer) if customer and desk.rules else desk.intake}
                channel = "support" if desk.chat == "everything to support" or not customer else "cust-" + customer
                desk.told.append((channel, title))
                return 201, number

            def see(self, ticket):
                return 200 if desk.may_see(login, desk.tickets[ticket]) else 403

            def queue_of(self, ticket):
                return desk.tickets[ticket]["queue"] if desk.may_see(login, desk.tickets[ticket]) else None

            def queues_listed(self):
                return {t["queue"] for t in desk.tickets.values() if desk.may_see(login, t)}

            def say(self, ticket, text, internal):
                if not desk.may_see(login, desk.tickets[ticket]):
                    return 403
                desk.tickets[ticket]["articles"].append((text, internal))
                return 201

            def reads(self, ticket):
                agent = login not in desk.contacts
                return [text for text, internal in desk.tickets[ticket]["articles"] if agent or not internal]

            def send_to_developers(self, ticket):
                found = desk.tickets[ticket]
                if not desk.may_see(login, found):
                    return 403
                customer = desk.contacts[found["by"]]
                if desk.handover == "broken":
                    found["tags"].append(desk.tag)                   # the tag stays and nothing happens
                else:
                    project = "cust-bank-a" if desk.handover == "always bank-a" else "cust-" + customer
                    desk.packages.append((project, f"{found['title']} (Ticket#{ticket})"))
                    found["articles"].append((f"A work package was asked for in OpenProject, in project {project}.", True))
                return 201

            def tags(self, ticket):
                return list(desk.tickets[ticket]["tags"])

            def find(self, title):
                return next((n for n, t in desk.tickets.items() if t["title"] == title and desk.may_see(login, t)), None)

            def answer_by_email(self, ticket, to, text):
                if not desk.may_see(login, desk.tickets[ticket]):
                    return 403
                if desk.mail_kind != "answers lost":
                    desk.boxes.setdefault(to, []).append(("Re: your request", text))
                return 201

            def move(self, ticket, queue):
                if not ({desk.tickets[ticket]["queue"], queue} <= desk.queues(login)):
                    return 403
                desk.tickets[ticket]["queue"] = queue
                return 200

        return As()

    def chat_holds(self, channel, text):
        if self.chat == "off":
            return None
        return any(c == channel and text in title for c, title in self.told)

    def work_package_in(self, text):
        if self.handover == "off":
            return ""
        return next((project for project, subject in self.packages if text in subject), None)

    def grant(self, login, queue, access):
        self.extra.setdefault(login, set())
        (self.extra[login].add if access else self.extra[login].discard)(queue)

    def run_tool(self):
        return [f"agent {login} works in queue {queue} but the file gives them no place there"
                for login, queues in sorted(self.extra.items()) for queue in sorted(queues)]


class DeskSimulation(unittest.TestCase):
    def run_simulation(self, **kind):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        desk, lines = FakeDesk(cfg, **kind), []
        sim = SIM.Simulation(cfg, desk, out=lines.append, run_id="1", sleep=lambda seconds: None)
        return sim, sim.run(), desk, "\n".join(lines)

    def test_every_scenario_passes_against_a_desk_that_follows_the_structure(self):
        sim, code, desk, text = self.run_simulation()
        self.assertEqual(code, 0, text)
        self.assertEqual([r[0] for r in sim.results], [f"T{n}" for n in range(1, 39)])
        self.assertEqual((sim.agent, sim.assigned, sim.lead, sim.developer), ("sid", "sue", "lee", "dana"))
        self.assertEqual(sim.contacts, {"sim-ann@bank-a.example": "bank-a", "sim-amy@bank-a.example": "bank-a",
                                        "sim-ben@bank-b.example": "bank-b", "sim-walk-in@nowhere.example": None})
        self.assertEqual(desk.extra["sid"], set())            # what it gave by hand, it took back
        self.assertIn("38 of 38", text)
        self.assertEqual(len(desk.forgotten), 2)              # the accounts Zammad made for mail from strangers
        self.assertEqual(sorted(p for p, _ in desk.packages), ["cust-bank-a", "cust-bank-b"])

    def test_a_handover_that_does_nothing_or_files_in_the_wrong_project_fails_it(self):
        sim, code, _, _ = self.run_simulation(handover="broken")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T30", "T31", "T33"})
        sim, code, _, _ = self.run_simulation(handover="always bank-a")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T30"})          # bank-b's work in bank-a's project
        sim, code, _, _ = self.run_simulation(handover="off")
        self.assertEqual((code, len(sim.results)), (0, 33))

    def test_mail_that_makes_no_ticket_goes_astray_or_is_never_answered_fails_it(self):
        sim, code, _, _ = self.run_simulation(mail="never fetched")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T34", "T35", "T36", "T37", "T38"})
        sim, code, _, _ = self.run_simulation(mail="answers lost")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T36"})
        sim, code, _, _ = self.run_simulation(mail="domains unknown")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T37"})     # bank-b's newcomer waits where sid reads
        sim, code, _, text = self.run_simulation(mail="off")
        self.assertEqual((code, len(sim.results)), (0, 33))
        self.assertNotIn("By email", text)

    def test_notices_in_the_wrong_channel_fail_it_and_without_chat_they_are_left_out(self):
        sim, code, _, _ = self.run_simulation(chat="everything to support")
        self.assertEqual({r[0] for r in sim.results if not r[4]}, {"T25", "T26", "T27"})    # T27: bank-b's ticket leaked
        sim, code, _, text = self.run_simulation(chat="off")
        self.assertEqual((code, len(sim.results)), (0, 34))

    def test_a_desk_without_the_rules_or_open_to_every_agent_fails_it(self):
        sim, code, _, _ = self.run_simulation(rules=False)
        self.assertEqual(code, 1)
        self.assertLessEqual({"T2", "T4", "T7"}, {r[0] for r in sim.results if not r[4]})
        sim, code, _, _ = self.run_simulation(open_house=True)
        self.assertLessEqual({"T7", "T10", "T17", "T22"}, {r[0] for r in sim.results if not r[4]})

    def test_it_refuses_a_file_that_is_not_a_lab(self):
        self.assertEqual(SIM.main(["--config", str(STARTER)]), 1)

    def test_tidying_up_deletes_tickets_switches_the_made_up_people_off_and_takes_the_tokens_back(self):
        calls = []

        class Api:
            def request(self, method, path, body=None):
                calls.append((method, path, body))
                if path == "/tickets/8":
                    raise SIM.structure.ApiError(403, method, path, "{}")

        class Inside:
            def server_side(self, request):
                calls.append(("inside", request))
                return {}

        server = SIM.Server.__new__(SIM.Server)
        server.api, server.local = Api(), Inside()
        server.tickets, server.contacts, server.token_ids, server.packages = [7, 8], [40], [11, 12], []
        self.assertEqual(server.close(), 1)                   # one ticket could not be deleted, and it says so
        self.assertEqual(calls, [("DELETE", "/tickets/7", None), ("DELETE", "/tickets/8", None),
                                 ("PUT", "/users/40", {"active": False}), ("inside", {"revoke": [11, 12]})])
