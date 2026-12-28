#!/usr/bin/env python3
"""A local model reads related rules side by side and lists the pairs that may contradict.

    python3 spec_review.py                  inside a merge request pipeline, in a checkout
    python3 spec_review.py --all [folder]   by hand: every rule of a checkout against its relatives
    python3 spec_review.py --pairs <file>   by hand: pairs whose answer is known, to measure a model
                                            (add --plain to ask without the file's glossary)

`spec_check.py` decides what can be decided: missing facts, broken links, a delta outside its
bounds. Whether two statements contradict each other in what they say cannot be decided by a
rule, so a model is asked, and its answer is advice:

  - nothing here stops a merge request. A possible contradiction is listed in the job's log
    with both rules, where they are, and the model's reason. A person decides;
  - the model runs inside the company's environment. Its address and its name are two
    settings (MATRIX_MODEL_URL, MATRIX_MODEL_NAME), so a larger model replaces a small one
    without any other change. The address is an Ollama server's (its /api/chat is called);
  - a model that does not answer is reported and the review is skipped.

Which rules are put side by side. Every rule or invariant in a file the merge request changes
is compared with what it could meet:

  - every invariant (a root specification outranks every feature),
  - the other rules of its feature,
  - the rules it depends on, and the rules that depend on it,
  - the rules that vary by the same setting.

With each question the model is given the product's own meaning of the words the two rules
use, from the glossary (`docs/specs/glossary.yaml`), where there is one: a small model
otherwise guesses what "held" or "rejected" means here, and guesses differently each time.

Rules that are superseded or retired are left out, and so is a pair where one replaces the
other (`supersedes`) or where the conflict is already recorded (`conflictsWith`).

Ends with 0 when nothing was found, 3 when a possible contradiction is listed and 4 when the
review could not be done. The pipeline shows 3 and 4 as a warning, never as a failure.

Needs Python 3 and PyYAML.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

SPEC_DIR, DELTA_DIR = "docs/specs/", "customer/specs/deltas/"
GLOSSARY = "docs/specs/glossary.yaml"
FRONT = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)\Z", re.S)
YAML_BLOCK = re.compile(r"^```ya?ml[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
VERDICT = re.compile(r"VERDICT\s*:\s*\**\s*(CONTRADICTION|CONSISTENT)\b", re.I)
IN_FORCE = ("proposed", "accepted")
FOUND, NOT_DONE = 3, 4
DEFAULT_PAIRS, DEFAULT_SECONDS = 40, 180

# The order matters. A small model asked for the verdict first guesses it and then argues for
# its guess; asked to describe both rules first, it reaches the verdict from what it wrote.
QUESTION = """You check two rules of a software product. They contradict only if there is one concrete situation in which obeying one rule forces breaking the other. A rule that adds a separate duty the other rule does not mention is not a contradiction. Rules for different scopes that never meet do not contradict.
{words}
Rule {a_id}{a_scope}: {a_statement}

Rule {b_id}{b_scope}: {b_statement}

First, in two short sentences, say what each rule requires in the situation both are about, and whether one system can obey both. Then write a last line that is exactly VERDICT: CONTRADICTION or VERDICT: CONSISTENT."""


def as_list(value) -> list:
    return value if isinstance(value, list) else ([] if value is None else [value])


def is_spec(path: str) -> bool:
    if not path.endswith(".md"):
        return False
    if path.startswith(DELTA_DIR):
        return path.rsplit("/", 1)[-1].lower() != "readme.md"
    return path.startswith(SPEC_DIR) and path.count("/") == 3


# ------------------------------------------------------------------ the rules of a repository

def read_rules(files: dict[str, str]) -> list[dict]:
    """Every rule and invariant that is in force: {id, statement, kind, path, facts}. A file or
    a block that cannot be read is left out; saying so is spec_check's job."""
    found, seen = [], set()
    for path, text in sorted(files.items()):
        match = FRONT.match(text) if is_spec(path) else None
        if not match:
            continue
        for block in YAML_BLOCK.findall(match.group(2)):
            try:
                data = yaml.safe_load(block)
            except yaml.YAMLError:
                continue
            if not isinstance(data, dict):
                continue
            for kind, key in (("rule", "rules"), ("invariant", "invariants")):
                for entry in as_list(data.get(key)):
                    if not isinstance(entry, dict):
                        continue
                    name, statement = entry.get("id"), entry.get("statement")
                    if not (isinstance(name, str) and isinstance(statement, str) and statement.strip()):
                        continue
                    if kind == "rule" and str(entry.get("status") or "accepted") not in IN_FORCE:
                        continue
                    if name in seen:
                        continue
                    seen.add(name)
                    found.append({"id": name, "statement": " ".join(statement.split()), "kind": kind,
                                  "path": path, "facts": entry})
    return found


def names(value) -> set[str]:
    return {str(item.get("id") if isinstance(item, dict) else item) for item in as_list(value)}


def setting(rule: dict) -> str | None:
    varies = rule["facts"].get("variesBy")
    value = varies.get("setting") if isinstance(varies, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def relation(a: dict, b: dict) -> tuple[int, str] | None:
    """Why two rules are put side by side, most telling reason first; None when they are not."""
    fa, fb = a["facts"], b["facts"]
    if b["id"] in names(fa.get("supersedes")) or a["id"] in names(fb.get("supersedes")):
        return None                        # one replaces the other: they are meant to differ
    if b["id"] in names(fa.get("conflictsWith")) or a["id"] in names(fb.get("conflictsWith")):
        return None                        # already known, and recorded with its resolution
    if b["id"] in names(fa.get("dependsOn")) or a["id"] in names(fb.get("dependsOn")):
        return 0, "one depends on the other"
    if setting(a) and setting(a) == setting(b):
        return 1, f"both vary by {setting(a)}"
    if a["kind"] == "rule" and b["kind"] == "rule" and fa.get("partOf") and fa.get("partOf") == fb.get("partOf"):
        return 2, f"both belong to {fa.get('partOf')}"
    if "invariant" in (a["kind"], b["kind"]):
        return 3, "an invariant holds for every feature"
    return None


def pairs_for(rules: list[dict], changed: set[str] | None) -> list[tuple[dict, dict, str]]:
    """The pairs to compare, most telling first. `changed` is the set of files a merge request
    changes; None compares every rule with its relatives."""
    found: dict[tuple[str, str], tuple[int, dict, dict, str]] = {}
    for a in rules:
        if changed is not None and a["path"] not in changed:
            continue
        for b in rules:
            key = tuple(sorted((a["id"], b["id"])))
            if a["id"] == b["id"] or key in found:
                continue
            why = relation(a, b)
            if why:
                found[key] = (why[0], a, b, why[1])
    ordered = sorted(found.items(), key=lambda item: (item[1][0], item[0]))
    return [(a, b, reason) for _, (_, a, b, reason) in ordered]


# ------------------------------------------------------------------ the model

class NoAnswer(Exception):
    """The model could not be asked."""


def read_terms(source) -> list[dict]:
    """The glossary's terms that can be used: [{term, means, avoid}]. What is wrong with the
    glossary is spec_check's to say; an entry that cannot be read is left out here."""
    try:
        data = yaml.safe_load(source) if isinstance(source, str) else source
    except yaml.YAMLError:
        return []
    found = []
    for entry in (data.get("terms") if isinstance(data, dict) else None) or []:
        if isinstance(entry, dict) and isinstance(entry.get("term"), str) and isinstance(entry.get("means"), str) \
                and entry["term"].strip() and entry["means"].strip():
            found.append({"term": " ".join(entry["term"].split()), "means": " ".join(entry["means"].split()),
                          "avoid": [" ".join(w.split()) for w in as_list(entry.get("avoid")) if isinstance(w, str) and w.strip()]})
    return found


def words_used(terms: list[dict], *statements: str) -> str:
    """The meaning of each glossary term the statements use, as lines for the question."""
    text = " ".join(statements)

    def said(word: str) -> bool:
        inside = r"\s+".join(re.escape(part) for part in word.split())
        return bool(re.search(r"(?<![\w-])" + inside + r"(?![\w-])", text, re.I))
    lines = []
    for entry in terms:
        other = next((word for word in entry["avoid"] if said(word)), None)
        if said(entry["term"]):
            lines.append(f"- {entry['term']}: {entry['means']}")
        elif other:
            lines.append(f"- {other} (the product's term is {entry['term']}): {entry['means']}")
    return ("\nWords as this product uses them:\n" + "\n".join(lines) + "\n") if lines else ""


def question(a: dict, b: dict, terms: list[dict] | tuple = ()) -> str:
    def scope(rule: dict) -> str:
        value = rule.get("facts", {}).get("scope")
        return f" (scope: {value})" if isinstance(value, str) and value.strip() else ""
    return QUESTION.format(a_id=a["id"], a_scope=scope(a), a_statement=a["statement"],
                           b_id=b["id"], b_scope=scope(b), b_statement=b["statement"],
                           words=words_used(list(terms), a["statement"], b["statement"]))


def ask_ollama(url: str, model: str, prompt: str, seconds: int) -> str:
    body = json.dumps({"model": model, "stream": False, "think": False, "options": {"temperature": 0},
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    request = urllib.request.Request(url.rstrip("/") + "/api/chat", data=body,
                                     headers={"Content-Type": "application/json"})
    ctx = ssl.create_default_context() if url.lower().startswith("https") else None
    try:
        with urllib.request.urlopen(request, timeout=seconds, context=ctx) as response:
            answer = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:200].strip()
        raise NoAnswer(f"the model server answered HTTP {exc.code} ({detail})") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise NoAnswer(f"the model server did not answer ({getattr(exc, 'reason', exc)})") from None
    text = (answer.get("message") or {}).get("content") if isinstance(answer, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise NoAnswer("the model server answered without a text")
    return text.strip()


def verdict(answer: str) -> str | None:
    """'contradiction', 'consistent', or None when the answer has no verdict line. The last
    one counts: the model is asked to end with it."""
    found = VERDICT.findall(answer)
    return found[-1].lower() if found else None


def reason(answer: str) -> str:
    text = VERDICT.split(answer)[0]
    return " ".join(text.replace("*", "").split()) or "(the model gave no reason)"


# ------------------------------------------------------------------ a merge request, or a checkout

def review(rules: list[dict], changed: set[str] | None, ask, limit: int, out=print, clock=time.monotonic,
           terms: list[dict] | tuple = ()) -> int:
    pairs = pairs_for(rules, changed)
    if not pairs:
        out("No rule this merge request touches has a related rule to compare it with." if changed is not None
            else "No rule has a related rule to compare it with.")
        return 0
    left_out = max(0, len(pairs) - limit)
    started, findings, unclear, done = clock(), 0, 0, 0
    for a, b, why in pairs[:limit]:
        try:
            answer = ask(question(a, b, terms))
        except NoAnswer as exc:
            out(f"note     The review stopped after {done} of {min(len(pairs), limit)} pair(s): {exc}.")
            out("         Nothing is wrong with the merge request because of this. Tell whoever runs the platform.")
            return FOUND if findings else NOT_DONE
        done += 1
        found = verdict(answer)
        if found == "contradiction":
            findings += 1
            out(f"WARNING  possible contradiction ({why})")
            for rule in (a, b):
                out(f"           {rule['id']}  {rule['path']}")
                out(f"             {rule['statement']}")
            out(f"           the model: {reason(answer)}")
        elif found is None:
            unclear += 1
            out(f"note     {a['id']} and {b['id']}: the model gave no verdict")
    out("")
    out(f"{done} pair(s) of related rules compared in {int(clock() - started)} s: "
        f"{findings} possible contradiction(s), {done - findings - unclear} consistent"
        + (f", {unclear} without a verdict" if unclear else "") + ".")
    if left_out:
        out(f"note     {left_out} more pair(s) were not compared: the limit is {limit} (MATRIX_MODEL_MAX_PAIRS).")
    if findings:
        out("A model can be wrong both ways. Where it is right: change one rule, or record the conflict "
            "and its resolution under conflictsWith (docs/specs/README.md).")
    return FOUND if findings else 0


def measure(path: Path, ask, out=print, clock=time.monotonic, plain: bool = False) -> int:
    """Pairs whose answer is known: how often is this model right, and how long does it take?"""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    pairs = data.get("pairs") if isinstance(data, dict) else None
    if not isinstance(pairs, list) or not pairs:
        raise SystemExit(f"specification review: {path} has no list of pairs")
    terms = [] if plain else read_terms(data)
    if terms:
        out(f"With the meaning of {len(terms)} term(s) from the file's own glossary (--plain asks without them).")
        out("")
    started, right, wrong = clock(), 0, []
    for number, pair in enumerate(pairs, 1):
        a, b = ({"id": side["id"], "statement": " ".join(str(side["statement"]).split()),
                 "facts": {"scope": side.get("scope")}} for side in (pair["a"], pair["b"]))
        try:
            answer = ask(question(a, b, terms))
        except NoAnswer as exc:
            out(f"Stopped at pair {number}: {exc}.")
            return NOT_DONE
        found = verdict(answer)
        good = found == pair["expect"]
        right += good
        out(f"{'ok   ' if good else 'WRONG'}  {number:>2}  {a['id']} / {b['id']}: expected {pair['expect']}, "
            f"the model said {found or 'nothing clear'}")
        if not good:
            wrong.append(number)
            out(f"           {reason(answer)}")
    seconds = int(clock() - started)
    missed = sum(1 for n in wrong if pairs[n - 1]["expect"] == "contradiction")
    out("")
    out(f"{right} of {len(pairs)} right in {seconds} s ({seconds // len(pairs)} s a pair). "
        f"Contradictions missed: {missed}. False alarms: {len(wrong) - missed}.")
    return 0


# ------------------------------------------------------------------ GitLab

def api_get(base: str, path: str, header: tuple[str, str], ctx):
    request = urllib.request.Request(base.rstrip("/") + path)
    request.add_header(*header)
    with urllib.request.urlopen(request, context=ctx, timeout=60) as response:
        return json.loads(response.read().decode())


def changed_paths(env: dict, get=api_get) -> set[str]:
    """The files this merge request changes, asked from GitLab with the job's own token."""
    ctx = ssl.create_default_context()
    ca_file = env.get("CI_SERVER_TLS_CA_FILE")
    if ca_file and os.path.exists(ca_file):
        ctx.load_verify_locations(cafile=ca_file)
    base = env["CI_API_V4_URL"]
    job = get(base, "/job", ("JOB-TOKEN", env["CI_JOB_TOKEN"]), ctx)
    found = re.match(r"^refs/merge-requests/(\d+)/", job["pipeline"]["ref"])
    if not found:
        raise NoAnswer(f"this pipeline is for {job['pipeline']['ref']}, not for a merge request")
    path = f"/projects/{job['pipeline']['project_id']}/merge_requests/{found.group(1)}/diffs"
    changed, page = set(), 1
    while True:
        chunk = get(base, f"{path}?per_page=100&page={page}", ("PRIVATE-TOKEN", env["MATRIX_GATE_TOKEN"]), ctx)
        changed |= {d["new_path"] for d in chunk if d.get("new_path") and not d.get("deleted_file")}
        if len(chunk) < 100:
            return changed
        page += 1


def read_files(root: Path) -> dict[str, str]:
    files = {}
    for folder in (SPEC_DIR, DELTA_DIR):
        for path in sorted((root / folder).rglob("*.md")) if (root / folder).is_dir() else []:
            if path.is_file():
                files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    if (root / GLOSSARY).is_file():
        files[GLOSSARY] = (root / GLOSSARY).read_text(encoding="utf-8", errors="replace")
    return files


def number(env: dict, name: str, default: int) -> int:
    try:
        return max(1, int(env.get(name) or default))
    except ValueError:
        return default


def main(argv: list[str] | None = None, env: dict | None = None, out=print, ask=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = dict(os.environ) if env is None else env
    url, model = (env.get("MATRIX_MODEL_URL") or "").strip(), (env.get("MATRIX_MODEL_NAME") or "").strip()
    if ask is None:
        if not (url and model):
            out("No local model is configured (MATRIX_MODEL_URL, MATRIX_MODEL_NAME): rule statements are not compared.")
            return 0
        seconds = number(env, "MATRIX_MODEL_SECONDS", DEFAULT_SECONDS)

        def ask(prompt: str) -> str:
            return ask_ollama(url, model, prompt, seconds)
    out(f"Advisory review of rule statements by a local model ({model or 'stand-in'}). It never blocks a merge request.")
    out("")
    limit = number(env, "MATRIX_MODEL_MAX_PAIRS", DEFAULT_PAIRS)
    if argv[:1] == ["--pairs"] and len(argv) in (2, 3) and argv[2:] in ([], ["--plain"]):
        return measure(Path(argv[1]), ask, out, plain=argv[2:] == ["--plain"])
    if argv[:1] == ["--all"] and len(argv) <= 2:
        files = read_files(Path(argv[1] if len(argv) == 2 else "."))
        return review(read_rules(files), None, ask, limit, out, terms=read_terms(files.get(GLOSSARY, "")))
    if argv:
        raise SystemExit(__doc__.split("\n\n")[1])
    root = Path(env.get("CI_PROJECT_DIR") or ".")
    try:
        for name in ("CI_API_V4_URL", "CI_JOB_TOKEN", "MATRIX_GATE_TOKEN"):
            if not env.get(name):
                raise NoAnswer(f"{name} is not set; without arguments this runs inside a GitLab pipeline job")
        changed = changed_paths(env)
    except (NoAnswer, urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        out(f"note     The review was not done: which files changed could not be asked from GitLab ({exc}).")
        return NOT_DONE
    files = read_files(root)
    return review(read_rules(files), changed, ask, limit, out, terms=read_terms(files.get(GLOSSARY, "")))


if __name__ == "__main__":
    sys.exit(main())
