#!/usr/bin/env python3
"""Prove the Nextcloud documentation structure by using it as the example people. LAB ONLY.

    sudo python3 nextcloud/simulate.py --config gitlab/platform.example.yml

Signs in to Nextcloud as a developer, a lead, a release manager, a security reviewer and a
developer assigned to an isolated customer, and tries what each should and should not be able
to do: see the areas, read, write where their team owns the area, be refused elsewhere, and
see or not see the isolated customer. Prints PASS or FAIL per scenario; exits 1 on any failure.

It works through the same door a person's computer uses (WebDAV), so it tests what people
actually experience, not what the configuration says. To sign in, it REPLACES THE PASSWORDS of
the example accounts it uses with random ones (held in memory, never printed, and replaced
again at the end). To sign in by hand afterwards, set a password again:
occ user:resetpassword <name>. It writes and removes a few small files named sim-<run>.txt.

Refuses to run unless the file says `simulation: {enabled: true}`.
"""
from __future__ import annotations

import argparse
import base64
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402  (gitlab/configure.py: the shared loader)
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("matrix_nextcloud_configure", Path(__file__).resolve().parent / "configure.py")
structure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(structure)

REFUSED = {403, 404}      # not allowed, or not even visible
FOUND = {200, 201, 204, 207}


class Dav:
    """One person's view of Nextcloud's files."""

    def __init__(self, url: str, user: str, password: str):
        self.base = f"{url.rstrip('/')}/remote.php/dav/files/{urllib.parse.quote(user)}/"
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def request(self, method: str, path: str, body: bytes | None = None, depth: str | None = None) -> tuple[int, str]:
        req = urllib.request.Request(self.base + urllib.parse.quote(path), data=body, method=method)
        req.add_header("Authorization", self.auth)
        if depth is not None:
            req.add_header("Depth", depth)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read().decode(errors="replace")
        except urllib.error.HTTPError as exc:
            return exc.code, ""

    def see(self, path: str) -> int:
        return self.request("PROPFIND", path, depth="0")[0]

    def listing(self, path: str) -> list[str]:
        status, body = self.request("PROPFIND", path, depth="1")
        if status != 207:
            return []
        prefix = urllib.parse.urlparse(self.base).path + urllib.parse.quote(path).rstrip("/") + "/"
        names = []
        for chunk in body.split("href>")[1::2]:
            href = chunk.split("<")[0]
            if href.startswith(prefix) and href != prefix:
                names.append(urllib.parse.unquote(href[len(prefix):].strip("/")))
        return names

    def write(self, path: str) -> int:
        return self.request("PUT", path, body=b"written by nextcloud/simulate.py\n")[0]

    def remove(self, path: str) -> int:
        return self.request("DELETE", path)[0]


class Simulation:
    def __init__(self, cfg: dict, sign_in, out=print, run_id: str | None = None):
        self.cfg, self.sign_in, self.out = cfg, sign_in, out
        self.run_id = run_id or time.strftime("%m%d%H%M")
        self.results: list[tuple[str, str, str, str, bool]] = []
        doc = cfg.get("documents") or {}
        self.root = doc.get("folder", "Engineering")
        self.areas = doc.get("areas") or {}
        teams = cfg["teams"]
        names = doc.get("usernames") or {}
        cast = (cfg.get("simulation") or {}).get("cast") or {}

        def first(team: str) -> str:
            members = (teams.get(team) or {}).get("members") or []
            if not members:
                raise ConfigError(f"simulation: team '{team}' has no members; set simulation.cast")
            return names.get(members[0], members[0])

        self.developer = cast.get("developer") or first("developers")
        self.lead = cast.get("lead") or first("leads")
        self.release_manager = cast.get("release_manager") or first("release-managers")
        self.security = cast.get("security") or first("security")
        # People in a team that has no place in GitLab (project managers): documents are for them too.
        self.outside_gitlab = [names.get(u, u) for team in doc.get("teams") or []
                               if (teams.get(team) or {}).get("gitlab") is False
                               for u in (teams.get(team) or {}).get("members") or []]
        self.written: list[tuple[str, str]] = []

    # ------------------------------------------------------------ recording

    def record(self, sid: str, text: str, expected: str, observed: str, ok: bool) -> None:
        self.results.append((sid, text, expected, observed, ok))
        self.out(f"  {'PASS' if ok else 'FAIL'}  {sid}  {text}\n        expected: {expected}; observed: {observed}")

    def describe(self, status: int) -> str:
        if status == 401:
            return "COULD NOT SIGN IN (HTTP 401)"
        return f"{'refused' if status in REFUSED else 'allowed' if status in FOUND else 'unexpected'} (HTTP {status})"

    def may(self, sid: str, user: str, verb: str, path: str, allowed: bool, why: str = "") -> None:
        dav, full = self.sign_in(user), f"{self.root}/{path}"
        if verb == "see":
            status = dav.see(full)
        elif verb == "remove":
            status = dav.remove(full)
        else:
            full = f"{full}/sim-{self.run_id}-{sid}.txt"
            status = dav.write(full)
            if status in FOUND:
                self.written.append((user, full))
        ok = (status in FOUND) if allowed else (status in REFUSED)
        self.record(sid, f"{user} {verb}s {'in ' if verb == 'write' else ''}{self.root}/{path}{' ' + why if why else ''}",
                    "allowed" if allowed else "refused", self.describe(status), ok)

    # ------------------------------------------------------------ scenarios

    def owners(self, area: str) -> list[str] | str:
        return (self.areas.get(area) or {}).get("edit", [])

    def run(self) -> int:
        dev, lead, rm, sec = self.developer, self.lead, self.release_manager, self.security
        self.out(f"Simulation run {self.run_id} in the Team folder {self.root} as {dev} (developer), {lead} (lead), "
                 f"{rm} (release manager), {sec} (security)")
        try:
            self.out("\nEverybody reads; the owners of an area write")
            seen = sorted(self.sign_in(dev).listing(self.root))
            self.record("D1", f"{dev} opens {self.root} and sees every area", ", ".join(sorted(self.areas)),
                        ", ".join(seen) or "nothing", seen == sorted(self.areas))
            self.may("D2", dev, "see", "Policies/Readme.md", True)
            self.may("D3", dev, "write", "Policies", False, "(owned by leads)")
            self.may("D4", lead, "write", "Policies", True)
            self.may("D5", dev, "remove", "Handbook/Readme.md", False)
            self.may("D6", dev, "write", "Projects", True, "(everyone works there)")
            self.may("D7", sec, "write", "Support", True, "(everyone works there)")

            product = sorted(self.cfg.get("products") or {})[:1]
            if product:
                lines = (self.cfg["products"][product[0]] or {}).get("supported_releases") or []
                where = f"Products/{product[0]}" + (f"/v{lines[0]}" if lines else "")
                self.out("\nWhat is published with a release")
                self.may("D8", dev, "see", where, True)
                self.may("D9", dev, "write", where, False)
                self.may("D10", rm, "write", where, True, "(release managers publish)")

            customers = self.cfg.get("customers") or {}
            names = (self.cfg.get("documents") or {}).get("usernames") or {}
            developers = [names.get(u, u) for u in (self.cfg["teams"].get("developers") or {}).get("members") or []]
            opened = sorted(c for c, e in customers.items() if not (e or {}).get("isolated"))[:1]
            closed = sorted(c for c, e in customers.items() if (e or {}).get("isolated") and (e or {}).get("members"))[:1]
            if opened:
                self.out("\nCustomers")
                self.may("D11", dev, "see", f"Customers/{opened[0]}/Profile", True)
                self.may("D12", dev, "write", f"Customers/{opened[0]}/Profile", False, "(leads and release managers write)")
            if closed:
                members = [names.get(u, u) for u in customers[closed[0]]["members"]]
                outsiders = [u for u in developers if u not in members]
                path = f"Customers/{closed[0]}"
                if outsiders:
                    self.may("D13", outsiders[0], "see", path, False, "(isolated; not assigned)")
                    listed = self.sign_in(outsiders[0]).listing(f"{self.root}/Customers")
                    self.record("D14", f"{outsiders[0]}'s list of customers does not mention {closed[0]}", "not listed",
                                "LISTED" if closed[0] in listed else "not listed", closed[0] not in listed)
                self.may("D15", members[0], "see", f"{path}/Profile", True, "(assigned)")
                self.may("D16", members[0], "write", f"{path}/Profile", False)
                self.may("D17", lead, "write", f"{path}/Profile", True, "(leads see every customer)")
                self.may("D18", sec, "see", f"{path}/Profile", True, "(security reviews every customer)")
                self.may("D19", sec, "write", f"{path}/Profile", False)
            if self.outside_gitlab:
                self.out("\nPeople without a GitLab account (project managers)")
                closed_members = [names.get(u, u) for u in customers[closed[0]]["members"]] if closed else []
                unassigned = [u for u in self.outside_gitlab if u not in closed_members]
                assigned = [u for u in self.outside_gitlab if u in closed_members]
                anyone = (unassigned or assigned)[0]
                if "Projects" in self.areas:
                    self.may("D20", anyone, "write", "Projects", True, "(project work is kept there)")
                if opened:
                    self.may("D21", anyone, "see", f"Customers/{opened[0]}/Profile", True)
                if closed and unassigned:
                    self.may("D22", unassigned[0], "see", f"Customers/{closed[0]}", False, "(isolated; not assigned)")
                if closed and assigned:
                    self.may("D23", assigned[0], "see", f"Customers/{closed[0]}/Profile", True, "(assigned)")
        finally:
            for user, path in self.written:
                self.sign_in(user).remove(path)
        failed = [r for r in self.results if not r[4]]
        self.out(f"\n{len(self.results) - len(failed)} of {len(self.results)} scenarios went as the structure says.")
        self.out("The example accounts used now have random passwords; set one again to sign in by hand.")
        for sid, text, expected, observed, _ in failed:
            self.out(f"  FAIL  {sid}  {text}: expected {expected}, observed {observed}")
        return 1 if failed else 0


class Passwords:
    """Signs in as the example accounts by giving each a fresh random password, through occ.

    Nextcloud will not create an app password without the account's own password, so the
    simulation replaces it. The new password is held in memory, never printed, and replaced
    once more when the run ends, so nothing that was used stays valid.
    """

    def __init__(self, occ, url: str, make_dav=Dav):
        self.occ, self.url, self.make_dav = occ, url, make_dav
        self.views: dict[str, object] = {}

    def reset(self, user: str) -> str:
        password = secrets.token_urlsafe(24)
        self.occ.occ("user:resetpassword", "--password-from-env", user, env={"NC_PASS": password, "OC_PASS": password})
        return password

    def __call__(self, user: str):
        if user not in self.views:
            self.views[user] = self.make_dav(self.url, user, self.reset(user))
        return self.views[user]

    def close(self) -> None:
        for user in self.views:
            try:
                self.reset(user)
            except structure.OccError:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        if not (cfg.get("simulation") or {}).get("enabled"):
            raise ConfigError("simulation.enabled is not true in this file. The simulation writes test files "
                              "and is meant for a lab; it will not run against this configuration.")
        doc = cfg.get("documents") or {}
        if not doc.get("url"):
            raise ConfigError("documents.url is missing: the address Nextcloud answers on, from this machine")
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    people = Passwords(structure.Occ(doc.get("run") or structure.DEFAULT_RUN), doc["url"])
    try:
        return Simulation(cfg, people).run()
    except (ConfigError, structure.OccError, urllib.error.URLError) as exc:
        print(f"\nThe simulation stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        people.close()


if __name__ == "__main__":
    sys.exit(main())
