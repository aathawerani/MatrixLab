#!/usr/bin/env python3
"""Add one person to the platform, on the machine this is run on.

    sudo python3 scripts/onboard.py add jdoe "Jane Doe" jane@example.com developers
    sudo python3 scripts/onboard.py add jdoe "Jane Doe" jane@example.com developers,leads
    sudo python3 scripts/onboard.py password jdoe
    sudo python3 scripts/onboard.py tools                 # only says which tools are on this machine

Run `add` on the machine with Nextcloud, Mattermost and OpenProject FIRST, then the very same
command on the GitLab machine: GitLab picks up what the other tools create, so it goes last.
The script finds out by itself which of the four tools live on the machine it runs on.

What `add` does, in this order, stopping at the first problem:

  1. Writes the person into the platform file (default /etc/matrix-platform/platform.yml):
     one line under `users`, and the username in each team named. A copy of the file as it
     was is kept next to it (platform.yml.before-<username>). The change is checked before it
     is written: if anything other than those lines would differ, nothing is written.
  2. For every tool on this machine: shows the tool's own preview and asks before applying.
     For GitLab the preview is summarised and checked first (nothing destroyed, nothing
     replaced); then GitLab's own apply shows the complete plan and asks for "yes" itself.
  3. Asks for a first password at a hidden prompt and sets it on every tool on this machine
     (`password` does only this step). Use the same password on both machines and hand it to
     the person outside any chat; make one with `openssl rand -base64 15`.

`password --password-stdin` reads the password from standard input instead of asking, for a
wrapper that sends the same password to both machines over SSH.

The password is never shown, never put on a command line and never written to a file.
GitLab and OpenProject make the person choose a new password at the first sign-in; Nextcloud
and Mattermost cannot, so tell the person to change it there.

Nothing is ever deleted, and running it again for the same person is safe: what is already in
place is left as it is.
"""
from __future__ import annotations

import argparse
import base64
import difflib
import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = Path("/etc/matrix-platform/platform.yml")
USERNAME = re.compile(r"^[a-z][a-z0-9._-]{1,30}$")
EMAIL = re.compile(r"^[^@\s,{}\[\]\"']+@[^@\s,{}\[\]\"']+\.[^@\s,{}\[\]\"']+$")
PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$")
NEXTCLOUD_RUN = ["docker", "exec", "-i", "-e", "NC_PASS", "-e", "OC_PASS", "-u", "www-data", "nextcloud-app-1"]
OPENPROJECT_RUN = ["docker", "exec", "-i", "openproject-web-1"]
MATTERMOST_PASSWORD_FILE = "/etc/matrix-platform/mattermost-tools-password"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
CONTENT = re.compile(r'~ content\s+= "([A-Za-z0-9+/=]*)" -> "([A-Za-z0-9+/=]*)"')


class Stop(Exception):
    """Something is not as expected; nothing further is done."""


# ---------------------------------------------------------------------- the platform file

def scalar(text: str) -> str:
    """A value for a `{key: value}` line: as it is when harmless, quoted otherwise."""
    return text if PLAIN.match(text) else json.dumps(text, ensure_ascii=False)


def add_person(text: str, username: str, name: str, email: str, teams: list[str]) -> str:
    """The platform file with the person added. Comments and layout are kept.

    Raises Stop when the file is laid out in a way this cannot edit safely, or when the result
    would differ from the original in anything other than this person.
    """
    before = yaml.safe_load(text) or {}
    known = before.get("teams") or {}
    for team in teams:
        if team not in known:
            raise Stop(f"no such team in the file: {team} (teams: {', '.join(known)})")
    users = before.get("users") or []
    have = next((u for u in users if u.get("username") == username), None)
    if have and (have.get("name"), have.get("email")) != (name, email):
        raise Stop(f"{username} is already under `users` with another name or email "
                   f"({have.get('name')}, {have.get('email')}); change that by hand")
    clash = next((u for u in users if u.get("email") == email and u.get("username") != username), None)
    if clash:
        raise Stop(f"{email} already belongs to {clash.get('username')}")

    lines = text.split("\n")
    entry = f"  - {{username: {username}, name: {scalar(name)}, email: {email}}}"
    if not have:
        at = next((i for i, line in enumerate(lines) if re.match(r"^users:", line)), None)
        if at is None:
            lines += ([""] if lines and lines[-1] else []) + ["users:", entry, ""]
        elif re.match(r"^users:\s*\[\s*\]\s*(#.*)?$", lines[at]):
            lines[at:at + 1] = ["users:", entry]
        elif re.match(r"^users:\s*(#.*)?$", lines[at]):
            last = at
            for i in range(at + 1, len(lines)):
                if re.match(r"^\s+-\s", lines[i]):
                    last = i
                elif re.match(r"^\S", lines[i]):
                    break
            lines.insert(last + 1, entry)
        else:
            raise Stop("the `users:` line is written in a way this script cannot extend; add the person by hand")

    start = next((i for i, line in enumerate(lines) if re.match(r"^teams:\s*(#.*)?$", line)), None)
    if start is None:
        raise Stop("cannot find the `teams:` section")
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^[^\s#]", lines[i])), len(lines))
    for team in teams:
        if username in ((known[team] or {}).get("members") or []):
            continue
        pattern = re.compile(r"^(\s+" + re.escape(team) + r":\s*\{\s*members:\s*\[)([^\]]*)(\].*)$")
        at = next((i for i in range(start + 1, end) if pattern.match(lines[i])), None)
        if at is None:
            raise Stop(f"team {team} is not written as `{team}: {{members: [...]}}`; add {username} by hand")
        found = pattern.match(lines[at])
        members = found.group(2).strip()
        lines[at] = found.group(1) + (f"{members}, {username}" if members else username) + found.group(3)

    result = "\n".join(lines)
    wanted = yaml.safe_load(text) or {}
    if not have:
        wanted["users"] = list(wanted.get("users") or []) + [{"username": username, "name": name, "email": email}]
    for team in teams:
        members = (wanted["teams"][team] or {}).get("members") or []
        if username not in members:
            wanted["teams"][team] = {**(wanted["teams"][team] or {}), "members": list(members) + [username]}
    if yaml.safe_load(result) != wanted:
        raise Stop("the edited file would not mean exactly 'the old file plus this person'; nothing was written")
    return result


def write_config(path: Path, text: str, username: str, out=print) -> None:
    backup = path.with_name(f"{path.name}.before-{username}")
    if backup.exists():
        out(f"  (the copy {backup.name} already exists and is kept as it is)")
    else:
        shutil.copy2(path, backup)
        info = path.stat()
        os.chown(backup, info.st_uid, info.st_gid)
    info = path.stat()
    temporary = path.with_name(path.name + ".new")
    temporary.touch(mode=0o600, exist_ok=True)
    temporary.write_text(text)
    os.chmod(temporary, info.st_mode & 0o7777)
    os.chown(temporary, info.st_uid, info.st_gid)
    os.replace(temporary, path)


# ---------------------------------------------------------------------- which tools are here

def works(command: list[str]) -> bool:
    try:
        return subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=60).returncode == 0
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired):
        return False


def tools_here(cfg: dict) -> list[str]:
    """The tools on this machine, in the order they are applied (GitLab last)."""
    here = []
    if works(((cfg.get("documents") or {}).get("run") or NEXTCLOUD_RUN) + ["php", "occ", "--version"]):
        here.append("nextcloud")
    admin = ((cfg.get("chat") or {}).get("admin") or {})
    if Path(admin.get("password_file", MATTERMOST_PASSWORD_FILE)).exists():
        here.append("mattermost")
    planning = cfg.get("planning") or {}
    if works((planning["run"] if "run" in planning else OPENPROJECT_RUN) + ["true"]):
        here.append("openproject")
    if shutil.which("gitlab-rake"):
        here.append("gitlab")
    return here


# ---------------------------------------------------------------------- previews and applies

def ask_yes(question: str) -> bool:
    return input(f'{question} Only "yes" is accepted: ').strip() == "yes"


def run_tool(tool: str, action: str, config: Path) -> tuple[int, list[str]]:
    """Run a tool's own plan or apply; its output is shown as it comes and also returned."""
    process = subprocess.Popen([sys.executable, str(REPO / tool / "configure.py"), action, "--config", str(config)],
                               stdout=subprocess.PIPE, text=True)
    seen = []
    for line in process.stdout:
        sys.stdout.write(line)
        seen.append(line.rstrip("\n"))
    return process.wait(), seen


def about_others(lines: list[str], names: set[str]) -> list[str]:
    """Planned changes that do not mention the person: shown again so they are not missed."""
    words = re.compile(r"(?<![A-Za-z0-9._-])(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9._-])")
    return [line.strip() for line in lines if line.startswith("  would ") and not words.search(line)]


def apply_tool(tool: str, config: Path, names: set[str], out=print) -> None:
    out(f"\n== {tool}: preview")
    code, seen = run_tool(tool, "plan", config)
    if code:
        raise Stop(f"the {tool} preview failed; nothing was applied there")
    total = next((re.match(r"^(\d+) to change", line) for line in reversed(seen) if re.match(r"^\d+ to change", line)), None)
    if total and total.group(1) == "0":
        out(f"== {tool}: nothing to change")
        return
    others = about_others(seen, names)
    if others:
        out(f"\nNOTE: {len(others)} planned change(s) are not about this person:")
        for line in others:
            out(f"  {line}")
    if not ask_yes(f"\nApply this to {tool}?"):
        raise Stop(f"not applied to {tool}; nothing further was done")
    code, _ = run_tool(tool, "apply", config)
    if code:
        raise Stop(f"the {tool} apply failed")


def review_gitlab_plan(text: str, username: str) -> tuple[list[str], list[str], bool]:
    """(what the plan says, reasons not to apply, whether anything would change)."""
    text = ANSI.sub("", text)
    report: list[str] = []
    stops: list[str] = []
    for old, new in CONTENT.findall(text):
        try:
            a, b = base64.b64decode(old).decode().splitlines(), base64.b64decode(new).decode().splitlines()
        except (ValueError, UnicodeDecodeError):
            report.append("  (a file changes; its content could not be compared here)")
            continue
        report.append("  the file changes in these lines only:")
        report += [f"    {line}" for line in difflib.unified_diff(a, b, lineterm="", n=0)
                   if not line.startswith(("---", "+++", "@@"))]
    text = CONTENT.sub("~ content = (file content)", text)
    if re.search(r"^No changes\.", text, re.M):
        return ["  no changes"], [], False
    summary = re.search(r"Plan: (\d+) to add, (\d+) to change, (\d+) to destroy\.", text)
    if not summary:
        return report, ["the preview has no summary line; read it yourself with run.sh plan"], True
    headers = re.findall(r"^\s*# (\S+) (will be .*|must be .*)$", text, re.M)
    expected = re.compile(r'^(gitlab_user\.managed\["%s"\]|gitlab_group_membership\.team\["[^"/]+/%s"\]|'
                          r"gitlab_repository_file\.ci_policy)$" % (re.escape(username), re.escape(username)))
    report = [f"  {address} {what}" for address, what in headers] + report
    report.append(f"  {summary.group(0)}")
    if summary.group(3) != "0":
        stops.append(f"{summary.group(3)} to destroy")
    if any("destroyed" in what or "replaced" in what for _, what in headers) or re.search(r"^\s*(-/\+|-) resource", text, re.M):
        stops.append("something would be destroyed or replaced")
    if "dev/pocs" in text or "dev/demos" in text:
        stops.append("the plan touches dev/pocs or dev/demos")
    unexpected = [address for address, _ in headers if not expected.match(address)]
    if unexpected:
        stops.append("changes that are not about this person: " + ", ".join(unexpected))
    return report, stops, True


def apply_gitlab(config: Path, username: str, out=print) -> None:
    script = ["bash", str(REPO / "gitlab" / "opentofu" / "run.sh")]
    out("\n== gitlab: preview (about a minute)")
    done = subprocess.run(script + ["plan", str(config)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise Stop("the GitLab preview failed:\n" + ANSI.sub("", done.stderr.strip())[-600:])
    report, stops, changes = review_gitlab_plan(done.stdout, username)
    for line in report:
        out(line)
    if not changes:
        out("== gitlab: nothing to change")
        return
    if stops:
        raise Stop("GitLab was NOT applied: " + "; ".join(stops) +
                   f".\nRead the full preview: sudo bash gitlab/opentofu/run.sh plan {config}")
    out("\n== gitlab: the checks pass (nothing destroyed, nothing replaced, only this person).")
    out("== GitLab's own apply now shows the complete plan and asks for \"yes\".")
    if subprocess.run(script + ["apply", str(config)]).returncode:
        raise Stop("the GitLab apply failed")


# ---------------------------------------------------------------------- first password

def ask_password(username: str) -> str:
    first = getpass.getpass(f"First password for {username} (hidden): ")
    if len(first) < 12:
        raise Stop("use at least 12 characters; make one with: openssl rand -base64 15")
    if getpass.getpass("Again: ") != first:
        raise Stop("the two entries differ; nothing was changed")
    return first


def load_tool(tool: str):
    spec = importlib.util.spec_from_file_location(f"matrix_{tool}_configure", REPO / tool / "configure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tail(done: subprocess.CompletedProcess) -> str:
    return ANSI.sub("", (done.stderr or done.stdout or "").strip())[-400:]


def password_nextcloud(cfg: dict, username: str, password: str) -> None:
    documents = cfg.get("documents") or {}
    user = (documents.get("usernames") or {}).get(username, username)
    done = subprocess.run((documents.get("run") or NEXTCLOUD_RUN) +
                          ["php", "occ", "--no-interaction", "user:resetpassword", "--password-from-env", user],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "NC_PASS": password, "OC_PASS": password})
    if done.returncode:
        raise Stop(tail(done))


def password_mattermost(cfg: dict, username: str, password: str) -> None:
    tool = load_tool("mattermost")
    chat = cfg.get("chat") or {}
    admin = {**tool.DEFAULT_ADMIN, **(chat.get("admin") or {})}
    user = (chat.get("usernames") or {}).get(username, username)
    api = tool.Api(chat.get("url", "http://localhost:8065"))
    secret = tool.read_secret(Path(admin["password_file"]))
    try:
        if not secret or not api.login(admin["username"], secret):
            raise Stop(f"could not sign in as {admin['username']}")
        found = api.get(f"/users/username/{urllib.parse.quote(user)}", missing_ok=True)
        if not found:
            raise Stop(f"no Mattermost account {user}")
        api.put(f"/users/{found['id']}/password", {"new_password": password})
    except (tool.ChatError, tool.ApiError) as exc:
        raise Stop(str(exc)[-400:]) from None


RUBY_OPENPROJECT = ('u = User.find_by!(login: %s); pw = STDIN.read; u.password = pw; u.password_confirmation = pw; '
                    'u.force_password_change = true; u.save!; puts "done"')
RUBY_GITLAB = ('u = User.find_by_username!(%s); pw = STDIN.read; u.password = pw; u.password_confirmation = pw; '
               'u.password_automatically_set = false; u.password_expires_at = Time.current; u.save!; puts "done"')


def password_openproject(cfg: dict, username: str, password: str) -> None:
    planning = cfg.get("planning") or {}
    user = (planning.get("usernames") or {}).get(username, username)
    done = subprocess.run((planning["run"] if "run" in planning else OPENPROJECT_RUN) +
                          ["bundle", "exec", "rails", "runner", RUBY_OPENPROJECT % json.dumps(user)],
                          input=password, capture_output=True, text=True)
    if done.returncode or "done" not in done.stdout:
        raise Stop(tail(done))


def password_gitlab(cfg: dict, username: str, password: str) -> None:
    done = subprocess.run(["gitlab-rails", "runner", RUBY_GITLAB % json.dumps(username)],
                          input=password, capture_output=True, text=True)
    if done.returncode or "done" not in done.stdout:
        raise Stop(tail(done))


SETTERS = {"nextcloud": password_nextcloud, "mattermost": password_mattermost,
           "openproject": password_openproject, "gitlab": password_gitlab}
BY_HAND = {
    "nextcloud": "sudo docker exec -it -u www-data nextcloud-app-1 php occ user:resetpassword {user}",
    "mattermost": "sudo -u mattermost mmctl --local user change-password {user}",
    "openproject": "set it in OpenProject as an administrator: Administration > Users > {user}",
    "gitlab": 'sudo gitlab-rake "gitlab:password:reset[{user}]"',
}
FORCED = {"gitlab", "openproject"}


def read_password() -> str:
    password = sys.stdin.read().rstrip("\r\n")
    if len(password) < 12:
        raise Stop("the password on standard input is shorter than 12 characters; nothing was changed")
    return password


def set_passwords(cfg: dict, tools: list[str], username: str, out=print, from_stdin: bool = False) -> bool:
    password = read_password() if from_stdin else ask_password(username)
    failed = []
    for tool in tools:
        out(f"  {tool}: setting the password (up to a minute) ...")
        try:
            SETTERS[tool](cfg, username, password)
        except Stop as exc:
            failed.append(tool)
            out(f"  {tool}: NOT set: {exc}")
            out(f"  {tool}: by hand instead:  {BY_HAND[tool].format(user=username)}")
            continue
        out(f"  {tool}: set" + (" (a new one must be chosen at the first sign-in)" if tool in FORCED
                                else " (tell the person to change it after signing in)"))
    return not failed


# ---------------------------------------------------------------------- commands

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="add the person to the file and to every tool on this machine")
    add.add_argument("username")
    add.add_argument("name", help='in quotes: "Jane Doe"')
    add.add_argument("email")
    add.add_argument("teams", help="one team, or several separated by commas")
    add.add_argument("--no-password", action="store_true", help="do not ask for a first password at the end")
    password = commands.add_parser("password", help="only set a first password on every tool on this machine")
    password.add_argument("username")
    password.add_argument("--password-stdin", action="store_true", help="read the password from standard input, do not ask")
    commands.add_parser("tools", help="only say which of the four tools are on this machine")
    args = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise Stop("run it with sudo: the platform file and the tools' secrets are readable by root only")
        if args.command != "tools" and not USERNAME.match(args.username):
            raise Stop(f"username {args.username!r}: lowercase letters, digits, . _ - only, starting with a letter")
        text = args.config.read_text()
        cfg = yaml.safe_load(text) or {}
        tools = tools_here(cfg)
        if not tools:
            raise Stop("none of the four tools was found on this machine")
        print(f"On this machine: {', '.join(tools)}")
        if args.command == "tools":
            return 0
        if args.command == "add":
            name = " ".join(args.name.split())
            teams = [t.strip() for t in args.teams.split(",") if t.strip()]
            if not name or not teams or not EMAIL.match(args.email):
                raise Stop("give a name, a valid email address and at least one team")
            if tools == ["gitlab"]:
                print("GitLab goes last: run this on the machine with the other tools first, if you have not yet.")
            changed = add_person(text, args.username, name, args.email, teams)
            if changed == text:
                print("\n== platform file: this person is already in it; nothing to change")
            else:
                print("\n== platform file: the change")
                for line in difflib.unified_diff(text.splitlines(), changed.splitlines(), "before", "after", lineterm="", n=0):
                    print(f"  {line}")
                if not ask_yes("\nWrite this to the platform file?"):
                    raise Stop("nothing was written")
                write_config(args.config, changed, args.username)
                cfg = yaml.safe_load(changed)
            names = {args.username} | {((cfg.get(section) or {}).get("usernames") or {}).get(args.username, args.username)
                                       for section in ("documents", "chat", "planning")}
            for tool in tools:
                if tool == "gitlab":
                    apply_gitlab(args.config, args.username)
                else:
                    apply_tool(tool, args.config, names)
            if args.no_password:
                return 0
        elif args.username not in {u.get("username") for u in cfg.get("users") or []} | \
                {m for team in (cfg.get("teams") or {}).values() for m in (team or {}).get("members") or []}:
            raise Stop(f"{args.username} is not in the platform file")
        print(f"\n== first password for {args.username}")
        if not set_passwords(cfg, tools, args.username, from_stdin=getattr(args, "password_stdin", False)):
            return 1
        if "gitlab" not in tools and not getattr(args, "password_stdin", False):
            print("\nNext: the same command on the GitLab machine, with the same password.")
    except Stop as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 1
    except (FileNotFoundError, PermissionError, yaml.YAMLError) as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped by you.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
