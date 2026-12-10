"""Tests for scripts/onboard.py: the edit of the platform file and the review of a GitLab preview."""
import base64
import importlib.util
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "gitlab" / "platform.example.yml"
STARTER = REPO / "gitlab" / "platform.starter.yml"

spec = importlib.util.spec_from_file_location("matrix_onboard", REPO / "scripts" / "onboard.py")
O = importlib.util.module_from_spec(spec)
spec.loader.exec_module(O)

JANE = ("jdoe", "Jane Doe", "jane@example.com")


def changed_lines(before: str, after: str) -> tuple[list[str], list[str]]:
    old, new = before.split("\n"), after.split("\n")
    return [line for line in old if line not in new], [line for line in new if line not in old]


class AddPerson(unittest.TestCase):
    def test_starter_file_gets_its_first_person(self):
        text = STARTER.read_text()
        result = O.add_person(text, *JANE, ["developers"])
        removed, added = changed_lines(text, result)
        self.assertEqual(removed, ["  developers:       {members: []}", "users: []"])
        self.assertEqual(added, ["  developers:       {members: [jdoe]}", "users:",
                                 "  - {username: jdoe, name: Jane Doe, email: jane@example.com}"])

    def test_example_file_keeps_everybody_and_every_comment(self):
        text = EXAMPLE.read_text()
        result = O.add_person(text, *JANE, ["developers", "leads"])
        removed, added = changed_lines(text, result)
        self.assertEqual(len(removed), 2)
        self.assertEqual(len(added), 3)
        cfg = yaml.safe_load(result)
        self.assertEqual(cfg["users"][-1], {"username": "jdoe", "name": "Jane Doe", "email": "jane@example.com"})
        self.assertEqual(cfg["teams"]["developers"]["members"][-1], "jdoe")
        self.assertEqual(cfg["teams"]["leads"]["members"][-1], "jdoe")
        self.assertEqual(text.count("#"), result.count("#"))

    def test_running_it_again_changes_nothing(self):
        once = O.add_person(STARTER.read_text(), *JANE, ["developers"])
        self.assertEqual(O.add_person(once, *JANE, ["developers"]), once)

    def test_a_second_team_can_be_added_later(self):
        once = O.add_person(STARTER.read_text(), *JANE, ["developers"])
        twice = O.add_person(once, *JANE, ["developers", "leads"])
        cfg = yaml.safe_load(twice)
        self.assertEqual(len(cfg["users"]), 1)
        self.assertEqual(cfg["teams"]["leads"]["members"], ["jdoe"])

    def test_a_name_with_special_characters_is_quoted(self):
        result = O.add_person(STARTER.read_text(), "pom", "Pat O'Malley: Jr, {x}", "pat@example.com", ["developers"])
        self.assertEqual(yaml.safe_load(result)["users"][0]["name"], "Pat O'Malley: Jr, {x}")

    def test_unknown_team_is_refused(self):
        with self.assertRaises(O.Stop):
            O.add_person(STARTER.read_text(), *JANE, ["no-such-team"])

    def test_same_username_with_other_details_is_refused(self):
        once = O.add_person(STARTER.read_text(), *JANE, ["developers"])
        with self.assertRaises(O.Stop):
            O.add_person(once, "jdoe", "Jane Doe", "other@example.com", ["developers"])

    def test_an_email_address_belongs_to_one_person(self):
        once = O.add_person(STARTER.read_text(), *JANE, ["developers"])
        with self.assertRaises(O.Stop):
            O.add_person(once, "jane2", "Jane Two", "jane@example.com", ["developers"])

    def test_a_layout_it_cannot_edit_is_refused_not_guessed(self):
        text = STARTER.read_text().replace("  developers:       {members: []}", "  developers:\n    members: []")
        with self.assertRaises(O.Stop):
            O.add_person(text, *JANE, ["developers"])


class WriteConfig(unittest.TestCase):
    def test_the_first_copy_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "platform.yml"
            path.write_text("one\n")
            path.chmod(0o600)
            O.write_config(path, "two\n", "jdoe", out=lambda *_: None)
            O.write_config(path, "three\n", "jdoe", out=lambda *_: None)
            self.assertEqual(path.read_text(), "three\n")
            self.assertEqual((Path(folder) / "platform.yml.before-jdoe").read_text(), "one\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


def plan(*blocks: str, summary: str) -> str:
    return "OpenTofu will perform the following actions:\n\n" + "\n\n".join(blocks) + f"\n\n{summary}\n"


USER = '  # gitlab_user.managed["jdoe"] will be created\n  + resource "gitlab_user" "managed" {\n    }'
MEMBER = '  # gitlab_group_membership.team["developers/jdoe"] will be created\n  + resource "gitlab_group_membership" "team" {\n    }'


def policy(old: str, new: str) -> str:
    encode = lambda text: base64.b64encode(text.encode()).decode()  # noqa: E731
    return ('  # gitlab_repository_file.ci_policy will be updated in-place\n  ~ resource "gitlab_repository_file" "ci_policy" {\n'
            f'      ~ content          = "{encode(old)}" -> "{encode(new)}"\n    }}')


class ReviewGitlabPlan(unittest.TestCase):
    def test_one_person_passes_and_the_file_change_is_shown_readably(self):
        text = plan(MEMBER, policy("a\nteams: []\nb\n", "a\nteams: [jdoe]\nb\n"), USER,
                    summary="Plan: 2 to add, 1 to change, 0 to destroy.")
        report, stops, changes = O.review_gitlab_plan(text, "jdoe")
        self.assertEqual(stops, [])
        self.assertTrue(changes)
        self.assertIn("    -teams: []", report)
        self.assertIn("    +teams: [jdoe]", report)
        self.assertFalse(any(len(line) > 200 for line in report))

    def test_no_changes(self):
        _, stops, changes = O.review_gitlab_plan("No changes. Your infrastructure matches the configuration.\n", "jdoe")
        self.assertEqual((stops, changes), ([], False))

    def test_anything_destroyed_stops_it(self):
        gone = '  # gitlab_user.managed["old"] will be destroyed\n  - resource "gitlab_user" "managed" {\n    }'
        _, stops, _ = O.review_gitlab_plan(plan(USER, gone, summary="Plan: 1 to add, 0 to change, 1 to destroy."), "jdoe")
        self.assertTrue(any("destroy" in stop for stop in stops))

    def test_anything_replaced_stops_it(self):
        swap = '  # gitlab_group.team["developers"] must be replaced\n-/+ resource "gitlab_group" "team" {\n    }'
        _, stops, _ = O.review_gitlab_plan(plan(USER, swap, summary="Plan: 2 to add, 0 to change, 1 to destroy."), "jdoe")
        self.assertTrue(any("replaced" in stop for stop in stops))

    def test_a_change_about_something_else_stops_it(self):
        other = '  # gitlab_group.top["products"] will be updated in-place\n  ~ resource "gitlab_group" "top" {\n    }'
        _, stops, _ = O.review_gitlab_plan(plan(USER, other, summary="Plan: 1 to add, 1 to change, 0 to destroy."), "jdoe")
        self.assertEqual(stops, ['changes that are not about this person: gitlab_group.top["products"]'])

    def test_another_person_with_a_similar_name_is_not_this_person(self):
        other = USER.replace('"jdoe"', '"jdoe2"')
        _, stops, _ = O.review_gitlab_plan(plan(USER, other, summary="Plan: 2 to add, 0 to change, 0 to destroy."), "jdoe")
        self.assertEqual(len(stops), 1)

    def test_colour_codes_do_not_hide_the_summary(self):
        text = plan(USER, summary="\x1b[1mPlan:\x1b[0m 1 to add, 0 to change, 0 to destroy.").replace("# git", "\x1b[1m# git")
        _, stops, changes = O.review_gitlab_plan(text, "jdoe")
        self.assertEqual((stops, changes), ([], True))

    def test_a_preview_without_a_summary_is_not_trusted(self):
        _, stops, _ = O.review_gitlab_plan("something unexpected\n", "jdoe")
        self.assertEqual(len(stops), 1)


class ReadPassword(unittest.TestCase):
    def test_it_comes_from_standard_input_without_the_line_end(self):
        import io
        from unittest import mock
        with mock.patch("sys.stdin", io.StringIO("a-long-enough-one\n")):
            self.assertEqual(O.read_password(), "a-long-enough-one")
        with mock.patch("sys.stdin", io.StringIO("short\n")), self.assertRaises(O.Stop):
            O.read_password()


class AboutOthers(unittest.TestCase):
    def test_changes_that_do_not_name_the_person_are_singled_out(self):
        lines = ["Accounts", "  would    account jdoe: create (random password)", "  would    group developers: add jdoe",
                 "  would    group developers: add jdoe2", "  would    setting x: true", "  WARNING  something"]
        self.assertEqual(O.about_others(lines, {"jdoe"}),
                         ["would    group developers: add jdoe2", "would    setting x: true"])


if __name__ == "__main__":
    unittest.main()
