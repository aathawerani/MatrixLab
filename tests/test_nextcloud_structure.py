"""Tests for nextcloud/configure.py against a stand-in for Nextcloud's occ command."""
import contextlib
import copy
import io
import importlib.util
import stat
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "gitlab" / "platform.example.yml"
STARTER = REPO / "gitlab" / "platform.starter.yml"
sys.path.insert(0, str(REPO / "gitlab"))

spec = importlib.util.spec_from_file_location("matrix_nextcloud_configure", REPO / "nextcloud" / "configure.py")
N = importlib.util.module_from_spec(spec)
spec.loader.exec_module(N)

DATA = "/var/www/html/data"
SCRATCH = tempfile.TemporaryDirectory()


def example_cfg():
    """The example file, with the release pipeline's app password kept in a scratch folder."""
    cfg = yaml.safe_load(EXAMPLE.read_text())
    folder = tempfile.mkdtemp(dir=SCRATCH.name)
    cfg["documents"]["publish"]["token_file"] = f"{folder}/secrets/nextcloud-publisher-token"
    return cfg


class FakeNextcloud:
    """Groups, accounts, one kind of Team folder, its rules and its files."""

    def __init__(self, new_layout=False, name_key="mount_point"):
        self.name_key = name_key
        self.groups, self.users, self.folders, self.rules = {}, {"ncadmin": "Admin"}, [], {}
        self.dirs, self.files, self.calls, self.scans = set(), {}, [], 0
        self.overwritten = []                    # existing files written again: only ever by --replace
        self.settings, self.tokens, self.passwords = {}, {}, {}
        self.apps = {"files": "1", "groupfolders": "21"}
        self.new_layout = new_layout

    # -- what the tool calls
    def exists(self, path):
        return path in self.dirs or path in self.files

    def call(self, args, stdin=None, env=None, check=True):
        self.calls.append((list(args), dict(env or {})))
        if args[0] == "mkdir":
            parts = args[2].split("/")
            self.dirs.update("/".join(parts[:i]) for i in range(2, len(parts) + 1))
        elif args[0] == "sh":
            if args[-1] in self.files:
                self.overwritten.append(args[-1])
            self.files[args[-1]] = stdin
        elif args[0] == "cat":
            return self.files[args[-1]]
        return ""

    def setting(self, name):
        return self.settings.get(name)

    def json(self, *args):
        if args[0] == "app:list":
            return {"enabled": dict(self.apps), "disabled": {}}
        if args[0] == "group:list":
            return copy.deepcopy(self.groups)
        if args[0] == "user:list":
            return dict(self.users)
        if args[0] == "groupfolders:list":
            return copy.deepcopy(self.folders)
        if args[0] == "groupfolders:permissions":
            out = {}
            for (path, group), rule in self.rules.items():
                mask = sum(N.BITS[name] for name in rule)
                allowed = sum(N.BITS[name] for name, allow in rule.items() if allow)
                out.setdefault(path, []).append({"mapping": {"type": "group", "id": group}, "mask": mask, "permissions": allowed})
            return out
        raise AssertionError(args)

    def occ(self, *args, env=None):
        self.calls.append((list(args), dict(env or {})))
        command = args[0]
        if command == "config:system:get":
            return DATA + "\n"
        if command == "config:system:set":
            self.settings[args[1]] = args[2].split("=", 1)[1]
            return ""
        if command == "user:resetpassword":
            assert "--password-from-env" in args and env["NC_PASS"] == env["OC_PASS"] and len(env["NC_PASS"]) > 20
            self.tokens.setdefault(args[-1], []).append(env["NC_PASS"])  # every password this account has had
            self.passwords[args[-1]] = env["NC_PASS"]
            return ""
        if command == "group:add":
            self.groups[args[1]] = []
        elif command == "user:add":
            assert "--password-from-env" in args and env["NC_PASS"] == env["OC_PASS"] and len(env["NC_PASS"]) > 20
            self.users[args[-1]] = args[2].split("=", 1)[1]
            self.passwords[args[-1]] = env["NC_PASS"]
        elif command == "user:auth-tokens:add":
            # As the real one: no app password without the account's own password.
            if env.get("NC_PASS") != self.passwords.get(args[-1]):
                raise N.OccError(f"The given password is invalid for login {args[-1]}")
            return f"app password:\napp-token-of-{args[-1]}\n"
        elif command == "group:adduser":
            self.groups[args[1]].append(args[2])
        elif command == "groupfolders:create":
            folder = {"id": len(self.folders) + 1, self.name_key: args[1], "groups": {}, "acl": False}
            self.folders.append(folder)
            base = f"{DATA}/__groupfolders/{folder['id']}"
            self.dirs.add(base)
            if self.new_layout:
                self.dirs.add(base + "/files")
            return f"{folder['id']}\n"
        elif command == "groupfolders:group":
            assert args[3:] == ("write", "delete")
            self.folders[int(args[1]) - 1]["groups"][args[2]] = 15
        elif command == "groupfolders:permissions" and args[2] == "--enable":
            self.folders[int(args[1]) - 1]["acl"] = True
        elif command == "groupfolders:permissions":
            assert args[2] == "--group" and args[5] == "--"
            self.rules[(args[4], args[3])] = {p[1:]: p[0] == "+" for p in args[6:]}
        elif command == "groupfolders:scan":
            self.scans += 1
        else:
            raise AssertionError(args)
        return ""

    # -- what a person would experience
    def can(self, user, path, permission):
        """Nearest rule on the way down decides; among a person's groups, an allow wins."""
        mine = [g for g, members in self.groups.items() if user in members and g in self.folders[0]["groups"]]
        if not mine:
            return False
        allowed, parts = True, path.split("/")
        for depth in range(1, len(parts) + 1):
            said = [self.rules[(key, g)][permission] for g in mine
                    for key in ["/".join(parts[:depth])] if (key, g) in self.rules and permission in self.rules[(key, g)]]
            if said:
                allowed = any(said)
        return allowed


def run(fake, cfg, apply, replace=None):
    token = str((cfg.get("documents") or {}).get("publish", {}).get("token_file", SCRATCH.name))
    assert token.startswith(SCRATCH.name), f"a test must never use the real token path ({token}); start from example_cfg()"
    structure = N.Structure(cfg, fake, apply, out=lambda line: None, replace=replace)
    structure.run()
    if not replace:
        assert not fake.overwritten, "an existing file is never written again unless it is named with --replace"
    return structure


class ExampleStructure(unittest.TestCase):
    def setUp(self):
        self.cfg = example_cfg()
        self.fake = FakeNextcloud()

    def test_plan_changes_nothing(self):
        plan = run(self.fake, self.cfg, apply=False)
        self.assertEqual(plan.warnings, [])  # the account it is about to create is not reported as missing
        self.assertIn("group publishers: add gitlab-publisher", plan.changes)
        self.assertEqual((self.fake.groups, self.fake.folders, self.fake.rules, self.fake.dirs), ({}, [], {}, set()))
        self.assertIn("group leads: create", plan.changes)
        self.assertIn("team folder Engineering: create", plan.changes)
        self.assertIn("folder Engineering/Products/payments/v2.3: create", plan.changes)
        self.assertIn("Engineering/Policies: group developers +read -write -create -delete -share", plan.changes)

    def test_apply_builds_groups_folders_and_files_then_finds_nothing_to_change(self):
        run(self.fake, self.cfg, apply=True)
        self.assertEqual(sorted(self.fake.groups),
                         ["architects", "bank-b", "developers", "leads", "project-managers", "publishers",
                          "release-managers", "security", "support"])
        self.assertEqual(self.fake.groups["developers"], ["dana", "devi"])
        self.assertEqual(self.fake.groups["bank-b"], ["devi", "pam", "sue"])
        self.assertEqual(self.fake.groups["support"], ["sue", "sid"])
        self.assertEqual(self.fake.groups["project-managers"], ["pam", "pete"])
        self.assertNotIn("agent-coder", self.fake.users)  # agents are not a documents team
        root = f"{DATA}/__groupfolders/1"
        for path in ("Handbook", "Products/payments/Overview", "Products/payments/v2.3", "Products/wallet/v1.8",
                     "Customers/bank-a/Evidence", "Customers/bank-b/Support", "Projects", "Archive"):
            self.assertIn(f"{root}/{path}", self.fake.dirs, path)
        self.assertIn("named exactly as in GitLab", self.fake.files[f"{root}/Customers/Readme.md"])
        self.assertTrue(self.fake.folders[0]["acl"])
        self.assertEqual(self.fake.scans, 1)
        again = run(self.fake, self.cfg, apply=False)
        self.assertEqual((again.changes, again.warnings), ([], []))

    def test_who_can_do_what(self):
        run(self.fake, self.cfg, apply=True)
        can = self.fake.can
        self.assertTrue(can("dana", "Products/payments/v2.3", "read"))
        self.assertFalse(can("dana", "Products/payments/v2.3", "write"))
        self.assertTrue(can("rita", "Products/payments/v2.3", "write"))      # release managers publish
        self.assertFalse(can("dana", "Policies", "write"))
        self.assertTrue(can("lee", "Policies", "write"))
        self.assertTrue(can("dana", "Projects", "create"))                    # everyone works in Projects
        self.assertTrue(can("ari", "Handbook", "write"))
        self.assertFalse(can("sam", "Handbook", "write"))
        self.assertFalse(can("ncadmin", "Handbook", "read"))                  # not in any team: sees nothing

    def test_an_isolated_customer_is_hidden_from_the_default_team_as_in_gitlab(self):
        run(self.fake, self.cfg, apply=True)
        can = self.fake.can
        self.assertTrue(can("dana", "Customers/bank-a/Profile", "read"))
        self.assertFalse(can("dana", "Customers/bank-b", "read"))
        self.assertFalse(can("dana", "Customers/bank-b/Profile", "read"))
        self.assertTrue(can("devi", "Customers/bank-b/Profile", "read"))      # assigned to bank-b
        self.assertFalse(can("devi", "Customers/bank-b/Profile", "write"))
        self.assertTrue(can("lee", "Customers/bank-b/Profile", "write"))      # leads see every customer
        self.assertTrue(can("sam", "Customers/bank-b/Profile", "read"))       # so does security, read-only
        self.assertFalse(can("sam", "Customers/bank-b/Profile", "write"))

    def test_project_managers_have_no_gitlab_account_and_work_in_the_documents_like_everybody(self):
        run(self.fake, self.cfg, apply=True)
        can = self.fake.can
        self.assertTrue(can("pete", "Projects", "create"))
        self.assertTrue(can("pete", "Customers/bank-a/Profile", "read"))
        self.assertFalse(can("pete", "Customers/bank-a/Profile", "write"))
        self.assertFalse(can("pete", "Customers/bank-b", "read"))             # isolated, and not assigned
        self.assertTrue(can("pam", "Customers/bank-b/Profile", "read"))       # assigned to bank-b

    def test_passwords_never_appear_in_a_command(self):
        run(self.fake, self.cfg, apply=True)
        secrets_used = {env["NC_PASS"] for _, env in self.fake.calls if env.get("NC_PASS")}
        self.assertEqual(len(secrets_used), 11)  # one per account, all different
        token = Path(self.cfg["documents"]["publish"]["token_file"])
        for args, _ in self.fake.calls:
            self.assertNotIn(token.read_text().strip(), args)
        for args, _ in self.fake.calls:
            self.assertFalse(secrets_used & set(args))
        self.assertIn("-e", N.DEFAULT_RUN)  # the container receives them from the environment

    def test_the_release_pipeline_gets_an_account_that_writes_only_where_releases_go(self):
        run(self.fake, self.cfg, apply=True)
        token = Path(self.cfg["documents"]["publish"]["token_file"])
        self.assertEqual(token.read_text(), "app-token-of-gitlab-publisher\n")
        self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o600)
        self.assertEqual(self.fake.groups["publishers"], ["gitlab-publisher"])
        can = lambda path, what: self.fake.can("gitlab-publisher", path, what)  # noqa: E731
        self.assertTrue(can("Products/payments/v2.3", "create"))
        self.assertTrue(can("Customers/bank-a/Deliverables", "create"))
        self.assertTrue(can("Customers/bank-b/Deliverables", "create"))      # deliveries to isolated customers too
        for elsewhere in ("Policies", "Handbook", "Projects", "Support", "Templates", "Customers/bank-a/Profile",
                          "Customers/bank-a/Evidence", "Customers"):
            self.assertFalse(can(elsewhere, "create"), elsewhere)
            self.assertFalse(can(elsewhere, "write"), elsewhere)
        self.assertFalse(can("Customers/bank-a/Deliverables", "delete"))     # it adds; it never removes

    def test_the_app_password_is_made_once_and_remade_only_if_its_file_is_lost(self):
        run(self.fake, self.cfg, apply=True)
        token = Path(self.cfg["documents"]["publish"]["token_file"])
        self.assertEqual(run(self.fake, self.cfg, apply=False).changes, [])
        token.unlink()
        plan = run(self.fake, self.cfg, apply=False)
        self.assertEqual(len(plan.changes), 1)
        self.assertIn("new app password", plan.changes[0])
        self.assertFalse(token.exists())
        run(self.fake, self.cfg, apply=True)
        self.assertTrue(token.read_text().strip())

    def test_templates_always_and_worked_examples_only_when_asked(self):
        run(self.fake, self.cfg, apply=True)
        root = f"{DATA}/__groupfolders/1"
        self.assertIn("## Timeline", self.fake.files[f"{root}/Templates/Root-cause report.md"])
        self.assertIn("(example)", self.fake.files[f"{root}/Customers/bank-a/Profile/Profile.md"])
        self.assertIn(f"{root}/Support/Knowledge base", self.fake.dirs)
        plain = FakeNextcloud()
        self.cfg["documents"]["samples"] = False
        run(plain, self.cfg, apply=True)
        self.assertIn(f"{root}/Templates/Customer profile.md", plain.files)
        self.assertFalse([f for f in plain.files if "bank-a/Profile/Profile.md" in f or "Knowledge base" in f])

    def test_existing_files_and_extra_members_are_left_alone_and_reported(self):
        run(self.fake, self.cfg, apply=True)
        self.fake.groups["leads"].append("mallory")
        self.fake.rules[("Projects", "developers")] = {"write": False}  # somebody added a rule by hand
        self.fake.rules.pop(("Policies", "developers"))
        before = dict(self.fake.files)
        plan = run(self.fake, self.cfg, apply=False)
        self.assertEqual(plan.changes, ["Engineering/Policies: group developers +read -write -create -delete -share"])
        self.assertEqual(plan.warnings, ["group leads: mallory is a member in Nextcloud but not in the file",
                                         "Engineering/Projects: a rule for group developers exists that is not in the file"])
        run(self.fake, self.cfg, apply=True)
        self.assertEqual(self.fake.files, before)
        self.assertIn("mallory", self.fake.groups["leads"])  # never removed
        self.assertIn(("Projects", "developers"), self.fake.rules)

    def test_the_team_folder_is_recognised_whatever_the_app_calls_its_name(self):
        for key in N.NAME_KEYS:
            fake = FakeNextcloud(name_key=key)
            run(fake, self.cfg, apply=True)
            run(fake, self.cfg, apply=True)
            self.assertEqual(len(fake.folders), 1, key)  # never a second folder of the same name
            self.assertEqual(run(fake, self.cfg, apply=False).changes, [], key)

    def test_an_unreadable_folder_list_stops_the_tool_instead_of_creating_a_duplicate(self):
        fake = FakeNextcloud(name_key="label")
        run(fake, self.cfg, apply=True)
        with self.assertRaisesRegex(N.OccError, "label"):
            run(fake, self.cfg, apply=True)
        self.assertEqual(len(fake.folders), 1)

    def test_the_newer_storage_layout_is_detected(self):
        fake = FakeNextcloud(new_layout=True)
        run(fake, self.cfg, apply=True)
        self.assertIn(f"{DATA}/__groupfolders/1/files/Handbook", fake.dirs)
        self.assertNotIn(f"{DATA}/__groupfolders/1/Handbook", fake.dirs)


SPEC = importlib.util.spec_from_file_location("matrix_nextcloud_simulate", REPO / "nextcloud" / "simulate.py")
SIM = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SIM)


class PersonInTwoTeams(unittest.TestCase):
    """Somebody in a team that may edit an area and in one that may not gets the more generous of the two."""

    def setUp(self):
        self.cfg = example_cfg()
        self.fake = FakeNextcloud()
        run(self.fake, self.cfg, apply=True)

    def join(self, user, *teams):
        for team in teams:
            self.fake.groups[team] = [*self.fake.groups[team], user]

    def test_a_lead_who_is_also_a_release_manager_can_still_edit_the_handbook(self):
        self.join("both", "leads", "release-managers")
        for permission in ("read", "write", "create", "delete"):
            self.assertTrue(self.fake.can("both", "Handbook", permission), permission)
            self.assertTrue(self.fake.can("both", "Policies", permission), permission)

    def test_being_in_a_second_team_never_gives_what_neither_team_has(self):
        self.join("both", "developers", "security")
        self.assertTrue(self.fake.can("both", "Handbook", "read"))
        for permission in ("write", "create", "delete"):
            self.assertFalse(self.fake.can("both", "Handbook", permission), permission)

    def test_every_team_has_its_rights_spelled_out_wherever_another_team_is_restricted(self):
        structure = N.Structure(self.cfg, self.fake, False, out=lambda line: None)
        rules = structure.rules()
        self.assertEqual(rules[("Handbook", "leads")], N.EDIT)
        self.assertEqual(rules[("Handbook", "architects")], N.EDIT)
        self.assertEqual(rules[("Handbook", "developers")], N.READ_ONLY)
        self.assertNotIn(("Projects", "developers"), rules)  # everybody edits there: nothing to spell out
        teams = set(structure.teams)
        for area, spec in structure.areas.items():
            if (spec or {}).get("edit") != "all":
                self.assertEqual({group for path, group in rules if path == area} & teams, teams, area)

    def test_a_lead_who_is_also_a_developer_still_sees_and_edits_an_isolated_customer(self):
        self.join("both", "leads", "developers")
        self.assertFalse(self.fake.can("pete", "Customers/bank-b", "read"))  # a developer who is not assigned
        for permission in ("read", "write", "create"):
            self.assertTrue(self.fake.can("both", "Customers/bank-b", permission), permission)

    def test_a_second_run_changes_nothing(self):
        again = run(self.fake, self.cfg, apply=False)
        self.assertEqual(again.changes, [])


class FakeDav:
    """What one person experiences, judged by the stand-in's rules."""

    def __init__(self, fake, user, password, enforce=True):
        assert password == fake.tokens[user][-1]  # the password in force when signing in
        self.fake, self.user, self.enforce = fake, user, enforce
        self.password = password
        self.root = f"{DATA}/__groupfolders/1/"

    def split(self, path):
        assert path.startswith("Engineering")
        return path[len("Engineering"):].strip("/")

    def can(self, inner, permission):
        if not inner:
            return any(self.user in members for members in self.fake.groups.values())
        return self.fake.can(self.user, inner, permission) if self.enforce else True

    def see(self, path):
        inner = self.split(path)
        return 207 if (not inner or self.fake.exists(self.root + inner)) and self.can(inner, "read") else 404

    def listing(self, path):
        inner = self.split(path)
        prefix = self.root + (inner + "/" if inner else "")
        names = {p[len(prefix):] for p in self.fake.dirs | set(self.fake.files) if p.startswith(prefix)}
        return sorted(n for n in names if n and "/" not in n and self.can((inner + "/" if inner else "") + n, "read"))

    def write(self, path):
        inner = self.split(path)
        parent = inner.rsplit("/", 1)[0]
        if not self.can(parent, "read"):
            return 404
        if not self.can(parent, "create"):
            return 403
        self.fake.files[self.root + inner] = "x"
        return 201

    def remove(self, path):
        inner = self.split(path)
        if not self.can(inner.rsplit("/", 1)[0], "delete"):
            return 403
        self.fake.files.pop(self.root + inner)
        return 204


class NextcloudSimulation(unittest.TestCase):
    def play(self, enforce=True):
        cfg = example_cfg()
        fake = FakeNextcloud(new_layout=False)
        run(fake, cfg, apply=True)
        before = dict(fake.files)
        lines = []
        people = SIM.Passwords(fake, "http://localhost:8081",
                                  make_dav=lambda url, user, password: FakeDav(fake, user, password, enforce))
        sim = SIM.Simulation(cfg, people, out=lines.append, run_id="1")
        code = sim.run()
        people.close()
        return sim, code, fake, before, "\n".join(lines)

    def test_every_scenario_passes_when_nextcloud_enforces_the_structure(self):
        sim, code, fake, before, text = self.play()
        self.assertEqual(code, 0, text)
        self.assertEqual([r[0] for r in sim.results], [f"D{n}" for n in range(1, 24)])
        self.assertEqual(fake.files, before)                      # its test files are removed again
        for user, history in fake.tokens.items():
            self.assertEqual(len(history), 2, user)        # the password used is replaced when the run ends
            self.assertNotEqual(history[0], history[1])
            self.assertNotIn(history[0], text)             # and was never printed
        self.assertIn("set one again to sign in by hand", text)
        passwords = [history[0] for history in fake.tokens.values()]
        for args, _ in fake.calls:
            self.assertFalse(set(passwords) & set(args))   # nor passed as an argument

    def test_a_nextcloud_without_the_rules_is_caught(self):
        sim, code, _, _, text = self.play(enforce=False)
        self.assertEqual(code, 1)
        failed = {r[0] for r in sim.results if not r[4]}
        self.assertEqual(failed, {"D3", "D5", "D9", "D12", "D13", "D14", "D16", "D19", "D22"}, text)

    def test_a_failed_sign_in_is_not_mistaken_for_a_refusal(self):
        sim = SIM.Simulation(example_cfg(), None, out=lambda line: None, run_id="1")
        self.assertIn("COULD NOT SIGN IN", sim.describe(401))
        self.assertNotIn(401, SIM.REFUSED)

    def test_it_refuses_a_file_that_does_not_enable_it(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(SIM.main(["--config", str(STARTER)]), 1)
        self.assertIn("simulation.enabled", err.getvalue())

    def test_listing_reads_a_webdav_answer(self):
        dav = SIM.Dav("http://localhost:8081", "dana", "x")
        body = ("<d:multistatus><d:response><d:href>/remote.php/dav/files/dana/Engineering/</d:href></d:response>"
                "<d:response><d:href>/remote.php/dav/files/dana/Engineering/Archive/</d:href></d:response>"
                "<d:response><d:href>/remote.php/dav/files/dana/Engineering/My%20notes.md</d:href></d:response></d:multistatus>")
        dav.request = lambda method, path, body_=None, depth=None: (207, body)
        self.assertEqual(dav.listing("Engineering"), ["Archive", "My notes.md"])


class EmptyHome(unittest.TestCase):
    def test_sample_files_are_switched_off_once(self):
        cfg = example_cfg()
        fake = FakeNextcloud()
        first = run(fake, cfg, apply=True)
        self.assertIn("new accounts start with an empty home (no sample files)", first.changes)
        self.assertEqual(fake.settings["skeletondirectory"], "")
        order = [args[0] for args, _ in fake.calls]
        self.assertLess(order.index("config:system:set"), order.index("user:add"))  # before any account exists
        self.assertEqual(run(fake, cfg, apply=False).changes, [])


class StarterStructure(unittest.TestCase):
    def setUp(self):
        self.cfg = yaml.safe_load(STARTER.read_text())

    def test_same_areas_and_rules_as_the_example_but_nothing_specific(self):
        example = example_cfg()
        for lab_only in ("url", "publish", "samples"):  # a real file gets its own when it needs them
            example["documents"].pop(lab_only)
        self.assertEqual(self.cfg["documents"], example["documents"])
        fake = FakeNextcloud()
        run(fake, self.cfg, apply=True)
        self.assertEqual(fake.users, {"ncadmin": "Admin"})  # no accounts are created
        self.assertEqual({d.split("/__groupfolders/1/")[1] for d in fake.dirs if "/__groupfolders/1/" in d},
                         set(self.cfg["documents"]["areas"]))
        names = {f.split("/__groupfolders/1/")[1] for f in fake.files}
        self.assertIn("Templates/Root-cause report.md", names)       # templates, yes
        self.assertIn("Handbook/GitLab manual.md", names)            # and the manual
        self.assertIn("Policies/Planning and tracking work.md", names)   # and the policy on OpenProject
        self.assertIn("Policies/Branching and releases.md", names)       # and the one on branches
        self.assertFalse([n for n in names if "fictional" in fake.files[f"{DATA}/__groupfolders/1/{n}"]])  # examples, no
        self.assertNotIn("publishers", fake.groups)                   # publishing is switched on later

    def test_folders_only_when_the_file_asks_for_no_files(self):
        self.cfg["documents"].update(readme_files=False, templates=False)
        self.cfg["teams"]["leads"]["members"] = ["jane"]
        fake = FakeNextcloud()
        fake.users["jane"] = "Jane"
        done = run(fake, self.cfg, apply=True)
        self.assertEqual(fake.files, {})                                  # not one file
        self.assertEqual(fake.users, {"ncadmin": "Admin", "jane": "Jane"})  # not one account
        self.assertEqual({d.split("/__groupfolders/1/")[1] for d in fake.dirs if "/__groupfolders/1/" in d},
                         set(self.cfg["documents"]["areas"]))             # exactly the eight areas
        self.assertFalse([c for c in done.changes if c.startswith(("file ", "account "))])
        self.assertEqual(run(fake, self.cfg, apply=False).changes, [])

    def test_existing_accounts_are_used_under_their_nextcloud_name_and_missing_ones_reported(self):
        self.cfg["teams"]["leads"]["members"] = ["jane.gitlab", "nobody"]
        self.cfg["documents"]["usernames"] = {"jane.gitlab": "jane"}
        fake = FakeNextcloud()
        fake.users["jane"] = "Jane"
        done = run(fake, self.cfg, apply=True)
        self.assertEqual(fake.groups["leads"], ["jane"])
        self.assertEqual(done.warnings, ["group leads: nobody has no Nextcloud account and is not under `users`; skipped"])
        self.assertNotIn("nobody", fake.users)


class Validation(unittest.TestCase):
    def test_problems_are_explained(self):
        cfg = example_cfg()
        fake = FakeNextcloud()
        fake.apps.pop("groupfolders")
        with self.assertRaisesRegex(N.ConfigError, "Team folders app"):
            run(fake, cfg, apply=False)
        broken = copy.deepcopy(cfg)
        broken["documents"]["areas"]["Policies"]["edit"] = ["managers"]
        with self.assertRaisesRegex(N.ConfigError, "managers"):
            run(FakeNextcloud(), broken, apply=False)
        broken = copy.deepcopy(cfg)
        broken.pop("documents")
        with self.assertRaisesRegex(N.ConfigError, "documents"):
            run(FakeNextcloud(), broken, apply=False)

    def test_rule_decoding(self):
        self.assertEqual(N.decode_rule({"mask": 31, "permissions": 1}), N.READ_ONLY)
        self.assertEqual(N.decode_rule({"mask": 1, "permissions": 1}), N.VISIBLE)
        self.assertEqual(N.decode_rule({"mask": 31, "permissions": 0}), N.HIDDEN)
        self.assertEqual(N.rule_text(N.READ_ONLY), "+read -write -create -delete -share")

    def test_every_area_has_its_description(self):
        cfg = example_cfg()
        for area in cfg["documents"]["areas"]:
            self.assertTrue((REPO / "nextcloud" / "readme" / f"{area}.md").exists(), area)


class BranchingPolicyPage(unittest.TestCase):
    """The policy people read names the branches the platform file protects and the manual's
    own sections, so that the reason and the steps cannot drift apart unnoticed."""

    def setUp(self):
        self.text = (REPO / "nextcloud/content/common/Policies/Branching and releases.md").read_text()
        self.manual = (REPO / "nextcloud/content/common/Handbook/GitLab manual.md").read_text()

    def test_it_names_every_protected_branch_and_the_work_branch_kinds(self):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        patterns = {rule["pattern"] for kind in ("product", "customer") for rule in cfg["branches"][kind]}
        self.assertEqual(patterns, {"main", "release/*", "customer/*"})
        for pattern in patterns:
            self.assertIn(f"`{pattern}`", self.text, pattern)
        for kind in ("feature/", "fix/", "chore/", "patch/", "change/", "upgrade/"):
            self.assertIn(f"`{kind}", self.text, kind)
        for kind in ("feature/", "fix/", "chore/", "patch/", "change/"):     # the manual has no upgrade steps yet
            self.assertIn(kind, self.manual, kind)
        self.assertIn("v2.3.1+bank-a.1", self.text)
        self.assertNotIn("backend/settlement", self.manual)                  # the layout before 1 January 2027

    def test_the_sections_of_the_manual_it_points_to_are_those_sections(self):
        for number, words in ((3, "one change from start to merge"), (6, "Fixing a defect"),
                              (9, "releasing a product"), (10, "delivering to a customer")):
            self.assertRegex(self.manual, rf"(?m)^## {number}\. .*{words}")
            self.assertIn(f"| section {number} |", self.text)
        self.assertEqual("upgrade/" in self.manual, "does not yet have the steps for an upgrade" not in self.text)

    def test_it_carries_the_header_every_policy_carries(self):
        for page in ("Branching and releases.md", "Planning and tracking work.md"):
            text = (REPO / "nextcloud/content/common/Policies" / page).read_text()
            for field in ("**Owner**", "**Status**", "**Classification**", "**Last reviewed**"):
                self.assertIn(field, text, (page, field))


class DocumentsThatChanged(unittest.TestCase):
    """A document that already exists is left alone, reported when it differs, and replaced
    only when it is named."""

    MANUAL, POLICY = "Handbook/GitLab manual.md", "Policies/Planning and tracking work.md"

    def setUp(self):
        self.cfg = example_cfg()                 # never the example file itself: it names the real token path
        self.fake = FakeNextcloud()
        run(self.fake, self.cfg, apply=True)
        self.root = f"{DATA}/__groupfolders/1"
        self.repo = dict(self.fake.files)
        self.fake.files[f"{self.root}/{self.MANUAL}"] = "an older manual"
        self.fake.files[f"{self.root}/{self.POLICY}"] = "a lead's own wording"

    def test_a_differing_document_is_reported_and_left(self):
        for apply in (False, True):
            again = run(self.fake, self.cfg, apply=apply)
            self.assertEqual(again.changes, [])
            self.assertEqual(again.warnings, [])
            self.assertEqual(again.differing, [self.MANUAL, self.POLICY])
        self.assertEqual(self.fake.files[f"{self.root}/{self.MANUAL}"], "an older manual")

    def test_what_an_editor_does_to_line_ends_is_not_a_difference(self):
        manual, policy = f"{self.root}/{self.MANUAL}", f"{self.root}/{self.POLICY}"
        self.fake.files[manual] = self.repo[manual].rstrip("\n")                       # Nextcloud's editor on save
        self.fake.files[policy] = self.repo[policy].replace("\n", "  \r\n") + "\n\n"   # another editor
        again = run(self.fake, self.cfg, apply=True)
        self.assertEqual((again.changes, again.differing), ([], []))
        run(self.fake, self.cfg, apply=True, replace=[self.MANUAL])                    # nothing to replace either
        self.assertEqual(self.fake.overwritten, [])
        self.fake.files[manual] = self.repo[manual].replace("merge request", "merge  request", 1)
        self.assertEqual(run(self.fake, self.cfg, apply=False).differing, [self.MANUAL])   # inside a line it counts

    def test_only_the_named_document_is_replaced(self):
        plan = run(self.fake, self.cfg, apply=False, replace=[self.MANUAL])
        self.assertEqual(plan.changes, [f"file Engineering/{self.MANUAL}: replace with the repository's text (--replace)"])
        self.assertEqual(self.fake.overwritten, [])                    # a preview writes nothing
        scans = self.fake.scans
        done = run(self.fake, self.cfg, apply=True, replace=[self.MANUAL])
        self.assertEqual(self.fake.overwritten, [f"{self.root}/{self.MANUAL}"])
        self.assertEqual(self.fake.files[f"{self.root}/{self.MANUAL}"], self.repo[f"{self.root}/{self.MANUAL}"])
        self.assertEqual(self.fake.files[f"{self.root}/{self.POLICY}"], "a lead's own wording")
        self.assertEqual(done.differing, [self.POLICY])
        self.assertGreater(self.fake.scans, scans)                     # Nextcloud is told the file changed
        again = run(self.fake, self.cfg, apply=True, replace=[self.MANUAL])   # naming it again changes nothing
        self.assertEqual(again.changes, [])
        self.assertEqual(len(self.fake.overwritten), 1)

    def test_an_area_readme_follows_the_same_rule(self):
        self.fake.files[f"{self.root}/Handbook/Readme.md"] = "edited"
        self.assertIn("Handbook/Readme.md", run(self.fake, self.cfg, apply=False).differing)
        run(self.fake, self.cfg, apply=True, replace=["Handbook/Readme.md"])
        self.assertEqual(self.fake.files[f"{self.root}/Handbook/Readme.md"], self.repo[f"{self.root}/Handbook/Readme.md"])

    def test_a_name_that_is_no_document_stops_the_run_before_anything_is_written(self):
        for name in ("Handbook/No such page.md", "Handbook", f"Engineering/{self.MANUAL}"):
            with self.assertRaises(N.ConfigError) as caught:
                run(self.fake, self.cfg, apply=True, replace=[name])
            self.assertIn("no such document", str(caught.exception))
            self.assertIn(self.MANUAL, str(caught.exception))
        self.assertEqual(self.fake.overwritten, [])

    def test_the_command_line_says_what_differs_and_takes_the_option_several_times(self):
        config = Path(tempfile.mkdtemp(dir=SCRATCH.name)) / "platform.yml"
        config.write_text(yaml.safe_dump(self.cfg))

        def command(*args):
            with mock.patch.object(N, "Occ", lambda prefix: self.fake), contextlib.redirect_stdout(io.StringIO()) as printed:
                code = N.main([*args, "--config", str(config)])
            return code, printed.getvalue()

        code, text = command("plan")
        self.assertEqual(code, 0)
        self.assertIn("0 to change, 0 warning(s).", text)
        self.assertIn("2 document(s) differ from the repository", text)
        self.assertIn(f'--replace "{self.MANUAL}"', text)
        code, text = command("apply", "--replace", self.MANUAL, "--replace", self.POLICY)
        self.assertEqual(code, 0)
        self.assertIn("2 changed, 0 warning(s).", text)
        self.assertNotIn("differ from the repository", text)
        self.assertEqual(len(self.fake.overwritten), 2)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            code, _ = command("apply", "--replace", "Handbook/No such page.md")
        self.assertEqual(code, 1)
        self.assertIn("no such document", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
