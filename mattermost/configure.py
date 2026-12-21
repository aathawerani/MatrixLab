#!/usr/bin/env python3
"""Set up the chat structure in Mattermost from the platform file.

    sudo python3 mattermost/configure.py plan  --config gitlab/platform.example.yml
    sudo python3 mattermost/configure.py apply --config gitlab/platform.example.yml
    sudo python3 mattermost/configure.py account --config <file>   # only the tools' own account

It reads the same file as the GitLab and Nextcloud tools, so a team, a product or a customer
has one name everywhere. From the `chat` section and the teams, products and customers it makes:

  - the server settings the platform relies on (closed to self-registration, incoming
    webhooks on, ...);
  - one Mattermost team that everybody in the listed teams joins;
  - the channels named in the file, one channel per product, and one PRIVATE channel per
    customer whose members are the people who can see that customer in GitLab;
  - one incoming webhook per channel that release pipelines post to. Their addresses are
    secrets; they are kept in a root-only file for gitlab/opentofu to hand to pipelines.

Run it on the machine where Mattermost runs. The first run creates an administrator account
for the tools through Mattermost's local mode (`chat.run`), and keeps its password in a
root-only file; after that it works through Mattermost's API. Until that account exists a
preview cannot look inside the server and lists everything as new; on a server that is already
in use, run `account` first, so that the preview shows exactly what would change. It never deletes a channel, a
team or an account, and it never removes anybody from a channel: what is in Mattermost but not
in the file is reported as a warning.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402

DEFAULT_RUN = ["docker", "exec", "-i", "mattermost-app-1"]
DEFAULT_ADMIN = {"username": "matrix-tools", "email": "matrix-tools@localhost.invalid",
                 "password_file": "/etc/matrix-platform/mattermost-tools-password"}
DEFAULT_WEBHOOK_FILE = "/etc/matrix-platform/mattermost-webhooks.json"
# What the platform relies on. `chat.settings` in the file adds to or overrides these.
DEFAULT_SETTINGS = {
    "TeamSettings.EnableOpenServer": False,            # nobody joins without an account made for them
    "ServiceSettings.EnableIncomingWebhooks": True,    # how release pipelines post
    "ServiceSettings.EnablePostUsernameOverride": True,  # so those posts appear as "GitLab"
    "ServiceSettings.EnablePostIconOverride": True,
    "ServiceSettings.EnableMultifactorAuthentication": True,  # people can switch on two-factor
}
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
PUBLIC, PRIVATE = "O", "P"


class ChatError(Exception):
    pass


class ApiError(ChatError):
    def __init__(self, status: int, method: str, path: str, body: str):
        super().__init__(f"{method} {path.split('?')[0]} -> HTTP {status}: {body[:200]}")
        self.status = status


class Api:
    """Mattermost's REST API (v4). The token is a session or personal access token."""

    def __init__(self, url: str, token: str | None = None):
        self.base, self.token = url.rstrip("/") + "/api/v4", token

    def request(self, method: str, path: str, body=None, raw: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode()
                return resp if raw else (json.loads(text) if text else None)
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, method, path, exc.read().decode(errors="replace")) from None
        except urllib.error.URLError as exc:
            raise ChatError(f"Mattermost does not answer at {self.base}: {exc.reason}") from None

    def get(self, path: str, missing_ok: bool = False):
        try:
            return self.request("GET", path)
        except ApiError as exc:
            if missing_ok and exc.status == 404:
                return None
            raise

    def pages(self, path: str) -> list:
        out, page = [], 0
        while True:
            chunk = self.get(f"{path}{'&' if '?' in path else '?'}per_page=200&page={page}") or []
            out += chunk
            if len(chunk) < 200:
                return out
            page += 1

    def post(self, path: str, body):
        return self.request("POST", path, body)

    def put(self, path: str, body):
        return self.request("PUT", path, body)

    def login(self, username: str, password: str) -> bool:
        """Sign in; True when it worked. The session token is kept for the calls that follow."""
        self.token = None
        try:
            resp = self.request("POST", "/users/login", {"login_id": username, "password": password}, raw=True)
        except ApiError as exc:
            if exc.status in (400, 401):
                return False
            raise
        self.token = resp.headers.get("Token")
        return bool(self.token)


class Local:
    """Mattermost's local mode: administration from where the server runs, without a password."""

    def __init__(self, run: list[str]):
        self.run = list(run)

    def mmctl(self, *args: str, check: bool = True) -> tuple[int, str]:
        done = subprocess.run(self.run + ["mmctl", "--local", *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        text = (done.stdout + done.stderr).strip()
        if check and done.returncode:
            # Never echo the arguments: one of them may be a password.
            raise ChatError(f"mmctl {' '.join(args[:2])} failed: {text[-300:]}")
        return done.returncode, text


def strong_password() -> str:
    return secrets.token_urlsafe(24) + "aA1!"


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


def title(name: str) -> str:
    return name.replace("-", " ").replace("_", " ").capitalize()


class Structure:
    def __init__(self, cfg: dict, api, local, apply: bool, out=print):
        self.cfg, self.api, self.local, self.apply, self.out = cfg, api, local, apply, out
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.chat = cfg.get("chat") or {}
        if not self.chat:
            raise ConfigError("the file has no `chat` section; see gitlab/platform.example.yml")
        team = self.chat.get("team") or {}
        self.team_name = team.get("name", "engineering")
        self.team_display = team.get("display_name", title(self.team_name))
        self.teams = list(self.chat.get("teams") or [])
        self.usernames = self.chat.get("usernames") or {}
        self.admin = {**DEFAULT_ADMIN, **(self.chat.get("admin") or {})}
        self.webhook_file = Path(self.chat.get("webhook_file", DEFAULT_WEBHOOK_FILE))
        self.signed_in = False
        self.me: dict = {}                     # the account the tool itself works with
        self.ids: dict[str, str] = {}          # username -> user id
        self.hooks: dict[str, str] = {}        # channel -> webhook address
        errors = [f"chat.teams: no such team {t!r}" for t in self.teams if t not in cfg["teams"]]
        if not self.teams:
            errors.append("chat.teams: name at least one team")
        for name, spec in self.channels().items():
            if not NAME.match(name):
                errors.append(f"chat: channel name {name!r} must be lowercase letters, digits, - or _ (2 to 63)")
            members = spec["members"]
            if members != "all":
                errors += [f"chat: channel {name}: no such team {t!r}" for t in members if t not in self.all_groups()]
        if not NAME.match(self.team_name):
            errors.append(f"chat.team.name {self.team_name!r} must be lowercase letters, digits, - or _")
        if errors:
            raise ConfigError("\n".join(errors))

    # ------------------------------------------------------------ reporting

    def change(self, message: str) -> None:
        self.changes.append(message)
        self.out(("  changed  " if self.apply else "  would    ") + message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        self.out("  WARNING  " + message)

    # ------------------------------------------------------------ what the file asks for

    def mm_user(self, username: str) -> str:
        return self.usernames.get(username, username)

    def isolated(self) -> dict[str, list[str]]:
        return {name: list((entry or {}).get("members") or [])
                for name, entry in sorted((self.cfg.get("customers") or {}).items()) if (entry or {}).get("isolated")}

    def all_groups(self) -> dict[str, list[str]]:
        """Team (as in GitLab) -> Mattermost usernames. Isolated customers have a team of their own."""
        groups = {team: [self.mm_user(u) for u in (self.cfg["teams"][team] or {}).get("members") or []]
                  for team in self.cfg["teams"]}
        for customer, members in self.isolated().items():
            groups[customer] = [self.mm_user(u) for u in members]
        return groups

    def everyone(self) -> list[str]:
        """Who has a place in chat: the listed teams and the teams of isolated customers."""
        groups = self.all_groups()
        people = [u for team in self.teams + list(self.isolated()) for u in groups[team]]
        return sorted(set(people))

    def channels(self) -> dict[str, dict]:
        """Channel -> {display_name, purpose, private, members ('all' or team names), post}."""
        wanted: dict[str, dict] = {}
        for name, spec in (self.chat.get("channels") or {}).items():
            spec = spec or {}
            wanted[name] = {"display_name": spec.get("display_name", title(name)), "purpose": spec.get("purpose", ""),
                            "private": bool(spec.get("private")), "members": spec.get("members", "all"),
                            "post": bool(spec.get("post"))}
        per_product = self.chat.get("product_channels")
        if per_product:
            suffix = per_product.get("suffix", "-dev")
            for product in sorted(self.cfg.get("products") or {}):
                wanted[product + suffix] = {
                    "display_name": f"{title(product)} development", "private": False, "members": "all", "post": True,
                    "purpose": f"Work on {product}: merge requests, pipelines, questions."}
        per_customer = self.chat.get("customer_channels")
        if per_customer:
            prefix = per_customer.get("prefix", "cust-")
            # Who sees a customer in GitLab: the teams invited into the customers group, plus the
            # customer's own team when it is isolated, or the default team when it is not.
            # Teams that have no role in GitLab (project managers, say) are named under `teams`:
            # they join every customer's channel except an isolated customer's, as the default team does.
            sees_all = [t for t in (self.cfg.get("access") or {}).get("customers") or {} if t in self.cfg["teams"]]
            default_team = self.cfg.get("customer_default_team")
            unless_isolated = ([default_team] if default_team else []) + list(per_customer.get("teams") or [])
            isolated = self.isolated()
            for customer in sorted(self.cfg.get("customers") or {}):
                own = [customer] if customer in isolated else unless_isolated
                wanted[prefix + customer] = {
                    "display_name": f"Customer {customer}", "private": True, "post": True,
                    "members": sorted(set(sees_all + own)),
                    "purpose": f"Deliveries and questions for {customer}. Private: only people who work for this customer."}
        return wanted

    def channel_members(self, spec: dict) -> list[str]:
        if spec["members"] == "all":
            return self.everyone()
        groups = self.all_groups()
        # Only people who have a place in chat at all (a team outside chat.teams adds nobody).
        return sorted({u for team in spec["members"] for u in groups[team]} & set(self.everyone()))

    def settings(self) -> dict[str, object]:
        return {**DEFAULT_SETTINGS, **(self.chat.get("settings") or {})}

    # ------------------------------------------------------------ signing in

    def sign_in(self) -> None:
        """Use the tools' administrator account; create it through local mode on the first run."""
        self.out("Administrator account for the tools")
        token = os.environ.get("MATTERMOST_TOKEN") or read_secret(Path(self.chat.get("token_file", "/nonexistent")))
        if token:
            self.api.token = token
            self.signed_in = True
        else:
            password_file = Path(self.admin["password_file"])
            password = read_secret(password_file)
            if password and self.api.login(self.admin["username"], password):
                self.signed_in = True
            else:
                self.change(f"account {self.admin['username']}: create as administrator, password kept in "
                            f"{password_file} (root only)")
                if not self.apply:
                    return
                self.bootstrap(password_file)
                self.signed_in = True
        me = self.api.get("/users/me")
        if "system_admin" not in (me.get("roles") or "").split():
            raise ChatError(f"{me.get('username')} is not a Mattermost administrator; the tools need one")
        self.me = me

    def bootstrap(self, password_file: Path) -> None:
        """Make the account with a throwaway password, then set the real one through the API,
        so the password that is kept never appears on a command line."""
        user, throwaway, final = self.admin["username"], strong_password(), strong_password()
        code, text = self.local.mmctl("user", "create", "--email", self.admin["email"], "--username", user,
                                      "--password", throwaway, "--system-admin", check=False)
        if code:
            # It exists already (an earlier run was interrupted), or this mmctl spells the flag differently.
            code, text = self.local.mmctl("user", "change-password", user, "--password", throwaway, check=False)
            if code:
                self.local.mmctl("user", "create", "--email", self.admin["email"], "--username", user,
                                 "--password", throwaway)
            self.local.mmctl("roles", "system-admin", user, check=False)  # sign_in checks the result
        if not self.api.login(user, throwaway):
            raise ChatError(f"could not sign in as {user} right after creating it")
        me = self.api.get("/users/me")
        self.api.put(f"/users/{me['id']}/password", {"current_password": throwaway, "new_password": final})
        write_secret(password_file, final + "\n")
        if not self.api.login(user, final):
            raise ChatError(f"could not sign in as {user} with its new password")

    # ------------------------------------------------------------ doing it

    def ensure_settings(self) -> None:
        self.out("Settings")
        current = self.api.get("/config") if self.signed_in else {}
        patch: dict = {}
        for path, value in self.settings().items():
            section, key = path.split(".", 1)
            if (current.get(section) or {}).get(key) != value:
                self.change(f"setting {path}: {json.dumps(value)}")
                patch.setdefault(section, {})[key] = value
        if patch and self.apply:
            self.api.put("/config/patch", patch)

    def ensure_accounts(self) -> None:
        self.out("Accounts")
        managed = {self.mm_user(u["username"]): u for u in self.cfg.get("users") or []}
        for username in self.everyone():
            found = self.api.get(f"/users/username/{urllib.parse.quote(username)}", missing_ok=True) if self.signed_in else None
            if found:
                self.ids[username] = found["id"]
                if found.get("delete_at"):
                    self.warn(f"account {username} is deactivated in Mattermost but is in the file")
                elif self.chat.get("require_two_factor") and not found.get("mfa_active"):
                    # This edition cannot force two-factor on; the least it can do is say who lacks it.
                    self.warn(f"{username} has not switched on two-factor authentication")
                continue
            source = managed.get(username)
            if source is None:
                self.warn(f"{username} has no Mattermost account and is not under `users`; skipped")
                continue
            # People may rename themselves in chat. The account is then found by its email, which
            # they cannot change to somebody else's: it is the same person, and they keep their
            # place. Without this, one rename would stop every later run for everybody.
            renamed = self.api.get(f"/users/email/{urllib.parse.quote(source['email'])}", missing_ok=True) \
                if self.signed_in and source.get("email") else None
            if renamed:
                self.ids[username] = renamed["id"]
                self.warn(f"{username} is called {renamed['username']} in Mattermost (the account with their email); "
                          f"used as it is. To stop this note, record it in the file: chat.usernames: "
                          f"{{{username}: {renamed['username']}}}")
                if renamed.get("delete_at"):
                    self.warn(f"account {renamed['username']} ({username}) is deactivated in Mattermost but is in the file")
                continue
            self.change(f"account {username}: create (random password; set one in Mattermost or reset it)")
            self.ids[username] = "(new)"
            if self.apply:
                first, _, last = source["name"].partition(" ")
                try:
                    made = self.api.post("/users", {"username": username, "email": source["email"], "first_name": first,
                                                    "last_name": last, "password": strong_password()})
                except ApiError as exc:
                    # One person Mattermost will not take must not stop the run for everybody else.
                    del self.ids[username]
                    self.warn(f"account {username}: Mattermost refused to create it (HTTP {exc.status}); "
                              "this person is left out of this run, everybody else is done")
                    continue
                self.ids[username] = made["id"]

    def ensure_team(self) -> str | None:
        self.out(f"Team {self.team_name}")
        team = self.api.get(f"/teams/name/{self.team_name}", missing_ok=True) if self.signed_in else None
        if team is None:
            self.change(f"team {self.team_name}: create (by invitation only)")
            if not self.apply:
                for username in self.ids:
                    self.change(f"team {self.team_name}: add {username}")
                return None
            team = self.api.post("/teams", {"name": self.team_name, "display_name": self.team_display, "type": "I"})
        members = {m["user_id"] for m in self.api.pages(f"/teams/{team['id']}/members")}
        # In a team that existed before, the tools' account is a stranger. It joins, so that the
        # channels it creates do not end up with a member from outside the team.
        if self.me.get("id") and self.me["id"] not in members:
            self.change(f"team {self.team_name}: add {self.me['username']} (the tools' own account)")
            if self.apply:
                self.api.post(f"/teams/{team['id']}/members", {"team_id": team["id"], "user_id": self.me["id"]})
        for username, user_id in sorted(self.ids.items()):
            if user_id not in members:
                self.change(f"team {self.team_name}: add {username}")
                if self.apply:
                    self.api.post(f"/teams/{team['id']}/members", {"team_id": team["id"], "user_id": user_id})
        return team["id"]

    def ensure_channels(self, team_id: str | None) -> dict[str, str]:
        self.out("Channels")
        made: dict[str, str] = {}
        by_id = {user_id: name for name, user_id in self.ids.items()}
        for name, spec in self.channels().items():
            kind = PRIVATE if spec["private"] else PUBLIC
            channel = (self.api.get(f"/teams/{team_id}/channels/name/{name}?include_deleted=true", missing_ok=True) if team_id else None)
            wanted = [u for u in self.channel_members(spec) if u in self.ids]
            if channel is None:
                self.change(f"channel {name}: create ({'private' if spec['private'] else 'public'})")
                if not self.apply:
                    for username in wanted:
                        self.change(f"channel {name}: add {username}")
                    continue
                channel = self.api.post("/channels", {"team_id": team_id, "name": name, "type": kind,
                                                      "display_name": spec["display_name"], "purpose": spec["purpose"]})
            elif channel.get("delete_at"):
                self.warn(f"channel {name} is archived in Mattermost but is in the file")
                continue
            elif channel["type"] != kind:
                # Opening a private channel would show its history to everybody: never done here.
                self.warn(f"channel {name} is {'private' if channel['type'] == PRIVATE else 'public'} in Mattermost "
                          f"but {'private' if spec['private'] else 'public'} in the file; change it by hand")
            made[name] = channel["id"]
            members = {m["user_id"] for m in self.api.pages(f"/channels/{channel['id']}/members")}
            for username in wanted:
                if self.ids[username] not in members:
                    self.change(f"channel {name}: add {username}")
                    if self.apply:
                        self.api.post(f"/channels/{channel['id']}/members", {"user_id": self.ids[username]})
            if spec["private"]:
                tools = self.admin["username"]
                for user_id in sorted(members - {self.ids[u] for u in wanted}):
                    extra = by_id.get(user_id) or (self.api.get(f"/users/{user_id}", missing_ok=True) or {}).get("username", user_id)
                    if extra != tools:
                        self.warn(f"private channel {name}: {extra} is a member in Mattermost but not in the file")
        return made

    def ensure_webhooks(self, team_id: str | None, channels: dict[str, str]) -> None:
        """One incoming webhook per channel pipelines post to. The address is the secret."""
        posting = [name for name, spec in self.channels().items() if spec["post"]]
        if not posting:
            return
        self.out("Webhooks for release pipelines")
        # Where a pipeline job reaches Mattermost; not always where this tool reaches it.
        base = (self.chat.get("publish_url") or self.chat.get("url") or "http://localhost:8065").rstrip("/")
        existing = self.api.pages(f"/hooks/incoming?team_id={team_id}") if team_id else []
        ours = {h["channel_id"]: h for h in existing if h.get("display_name") == "GitLab" and h.get("channel_locked")}
        for name in posting:
            channel_id = channels.get(name)
            hook = ours.get(channel_id) if channel_id else None
            if hook is None:
                self.change(f"channel {name}: webhook for release pipelines")
                if not self.apply or not channel_id:
                    continue
                hook = self.api.post("/hooks/incoming", {"channel_id": channel_id, "display_name": "GitLab",
                                                         "description": "Release pipelines. Managed by MatrixLab.",
                                                         "channel_locked": True})
            self.hooks[name] = f"{base}/hooks/{hook['id']}"
        if not self.signed_in:
            return
        text = json.dumps(self.hooks, indent=2, sort_keys=True) + "\n"
        if read_secret(self.webhook_file) != text.strip():
            self.change(f"webhook addresses: write to {self.webhook_file} (root only)")
            if self.apply:
                write_secret(self.webhook_file, text)

    def run(self) -> None:
        self.sign_in()
        self.ensure_settings()
        self.ensure_accounts()
        team_id = self.ensure_team()
        channels = self.ensure_channels(team_id)
        self.ensure_webhooks(team_id, channels)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply", "account"])
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    apply = args.command != "plan"
    try:
        cfg = load_config(args.config)
        chat = cfg.get("chat") or {}
        structure = Structure(cfg, Api(chat.get("url", "http://localhost:8065")), Local(chat["run"] if "run" in chat else DEFAULT_RUN), apply)
        if args.command == "account":
            structure.sign_in()      # creates the tools' account if it is missing, and nothing else
        else:
            structure.run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (ChatError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print(f"\n{len(structure.changes)} {'changed' if apply else 'to change'}, {len(structure.warnings)} warning(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
