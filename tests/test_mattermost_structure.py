"""Tests for mattermost/configure.py against a stand-in for Mattermost's API and local mode."""
import importlib.util
import json
import re
import stat
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "gitlab" / "platform.example.yml"
STARTER = REPO / "gitlab" / "platform.starter.yml"
sys.path.insert(0, str(REPO / "gitlab"))

spec = importlib.util.spec_from_file_location("matrix_mattermost_configure", REPO / "mattermost" / "configure.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

SCRATCH = tempfile.TemporaryDirectory()


def cfg_from(path=EXAMPLE):
    """A platform file with the tool's secret files kept in a scratch folder."""
    cfg = yaml.safe_load(path.read_text())
    folder = tempfile.mkdtemp(dir=SCRATCH.name)
    cfg["chat"]["admin"] = {"password_file": f"{folder}/secrets/tools-password"}
    cfg["chat"]["webhook_file"] = f"{folder}/secrets/webhooks.json"
    return cfg


class FakeMattermost:
    """Accounts, one server configuration, teams, channels, members and incoming webhooks.

    It is the API and local mode at once, as the real server is."""

    def __init__(self):
        self.users, self.passwords = {}, {}            # id -> user, username -> password
        self.teams, self.team_members = {}, {}         # id -> team, id -> {user ids}
        self.channels, self.channel_members = {}, {}
        self.hooks = {}
        self.config = {"TeamSettings": {"EnableOpenServer": True}, "ServiceSettings": {"EnableIncomingWebhooks": False}}
        self.token, self.session_user, self.count = None, None, 0
        self.writes, self.local_calls = [], []
        self.refused: set = set()            # usernames Mattermost will not create an account for

    def new_id(self, kind):
        self.count += 1
        return f"{kind}{self.count:04d}"

    def by_name(self, username):
        return next((u for u in self.users.values() if u["username"] == username), None)

    # -- local mode
    def mmctl(self, *args, check=True):
        self.local_calls.append(args)
        if args[:2] == ("user", "create"):
            options = dict(zip(args[2::2], args[3::2])) if "--system-admin" not in args else \
                dict(zip([a for a in args[2:] if a != "--system-admin"][::2], [a for a in args[2:] if a != "--system-admin"][1::2]))
            if self.by_name(options["--username"]):
                return 1, "Unable to create user: an account with that username already exists"
            uid = self.new_id("u")
            roles = "system_user system_admin" if "--system-admin" in args else "system_user"
            self.users[uid] = {"id": uid, "username": options["--username"], "email": options["--email"],
                               "roles": roles, "delete_at": 0}
            self.passwords[options["--username"]] = options["--password"]
            return 0, "Created user"
        if args[:2] == ("user", "change-password"):
            if not self.by_name(args[2]):
                return 1, "user not found"
            self.passwords[args[2]] = args[4]
            return 0, "changed"
        if args[0] == "roles":
            return 0, "ok"
        raise AssertionError(f"unexpected mmctl call {args[:2]}")

    # -- API
    def login(self, username, password):
        self.token = None
        if self.passwords.get(username) != password:
            return False
        self.token, self.session_user = "session", self.by_name(username)
        return True

    def need_admin(self):
        assert self.token and "system_admin" in self.session_user["roles"], "API call without an administrator session"

    def get(self, path, missing_ok=False):
        self.need_admin()
        if path == "/users/me":
            return dict(self.session_user)
        if path == "/config":
            return json.loads(json.dumps(self.config))
        found = None
        if m := re.fullmatch(r"/users/username/(.+)", path):
            found = self.by_name(m[1])
        elif m := re.fullmatch(r"/users/email/(.+)", path):
            email = urllib.parse.unquote(m[1])
            found = next((u for u in self.users.values() if u.get("email") == email), None)
        elif m := re.fullmatch(r"/users/(\w+)", path):
            found = self.users.get(m[1])
        elif m := re.fullmatch(r"/teams/name/(.+)", path):
            found = next((t for t in self.teams.values() if t["name"] == m[1]), None)
        elif m := re.fullmatch(r"/teams/(\w+)/channels/name/([^?]+)\?include_deleted=true", path):
            found = next((c for c in self.channels.values() if c["team_id"] == m[1] and c["name"] == m[2]), None)
        else:
            raise AssertionError(f"unexpected GET {path}")
        if found is None and not missing_ok:
            raise M.ApiError(404, "GET", path, "not found")
        return dict(found) if found else None

    def pages(self, path):
        self.need_admin()
        if m := re.fullmatch(r"/teams/(\w+)/members", path):
            return [{"user_id": u} for u in sorted(self.team_members[m[1]])]
        if m := re.fullmatch(r"/channels/(\w+)/members", path):
            return [{"user_id": u} for u in sorted(self.channel_members[m[1]])]
        if m := re.fullmatch(r"/hooks/incoming\?team_id=(\w+)", path):
            return [dict(h) for h in self.hooks.values() if h["team_id"] == m[1]]
        raise AssertionError(f"unexpected list {path}")

    def post(self, path, body):
        self.need_admin()
        self.writes.append(("POST", path))
        if path == "/users":
            assert not self.by_name(body["username"]), "account created twice"
            if any(u.get("email") == body["email"] for u in self.users.values()) or body["username"] in self.refused:
                raise M.ApiError(400, "POST", path, "an account with that email already exists")
            uid = self.new_id("u")
            self.users[uid] = {"id": uid, "username": body["username"], "email": body["email"],
                               "roles": "system_user", "delete_at": 0}
            self.passwords[body["username"]] = body["password"]
            return dict(self.users[uid])
        if path == "/teams":
            tid = self.new_id("t")
            self.teams[tid] = {"id": tid, **body}
            self.team_members[tid] = {self.session_user["id"]}
            return dict(self.teams[tid])
        if m := re.fullmatch(r"/teams/(\w+)/members", path):
            self.team_members[m[1]].add(body["user_id"])
            return body
        if path == "/channels":
            cid = self.new_id("c")
            self.channels[cid] = {"id": cid, "delete_at": 0, **body}
            self.channel_members[cid] = {self.session_user["id"]}   # the creator joins
            return dict(self.channels[cid])
        if m := re.fullmatch(r"/channels/(\w+)/members", path):
            assert body["user_id"] in self.team_members[self.channels[m[1]]["team_id"]], "not in the team yet"
            self.channel_members[m[1]].add(body["user_id"])
            return body
        if path == "/hooks/incoming":
            hid = self.new_id("h")
            self.hooks[hid] = {"id": hid, "team_id": self.channels[body["channel_id"]]["team_id"], **body}
            return dict(self.hooks[hid])
        raise AssertionError(f"unexpected POST {path}")

    def put(self, path, body):
        self.need_admin()
        self.writes.append(("PUT", path))
        if m := re.fullmatch(r"/users/(\w+)/password", path):
            user = self.users[m[1]]
            assert self.passwords[user["username"]] == body["current_password"]
            self.passwords[user["username"]] = body["new_password"]
            return {}
        if path == "/config/patch":
            for section, values in body.items():
                self.config.setdefault(section, {}).update(values)
            return self.config
        raise AssertionError(f"unexpected PUT {path}")

    # -- for assertions
    def members_of(self, channel):
        cid = next(c["id"] for c in self.channels.values() if c["name"] == channel)
        return sorted(self.users[u]["username"] for u in self.channel_members[cid])


def run(cfg, server, apply=True):
    lines = []
    structure = M.Structure(cfg, server, server, apply, out=lines.append)
    structure.run()
    return structure, lines


class ExampleCompany(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg, cls.server = cfg_from(), FakeMattermost()
        cls.first, cls.first_lines = run(cls.cfg, cls.server)

    def test_the_first_run_creates_an_administrator_for_the_tools_through_local_mode(self):
        tools = self.server.by_name("matrix-tools")
        self.assertIn("system_admin", tools["roles"])
        password_file = Path(self.cfg["chat"]["admin"]["password_file"])
        self.assertEqual(stat.S_IMODE(password_file.stat().st_mode), 0o600)
        kept = password_file.read_text().strip()
        self.assertEqual(self.server.passwords["matrix-tools"], kept)
        # The password that is kept was set through the API: it never was a command-line argument.
        self.assertFalse(any(kept in call for call in self.server.local_calls))
        self.assertFalse(any(kept in line for line in self.first_lines))

    def test_the_server_is_closed_and_webhooks_are_on(self):
        self.assertIs(self.server.config["TeamSettings"]["EnableOpenServer"], False)
        self.assertIs(self.server.config["ServiceSettings"]["EnableIncomingWebhooks"], True)

    def test_everybody_gets_an_account_and_joins_the_team_except_agents(self):
        names = {u["username"] for u in self.server.users.values()}
        self.assertEqual(names, {"matrix-tools", "dana", "devi", "lee", "ari", "sam", "rita", "pam", "pete", "sue", "sid"})
        team = next(iter(self.server.teams.values()))
        self.assertEqual((team["name"], team["type"]), ("engineering", "I"))  # by invitation only
        self.assertEqual(len(self.server.team_members[team["id"]]), 11)

    def test_channels_follow_the_file_the_products_and_the_customers(self):
        kinds = {c["name"]: c["type"] for c in self.server.channels.values()}
        self.assertEqual(kinds, {"announcements": "O", "releases": "O", "support": "O", "platform": "P", "escalations": "P",
                                 "payments-dev": "O", "wallet-dev": "O", "cust-bank-a": "P", "cust-bank-b": "P"})

    def test_a_customer_channel_holds_exactly_the_people_who_see_that_customer_in_gitlab(self):
        self.assertEqual(self.server.members_of("cust-bank-a"),
                         ["ari", "dana", "devi", "lee", "matrix-tools", "pam", "pete", "rita", "sam", "sid", "sue"])
        # bank-b is isolated: dana, a developer who is not on its team, is not in its channel.
        self.assertEqual(self.server.members_of("cust-bank-b"),
                         ["ari", "devi", "lee", "matrix-tools", "pam", "rita", "sam", "sue"])
        self.assertEqual(self.server.members_of("platform"), ["lee", "matrix-tools"])

    def test_project_managers_have_no_role_in_gitlab_and_still_join_the_customers_they_manage(self):
        self.assertIs(self.cfg["teams"]["project-managers"]["gitlab"], False)
        self.assertNotIn("project-managers", self.cfg["access"]["customers"])
        for channel in ("announcements", "payments-dev", "cust-bank-a"):
            self.assertIn("pete", self.server.members_of(channel), channel)
        # An isolated customer: only the project manager listed under that customer.
        self.assertIn("pam", self.server.members_of("cust-bank-b"))
        self.assertNotIn("pete", self.server.members_of("cust-bank-b"))

    def test_pipelines_get_a_locked_webhook_per_channel_they_post_to_and_the_addresses_are_kept_private(self):
        posting = {self.server.channels[h["channel_id"]]["name"] for h in self.server.hooks.values()}
        # support and escalations are posted to by the support desk, the others by release pipelines.
        self.assertEqual(posting, {"releases", "payments-dev", "wallet-dev", "cust-bank-a", "cust-bank-b",
                                   "support", "escalations"})
        self.assertTrue(all(h["channel_locked"] for h in self.server.hooks.values()))
        webhook_file = Path(self.cfg["chat"]["webhook_file"])
        self.assertEqual(stat.S_IMODE(webhook_file.stat().st_mode), 0o600)
        kept = json.loads(webhook_file.read_text())
        self.assertEqual(set(kept), posting)
        self.assertTrue(all(url.startswith("http://10.250.10.11:8065/hooks/h") for url in kept.values()))
        # A webhook address lets anybody post: it is never shown.
        self.assertFalse(any("/hooks/" in line for line in self.first_lines))

    def test_a_second_run_changes_nothing(self):
        before = len(self.server.writes)
        for apply in (False, True):
            again, _ = run(self.cfg, self.server, apply=apply)
            self.assertEqual((again.changes, again.warnings), ([], []))
        self.assertEqual(len(self.server.writes), before)


class Preview(unittest.TestCase):
    def test_a_preview_of_an_empty_server_lists_everything_and_touches_nothing(self):
        cfg, server = cfg_from(), FakeMattermost()
        preview, lines = run(cfg, server, apply=False)
        self.assertEqual((server.users, server.writes, server.local_calls), ({}, [], []))
        self.assertFalse(Path(cfg["chat"]["admin"]["password_file"]).exists())
        text = "\n".join(preview.changes)
        for expected in ("account matrix-tools: create as administrator", "setting TeamSettings.EnableOpenServer: false",
                         "account dana: create", "team engineering: create", "channel cust-bank-b: create (private)",
                         "channel cust-bank-b: add devi", "channel releases: webhook for release pipelines"):
            self.assertIn(expected, text)
        self.assertNotIn("channel cust-bank-b: add dana", text)
        applied, _ = run(cfg, server)
        self.assertEqual(len(applied.changes), len(preview.changes) + 1)  # + writing the webhook file

    def test_the_account_alone_can_be_made_first_so_that_a_preview_sees_the_server(self):
        cfg, server = cfg_from(), FakeMattermost()
        first = M.Structure(cfg, server, server, True, out=lambda line: None)
        first.sign_in()
        self.assertEqual(len(first.changes), 1)
        self.assertEqual([u["username"] for u in server.users.values()], ["matrix-tools"])
        self.assertEqual((server.teams, server.channels, server.writes), ({}, {}, [("PUT", f"/users/{next(iter(server.users))}/password")]))
        preview, _ = run(cfg, server, apply=False)
        self.assertNotIn("account matrix-tools", "\n".join(preview.changes))
        self.assertIn('choices=["plan", "apply", "account"]', (REPO / "mattermost/configure.py").read_text())

    def test_an_existing_team_is_used_as_it_is_and_the_tools_account_joins_it(self):
        cfg, server = cfg_from(STARTER), FakeMattermost()
        server.mmctl("user", "create", "--email", "boss@x.invalid", "--username", "boss", "--password", "pw", "--system-admin")
        server.login("boss", "pw")
        server.post("/teams", {"name": "acme", "display_name": "ACME Ltd", "type": "O"})
        cfg["chat"]["team"] = {"name": "acme"}
        M.Structure(cfg, server, server, True, out=lambda line: None).sign_in()
        preview, _ = run(cfg, server, apply=False)
        self.assertIn("team acme: add matrix-tools (the tools' own account)", preview.changes)
        self.assertFalse([c for c in preview.changes if c.startswith("team acme: create")])
        run(cfg, server)
        team = next(iter(server.teams.values()))
        self.assertEqual((team["display_name"], team["type"], len(server.teams)), ("ACME Ltd", "O", 1))  # left alone
        tools = server.by_name("matrix-tools")["id"]
        self.assertIn(tools, server.team_members[team["id"]])
        again, _ = run(cfg, server, apply=False)
        self.assertEqual(again.changes, [])

    def test_an_interrupted_first_run_is_continued(self):
        cfg, server = cfg_from(), FakeMattermost()
        server.mmctl("user", "create", "--email", "x@y.invalid", "--username", "matrix-tools", "--password", "lost",
                     "--system-admin")
        run(cfg, server)
        self.assertEqual(server.passwords["matrix-tools"], Path(cfg["chat"]["admin"]["password_file"]).read_text().strip())


class Drift(unittest.TestCase):
    def setUp(self):
        self.cfg, self.server = cfg_from(), FakeMattermost()
        run(self.cfg, self.server)

    def test_an_outsider_in_a_private_channel_is_reported_and_never_removed(self):
        dana = self.server.by_name("dana")["id"]
        channel = next(c["id"] for c in self.server.channels.values() if c["name"] == "cust-bank-b")
        self.server.channel_members[channel].add(dana)
        again, _ = run(self.cfg, self.server)
        self.assertEqual(again.changes, [])
        self.assertEqual(again.warnings, ["private channel cust-bank-b: dana is a member in Mattermost but not in the file"])
        self.assertIn(dana, self.server.channel_members[channel])

    def test_a_private_channel_is_never_opened_and_an_archived_one_is_left_alone(self):
        for c in self.server.channels.values():
            if c["name"] == "platform":
                c["type"] = "O"
            if c["name"] == "announcements":
                c["delete_at"] = 1
        again, _ = run(self.cfg, self.server)
        self.assertEqual(again.changes, [])
        self.assertEqual(len(again.warnings), 2)
        self.assertTrue(any("change it by hand" in w for w in again.warnings))
        self.assertTrue(any("archived" in w for w in again.warnings))

    def test_a_new_product_and_a_new_person_are_added(self):
        self.cfg["products"]["ledger"] = {"supported_releases": ["1.0"]}
        self.cfg["teams"]["developers"]["members"].append("dino")
        self.cfg["users"].append({"username": "dino", "name": "Dino Developer", "email": "dino@acme.example"})
        again, _ = run(self.cfg, self.server)
        self.assertIn("channel ledger-dev: create (public)", again.changes)
        self.assertIn("dino", self.server.members_of("ledger-dev"))
        self.assertIn("dino", self.server.members_of("cust-bank-a"))       # the default team sees bank-a
        self.assertNotIn("dino", self.server.members_of("cust-bank-b"))    # but not the isolated customer

    def test_people_without_two_factor_are_named_when_the_file_asks_for_it(self):
        self.server.by_name("lee")["mfa_active"] = True
        self.cfg["chat"]["require_two_factor"] = True
        again, _ = run(self.cfg, self.server, apply=False)
        self.assertEqual(again.changes, [])
        self.assertEqual(again.warnings, [f"{u} has not switched on two-factor authentication"
                                          for u in ("ari", "dana", "devi", "pam", "pete", "rita", "sam", "sid", "sue")])
        # The tools' own account is not a person and is not chased.
        self.assertFalse([w for w in again.warnings if "matrix-tools" in w])

    def test_somebody_who_renamed_themselves_in_chat_is_found_by_their_email_and_keeps_their_place(self):
        dana = self.server.by_name("dana")
        dana["username"] = "d.developer"                       # she changed it herself, in her profile
        before = (dict(self.server.team_members), {k: set(v) for k, v in self.server.channel_members.items()})
        self.server.writes.clear()
        preview, _ = run(self.cfg, self.server, apply=False)
        note = ("dana is called d.developer in Mattermost (the account with their email); used as it is. "
                "To stop this note, record it in the file: chat.usernames: {dana: d.developer}")
        self.assertEqual((preview.changes, preview.warnings), ([], [note]))
        again, _ = run(self.cfg, self.server)
        self.assertEqual((again.changes, again.warnings, self.server.writes), ([], [note], []))     # nobody created, nothing moved
        self.assertEqual((dict(self.server.team_members), {k: set(v) for k, v in self.server.channel_members.items()}), before)
        self.assertIsNone(self.server.by_name("dana"))
        # Recorded in the file, the note goes; and somebody new is still added in the same run.
        self.cfg["chat"]["usernames"] = {"dana": "d.developer"}
        self.cfg["users"].append({"username": "dino", "name": "Dino Developer", "email": "dino@acme.example"})
        self.cfg["teams"]["developers"]["members"].append("dino")
        again, _ = run(self.cfg, self.server)
        self.assertEqual(again.warnings, [])
        self.assertIn("account dino: create (random password; set one in Mattermost or reset it)", again.changes)
        self.assertIsNotNone(self.server.by_name("dino"))

    def test_one_person_mattermost_refuses_does_not_stop_the_run_for_everybody_else(self):
        for name in ("dino", "dora"):
            self.cfg["users"].append({"username": name, "name": f"{name.title()} Developer", "email": f"{name}@acme.example"})
            self.cfg["teams"]["developers"]["members"].append(name)
        self.server.refused = {"dino"}
        again, _ = run(self.cfg, self.server)
        self.assertEqual(again.warnings, ["account dino: Mattermost refused to create it (HTTP 400); this person is left "
                                          "out of this run, everybody else is done"])
        self.assertIsNone(self.server.by_name("dino"))
        dora = self.server.by_name("dora")
        self.assertIn(dora["id"], next(iter(self.server.team_members.values())))
        self.assertFalse(any("dino" in change and "add" in change for change in again.changes))

    def test_someone_without_an_account_is_reported(self):
        self.cfg["teams"]["leads"]["members"].append("lena")
        again, _ = run(self.cfg, self.server)
        self.assertEqual(again.warnings, ["lena has no Mattermost account and is not under `users`; skipped"])


class Checks(unittest.TestCase):
    def test_the_file_is_checked_before_anything_happens(self):
        cfg = cfg_from()
        cfg["chat"]["channels"]["Bad Name"] = {}
        cfg["chat"]["channels"]["platform"]["members"] = ["nobody"]
        cfg["chat"]["teams"].append("ghosts")
        with self.assertRaises(M.ConfigError) as ctx:
            M.Structure(cfg, None, None, False)
        message = str(ctx.exception)
        for expected in ("no such team 'ghosts'", "channel name 'Bad Name'", "channel platform: no such team 'nobody'"):
            self.assertIn(expected, message)

    def test_a_token_file_replaces_local_mode(self):
        cfg, server = cfg_from(), FakeMattermost()
        server.mmctl("user", "create", "--email", "a@b.invalid", "--username", "boss", "--password", "pw", "--system-admin")
        token_file = Path(tempfile.mkdtemp(dir=SCRATCH.name)) / "token"
        token_file.write_text("personal-access-token\n")
        cfg["chat"]["token_file"] = str(token_file)
        server.login("boss", "pw")      # the stand-in accepts the token as this session
        server.local_calls.clear()
        run(cfg, server)
        self.assertEqual(server.local_calls, [])
        self.assertIsNone(server.by_name("matrix-tools"))
        self.assertIn("lee", server.members_of("platform"))


class Starter(unittest.TestCase):
    def test_the_starter_file_makes_the_structure_and_no_people_products_or_customers(self):
        cfg, server = cfg_from(STARTER), FakeMattermost()
        structure, _ = run(cfg, server)
        self.assertEqual({u["username"] for u in server.users.values()}, {"matrix-tools"})
        self.assertEqual({c["name"] for c in server.channels.values()}, {"announcements", "releases", "support", "platform", "escalations"})
        self.assertEqual(structure.warnings, [])
        self.assertEqual({server.channels[h["channel_id"]]["name"] for h in server.hooks.values()},
                             {"releases", "support", "escalations"})
        self.assertEqual(server.config["PasswordSettings"]["MinimumLength"], 12)
        self.assertIs(cfg["chat"]["require_two_factor"], True)

    def test_local_mode_can_be_reached_without_docker(self):
        cfg = cfg_from(STARTER)
        cfg["chat"]["run"] = ["sudo", "-u", "mattermost"]
        self.assertEqual(M.Local(cfg["chat"]["run"]).run, ["sudo", "-u", "mattermost"])
        self.assertIn('chat["run"] if "run" in chat else DEFAULT_RUN', (REPO / "mattermost/configure.py").read_text())



sim_spec = importlib.util.spec_from_file_location("matrix_mattermost_simulate", REPO / "mattermost" / "simulate.py")
SIM = importlib.util.module_from_spec(sim_spec)
sim_spec.loader.exec_module(SIM)


class FakeChat:
    """Mattermost as people meet it: channels with members, private ones invisible to outsiders.

    `flaw` switches on one thing a real server must never do, to show the simulation notices."""

    def __init__(self, cfg, flaw=None):
        tool = M.Structure(cfg, None, None, False, out=lambda line: None)
        self.wanted, self.flaw = tool.channels(), flaw
        self.members = {name: set(tool.channel_members(spec)) for name, spec in self.wanted.items()}
        self.messages, self.posts, self.added, self.signed_in, self.closed = [], [], [], [], False

    def private(self, name):
        return self.wanted[name]["private"]

    def user_id(self, username):
        return "id-" + username

    def channel_id(self, name):
        return "ch-" + name

    def sign_in(self, username):
        self.signed_in.append(username)
        return FakeView(self, username)

    def holds(self, channel, text):
        return any(c == channel and text in m for c, m in self.messages)

    def hook_post(self, channel, payload):
        target = payload.get("channel", channel)
        if target != channel and self.flaw != "unlocked-hook":
            return 403
        self.messages.append((target, payload["text"]))
        return 200

    def register(self, name):
        return 201 if self.flaw == "open-server" else 400

    def reported(self):
        if self.flaw == "silent-tool":
            return []
        return [f"private channel {name}: {user} is a member in Mattermost but not in the file"
                for name, spec in self.wanted.items() if spec["private"]
                for user in sorted(self.members[name] - set(M.Structure(CFG_FOR_SIM, None, None, False,
                                                                        out=lambda line: None).channel_members(spec)))]


class FakeView:
    def __init__(self, chat, user):
        self.chat, self.user = chat, user

    def inside(self, name):
        return self.user in self.chat.members[name]

    def name(self, channel_id):
        return channel_id[3:]

    def channels(self):
        return {n for n in self.chat.wanted if self.inside(n)} | {"town-square"}

    def find(self, name):
        return 200 if self.inside(name) or not self.chat.private(name) or self.chat.flaw == "visible-private" else 404

    def search(self, term):
        return {n for n in self.chat.wanted if term in n and (self.inside(n) or not self.chat.private(n))}

    def read(self, channel_id):
        name = self.name(channel_id)
        return 200 if self.inside(name) or not self.chat.private(name) or self.chat.flaw == "visible-private" else 403

    def join(self, channel_id):
        return 403 if self.chat.private(self.name(channel_id)) else 201

    def add(self, channel_id, user_id):
        name = self.name(channel_id)
        if not self.inside(name) or self.chat.flaw == "members-cannot-add":
            return 403
        self.chat.members[name].add(user_id[3:])
        return 201

    def post(self, channel_id, text):
        name = self.name(channel_id)
        if not self.inside(name):
            return 403, None
        self.chat.messages.append((name, text))
        return 201, f"post{len(self.chat.messages)}"

    def addresses(self):
        return 200 if self.chat.flaw == "addresses-readable" else 403


CFG_FOR_SIM = cfg_from()


class ChatSimulation(unittest.TestCase):
    def play(self, flaw=None):
        chat, lines = FakeChat(CFG_FOR_SIM, flaw), []
        sim = SIM.Simulation(CFG_FOR_SIM, chat, out=lines.append, run_id="1")
        return sim, sim.run(), chat, "\n".join(lines)

    def test_every_scenario_passes_against_a_server_that_behaves(self):
        sim, code, chat, text = self.play()
        self.assertEqual(code, 0, text)
        self.assertEqual([r[0] for r in sim.results], [f"C{n}" for n in range(1, 17)])
        self.assertEqual((sim.outsider, sim.insider, sim.secret, sim.team_only, sim.lead),
                         ("dana", "devi", "cust-bank-b", "escalations", "lee"))
        self.assertEqual(sim.manager, "pete")       # a project manager who is not on the isolated customer
        self.assertIn("16 of 16 scenarios went as the structure says.", text)
        # Nothing reached the isolated customer's channel except its own member's message.
        self.assertEqual([m for c, m in chat.messages if c == "cust-bank-b"], ["sim-1 hello from devi"])
        self.assertEqual(len(chat.posts), 3)                       # every message it wrote is queued for deletion
        self.assertEqual(chat.added, [("ch-cust-bank-b", "id-dana")])   # and the member it added, for removal

    def test_each_flaw_of_a_server_is_noticed(self):
        for flaw, scenario in (("visible-private", "C5"), ("open-server", "C12"), ("addresses-readable", "C13"),
                               ("unlocked-hook", "C14"), ("silent-tool", "C15")):
            sim, code, _, text = self.play(flaw)
            self.assertEqual(code, 1, flaw)
            failed = [r[0] for r in sim.results if not r[4]]
            self.assertIn(scenario, failed, (flaw, text))

    def test_an_edition_that_refuses_the_invitation_also_passes(self):
        sim, code, chat, text = self.play("members-cannot-add")
        self.assertEqual(code, 0, text)
        self.assertEqual(chat.added, [])

    def test_it_refuses_a_file_that_is_not_a_lab(self):
        self.assertEqual(SIM.main(["--config", str(STARTER)]), 1)


if __name__ == "__main__":
    unittest.main()
