#!/usr/bin/env python3
"""Publish what goes out with a release to Nextcloud. Run by the central pipeline on a version tag.

In a product repository, the tag v2.3.1 publishes the support pack (docs/support/) and the
change log to

    <folder>/Products/<product>/v2.3/2.3.1/

In a customer repository, the tag v2.3.1+bank-a.1 records the delivery in

    <folder>/Customers/bank-a/Deliverables/<product>-2.3.1+bank-a.1/

Nothing else leaves the repository: only docs/support/ and CHANGELOG.md are read. Each version
gets its own folder; nothing is replaced or deleted. A product version that merely arrives in
a customer repository publishes nothing (the product already did).

Needs only Python 3. Reads MATRIX_DOCS_URL, MATRIX_DOCS_USER, MATRIX_DOCS_PASSWORD and
MATRIX_DOCS_FOLDER, which the platform configuration provides to release pipelines only.
"""
from __future__ import annotations

import base64
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:\+([a-z0-9-]+)\.(\d+))?$")
SUPPORT = Path("docs/support")
EXTRA = ["CHANGELOG.md"]


def destination(project_path: str, tag: str, products_group: str = "products", customers_group: str = "customers",
                products_area: str = "Products", customers_area: str = "Customers") -> tuple[str, str, dict] | None:
    """('product' | 'delivery', folder below the Team folder, facts) or None when nothing is published."""
    found = TAG.match(tag)
    if not found:
        return None
    major, minor, patch, customer, build = found.groups()
    version, parts = f"{major}.{minor}.{patch}", project_path.split("/")
    if customer is None and len(parts) == 2 and parts[0] == products_group:
        return "product", f"{products_area}/{parts[1]}/v{major}.{minor}/{version}", {"product": parts[1], "version": version}
    if customer and len(parts) == 3 and parts[0] == customers_group and parts[1] == customer:
        full = f"{version}+{customer}.{build}"
        return ("delivery", f"{customers_area}/{customer}/Deliverables/{parts[2]}-{full}",
                {"product": parts[2], "version": version, "customer": customer, "build": build, "full": full})
    return None


def record(kind: str, facts: dict, env: dict) -> tuple[str, str]:
    lines = [("Product", facts["product"]), ("Product version", facts["version"])]
    if kind == "delivery":
        lines = [("Customer", facts["customer"])] + lines + [("Build for this customer", facts["build"]),
                                                              ("Tag", "v" + facts["full"])]
    lines += [("Published", env.get("CI_COMMIT_TIMESTAMP", "")[:19].replace("T", " ")),
              ("By", env.get("GITLAB_USER_NAME") or env.get("GITLAB_USER_LOGIN", "")),
              ("Commit", env.get("CI_COMMIT_SHA", "")[:12]),
              ("Pipeline", env.get("CI_PIPELINE_URL", ""))]
    title = (f"Delivery of {facts['product']} {facts['full']} to {facts['customer']}" if kind == "delivery"
             else f"{facts['product']} {facts['version']}")
    body = f"# {title}\n\n" + "".join(f"- **{k}:** {v}\n" for k, v in lines if v)
    body += "\nWritten by the release pipeline. Do not edit: it records what was published.\n"
    return ("Delivery.md" if kind == "delivery" else "Published.md"), body


def collect(kind: str, root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if kind == "product":
        if (root / SUPPORT).is_dir():
            for path in sorted((root / SUPPORT).rglob("*")):
                if path.is_file() and not any(part.startswith(".") for part in path.relative_to(root / SUPPORT).parts):
                    files[f"Support/{path.relative_to(root / SUPPORT).as_posix()}"] = path.read_bytes()
        for name in EXTRA:
            if (root / name).is_file():
                files[name] = (root / name).read_bytes()
    return files


class Dav:
    def __init__(self, url: str, user: str, password: str, folder: str, ca_file: str | None = None):
        self.base = f"{url.rstrip('/')}/remote.php/dav/files/{urllib.parse.quote(user)}/{urllib.parse.quote(folder)}"
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def request(self, method: str, path: str, body: bytes | None = None) -> int:
        req = urllib.request.Request(f"{self.base}/{urllib.parse.quote(path, safe='/')}", data=body, method=method)
        req.add_header("Authorization", self.auth)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def folder(self, path: str) -> None:
        made = ""
        for part in path.split("/"):
            made = f"{made}/{part}".strip("/")
            status = self.request("MKCOL", made)
            if status not in (201, 405):  # 405: it is already there
                raise SystemExit(f"publish: could not create {made} (HTTP {status})")

    def put(self, path: str, content: bytes) -> None:
        status = self.request("PUT", path, content)
        if status not in (201, 204):
            raise SystemExit(f"publish: could not write {path} (HTTP {status})")


def main(env: dict | None = None, root: Path | None = None, out=print, make_dav=Dav) -> int:
    env = dict(os.environ) if env is None else env
    where = destination(env.get("CI_PROJECT_PATH", ""), env.get("CI_COMMIT_TAG", ""),
                        env.get("MATRIX_PRODUCTS_GROUP") or "products", env.get("MATRIX_CUSTOMERS_GROUP") or "customers",
                        env.get("MATRIX_DOCS_PRODUCTS_AREA") or "Products", env.get("MATRIX_DOCS_CUSTOMERS_AREA") or "Customers")
    if where is None:
        out(f"Nothing to publish for the tag {env.get('CI_COMMIT_TAG', '')!r} in {env.get('CI_PROJECT_PATH', '')}.")
        return 0
    missing = [name for name in ("MATRIX_DOCS_URL", "MATRIX_DOCS_USER", "MATRIX_DOCS_PASSWORD") if not env.get(name)]
    if missing:
        out(f"Not published: {', '.join(missing)} not available. They are given to release pipelines only "
            "(protected tags); apply the platform configuration if they were never set.")
        return 1
    kind, path, facts = where
    files = collect(kind, root or Path.cwd())
    name, body = record(kind, facts, env)
    files[name] = body.encode()
    dav = make_dav(env["MATRIX_DOCS_URL"], env["MATRIX_DOCS_USER"], env["MATRIX_DOCS_PASSWORD"],
                   env.get("MATRIX_DOCS_FOLDER") or "Engineering")
    dav.folder(path)
    for sub in sorted({str(Path(f).parent.as_posix()) for f in files if "/" in f}):
        dav.folder(f"{path}/{sub}")
    for file_path, content in sorted(files.items()):
        dav.put(f"{path}/{file_path}", content)
        out(f"published  {path}/{file_path}")
    out(f"\n{len(files)} file(s) published to {env.get('MATRIX_DOCS_FOLDER') or 'Engineering'}/{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
