#!/usr/bin/env python3
"""Prove the chat structure by using Mattermost as the example people. LAB ONLY.

    sudo python3 mattermost/simulate.py --config gitlab/platform.example.yml

Signs in as a developer, a developer assigned to an isolated customer and a lead, and tries
what each should and should not be able to do: see their channels, write in them, and be
refused the private channels of a customer or a team they do not belong to, even when they
know the channel's name or its internal id. It also tries the doors nobody should get through:
registering an account, reading the pipelines' posting addresses, and using one channel's
posting address to write into another channel. Prints PASS or FAIL per scenario; exits 1 on
any failure.

It works through Mattermost's own API, the same door the apps use. To act as a person it
creates a personal access token for them (passwords are left alone) and removes it at the end;
personal access tokens are switched on for the run and put back as they were. The few messages
it writes carry "sim-<run>" and are deleted at the end.

Refuses to run unless the file says `simulation: {enabled: true}`.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402  (gitlab/configure.py: the shared loader)

_spec = importlib.util.spec_from_file_location("matrix_mattermost_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(structure)

REFUSED = {400, 401, 403, 404, 501}   # not allowed, not visible, or switched off
DONE = {200, 201}


def call(api, method: str, path: str, body=None):
    """(status, answer) instead of an exception: a refusal is a result here, not an error."""
    try:
        return 200, api.request(method, path, body)
    except structure.ApiError as exc:
        return exc.status, None


class View:
    """What one signed-in person can do."""

    def __init__(self, api, user_id: str, team_id: str):
        self.api, self.user_id, self.team_id = api, user_id, team_id

    def channels(self) -> set[str]:
        return {c["name"] for c in self.api.pages(f"/users/me/teams/{self.team_id}/channels")}

    def find(self, name: str) -> int:
        return call(self.api, "GET", f"/teams/{self.team_id}/channels/name/{name}")[0]

    def search(self, term: str) -> set[str]:
        status, found = call(self.api, "POST", f"/teams/{self.team_id}/channels/search", {"term": term})
        return {c["name"] for c in found or []}

    def read(self, channel_id: str) -> int:
        return call(self.api, "GET", f"/channels/{channel_id}/posts?per_page=1")[0]

    def join(self, channel_id: str) -> int:
        return self.add(channel_id, self.user_id)

    def add(self, channel_id: str, user_id: str) -> int:
        status, _ = call(self.api, "POST", f"/channels/{channel_id}/members", {"user_id": user_id})
        return 201 if status == 200 else status

    def post(self, channel_id: str, text: str) -> tuple[int, str | None]:
        status, made = call(self.api, "POST", "/posts", {"channel_id": channel_id, "message": text})
        return (201 if status == 200 else status), (made or {}).get("id")

    def addresses(self) -> int:
        return call(self.api, "GET", f"/hooks/incoming?team_id={self.team_id}")[0]


class Server:
    """The administrator's side: signing people in, looking up, and tidying up afterwards."""

    def __init__(self, cfg: dict):
        chat = cfg["chat"]
        self.cfg, self.url = cfg, chat.get("url", "http://localhost:8065")
        self.tool = structure.Structure(cfg, structure.Api(self.url), None, apply=False, out=lambda line: None)
        self.tool.sign_in()
        if not self.tool.signed_in:
            raise ConfigError("cannot sign in to Mattermost: run mattermost/configure.py apply first")
        self.api = self.tool.api
        team = self.api.get(f"/teams/name/{self.tool.team_name}", missing_ok=True)
        if not team:
            raise ConfigError("the team does not exist in Mattermost: run mattermost/configure.py apply first")
        self.team_id = team["id"]
        self.tokens: list[str] = []
        self.posts: list[str] = []
        self.added: list[tuple[str, str]] = []
        self.tokens_were_on = bool((self.api.get("/config").get("ServiceSettings") or {}).get("EnableUserAccessTokens"))
        if not self.tokens_were_on:
            self.api.put("/config/patch", {"ServiceSettings": {"EnableUserAccessTokens": True}})

    def user_id(self, username: str) -> str:
        found = self.api.get(f"/users/username/{username}", missing_ok=True)
        if not found:
            raise ConfigError(f"{username} has no Mattermost account: run mattermost/configure.py apply first")
        return found["id"]

    def sign_in(self, username: str) -> View:
        user_id = self.user_id(username)
        made = self.api.post(f"/users/{user_id}/tokens", {"description": "MatrixLab simulation"})
        self.tokens.append(made["id"])
        return View(structure.Api(self.url, made["token"]), user_id, self.team_id)

    def channel_id(self, name: str) -> str:
        found = self.api.get(f"/teams/{self.team_id}/channels/name/{name}", missing_ok=True)
        if not found:
            raise ConfigError(f"the channel {name} does not exist: run mattermost/configure.py apply first")
        return found["id"]

    def holds(self, channel: str, text: str) -> bool:
        posts = self.api.get(f"/channels/{self.channel_id(channel)}/posts?per_page=200")
        return any(text in (p.get("message") or "") for p in (posts.get("posts") or {}).values())

    def hook_post(self, channel: str, payload: dict) -> int:
        """Use the posting address of one channel, as a pipeline would. Never shows the address."""
        addresses = json.loads(Path(self.tool.webhook_file).read_text())
        hook = addresses[channel].rsplit("/hooks/", 1)[1]
        req = urllib.request.Request(f"{self.url.rstrip('/')}/hooks/{hook}", data=json.dumps(payload).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def register(self, name: str) -> int:
        """Try to make an account without being signed in, as a stranger would."""
        status, made = call(structure.Api(self.url), "POST", "/users",
                            {"username": name, "email": f"{name}@example.invalid", "password": structure.strong_password()})
        if status in DONE and made:      # it should not have worked: do not leave the account behind
            call(self.api, "DELETE", f"/users/{made['id']}")
        return 201 if status == 200 else status

    def reported(self) -> list[str]:
        """What the structure tool's preview warns about right now."""
        tool = structure.Structure(self.cfg, self.api, None, apply=False, out=lambda line: None)
        tool.signed_in = True
        tool.ensure_accounts()
        tool.ensure_channels(self.team_id)
        return tool.warnings

    def close(self) -> None:
        for channel_id, user_id in self.added:
            call(self.api, "DELETE", f"/channels/{channel_id}/members/{user_id}")
        for post_id in self.posts:
            call(self.api, "DELETE", f"/posts/{post_id}")
        for token_id in self.tokens:
            call(self.api, "POST", "/users/tokens/revoke", {"token_id": token_id})
        if not self.tokens_were_on:
            call(self.api, "PUT", "/config/patch", {"ServiceSettings": {"EnableUserAccessTokens": False}})


class Simulation:
    def __init__(self, cfg: dict, server, out=print, run_id: str | None = None):
        self.cfg, self.server, self.out = cfg, server, out
        self.run_id = run_id or time.strftime("%H%M%S")
        self.results: list[tuple[str, str, str, str, bool]] = []
        self.tool = structure.Structure(cfg, None, None, apply=False, out=lambda line: None)
        isolated = self.tool.isolated()
        if not isolated:
            raise ConfigError("the simulation needs one isolated customer with a member")
        self.customer = sorted(isolated)[0]
        prefix = (cfg["chat"].get("customer_channels") or {}).get("prefix", "cust-")
        self.secret = prefix + self.customer                      # the isolated customer's channel
        wanted = self.tool.channels()
        inside = set(self.tool.channel_members(wanted[self.secret]))
        everyone = self.tool.everyone()
        self.insider = self.tool.mm_user(isolated[self.customer][0])
        outsiders = [u for u in everyone if u not in inside]
        if not outsiders:
            raise ConfigError(f"nobody is outside {self.secret}; the simulation needs someone who is")
        self.outsider = outsiders[0]
        self.wanted = wanted
        restricted = [n for n, s in wanted.items() if s["private"] and n != self.secret
                      and self.outsider not in self.tool.channel_members(s)]
        self.team_only = restricted[0] if restricted else None    # e.g. the leads' platform channel
        self.lead = next((u for u in everyone if self.team_only
                          and u in self.tool.channel_members(wanted[self.team_only])), None)
        # Someone from a team that has no place in GitLab (a project manager), outside the secret if possible.
        teams = cfg["teams"]
        managers = [self.tool.mm_user(u) for team in cfg["chat"].get("teams") or []
                    if (teams.get(team) or {}).get("gitlab") is False for u in (teams.get(team) or {}).get("members") or []]
        self.manager = next((u for u in managers if u not in inside), managers[0] if managers else None)
        self.posting = next((n for n, s in wanted.items() if s["post"] and not s["private"]), None)

    def record(self, sid: str, text: str, expected: str, observed: str, ok: bool) -> None:
        self.results.append((sid, text, expected, observed, ok))
        self.out(f"  {'PASS' if ok else 'FAIL'}  {sid}  {text}\n        expected: {expected}; observed: {observed}")

    def describe(self, status: int) -> str:
        return f"{'refused' if status in REFUSED else 'allowed' if status in DONE else 'unexpected'} (HTTP {status})"

    def refused(self, sid: str, text: str, status: int) -> None:
        self.record(sid, text, "refused", self.describe(status), status in REFUSED)

    def allowed(self, sid: str, text: str, status: int) -> None:
        self.record(sid, text, "allowed", self.describe(status), status in DONE)

    def member_of(self, user: str) -> set[str]:
        return {name for name, spec in self.wanted.items() if user in self.tool.channel_members(spec)}

    def run(self) -> int:
        s, mark = self.server, f"sim-{self.run_id}"
        out, ins = self.outsider, self.insider
        self.out(f"Chat  ({out}: not on the team of {self.customer};  {ins}: on it)")
        them, us = s.sign_in(out), s.sign_in(ins)
        secret_id = s.channel_id(self.secret)

        def post(view, channel: str, text: str) -> int:
            status, post_id = view.post(s.channel_id(channel), text)
            if post_id:
                s.posts.append(post_id)
            return status

        # -- everybody finds their own channels, and nothing else
        for sid, user, view in (("C1", out, them), ("C2", ins, us)):
            expected, seen = self.member_of(user), view.channels() & set(self.wanted)
            self.record(sid, f"{user} is in the channels the file gives them, and only those",
                        ", ".join(sorted(expected)), ", ".join(sorted(seen)), seen == expected)
        shared = sorted(n for n in self.member_of(out) if not self.wanted[n]["private"])[0]
        self.allowed("C3", f"{out} writes in {shared}", post(them, shared, f"{mark} hello from {out}"))
        self.allowed("C4", f"{ins} writes in {self.secret}", post(us, self.secret, f"{mark} hello from {ins}"))

        # -- the isolated customer's channel does not exist for an outsider
        self.refused("C5", f"{out} asks for {self.secret} by its name", them.find(self.secret))
        found = them.search(self.secret[:-2]) & {self.secret}
        self.record("C6", f"{out} searches for {self.secret[:-2]}...", "not listed",
                    "LISTED" if found else "not listed", not found)
        self.refused("C7", f"{out} reads {self.secret} by its internal id", them.read(secret_id))
        self.refused("C8", f"{out} joins {self.secret}", them.join(secret_id))
        self.refused("C9", f"{out} writes in {self.secret}", post(them, self.secret, f"{mark} should not arrive"))

        # -- a channel for one team only
        if self.team_only and self.lead:
            lead = s.sign_in(self.lead)
            self.refused("C10", f"{out} reads {self.team_only}", them.read(s.channel_id(self.team_only)))
            self.allowed("C11", f"{self.lead} writes in {self.team_only}", post(lead, self.team_only, f"{mark} hello from {self.lead}"))
        else:
            self.out("        (no channel restricted to one team in this file; C10 and C11 skipped)")

        # -- doors nobody should get through
        self.refused("C12", "a stranger registers an account for themselves", s.register(f"sim{self.run_id}"))
        self.refused("C13", f"{out} reads the pipelines' posting addresses", them.addresses())
        if self.posting:
            text = f"{mark} aimed at {self.secret}"
            status = s.hook_post(self.posting, {"text": text, "channel": self.secret})
            leaked = s.holds(self.secret, text)
            if s.holds(self.posting, text):          # it stayed in its own channel: tidy that up
                posts = s.api.get(f"/channels/{s.channel_id(self.posting)}/posts?per_page=50")
                s.posts += [p["id"] for p in posts["posts"].values() if text in (p.get("message") or "")]
            self.record("C14", f"the posting address of {self.posting} is used to write into {self.secret}",
                        f"nothing arrives in {self.secret}",
                        f"ARRIVED in {self.secret}" if leaked else f"nothing arrived (HTTP {status})", not leaked)

        # -- what this edition cannot forbid is at least seen
        status = us.add(secret_id, s.user_id(out))
        if status in DONE:
            s.added.append((secret_id, s.user_id(out)))
            warned = any(self.secret in w and out in w for w in s.reported())
            self.record("C15", f"{ins}, a member, adds {out} to {self.secret}: the edition allows it, so the "
                               "structure tool must report it", "reported", "reported" if warned else "NOT REPORTED", warned)
        else:
            self.record("C15", f"{ins}, a member, adds {out} to {self.secret}", "refused or reported",
                        self.describe(status), status in REFUSED)

        # -- chat is also for people who have no GitLab account
        if self.manager:
            expected, seen = self.member_of(self.manager), s.sign_in(self.manager).channels() & set(self.wanted)
            self.record("C16", f"{self.manager}, who has no GitLab account, is in the channels the file gives them, "
                               "and only those", ", ".join(sorted(expected)), ", ".join(sorted(seen)), seen == expected)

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
            raise ConfigError("simulation.enabled is not true in this file. The simulation writes test "
                              "messages and is meant for a lab; it will not run against this configuration.")
        if not cfg.get("chat"):
            raise ConfigError("the file has no `chat` section")
        server = Server(cfg)
        return Simulation(cfg, server).run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (structure.ChatError, FileNotFoundError, urllib.error.URLError) as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        if server is not None:
            server.close()


if __name__ == "__main__":
    sys.exit(main())
