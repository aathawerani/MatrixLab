#!/usr/bin/env python3
"""Tell the chat that a release went out. Run by the central pipeline on a version tag, after
the documents have been published.

In a product repository, the tag v2.3.1 is announced in the releases channel; in a customer
repository, the tag v2.3.1+bank-a.1 is announced in that customer's private channel. Which
channel it is, is decided by the address in MATRIX_CHAT_URL: an incoming webhook that is
locked to one channel. The address is a secret and is never printed.

Needs only Python 3.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:\+([a-z0-9-]+)\.(\d+))?$")


def message(env: dict) -> str | None:
    """The announcement for this tag in this project, or None when there is nothing to say."""
    found = TAG.match(env.get("CI_COMMIT_TAG", ""))
    if not found:
        return None
    major, minor, patch, customer, build = found.groups()
    version, parts = f"{major}.{minor}.{patch}", env.get("CI_PROJECT_PATH", "").split("/")
    products = env.get("MATRIX_PRODUCTS_GROUP") or "products"
    customers = env.get("MATRIX_CUSTOMERS_GROUP") or "customers"
    if customer is None and len(parts) == 2 and parts[0] == products:
        headline = f"{parts[1]} {version} is published"
        folder = f"{env.get('MATRIX_DOCS_PRODUCTS_AREA') or 'Products'}/{parts[1]}/v{major}.{minor}/{version}"
        documents = "Support pack and change log"
    elif customer and len(parts) == 3 and parts[0] == customers and parts[1] == customer:
        full = f"{version}+{customer}.{build}"
        headline = f"{parts[2]} {full} was delivered to {customer}"
        folder = f"{env.get('MATRIX_DOCS_CUSTOMERS_AREA') or 'Customers'}/{customer}/Deliverables/{parts[2]}-{full}"
        documents = "Delivery record"
    else:
        return None
    links = []
    if env.get("CI_PROJECT_URL"):
        links.append(f"[Tag in GitLab]({env['CI_PROJECT_URL']}/-/tags/{urllib.parse.quote(env['CI_COMMIT_TAG'], safe='')})")
    if env.get("MATRIX_DOCS_URL"):
        where = urllib.parse.quote(f"/{env.get('MATRIX_DOCS_FOLDER') or 'Engineering'}/{folder}")
        links.append(f"[{documents}]({env['MATRIX_DOCS_URL'].rstrip('/')}/apps/files/?dir={where})")
    who = env.get("GITLAB_USER_NAME") or env.get("GITLAB_USER_LOGIN") or ""
    lines = [f"#### {headline}", " | ".join(links), f"Published by {who}." if who else ""]
    return "\n".join(line for line in lines if line)


def post(url: str, text: str, opener=urllib.request.urlopen) -> int:
    """Send it; returns the HTTP status (0 when the chat could not be reached)."""
    body = json.dumps({"text": text, "username": "GitLab"}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with opener(req, timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError):
        return 0


def main(env: dict | None = None, out=print, send=post) -> int:
    env = dict(os.environ) if env is None else env
    text = message(env)
    if text is None:
        out(f"Nothing to announce for the tag {env.get('CI_COMMIT_TAG', '')!r} in {env.get('CI_PROJECT_PATH', '')}.")
        return 0
    if not env.get("MATRIX_CHAT_URL"):
        out("Not announced: MATRIX_CHAT_URL is not available. It is given to release pipelines only "
            "(protected tags); apply the platform configuration if it was never set.")
        return 1
    status = send(env["MATRIX_CHAT_URL"], text)
    if status != 200:
        # Never show the address: whoever has it can post to the channel.
        out(f"Not announced: the chat {'did not answer' if status == 0 else f'answered HTTP {status}'}.")
        return 1
    out("announced: " + text.splitlines()[0].lstrip("# "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
