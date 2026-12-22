#!/usr/bin/env python3
"""Set up the documentation structure in Nextcloud from the platform file.

    sudo python3 nextcloud/configure.py plan  --config gitlab/platform.example.yml
    sudo python3 nextcloud/configure.py apply --config gitlab/platform.example.yml
    sudo python3 nextcloud/configure.py apply --config <file> --replace "Handbook/GitLab manual.md"

It reads the same file as the GitLab tools, so a team, a product or a customer has one name
in both systems. From the `documents` section and the teams, products and customers it makes:

  - one Nextcloud group per team (and per isolated customer), with the team's members;
  - one Team folder (the "Team folders" app, formerly Group folders) that those groups see;
  - the areas inside it (Handbook, Policies, Products, Customers, ...), a folder per product
    with one per release line, and a folder per customer;
  - who may change what: everybody reads, the teams named under `edit` write; an isolated
    customer's folder is hidden from the default team, as its repository is in GitLab.

Run it on the machine where Nextcloud runs. It works through Nextcloud's own `occ` command
(see `documents.run`), so it needs no Nextcloud password. It never deletes a folder, a file,
a group or an account.

A document that already exists is left as it is, because people may have edited it in
Nextcloud. When its wording is no longer the repository's, the run says so and counts it (a
missing last line break, other line endings or spaces at the end of a line are not a
difference: Nextcloud's own editor makes those). It is
replaced only when you name it with `--replace` (the path below the Team folder, as the run
prints it; the option may be given several times). What stood in Nextcloud is then gone:
look at the document there first if somebody may have edited it.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gitlab"))
from configure import ConfigError, load_config  # noqa: E402

DEFAULT_RUN = ["docker", "exec", "-i", "-e", "NC_PASS", "-e", "OC_PASS", "-u", "www-data", "nextcloud-app-1"]
BITS = {"read": 1, "write": 2, "create": 4, "delete": 8, "share": 16}
READ_ONLY = {"read": True, "write": False, "create": False, "delete": False, "share": False}
EDIT = {"read": True, "write": True, "create": True, "delete": True}
HIDDEN = {"read": False, "write": False, "create": False, "delete": False, "share": False}
VISIBLE = {"read": True}
DELIVER = {"read": True, "write": True, "create": True}


class OccError(Exception):
    pass


class Occ:
    """Runs commands where Nextcloud lives. `run` is the prefix that gets you there."""

    def __init__(self, run: list[str]):
        self.run = list(run)

    def call(self, args: list[str], stdin: str | None = None, env: dict | None = None, check: bool = True) -> str:
        done = subprocess.run(self.run + args, capture_output=True, text=True, env={**os.environ, **(env or {})},
                              **({"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}))
        if check and done.returncode:
            raise OccError(f"{' '.join(args[:4])} failed: {(done.stderr or done.stdout).strip()[-300:]}")
        return done.stdout if done.returncode == 0 else ""

    def exists(self, path: str) -> bool:
        return subprocess.run(self.run + ["test", "-e", path], capture_output=True,
                              stdin=subprocess.DEVNULL).returncode == 0

    def setting(self, name: str) -> str | None:
        """A system setting; None when it has never been set."""
        done = subprocess.run(self.run + ["php", "occ", "config:system:get", name], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        return done.stdout.strip() if done.returncode == 0 else None

    def occ(self, *args: str, env: dict | None = None) -> str:
        return self.call(["php", "occ", "--no-interaction", *args], env=env)

    def json(self, *args: str):
        out = self.occ(*args, "--output=json")
        start = min((i for i in (out.find("{"), out.find("[")) if i >= 0), default=-1)
        if start < 0:
            raise OccError(f"{args[0]} did not answer with JSON: {out.strip()[:200]}")
        return json.loads(out[start:])


NAME_KEYS = ("mount_point", "mountPoint", "mount_name", "name")


def folder_name(folder: dict) -> str:
    return str(next(folder[key] for key in NAME_KEYS if key in folder)).strip("/")


def same_wording(a: str, b: str) -> bool:
    """Two texts say the same. Nextcloud's editor drops the last line break when it saves, and
    editors differ over line endings and spaces at the end of a line; none of that is a change
    somebody made to a document."""
    def tidy(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).rstrip()
    return tidy(a) == tidy(b)


def rule_text(rule: dict[str, bool]) -> str:
    return " ".join(("+" if allow else "-") + name for name, allow in rule.items())


def decode_rule(entry: dict) -> dict[str, bool]:
    """A stored rule ({"mask": .., "permissions": ..}) as {"read": True, "write": False, ...}."""
    mask, allowed = int(entry.get("mask", 0)), int(entry.get("permissions", 0))
    return {name: bool(allowed & bit) for name, bit in BITS.items() if mask & bit}


class Structure:
    def __init__(self, cfg: dict, occ, apply: bool, out=print, readme_dir: Path | None = None,
                 replace: list[str] | None = None):
        self.cfg, self.occ, self.apply, self.out = cfg, occ, apply, out
        self.changes: list[str] = []
        self.warnings: list[str] = []
        self.differing: list[str] = []           # documents whose text is no longer the repository's, left alone
        self.replace = {str(name).strip("/") for name in replace or []}
        self.replaced: set[str] = set()
        self.doc = cfg.get("documents") or {}
        if not self.doc:
            raise ConfigError("the file has no `documents` section; see gitlab/platform.example.yml")
        self.folder_name = self.doc.get("folder", "Engineering")
        self.teams = list(self.doc.get("teams") or [])
        self.areas = self.doc.get("areas") or {}
        self.usernames = self.doc.get("usernames") or {}
        self.readme_dir = readme_dir or Path(__file__).resolve().parent / "readme"
        self.content_dir = Path(__file__).resolve().parent / "content"
        self.publish = self.doc.get("publish") or None
        self.publish_group = (self.publish or {}).get("group", "publishers")
        self.planned_accounts: set[str] = set()
        errors = [f"documents.teams: no such team {t!r}" for t in self.teams if t not in cfg["teams"]]
        for area, spec in self.areas.items():
            edit = (spec or {}).get("edit", [])
            if edit != "all":
                errors += [f"documents.areas.{area}.edit: {t!r} is not in documents.teams" for t in edit if t not in self.teams]
        if not self.teams:
            errors.append("documents.teams: name at least one team")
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

    def nc_user(self, username: str) -> str:
        return self.usernames.get(username, username)

    def isolated(self) -> dict[str, list[str]]:
        return {name: list((entry or {}).get("members") or [])
                for name, entry in sorted((self.cfg.get("customers") or {}).items()) if (entry or {}).get("isolated")}

    def groups(self) -> dict[str, list[str]]:
        """Nextcloud group -> members. Teams keep their GitLab name; so do isolated customers' teams."""
        wanted = {team: [self.nc_user(u) for u in (self.cfg["teams"][team] or {}).get("members") or []]
                  for team in self.teams}
        for customer, members in self.isolated().items():
            wanted[customer] = [self.nc_user(u) for u in members]
        if self.publish:
            wanted[self.publish_group] = [self.publish["user"]]
        return wanted

    def folders(self) -> list[str]:
        paths = []
        for area in self.areas:
            paths.append(area)
            if area == self.doc.get("products_area", "Products"):
                for product, spec in sorted((self.cfg.get("products") or {}).items()):
                    paths.append(f"{area}/{product}")
                    paths += [f"{area}/{product}/{sub}" for sub in self.doc.get("product_folders") or []]
                    paths += [f"{area}/{product}/v{line}" for line in (spec or {}).get("supported_releases") or []]
            if area == self.doc.get("customers_area", "Customers"):
                for customer in sorted(self.cfg.get("customers") or {}):
                    paths.append(f"{area}/{customer}")
                    paths += [f"{area}/{customer}/{sub}" for sub in self.doc.get("customer_folders") or []]
        return paths

    def rules(self) -> dict[tuple[str, str], dict[str, bool]]:
        """(path, group) -> rule. Every group can do everything unless a rule says otherwise.

        Nextcloud combines the rules of all of a person's groups at one folder, and there an allow
        wins over a deny. A group WITHOUT a rule at that folder says nothing, so it cannot win:
        a lead who is also a release manager would be read-only wherever release managers are.
        So wherever some team is restricted, the teams that keep their rights get them spelled
        out (EDIT), and "a person in two teams gets the more generous of the two" holds.
        """
        wanted: dict[tuple[str, str], dict[str, bool]] = {}
        isolated = self.isolated()
        everyone = self.teams + list(isolated)
        products_area = self.doc.get("products_area", "Products")
        customers_area = self.doc.get("customers_area", "Customers")
        for area, spec in self.areas.items():
            edit = (spec or {}).get("edit", [])
            for group in everyone:
                if edit != "all":
                    wanted[(area, group)] = dict(EDIT if group in edit else READ_ONLY)
            # The release pipeline's account writes under Products and nowhere else at this level.
            if self.publish and area != products_area:
                wanted[(area, self.publish_group)] = dict(READ_ONLY)
        if self.publish and customers_area in self.areas and "Deliverables" in (self.doc.get("customer_folders") or []):
            for customer in sorted(self.cfg.get("customers") or {}):
                wanted[(f"{customers_area}/{customer}/Deliverables", self.publish_group)] = dict(DELIVER)
        if customers_area in self.areas:
            # Who sees every customer: the teams GitLab invites into the customers group.
            sees_all = set((self.cfg.get("access") or {}).get("customers") or {})
            edit = (self.areas[customers_area] or {}).get("edit", [])
            for customer in isolated:
                path = f"{customers_area}/{customer}"
                for group in everyone:
                    if group == customer:
                        wanted[(path, group)] = dict(VISIBLE)
                    elif group not in sees_all:
                        wanted[(path, group)] = dict(HIDDEN)
                    else:
                        # Said again here, so that it wins over a HIDDEN from another team of the same person.
                        wanted[(path, group)] = dict(EDIT if edit == "all" or group in edit else READ_ONLY)
        return wanted

    # ------------------------------------------------------------ doing it

    def ensure_settings(self) -> None:
        """New accounts start empty instead of with Nextcloud's sample files."""
        if not self.doc.get("empty_home_for_new_accounts"):
            return
        self.out("Settings")
        current = self.occ.setting("skeletondirectory")
        if current != "":
            self.change("new accounts start with an empty home (no sample files)")
            if self.apply:
                self.occ.occ("config:system:set", "skeletondirectory", "--value=")

    def ensure_publisher(self) -> None:
        """The account release pipelines write with, and its app password in a root-only file."""
        if not self.publish:
            return
        self.out("Release pipeline account")
        user, token_file = self.publish["user"], Path(self.publish["token_file"])
        exists = user in set(self.occ.json("user:list"))
        if exists and token_file.exists() and token_file.stat().st_size:
            return
        self.change(f"account {user}: {'new app password' if exists else 'create'}, kept in {token_file} (root only)")
        self.planned_accounts.add(user)
        if not self.apply:
            return
        password = secrets.token_urlsafe(24)
        env = {"NC_PASS": password, "OC_PASS": password}
        if exists:
            self.occ.occ("user:resetpassword", "--password-from-env", user, env=env)
        else:
            self.occ.occ("user:add", "--password-from-env", "--display-name=Release pipeline", user, env=env)
        answer = [line.strip() for line in self.occ.occ("user:auth-tokens:add", "--password-from-env", user, env=env).splitlines()
                  if line.strip()]
        if not answer:
            raise OccError(f"Nextcloud returned no app password for {user}")
        token_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        token_file.touch(mode=0o600, exist_ok=True)
        token_file.chmod(0o600)
        token_file.write_text(answer[-1] + "\n")

    def ensure_groups(self) -> None:
        self.out("Groups and members")
        have = self.occ.json("group:list")
        users = set(self.occ.json("user:list")) | self.planned_accounts  # a preview has not created them yet
        managed = {u["username"]: u for u in self.cfg.get("users") or []}
        for group, members in self.groups().items():
            if group not in have:
                self.change(f"group {group}: create")
                if self.apply:
                    self.occ.occ("group:add", group)
            for member in members:
                if member not in users:
                    source = next((u for name, u in managed.items() if self.nc_user(name) == member), None)
                    if source is None:
                        self.warn(f"group {group}: {member} has no Nextcloud account and is not under `users`; skipped")
                        continue
                    self.change(f"account {member}: create (random password; set one in Nextcloud or reset it)")
                    if self.apply:
                        password = secrets.token_urlsafe(24)
                        self.occ.occ("user:add", "--password-from-env", f"--display-name={source['name']}",
                                     f"--email={source['email']}", member,
                                     env={"NC_PASS": password, "OC_PASS": password})
                    users.add(member)
                if member not in (have.get(group) or []):
                    self.change(f"group {group}: add {member}")
                    if self.apply:
                        self.occ.occ("group:adduser", group, member)
            for extra in sorted(set(have.get(group) or []) - set(members)):
                self.warn(f"group {group}: {extra} is a member in Nextcloud but not in the file")

    def ensure_folder(self) -> int | None:
        self.out(f"Team folder {self.folder_name}")
        folders = self.occ.json("groupfolders:list")
        folders = list(folders.values()) if isinstance(folders, dict) else folders
        # The app has named this field differently over its versions. Refuse to guess: creating
        # a second folder with the same name because the first was not recognised would be worse.
        unreadable = [f for f in folders if not any(key in f for key in NAME_KEYS)]
        if unreadable:
            raise OccError("cannot tell the names of the existing Team folders; the app reports the fields "
                           + ", ".join(sorted(unreadable[0])))
        found = next((f for f in folders if folder_name(f) == self.folder_name), None)
        if found is None:
            self.change(f"team folder {self.folder_name}: create")
            if not self.apply:
                return None
            created = self.occ.occ("groupfolders:create", self.folder_name).strip().split()
            folder_id, found = int(created[-1]), {"groups": {}, "acl": False}
        else:
            folder_id = int(found["id"])
        current = found.get("groups") or {}
        for group in self.groups():
            if group not in current:
                self.change(f"team folder {self.folder_name}: give group {group} access")
                if self.apply:
                    self.occ.occ("groupfolders:group", str(folder_id), group, "write", "delete")
        for extra in sorted(set(current) - set(self.groups())):
            self.warn(f"team folder {self.folder_name}: group {extra} has access but is not in the file")
        if not found.get("acl"):
            self.change(f"team folder {self.folder_name}: switch on advanced permissions")
            if self.apply:
                self.occ.occ("groupfolders:permissions", str(folder_id), "--enable")
        return folder_id

    def storage(self, folder_id: int) -> str:
        data = self.occ.occ("config:system:get", "datadirectory").strip()
        base = f"{data}/__groupfolders/{folder_id}"
        # Newer versions of the app keep the files in a "files" subfolder.
        return f"{base}/files" if self.occ.exists(f"{base}/files") else base

    def ensure_tree(self, folder_id: int | None) -> None:
        self.out("Folders")
        root = self.storage(folder_id) if folder_id is not None else None
        touched = False
        for path in self.folders():
            if root is None or not self.occ.exists(f"{root}/{path}"):
                self.change(f"folder {self.folder_name}/{path}: create")
                if self.apply:
                    self.occ.call(["mkdir", "-p", f"{root}/{path}"])
                    touched = True
        documents = []
        for area in self.areas if self.doc.get("readme_files", True) else []:
            source = self.readme_dir / f"{area}.md"
            if source.exists():
                documents.append((source, f"{area}/Readme.md", " (what this area is for)"))
        documents += [(source, target, "") for source, target in self.content()]
        for source, target, what in documents:
            text = source.read_text()
            if root is None or not self.occ.exists(f"{root}/{target}"):
                self.replaced.add(target)        # asked to replace what is not there yet: adding it does that
                self.change(f"file {self.folder_name}/{target}: add{what}")
                if self.apply:
                    self.occ.call(["mkdir", "-p", f"{root}/{target.rsplit('/', 1)[0]}"])
                    self.occ.call(["sh", "-c", 'cat > "$0"', f"{root}/{target}"], stdin=text)
                    touched = True
                continue
            if same_wording(self.occ.call(["cat", f"{root}/{target}"]), text):
                self.replaced.add(target)
                continue
            if target in self.replace:
                self.replaced.add(target)
                self.change(f"file {self.folder_name}/{target}: replace with the repository's text (--replace)")
                if self.apply:
                    self.occ.call(["sh", "-c", 'cat > "$0"', f"{root}/{target}"], stdin=text)
                    touched = True
            else:
                self.differing.append(target)
                self.out(f"  differs  file {self.folder_name}/{target}: not the repository's text; left as it is")
        unknown = sorted(self.replace - self.replaced)
        if unknown:
            known = ", ".join(sorted(target for _, target, _ in documents))
            raise ConfigError(f"--replace: no such document: {', '.join(unknown)}\nThe documents this tool places: {known}")
        if touched:
            self.occ.occ("groupfolders:scan", str(folder_id))

    def content(self) -> list[tuple[Path, str]]:
        """Starting documents: templates for everyone, and worked examples when the file asks for them."""
        sets = (["common"] if self.doc.get("templates", True) else []) + (["example"] if self.doc.get("samples") else [])
        found = []
        for name in sets:
            base = self.content_dir / name
            for path in sorted(base.rglob("*")) if base.is_dir() else []:
                if path.is_file() and path.relative_to(base).parts[0] in self.areas:
                    found.append((path, path.relative_to(base).as_posix()))
        return found

    def ensure_rules(self, folder_id: int | None) -> None:
        self.out("Who may change what")
        have: dict[tuple[str, str], dict[str, bool]] = {}
        if folder_id is not None:
            try:
                listed = self.occ.json("groupfolders:permissions", str(folder_id))
            except OccError:
                listed = {}
            for path, entries in (listed.items() if isinstance(listed, dict) else []):
                for entry in entries or []:
                    mapping = entry.get("mapping") or {}
                    if mapping.get("type") == "group":
                        have[(path.strip("/"), mapping.get("id"))] = decode_rule(entry)
        wanted = self.rules()
        for (path, group), rule in wanted.items():
            if have.get((path, group)) != rule:
                self.change(f"{self.folder_name}/{path}: group {group} {rule_text(rule)}")
                if self.apply:
                    self.occ.occ("groupfolders:permissions", str(folder_id), "--group", group, path, "--",
                                 *rule_text(rule).split())
        for (path, group) in sorted(set(have) - set(wanted)):
            self.warn(f"{self.folder_name}/{path}: a rule for group {group} exists that is not in the file")

    def run(self) -> None:
        enabled = self.occ.json("app:list").get("enabled") or {}
        if "groupfolders" not in enabled:
            raise ConfigError("The Team folders app (groupfolders) is not enabled in this Nextcloud. "
                              "Install it under Apps, or: occ app:install groupfolders")
        self.ensure_settings()
        self.ensure_publisher()
        self.ensure_groups()
        folder_id = self.ensure_folder()
        self.ensure_tree(folder_id)
        self.ensure_rules(folder_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "apply"])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--replace", action="append", default=[], metavar="DOCUMENT",
                        help='replace this document with the repository\'s text, e.g. "Handbook/GitLab manual.md" '
                             "(may be given several times)")
    args = parser.parse_args(argv)
    apply = args.command == "apply"
    try:
        cfg = load_config(args.config)
        structure = Structure(cfg, Occ((cfg.get("documents") or {}).get("run") or DEFAULT_RUN), apply,
                              replace=args.replace)
        structure.run()
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except (OccError, FileNotFoundError) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print(f"\n{len(structure.changes)} {'changed' if apply else 'to change'}, {len(structure.warnings)} warning(s).")
    if structure.differing:
        print(f"{len(structure.differing)} document(s) differ from the repository and were left as they are. "
              "To take the repository's text for one, name it:")
        for target in structure.differing:
            print(f'  --replace "{target}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
