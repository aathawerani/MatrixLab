"""Tests for gitlab/configure.py against an in-memory stand-in for the GitLab API."""
import re
import copy
import importlib.util
import io
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("gitlab_configure", REPO / "gitlab" / "configure.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

EXAMPLE = REPO / "gitlab" / "platform.example.yml"


class FakeGitLab:
    """Implements just the endpoints platform.py uses, with GitLab's field names."""

    def __init__(self):
        self.settings = {"signup_enabled": True, "restricted_visibility_levels": [],
                         "default_projects_limit": 100000, "can_create_group": True,
                         "require_two_factor_authentication": False, "two_factor_grace_period": 48}
        self.users, self.groups, self.projects = {}, {}, {}
        self.members, self.labels = {}, {}
        self.pbranches, self.ptags, self.branches, self.tags = {}, {}, {}, {}
        self.next_id = 1
        self.writes = []

    def _id(self):
        self.next_id += 1
        return self.next_id

    def _group(self, ref):
        ref = urllib.parse.unquote(str(ref))
        for g in self.groups.values():
            if str(g["id"]) == ref or g["full_path"] == ref:
                return g
        raise P.ApiError(404, "GET", f"/groups/{ref}", "404 Group Not Found")

    def _project(self, ref):
        ref = urllib.parse.unquote(str(ref))
        for p in self.projects.values():
            if str(p["id"]) == ref or p["path_with_namespace"] == ref:
                return p
        raise P.ApiError(404, "GET", f"/projects/{ref}", "404 Project Not Found")

    # -- client interface
    def get(self, path, params=None):
        return self.request("GET", path, params)

    def find(self, path, params=None):
        try:
            return self.get(path, params)
        except P.ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def list(self, path, params=None):
        return self.get(path, params)

    def request(self, method, path, params=None):
        params = params or {}
        parts = path.strip("/").split("/")
        if method != "GET":
            self.writes.append((method, path))
        if parts == ["application", "settings"]:
            if method == "PUT":
                self.settings.update(params)
            return dict(self.settings)
        if parts[0] == "users":
            if method == "GET":
                return [u for u in self.users.values() if u["username"] == params.get("username")]
            user = {"id": self._id(), "username": params["username"]}
            assert params["skip_confirmation"] and len(params["password"]) >= 20
            self.users[user["id"]] = user
            return user
        if parts[0] == "groups":
            return self._groups(method, parts[1:], params)
        if parts[0] == "projects":
            return self._projects(method, parts[1:], params)
        raise AssertionError(f"unexpected call {method} {path}")

    def _groups(self, method, parts, params):
        if not parts and method == "POST":
            parent = self.groups.get(params.get("parent_id"))
            full = (parent["full_path"] + "/" if parent else "") + params["path"]
            assert not any(g["full_path"] == full for g in self.groups.values()), "duplicate group"
            group = {"id": self._id(), "full_path": full, "visibility": params["visibility"],
                     "project_creation_level": params.get("project_creation_level", "developer"),
                     "shared_with_groups": []}
            if "default_branch_protection_defaults" in params:
                # GitLab answers with more parts than it was given.
                group["default_branch_protection_defaults"] = {**params["default_branch_protection_defaults"],
                                                               "code_owner_approval_required": False}
            self.groups[group["id"]] = group
            return group
        group = self._group(parts[0])
        rest = parts[1:]
        if not rest:
            if method == "PUT":
                group.update(params)
            return group
        if rest[0] == "share":
            if method == "POST":
                assert params["group_id"] in self.groups
                assert not any(s["group_id"] == params["group_id"] for s in group["shared_with_groups"]), "already shared"
                group["shared_with_groups"].append({
                    "group_id": params["group_id"], "group_access_level": params["group_access"],
                    "group_full_path": self.groups[params["group_id"]]["full_path"]})
                return group
            group["shared_with_groups"] = [s for s in group["shared_with_groups"] if str(s["group_id"]) != rest[1]]
            return None
        if rest[0] == "members":
            members = self.members.setdefault(group["id"], [])
            if method == "POST":
                user = self.users[params["user_id"]]
                members.append({"id": user["id"], "username": user["username"], "access_level": params["access_level"]})
            if method == "PUT":
                next(m for m in members if str(m["id"]) == rest[1])["access_level"] = params["access_level"]
            return list(members)
        if rest[0] == "labels":
            labels = self.labels.setdefault(group["id"], [])
            if method == "POST":
                assert not any(l["name"] == params["name"] for l in labels), "duplicate label"
                labels.append({"name": params["name"], "color": params["color"]})
            return list(labels)
        raise AssertionError(f"unexpected group call {method} {parts}")

    def _new_project(self, namespace_id, path, settings):
        group = self.groups[namespace_id]
        full = f"{group['full_path']}/{path}"
        assert not any(p["path_with_namespace"] == full for p in self.projects.values()), "duplicate project"
        project = {"id": self._id(), "path_with_namespace": full, "import_status": "finished",
                   "visibility": "private", "merge_method": "merge",
                   "only_allow_merge_if_pipeline_succeeds": False,
                   "only_allow_merge_if_all_discussions_are_resolved": False,
                   "remove_source_branch_after_merge": True}
        project.update({k: v for k, v in settings.items() if k in project})
        self.projects[project["id"]] = project
        self.branches[project["id"]], self.tags[project["id"]] = {"main"}, set()
        self.pbranches[project["id"]], self.ptags[project["id"]] = {}, {}
        return project

    def _projects(self, method, parts, params):
        if not parts and method == "POST":
            assert params["initialize_with_readme"] and params["default_branch"] == "main"
            return self._new_project(params["namespace_id"], params["path"], params)
        project = self._project(parts[0])
        pid, rest = project["id"], parts[1:]
        if not rest:
            if method == "PUT":
                project.update(params)
            return project
        if rest[0] == "fork":
            fork = self._new_project(params["namespace_id"], params["path"], {})
            fork["forked_from_project"] = {"id": pid}
            self.branches[fork["id"]] = set(self.branches[pid])
            self.tags[fork["id"]] = set(self.tags[pid])
            return fork
        if rest[0] == "protected_branches":
            store = self.pbranches[pid]
            if method == "GET":
                return list(store.values())
            name = urllib.parse.unquote(rest[1]) if len(rest) > 1 else params["name"]
            if method == "DELETE":
                del store[name]
                return None
            assert name not in store, "already protected"
            store[name] = {"name": name, "allow_force_push": params["allow_force_push"],
                           "push_access_levels": [{"access_level": params["push_access_level"]}],
                           "merge_access_levels": [{"access_level": params["merge_access_level"]}]}
            return store[name]
        if rest[0] == "protected_tags":
            store = self.ptags[pid]
            if method == "GET":
                return list(store.values())
            name = urllib.parse.unquote(rest[1]) if len(rest) > 1 else params["name"]
            if method == "DELETE":
                del store[name]
                return None
            store[name] = {"name": name, "create_access_levels": [{"access_level": params["create_access_level"]}]}
            return store[name]
        if rest[:2] == ["repository", "branches"]:
            if method == "POST":
                assert params["ref"] in self.tags[pid] | self.branches[pid], "ref missing"
                self.branches[pid].add(params["branch"])
                return {"name": params["branch"]}
            name = urllib.parse.unquote(rest[2])
            if name not in self.branches[pid]:
                raise P.ApiError(404, "GET", "branch", "404 Branch Not Found")
            return {"name": name}
        if rest[:2] == ["repository", "tags"]:
            name = urllib.parse.unquote(rest[2])
            if name not in self.tags[pid]:
                raise P.ApiError(404, "GET", "tag", "404 Tag Not Found")
            return {"name": name}
        raise AssertionError(f"unexpected project call {method} {parts}")


def run(fake, cfg, apply):
    out = io.StringIO()
    platform = P.Platform(fake, cfg, apply=apply, out=lambda line: out.write(line + "\n"))
    platform.run()
    return platform, out.getvalue()


class ExampleConfiguration(unittest.TestCase):
    def setUp(self):
        self.cfg = P.load_config(EXAMPLE)
        self.fake = FakeGitLab()

    def path_of(self, project):
        return next(p for p in self.fake.projects.values() if p["path_with_namespace"] == project)

    def test_plan_changes_nothing(self):
        platform, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual(self.fake.writes, [])
        self.assertGreater(len(platform.changes), 40)

    def test_apply_builds_the_structure_and_second_apply_changes_nothing(self):
        run(self.fake, self.cfg, apply=True)
        groups = {g["full_path"] for g in self.fake.groups.values()}
        for expected in ("teams/developers", "teams/agents", "teams/bank-b", "products", "dev", "platform",
                         "customers/bank-a", "customers/bank-b"):
            self.assertIn(expected, groups)
        self.assertNotIn("teams/bank-a", groups)
        projects = {p["path_with_namespace"] for p in self.fake.projects.values()}
        self.assertEqual(projects, {
            "platform/platform-config", "products/payments", "products/wallet",
            "customers/bank-a/payments", "customers/bank-a/wallet", "customers/bank-b/payments"})
        self.assertTrue(all(g["visibility"] == "private" for g in self.fake.groups.values()))
        self.assertEqual(self.fake.settings["signup_enabled"], False)
        self.assertEqual(self.fake.settings["restricted_visibility_levels"], ["public"])
        self.assertEqual(self.fake.settings["default_projects_limit"], 0)

        self.fake.writes.clear()
        again, _ = run(self.fake, self.cfg, apply=True)
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(again.changes, [])

    def test_access_is_granted_to_teams_by_role(self):
        run(self.fake, self.cfg, apply=True)
        by_path = {g["full_path"]: g for g in self.fake.groups.values()}

        def shares(path):
            return {s["group_full_path"]: s["group_access_level"] for s in by_path[path]["shared_with_groups"]}

        self.assertEqual(shares("products")["teams/leads"], 40)
        self.assertEqual(shares("products")["teams/developers"], 30)
        self.assertEqual(shares("products")["teams/agents"], 30)
        self.assertNotIn("teams/agents", shares("customers"))
        self.assertNotIn("teams/developers", shares("customers"))
        self.assertEqual(shares("customers/bank-a"), {"teams/developers": 30})
        self.assertEqual(shares("customers/bank-b"), {"teams/bank-b": 30})
        self.assertEqual(shares("platform"), {})
        self.assertEqual(by_path["dev"]["project_creation_level"], "developer")
        self.assertEqual(by_path["products"]["project_creation_level"], "maintainer")

    def test_whoever_may_create_a_sandbox_project_may_fill_it(self):
        run(self.fake, self.cfg, apply=True)
        by_path = {g["full_path"]: g for g in self.fake.groups.values()}
        rule = by_path["dev"]["default_branch_protection_defaults"]
        self.assertEqual(rule["allowed_to_push"], [{"access_level": 30}])
        self.assertEqual(rule["allowed_to_merge"], [{"access_level": 30}])
        self.assertTrue(rule["developer_can_initial_push"])
        self.assertFalse(rule["allow_force_push"])
        for path in ("products", "customers", "teams", "platform"):
            self.assertNotIn("default_branch_protection_defaults", by_path[path])

    def test_a_sandbox_that_lacks_the_rule_gets_it_and_one_that_has_it_is_left_alone(self):
        run(self.fake, self.cfg, apply=True)
        dev = next(g for g in self.fake.groups.values() if g["full_path"] == "dev")
        dev["default_branch_protection_defaults"] = {"allowed_to_push": [{"access_level": 40}], "allow_force_push": False,
                                                     "allowed_to_merge": [{"access_level": 40}],
                                                     "developer_can_initial_push": False}
        preview, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual([c for c in preview.changes if c.startswith("group dev:")],
                         ["group dev: default_branch_protection_defaults=developers push to the default branch "
                          "of new projects (no force push)"])
        run(self.fake, self.cfg, apply=True)
        again, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual(again.changes, [])

    def test_opentofu_opens_the_sandbox_the_same_way_and_nothing_else(self):
        main = (REPO / "gitlab" / "opentofu" / "main.tf").read_text()
        self.assertEqual(main.count('dynamic "default_branch_protection_defaults"'), 1)
        self.assertIn("for_each = each.value.open ? [1] : []", main)
        self.assertEqual(re.findall(r"^\s+(\w+)\s+= \{ path = [^}]*open = true \}", main, re.M), ["sandbox"])
        for line in ('allowed_to_push            = ["developer"]', "allow_force_push           = false",
                     'allowed_to_merge           = ["developer"]', "developer_can_initial_push = true"):
            self.assertIn(line, main)

    def test_project_rules(self):
        run(self.fake, self.cfg, apply=True)
        product = self.path_of("products/payments")
        self.assertEqual(product["merge_method"], "ff")
        self.assertTrue(product["only_allow_merge_if_pipeline_succeeds"])
        self.assertTrue(product["only_allow_merge_if_all_discussions_are_resolved"])
        protected = self.fake.pbranches[product["id"]]
        self.assertEqual(set(protected), {"main", "release/*"})
        self.assertEqual(protected["main"]["push_access_levels"], [{"access_level": 0}])
        self.assertEqual(protected["main"]["merge_access_levels"], [{"access_level": 40}])
        self.assertFalse(protected["main"]["allow_force_push"])
        self.assertEqual(self.fake.ptags[product["id"]]["v*"]["create_access_levels"], [{"access_level": 40}])
        fork = self.path_of("customers/bank-a/payments")
        self.assertEqual(fork["forked_from_project"]["id"], product["id"])
        self.assertEqual(set(self.fake.pbranches[fork["id"]]), {"main", "release/*", "customer/*"})

    def test_customer_branch_waits_for_the_product_tag(self):
        platform, _ = run(self.fake, self.cfg, apply=True)
        fork = self.path_of("customers/bank-a/payments")
        self.assertNotIn("customer/2.3", self.fake.branches[fork["id"]])
        self.assertTrue(any("tag v2.3.0 is not in the fork" in w for w in platform.warnings))

        self.fake.tags[fork["id"]].add("v2.3.0")
        platform, _ = run(self.fake, self.cfg, apply=True)
        self.assertIn("customer/2.3", self.fake.branches[fork["id"]])
        self.assertIn("project customers/bank-a/payments: create branch customer/2.3 from tag v2.3.0", platform.changes)

    def test_a_deployment_project_is_created_only_when_asked_for(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["customers"]["bank-b"]["deployment"] = True
        run(self.fake, cfg, apply=True)
        projects = {p["path_with_namespace"] for p in self.fake.projects.values()}
        self.assertIn("customers/bank-b/deployment", projects)
        self.assertNotIn("customers/bank-a/deployment", projects)
        main = (REPO / "gitlab" / "opentofu" / "main.tf").read_text()
        self.assertIn("cust => entry if try(entry.deployment, false)", main)

    def test_team_members_hold_the_role_their_team_is_invited_with(self):
        """GitLab grants the lower of the two roles, so a lead must be a Maintainer inside teams/leads."""
        run(self.fake, self.cfg, apply=True)

        def roles(team):
            group = next(g for g in self.fake.groups.values() if g["full_path"] == f"teams/{team}")
            return {m["username"]: m["access_level"] for m in self.fake.members[group["id"]]}

        self.assertEqual(roles("leads"), {"lee": 40})
        self.assertEqual(roles("release-managers"), {"rita": 40})
        self.assertEqual(roles("developers"), {"dana": 30, "devi": 30})
        self.assertEqual(roles("bank-b"), {"devi": 30})

        leads = next(g for g in self.fake.groups.values() if g["full_path"] == "teams/leads")
        self.fake.members[leads["id"]][0]["access_level"] = 30  # as an earlier version created it
        platform, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual(platform.changes, ["team teams/leads: lee is developer, should be maintainer"])
        run(self.fake, self.cfg, apply=True)
        self.assertEqual(roles("leads"), {"lee": 40})

    def test_upgrade_then_retire_locks_the_old_line_and_never_deletes_it(self):
        run(self.fake, self.cfg, apply=True)
        fork = self.path_of("customers/bank-a/payments")
        self.fake.tags[fork["id"]] |= {"v2.3.0", "v2.4.0"}
        run(self.fake, self.cfg, apply=True)

        cfg = copy.deepcopy(self.cfg)
        cfg["customers"]["bank-a"]["products"]["payments"] = {"2.3": "active", "2.4": "upgrading"}
        run(self.fake, cfg, apply=True)
        self.assertNotIn("customer/2.4", self.fake.branches[fork["id"]])

        self.fake.branches[fork["id"]].add("customer/2.4")  # the upgrade went live
        cfg["customers"]["bank-a"]["products"]["payments"] = {"2.3": "retired", "2.4": "active"}
        run(self.fake, cfg, apply=True)
        self.assertIn("customer/2.3", self.fake.branches[fork["id"]])
        locked = self.fake.pbranches[fork["id"]]["customer/2.3"]
        self.assertEqual(locked["push_access_levels"], [{"access_level": 0}])
        self.assertEqual(locked["merge_access_levels"], [{"access_level": 0}])
        self.assertFalse(any(m == "DELETE" and "repository/branches" in p for m, p in self.fake.writes))

    def test_drift_is_detected_and_repaired(self):
        run(self.fake, self.cfg, apply=True)
        product = self.path_of("products/payments")
        product["merge_method"] = "merge"
        self.fake.pbranches[product["id"]]["main"]["push_access_levels"] = [{"access_level": 40}]
        self.fake.settings["signup_enabled"] = True
        by_path = {g["full_path"]: g for g in self.fake.groups.values()}
        rogue = by_path["teams/security"]
        by_path["platform"]["shared_with_groups"].append(
            {"group_id": rogue["id"], "group_access_level": 50, "group_full_path": "teams/security"})

        plan, _ = run(self.fake, self.cfg, apply=False)
        text = "\n".join(plan.changes)
        self.assertIn("instance settings: signup_enabled=False", text)
        self.assertIn("project products/payments: merge_method=ff", text)
        self.assertIn("project products/payments: protect main (push: none, merge: maintainer)", text)
        self.assertTrue(any("group platform: also shared with teams/security (owner)" in w for w in plan.warnings))

        run(self.fake, self.cfg, apply=True)
        self.assertEqual(product["merge_method"], "ff")
        self.assertEqual(self.fake.pbranches[product["id"]]["main"]["push_access_levels"], [{"access_level": 0}])

    def test_members_are_added_and_strangers_reported(self):
        run(self.fake, self.cfg, apply=True)
        by_path = {g["full_path"]: g for g in self.fake.groups.values()}
        leads = self.fake.members[by_path["teams/leads"]["id"]]
        self.assertEqual([m["username"] for m in leads], ["lee"])
        leads.append({"username": "mallory", "access_level": 30})
        plan, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual(plan.changes, [])
        self.assertTrue(any("teams/leads: mallory is a member but is not in the file" in w for w in plan.warnings))


class TeamsOutsideGitLab(unittest.TestCase):
    """Project managers plan and talk; they have no account, group or role in GitLab."""

    def setUp(self):
        self.cfg = P.load_config(EXAMPLE)
        self.fake = FakeGitLab()
        run(self.fake, self.cfg, apply=True)

    def test_they_get_no_account_no_group_and_no_membership(self):
        self.assertEqual(P.outside_gitlab(self.cfg), {"pam", "pete", "sue", "sid"})
        names = {u["username"] for u in self.fake.users.values()}
        self.assertFalse({"pam", "pete", "sue", "sid"} & names)
        self.assertIn("dana", names)
        groups = {g["full_path"]: g["id"] for g in self.fake.groups.values()}
        self.assertNotIn("teams/project-managers", groups)
        # pam manages the isolated customer bank-b: listed there for chat and documents, absent here.
        self.assertIn("pam", self.cfg["customers"]["bank-b"]["members"])
        self.assertEqual([m["username"] for m in self.fake.members[groups["teams/bank-b"]]], ["devi"])
        again, _ = run(self.fake, self.cfg, apply=False)
        self.assertEqual(again.changes, [])

    def test_someone_who_is_also_in_a_gitlab_team_keeps_gitlab(self):
        self.cfg["teams"]["project-managers"]["members"].append("lee")
        self.assertEqual(P.outside_gitlab(self.cfg), {"pam", "pete", "sue", "sid"})

    def test_opentofu_leaves_them_out_the_same_way(self):
        main = (REPO / "gitlab" / "opentofu" / "main.tf").read_text()
        self.assertIn("if !contains(local.outside_gitlab, u.username)", main)
        self.assertIn("teams_json = jsonencode(local.gitlab_teams)", main)   # nor are they named to pipelines
        self.assertNotIn("for team, spec in local.cfg.teams : team => try(spec.members, []) }", main)


class ConfigurationValidation(unittest.TestCase):
    def load(self, mutate):
        cfg = yaml.safe_load(EXAMPLE.read_text())
        mutate(cfg)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.yml"
            path.write_text(yaml.safe_dump(cfg))
            return P.load_config(path)

    def test_unknown_team_role_product_and_state_are_rejected(self):
        cases = [
            (lambda c: c["access"]["products"].update({"ghosts": "developer"}), "no such team"),
            (lambda c: c["access"]["products"].update({"leads": "owner"}), "invalid role"),
            (lambda c: c["customers"]["bank-a"]["products"].update({"cards": {"1.0": "active"}}), "no such product"),
            (lambda c: c["customers"]["bank-a"]["products"]["payments"].update({"2.3": "paused"}), "state must be"),
            (lambda c: c["products"]["payments"].update({"supported_releases": [2.3]}), "quoted"),
            (lambda c: c["merge"].update({"method": "squash"}), "merge.method"),
            (lambda c: c["branches"]["product"][0].update({"push": "owner"}), "push must be"),
            (lambda c: c["groups"].update({"admin": "admin"}), "GitLab reserves"),
            (lambda c: c["groups"].update({"products": "projects"}), "GitLab reserves"),
            (lambda c: c["access"]["customers"].update({"project-managers": "developer"}), "cannot have a role in GitLab"),
            (lambda c: c.update({"customer_default_team": "project-managers"}), "is marked `gitlab: false`"),
        ]
        for mutate, message in cases:
            with self.assertRaises(P.ConfigError) as ctx:
                self.load(mutate)
            self.assertIn(message, str(ctx.exception))

    def test_own_approval_names_a_real_person_who_is_not_an_agent_and_real_paths(self):
        grant = lambda entry: (lambda c: c["policy"].update({"own_approval": entry}))      # noqa: E731
        self.assertNotIn("own_approval", yaml.safe_load(EXAMPLE.read_text())["policy"])    # nobody, unless asked for
        self.load(grant([{"person": "ari", "paths": ["docs/specs/**"]}]))
        self.load(grant(None))
        cases = [
            (grant({"person": "ari"}), "must be a list"),
            (grant([{"paths": ["docs/**"]}]), "names a person"),
            (grant([{"person": "nobody", "paths": ["docs/**"]}]), "not a member of any team"),
            (grant([{"person": "agent-coder", "paths": ["docs/**"]}]), "agents never approve"),
            (grant([{"person": "ari"}]), "must list the paths"),
            (grant([{"person": "ari", "paths": []}]), "must list the paths"),
            (grant([{"person": "ari", "paths": ["doc's/**"]}]), "may not contain a quote"),
        ]
        for mutate, message in cases:
            with self.assertRaises(P.ConfigError) as ctx:
                self.load(mutate)
            self.assertIn(message, str(ctx.exception))

    def test_the_review_model_is_an_address_and_a_name(self):
        def model(value):
            return lambda cfg: cfg["policy"].__setitem__("review_model", value)
        good = {"url": "http://10.250.10.11:11434", "name": "qwen3.5:4b"}
        self.load(model(good))
        self.load(model({**good, "url": "https://models.acme.example", "name": "qwen3.5:9b", "max_pairs": 100}))
        self.load(lambda cfg: cfg["policy"].pop("review_model"))                   # it is optional
        self.load(lambda cfg: cfg["policy"].pop("review_record"))                  # and so is the review record
        with self.assertRaises(P.ConfigError) as ctx:
            self.load(lambda cfg: cfg["policy"].__setitem__("review_record", "yes"))
        self.assertIn("policy.review_record is true or false", str(ctx.exception))
        cases = [
            (model({**good, "url": "10.250.10.11:11434"}), "review_model.url must be the address"),
            (model({**good, "url": "http://x' y"}), "review_model.url must be the address"),
            (model({"url": good["url"]}), "review_model.name must be the model's name"),
            (model({**good, "name": "qwen3.5:4b; rm"}), "review_model.name must be the model's name"),
            (model({**good, "max_pairs": 0}), "max_pairs must be a number from 1 to 500"),
            (model({**good, "token": "x"}), "review_model takes url, name"),
            (model("qwen3.5:4b"), "review_model takes url, name"),
        ]
        for mutate, message in cases:
            with self.assertRaises(P.ConfigError) as ctx:
                self.load(mutate)
            self.assertIn(message, str(ctx.exception))

    def test_example_uses_only_fictional_names(self):
        text = EXAMPLE.read_text()
        self.assertIn("acme.example", text)
        self.assertNotIn("token:", text.replace("token_file:", ""))


class StarterFile(unittest.TestCase):
    """gitlab/platform.starter.yml: what a real instance starts from."""

    def setUp(self):
        self.path = REPO / "gitlab" / "platform.starter.yml"
        self.cfg = P.load_config(self.path)
        self.example = yaml.safe_load(EXAMPLE.read_text())

    def test_it_has_no_products_customers_people_or_simulation(self):
        self.assertEqual((self.cfg["products"], self.cfg["customers"], self.cfg["users"]), ({}, {}, []))
        self.assertTrue(all(team["members"] == [] for team in self.cfg["teams"].values()))
        self.assertNotIn("simulation", self.cfg)
        self.assertIs(self.cfg["instance"]["require_two_factor"], True)
        text = self.path.read_text()
        for example_name in ("acme", "dana", "matrixlab.internal"):
            self.assertNotIn(example_name, text)

    def test_everything_else_is_the_example(self):
        for key in ("groups", "access", "branches", "merge", "labels", "customer_default_team"):
            self.assertEqual(self.cfg[key], self.example[key], key)
        # The model server's address belongs to one environment: the example names the lab's,
        # the starter names none until its own is known.
        self.assertNotIn("review_model", self.cfg["policy"])
        # A review record for every changed rule is switched on per environment, once people know the form.
        self.assertNotIn("review_record", self.cfg["policy"])
        self.assertEqual(self.cfg["policy"], {k: v for k, v in self.example["policy"].items()
                                              if k not in ("review_model", "review_record")})
        self.assertIn("# review_model:", self.path.read_text())
        self.assertIn("# review_record: true", self.path.read_text())
        self.assertEqual(set(self.cfg["teams"]), set(self.example["teams"]))

    def test_it_applies_to_an_empty_gitlab_and_creates_only_structure(self):
        fake = FakeGitLab()
        platform, _ = run(fake, self.cfg, apply=True)
        self.assertEqual({p["path_with_namespace"] for p in fake.projects.values()}, {"platform/platform-config"})
        self.assertEqual({g["full_path"] for g in fake.groups.values() if "/" not in g["full_path"]},
                         {"teams", "products", "customers", "dev", "platform"})
        self.assertEqual(len(fake.users), 0)  # no accounts are created
        again, _ = run(fake, self.cfg, apply=False)
        self.assertEqual(again.changes, [])


class OpenTofuTeamRoles(unittest.TestCase):
    def test_membership_role_follows_the_invitations(self):
        main = (REPO / "gitlab" / "opentofu" / "main.tf").read_text()
        self.assertIn("access_level = local.team_role[each.value.team]", main)
        self.assertNotIn('access_level = "developer"', main)



class RunScript(unittest.TestCase):
    def setUp(self):
        self.script = (Path(__file__).resolve().parent.parent / "gitlab/opentofu/run.sh").read_text()

    def test_the_question_is_asked_on_the_terminal_and_a_refusal_is_not_retried(self):
        # Piping the output into tail or grep must not hide the question, and answering
        # anything but "yes" must end the run instead of starting the retry-and-adopt path.
        self.assertIn(">/dev/tty", self.script)
        self.assertIn("Not applied. Nothing was changed.", self.script)
        self.assertNotIn("apply -parallelism=1 $approve", self.script)

    def test_what_is_applied_is_the_plan_that_was_shown(self):
        self.assertIn('-out="$plan"', self.script)
        self.assertIn('apply -parallelism=1 "$plan"', self.script)
        self.assertGreaterEqual(self.script.count('rm -f "$plan"'), 3)   # the plan file holds secrets

    def test_adopt_never_imports_what_is_already_managed(self):
        # With pipefail, `printf ... | grep -q` reports "not found" when grep leaves early.
        self.assertIn('grep -qxF -- "$address" <<<"$known"', self.script)
        self.assertNotRegex(self.script, r"\|\s*grep -q")


if __name__ == "__main__":
    unittest.main()


class HttpClient(unittest.TestCase):
    """The real client against a local HTTP server: encoding, headers, paging and errors."""

    def test_requests_are_encoded_as_gitlab_expects(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                seen.append(("GET", self.path, self.headers.get("PRIVATE-TOKEN"), None))
                if "missing" in self.path:
                    return self._reply(404, {"message": "404 Not Found"})
                if "/labels" in self.path:
                    page = int(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)["page"][0])
                    return self._reply(200, [{"name": f"l{page}-{i}"} for i in range(100 if page == 1 else 3)])
                self._reply(200, {"id": 7})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                seen.append(("POST", self.path, self.headers.get("Content-Type"), json.loads(self.rfile.read(length))))
                self._reply(201, {"id": 8})

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            api = P.Api(f"http://127.0.0.1:{server.server_port}", "secret-token")
            self.assertEqual(api.get(f"/groups/{P.quote('customers/bank-a')}", {"with_projects": "false"}), {"id": 7})
            self.assertIsNone(api.find("/projects/missing"))
            self.assertEqual(len(api.list("/groups/7/labels")), 103)
            self.assertEqual(api.request("POST", "/groups", {"name": "x", "parent_id": 7}), {"id": 8})
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen[0][:3], ("GET", "/api/v4/groups/customers%2Fbank-a?with_projects=false", "secret-token"))
        self.assertEqual(seen[-1], ("POST", "/api/v4/groups", "application/json", {"name": "x", "parent_id": 7}))


class OpenTofuConfiguration(unittest.TestCase):
    """Static checks only; the schema is validated by `tofu validate` in CI and on the lab."""

    MAIN = REPO / "gitlab" / "opentofu" / "main.tf"

    def test_every_required_yaml_key_exists_in_the_example(self):
        import re
        cfg = yaml.safe_load(EXAMPLE.read_text())
        text = "\n".join(line for line in self.MAIN.read_text().splitlines() if "try(" not in line)
        paths = set(re.findall(r"local\.cfg((?:\.[a-z_]+)+)", text))
        self.assertIn(".products", paths)
        for path in paths:
            node = cfg
            for key in path.strip(".").split("."):
                self.assertIn(key, node, f"local.cfg{path} is not in the example file")
                node = node[key]

    def test_nothing_can_be_destroyed_by_removing_it_from_the_file(self):
        import re
        text = self.MAIN.read_text()
        blocks = re.findall(r'resource "(gitlab_group|gitlab_project|gitlab_user)" "[a-z_]+" \{.*?\n\}\n', text, re.S)
        bodies = re.findall(r'resource "(?:gitlab_group|gitlab_project|gitlab_user)" "[a-z_]+" \{(.*?)\n\}\n', text, re.S)
        self.assertEqual(len(blocks), 9)
        for body in bodies:
            self.assertIn("prevent_destroy = true", body)

    def test_the_planning_webhook_keeps_its_key_out_of_the_address(self):
        import re
        text = self.MAIN.read_text()
        body = re.search(r'resource "gitlab_project_hook" "planning" \{(.*?)\n\}\n', text, re.S).group(1)
        # The token is a header GitLab hides, never part of the address, which anybody who may
        # open the webhook's settings can read.
        self.assertIn('url = "${local.planning_url}/webhooks/gitlab"\n', body)
        self.assertIn('{ key = "X-OpenProject-API-Key", value = sensitive(local.planning_key) }', body)
        self.assertNotIn("url_variables", body)
        self.assertEqual(body.count("planning_key"), 1)
        self.assertIn("depends_on = [gitlab_application_settings.this]", body)
        self.assertIn('if local.planning_key != "" && local.planning_url != ""', text)   # no token, no webhooks

    def test_token_is_never_written_into_the_configuration(self):
        for name in ("main.tf", "versions.tf", "run.sh"):
            text = (REPO / "gitlab" / "opentofu" / name).read_text()
            self.assertNotRegex(text, r"token\s*=\s*\"")
