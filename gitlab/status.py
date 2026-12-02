#!/usr/bin/env python3
"""Show what a GitLab looks like right now: settings, groups, projects, invitations. Read-only.

    sudo python3 gitlab/status.py --config <your file>
    sudo python3 gitlab/status.py --config <your file> --save /root/gitlab-before.txt

Run it before the first apply and keep the result: it is the record you roll back to. Run it
again afterwards to confirm that projects the file does not name were left alone (their
"pipeline file" is still the default and their "last activity" has not moved).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from configure import ACCESS_NAME, Api, ApiError, ConfigError, load_config, quote, read_token  # noqa: E402

SETTINGS = ("signup_enabled", "require_two_factor_authentication", "two_factor_grace_period",
            "default_projects_limit", "can_create_group", "restricted_visibility_levels")
GROUP = ("visibility", "project_creation_level", "subgroup_creation_level")


def report(api, cfg: dict) -> list[str]:
    lines = ["Instance settings"]
    settings = api.get("/application/settings")
    lines += [f"  {key}: {settings.get(key)}" for key in SETTINGS]

    lines.append("Groups")
    names = set((cfg.get("groups") or {}).values())
    for group in sorted(api.list("/groups", {"all_available": "true"}), key=lambda g: g["full_path"]):
        managed = group["full_path"].split("/")[0] in names
        lines.append(f"  {group['full_path']}{'' if managed else '   (not in the file)'}")
        if "/" not in group["full_path"]:
            detail = api.get(f"/groups/{quote(group['full_path'])}")
            lines.append("      " + ", ".join(f"{key}={detail.get(key)}" for key in GROUP))
            for share in sorted(detail.get("shared_with_groups") or [], key=lambda s: s["group_full_path"]):
                role = ACCESS_NAME.get(share["group_access_level"], share["group_access_level"])
                lines.append(f"      invited: {share['group_full_path']} as {role}")

    lines.append("Projects")
    for project in sorted(api.list("/projects"), key=lambda p: p["path_with_namespace"]):
        lines.append(f"  {project['path_with_namespace']}")
        lines.append(f"      pipeline file: {project.get('ci_config_path') or 'default'}, "
                     f"last activity: {project['last_activity_at'][:16]}, "
                     f"opens on: {project.get('default_branch') or 'nothing yet'}")

    lines.append("Accounts")
    for user in sorted(api.list("/users", {"humans": "true"}), key=lambda u: u["username"]):
        lines.append(f"  {user['username']}: {user.get('state')}, administrator={user.get('is_admin', False)}, "
                     f"projects_limit={user.get('projects_limit')}, can_create_group={user.get('can_create_group')}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--save", type=Path, help="also write the report to this file (readable by its owner only)")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        api = Api(os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"], read_token(cfg), cfg["gitlab"].get("ca_file"))
        lines = report(api, cfg)
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    except ApiError as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    if args.save:
        args.save.touch(mode=0o600, exist_ok=True)
        args.save.write_text("\n".join(lines) + "\n")
        print(f"\nSaved to {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
