#!/usr/bin/env python3
"""Check that the GitLab Runner can run the policy jobs, before relying on them.

    sudo python3 gitlab/runner_check.py --config <your file>

Creates a small private project in the administrator's own namespace, runs one pipeline in it
that does what the policy jobs need, reports the result, and removes the project again:

  - the runner picks up a job and can pull the policy image (Docker Hub or your mirror);
  - the job can install PyYAML (PyPI or your mirror);
  - the job can reach GitLab's API by name and trusts its certificate.

It touches no existing group or project.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from configure import Api, ApiError, ConfigError, load_config, read_token  # noqa: E402

PIPELINE = """\
check:
  image: {image}
  variables:
    GIT_STRATEGY: none
  script:
    - echo "1. the runner started the job and pulled {image}"
    - pip install --quiet --disable-pip-version-check --root-user-action=ignore pyyaml
    - echo "2. PyYAML installed"
    - |
      python3 - <<'CHECK'
      import json, os, ssl, urllib.request, yaml
      ctx = ssl.create_default_context()
      ca = os.environ.get("CI_SERVER_TLS_CA_FILE")
      if ca:
          ctx.load_verify_locations(cafile=ca)
      req = urllib.request.Request(os.environ["CI_API_V4_URL"] + "/job")
      req.add_header("JOB-TOKEN", os.environ["CI_JOB_TOKEN"])
      job = json.load(urllib.request.urlopen(req, context=ctx, timeout=30))
      print("3. the job reached GitLab's API and trusts its certificate (job", job["id"], ")")
      CHECK
"""
FINISHED = {"success", "failed", "canceled", "skipped"}
PROOF = re.compile(r"\b([123]\. (?:the runner|PyYAML|the job) .*?)\s*(?:\x1b\[[0-9;]*m)*$")


def trace(api: Api, project: int, job: int) -> str:
    req = urllib.request.Request(f"{api.base}/projects/{project}/jobs/{job}/trace")
    req.add_header("PRIVATE-TOKEN", api.token)
    with urllib.request.urlopen(req, context=api.ctx, timeout=60) as resp:
        return resp.read().decode(errors="replace")


def check(api, image: str, out=print, sleep=time.sleep, timeout: int = 900, name: str | None = None,
          read_trace=trace) -> int:
    name = name or f"matrix-runner-check-{int(time.time())}"
    project = api.request("POST", "/projects", {"name": name, "visibility": "private", "initialize_with_readme": True})
    out(f"Created the temporary project {project['path_with_namespace']}")
    try:
        api.request("POST", f"/projects/{project['id']}/repository/commits", {
            "branch": project.get("default_branch") or "main", "commit_message": "Runner check",
            "actions": [{"action": "create", "file_path": ".gitlab-ci.yml", "content": PIPELINE.format(image=image)}]})
        out("Waiting for the runner (the first run downloads the image; this can take a few minutes) ...")
        deadline, pipeline, pipelines = time.time() + timeout, None, []
        while time.time() < deadline:
            pipelines = api.get(f"/projects/{project['id']}/pipelines")
            if pipelines and pipelines[0]["status"] in FINISHED:
                pipeline = pipelines[0]
                break
            sleep(5)
        if pipeline is None:
            state = pipelines[0]["status"] if pipelines else "no pipeline was created"
            out(f"FAILED: no result after {timeout // 60} minutes ({state}). "
                "Is a runner online, and does it accept jobs without tags?")
            return 1
        jobs = api.get(f"/projects/{project['id']}/pipelines/{pipeline['id']}/jobs")
        log = read_trace(api, project["id"], jobs[0]["id"]) if jobs else ""
        lines = [line for line in log.splitlines() if line.strip()]
        if pipeline["status"] == "success":
            for line in lines:
                found = PROOF.search(line)  # GitLab prefixes log lines with a timestamp and colour codes
                if found and "echo" not in line:
                    out("  " + found.group(1))
            out("PASSED: the runner can run the policy jobs.")
            return 0
        out(f"FAILED: the job ended as {pipeline['status']}. The end of its log:")
        for line in lines[-25:]:
            out("  " + line)
        return 1
    finally:
        try:
            api.request("DELETE", f"/projects/{project['id']}")
            out("Removed the temporary project.")
        except ApiError:
            out(f"Could not remove {project['path_with_namespace']}; delete it by hand.")
        else:
            # GitLab first schedules the deletion and renames the project; ask for it now.
            try:
                renamed = api.get(f"/projects/{project['id']}")["path_with_namespace"]
                api.request("DELETE", f"/projects/{project['id']}?permanently_remove=true"
                                      f"&full_path={urllib.parse.quote(renamed, safe='')}")
            except (ApiError, KeyError, TypeError):
                pass  # it is removed after GitLab's waiting period instead


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        token = read_token(cfg)
    except ConfigError as exc:
        print(f"Configuration problem:\n{exc}", file=sys.stderr)
        return 1
    api = Api(os.environ.get("GITLAB_URL") or cfg["gitlab"]["url"], token, cfg["gitlab"].get("ca_file"))
    try:
        return check(api, (cfg.get("policy") or {}).get("image", "python:3.12-alpine"))
    except ApiError as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
