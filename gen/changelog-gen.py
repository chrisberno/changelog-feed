#!/usr/bin/env python3
"""changelog-gen: turn a changelog source file into JSON Feed 1.1 files.

Standard library only. Two modes:

  Public mode (one source, writes into a checkout of the feed repo):
    changelog-gen.py --source FILE --project SLUG --pillar SLUG --title TEXT \
                     --sha SOURCE_COMMIT_SHA --out DIR

  Internal mode (several sources, every entry included, never published):
    changelog-gen.py --internal --source PILLAR/PROJECT=FILE [--source ...] \
                     [--title PROJECT=TEXT ...] --out DIR

The parser reads only the labelled lines of the entry grammar. An entry is
public only with the exact line "**Visibility:** public". In public mode the
finished output is checked by validate_public() and nothing is written unless
that passes. Error messages never repeat source text.
"""

import argparse
import datetime
import html
import json
import os
import re
import sys
import unicodedata
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ALLOWLIST_PATH = os.path.join(os.path.dirname(HERE), "allowlist.json")

FEED_VERSION = "https://jsonfeed.org/version/1.1"
BASE_URL = "https://chrisberno.github.io/changelog-feed/"
MARK_PUBLIC = "**Visibility:** public"
ALL_CAP = 200
MAX_SOURCE_BYTES = 2 * 1024 * 1024
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2}) · (\S+) (\S.*)$")
DATED_H2_RE = re.compile(r"^## \d{4}-\d{2}-\d{2}")
LINK_RE = re.compile(r"^🔗 \[[^\]]*\]\((\S+)\)$")
FORBIDDEN_NAMES = ("connie", "threadconnect")

KIND_MAP = {
    "✨": "New", "New": "New",
    "⚡": "Improved", "Improved": "Improved",
    "🔧": "Fix", "Fix": "Fix",
    "📚": "Docs", "Docs": "Docs",
}

# Text that must never appear in a public file. Case-insensitive. Each rule runs
# against the raw text and against the normalised comparison copy.
DENYLIST = [
    r"vault\.onreb\.ai",
    r"vault\.chrisberno\.dev",
    r"\]\(/operations",
    r"ONR-\d+",
    r"connie",
    r"threadconnect",
    r"-----BEGIN [A-Z ]*PRIVATE KEY",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"github_pat_",
    r"hub\.onreb\.ai",
    r"\.tn\.onreb\.ai",
    r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}",
    r"xox[abposr]-",
    r"AKIA[0-9A-Z]{16}",
    r"sk-ant-",
    r"(?:password|passwd|secret|api[_-]?key|token)\s*[=:]",
    r"[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}",
]
DENY_RES = [re.compile(p, re.IGNORECASE) for p in DENYLIST]

# Rules for space-split forms. They run only on the comparison copy with all
# whitespace removed.
NOSPACE_DENYLIST = [
    r"onr-?\d+",
    r"threadconnect",
    r"connie",
]
NOSPACE_RES = [re.compile(p, re.IGNORECASE) for p in NOSPACE_DENYLIST]

# Raw HTML or script-ish text refused in public text (feed text is plain text).
HTML_DENY_RES = [re.compile(p) for p in (r"<script", r"javascript:", r"vbscript:", r"data:text/html")]

# Look-alike letters mapped to Latin. Upper case is mapped before casefold (so
# Greek capital Nu reads as n), lower case after.
_LOOK_UPPER = {"\u0421": "c", "\u039d": "n"}
_LOOK_LOWER = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0443": "y", "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u0501": "d", "\u0578": "n", "\u03bd": "v", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u",
}
_LOOK_UPPER_MAP = str.maketrans(_LOOK_UPPER)
_LOOK_LOWER_MAP = str.maketrans(_LOOK_LOWER)


def html_compare_copy(text):
    """Comparison copy for the HTML refusal: NFKC, lower case, and no whitespace,
    control (Cc) or format (Cf, zero-width) characters. Never published."""
    t = unicodedata.normalize("NFKC", text).lower()
    return "".join(c for c in t if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf"))


def compare_copies(text):
    """Return (norm, nospace): comparison copies for the denylist. Never published.

    norm: HTML-unescaped twice, NFKC, combining marks dropped, upper-case look-alikes mapped, casefold, no
    Cc/Cf characters or soft hyphens, lower-case look-alikes mapped to Latin, and
    every dash-like character (Pd) turned into "-". nospace: norm with all
    whitespace removed."""
    t = html.unescape(html.unescape(text))
    t = unicodedata.normalize("NFKC", t)
    # drop combining marks (accents), so "Conni" + U+0301 + "e" compares as "connie"
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if unicodedata.category(c) != "Mn")
    t = t.translate(_LOOK_UPPER_MAP).casefold()
    t = "".join(c for c in t if c != "\u00ad" and unicodedata.category(c) not in ("Cc", "Cf")
                or c in "\t\n\r")
    t = t.translate(_LOOK_LOWER_MAP)
    t = "".join("-" if unicodedata.category(c) == "Pd" else c for c in t)
    return t, "".join(c for c in t if not c.isspace())


def has_forbidden_name(text):
    """True if the text carries a forbidden name in any raw or normalised form."""
    norm, nows = compare_copies(str(text))
    raw = str(text).casefold()
    return any(b in v for b in FORBIDDEN_NAMES for v in (raw, norm, nows))


class GenError(Exception):
    """A refusal. The message never contains source text."""


def load_allowlist():
    with open(ALLOWLIST_PATH, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- inputs

def check_slug(value, what):
    if has_forbidden_name(value):
        raise GenError("refused: %s may not be or contain a Connie or ThreadConnect name" % what)
    if not SLUG_RE.match(value):
        raise GenError("refused: %s must match [a-z0-9][a-z0-9-]{0,39}" % what)


def read_source(path, out_dir=None):
    """Read one source file under the source rules. Returns text."""
    parts = [p.casefold() for p in os.path.abspath(path).split(os.sep)]
    for p in parts:
        for bad in FORBIDDEN_NAMES:
            if bad in p:
                raise GenError("refused: source path may not contain a Connie or ThreadConnect name")
    if os.path.islink(path):
        raise GenError("refused: source may not be a symlink")
    if not os.path.isfile(path):
        raise GenError("refused: source is not a readable regular file")
    real = os.path.realpath(path)
    if out_dir is not None:
        out_real = os.path.realpath(out_dir)
        if real == out_real or real.startswith(out_real + os.sep):
            raise GenError("refused: source may not live inside the output directory")
    if os.path.getsize(real) > MAX_SOURCE_BYTES:
        raise GenError("refused: source is larger than %d bytes" % MAX_SOURCE_BYTES)
    with open(real, "rb") as f:
        raw = f.read()
    if b"\x00" in raw:
        raise GenError("refused: source contains NUL bytes")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise GenError("refused: source is not valid UTF-8")


# ---------------------------------------------------------------- parser

def slugify(title):
    s = unicodedata.normalize("NFKD", title)
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:60].strip("-") or "entry"


def parse_entries(text, label):
    """Parse the grammar. Returns a list of entry dicts in source order.

    Each dict: date, tag, title, fields (label -> first value), vis_lines
    (every line that begins with the Visibility label), link (raw), line.
    Only the labelled lines are read; everything else is ignored.
    """
    entries = []
    cur = None
    in_fence = False
    in_comment = False
    for lineno, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        # Skip fenced code and multi-line HTML comments entirely.
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        if line.startswith("```") or line.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("<!--") and "-->" not in line:
            in_comment = True
            continue
        if line.startswith("<!--"):
            continue
        if line.startswith("#"):
            m = HEADING_RE.match(line) if line.startswith("## ") else None
            cur = None
            if m:
                date, tag, title = m.groups()
                try:
                    datetime.date.fromisoformat(date)
                except ValueError:
                    # Warn with the slug and line number only; never the heading text.
                    sys.stderr.write("warning: %s: line %d has a date that is not a real calendar date, "
                                     "so it is left out of every feed\n" % (label, lineno))
                    continue
                cur = {"date": date, "tag": tag, "title": title.strip(),
                       "fields": {}, "vis_lines": [], "link": None, "line": lineno}
                entries.append(cur)
            elif DATED_H2_RE.match(line):
                sys.stderr.write("warning: %s: line %d looks like an entry heading (## and a date) but does not "
                                 "parse, so it is left out of every feed. Needs: ## YYYY-MM-DD \u00b7 tag Title\n"
                                 % (label, lineno))
            continue
        if cur is None:
            continue
        if line.startswith("**Visibility:**"):
            cur["vis_lines"].append(line)
        elif line.startswith("**What changed:** "):
            cur["fields"].setdefault("what", line[len("**What changed:** "):].strip())
        elif line.startswith("**Problem:** "):
            cur["fields"].setdefault("problem", line[len("**Problem:** "):].strip())
        elif line.startswith("**Shipped:** "):
            cur["fields"].setdefault("shipped", line[len("**Shipped:** "):].strip())
        elif line.startswith("🔗 "):
            m = LINK_RE.match(line)
            if m and cur["link"] is None:
                cur["link"] = m.group(1)
    for e in entries:
        e["public"] = (len(e["vis_lines"]) == 1 and e["vis_lines"][0] == MARK_PUBLIC)
        if len(e["vis_lines"]) > 1:
            sys.stderr.write("note: %s: entry at line %d has more than one Visibility line, treated as internal\n"
                             % (label, e["line"]))
    return entries


def clean_url(raw, link_hosts):
    """Return raw if it is an https URL on an allowed host, else None."""
    if raw is None or any(c in raw for c in "\\ \t\r\n") or any(ord(c) < 32 or ord(c) > 126 for c in raw):
        return None
    if not raw.startswith("https://"):
        return None
    try:
        u = urlparse(raw)
        host = u.hostname
        port = u.port
    except ValueError:
        return None
    if u.scheme != "https" or not host or port is not None or "@" in u.netloc:
        return None
    if u.netloc.lower() != host:
        return None
    if host not in link_hosts:
        return None
    return raw


def build_items(entries, project, include_internal, link_hosts):
    """Entries -> JSON Feed items, newest first (stable on source order)."""
    items = []
    seen = {}
    for e in entries:
        if not (e["public"] or include_internal):
            continue
        base = "%s:%s:%s" % (project, e["date"], slugify(e["title"]))
        seen[base] = seen.get(base, 0) + 1
        ident = base if seen[base] == 1 else "%s-%d" % (base, seen[base])
        f = e["fields"]
        onreb = {"project": project}
        kind = KIND_MAP.get(e["tag"].replace("️", ""))
        if kind:
            onreb["kind"] = kind
        if "problem" in f:
            onreb["problem"] = f["problem"]
        if "shipped" in f:
            onreb["shipped"] = f["shipped"]
        item = {
            "id": ident,
            "title": e["title"],
            "date_published": e["date"] + "T00:00:00Z",
            "tags": [e["tag"]],
            "content_text": f.get("what", f.get("shipped", "")),
        }
        url = clean_url(e["link"], link_hosts)
        if url:
            item["url"] = url
        item["_changelog"] = onreb
        items.append(item)
    items.sort(key=lambda it: it["date_published"], reverse=True)  # stable
    return items


# ---------------------------------------------------------------- feeds

def project_feed(project, pillar, title, items, source_sha=None, generated_at=None):
    feed = {"version": FEED_VERSION, "title": title,
            "home_page_url": BASE_URL}
    if generated_at is None:
        feed["feed_url"] = "%s%s/%s.json" % (BASE_URL, pillar, project)
    feed["items"] = items
    meta = {"project": project, "pillar": pillar}
    if source_sha:
        meta["source_sha"] = source_sha
    if generated_at:
        meta["generated_at"] = generated_at
    feed["_changelog"] = meta
    return feed


def merge_all(project_feeds, generated_at=None):
    rows = []
    for feed in project_feeds:
        proj = feed["_changelog"]["project"]
        for pos, it in enumerate(feed["items"]):
            rows.append((it["date_published"], proj, pos, it))
    # newest first; ties by project name, then position in the project file
    rows.sort(key=lambda r: (r[1], r[2]))
    rows.sort(key=lambda r: r[0], reverse=True)  # stable: ties keep project, position
    items = [r[3] for r in rows][:ALL_CAP]
    feed = {"version": FEED_VERSION, "title": "Onreb changelog, all projects",
            "home_page_url": BASE_URL}
    if generated_at is None:
        feed["feed_url"] = BASE_URL + "all.json"
    feed["items"] = items
    if generated_at:
        feed["_changelog"] = {"generated_at": generated_at}
    return feed


def build_index(project_feeds, generated_at=None):
    projects = []
    for feed in project_feeds:
        meta = feed["_changelog"]
        items = feed["items"]
        latest = max((i["date_published"] for i in items), default=None)
        rel = "%s/%s.json" % (meta["pillar"], meta["project"])
        projects.append({
            "project": meta["project"], "pillar": meta["pillar"],
            "title": feed["title"], "latest": latest, "count": len(items),
            "feed_url": rel if generated_at else BASE_URL + rel,
        })
    projects.sort(key=lambda p: p["project"])
    projects.sort(key=lambda p: p["latest"] or "", reverse=True)  # newest first, empty last
    out = {}
    if generated_at:
        out["generated_at"] = generated_at
    out["projects"] = projects
    return out


# ------------------------------------------------------------ validation

def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for x in obj:
            yield from _strings(x)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _strings(v)


def _flat_keys(d, allowed, where, errors):
    for k, v in d.items():
        if k == "_changelog" and isinstance(v, dict):
            for k2 in v:
                if "_changelog." + k2 not in allowed:
                    errors.append("%s: key _changelog.%s is not in the allowlist" % (where, k2))
        elif k not in allowed:
            errors.append("%s: key %s is not in the allowlist" % (where, k))


def validate_public(files, allow):
    """files: {relpath: object}. Returns a list of error strings (no source text).

    Fails on any key outside the allowlist, any denylisted text, a project or
    pillar named connie or threadconnect, and any item URL that is not https on
    an allowed host.
    """
    errors = []
    feed_allowed = set(allow["feed_keys"])
    item_allowed = set(allow["item_keys"])
    caps = allow.get("caps", {})
    for rel, obj in files.items():
        if rel == "index.json":
            _flat_keys(obj, set(allow["index_keys"]), rel, errors)
            for p in obj.get("projects", []):
                _flat_keys(p, set(allow["index_project_keys"]), rel + " project", errors)
        else:
            _flat_keys(obj, feed_allowed, rel, errors)
            for n, it in enumerate(obj.get("items", [])):
                _flat_keys(it, item_allowed, "%s item %d" % (rel, n), errors)
                u = it.get("url")
                if u is not None and clean_url(u, set(allow["link_hosts"])) is None:
                    errors.append("%s item %d: url is not https on an allowed host" % (rel, n))
                for k in ("title", "content_text"):
                    if not isinstance(it.get(k), str):
                        errors.append("%s item %d: %s is not a string" % (rel, n, k))
                for k, cap in (("title", caps.get("title")), ("content_text", caps.get("text"))):
                    v = it.get(k)
                    if cap and isinstance(v, str) and len(v) > cap:
                        errors.append("%s item %d: %s is longer than %d characters" % (rel, n, k, cap))
                tag_cap = caps.get("tag")
                for t in it.get("tags", []) or []:
                    if tag_cap and isinstance(t, str) and len(t) > tag_cap:
                        errors.append("%s item %d: a tag is longer than %d characters" % (rel, n, tag_cap))
                for k in ("problem", "shipped"):
                    v = (it.get("_changelog") or {}).get(k)
                    if caps.get("text") and isinstance(v, str) and len(v) > caps["text"]:
                        errors.append("%s item %d: %s is longer than %d characters" % (rel, n, k, caps["text"]))
            ids = [it.get("id") for it in obj.get("items", [])]
            if len(ids) != len(set(ids)):
                errors.append("%s: duplicate item ids" % rel)
        for s in _strings(obj):
            norm, nows = compare_copies(s)
            for n, rx in enumerate(DENY_RES):
                if rx.search(s) or rx.search(norm):
                    errors.append("%s: text matches denylist rule %d" % (rel, n + 1))
            for n, rx in enumerate(NOSPACE_RES):
                if rx.search(nows):
                    errors.append("%s: text matches denylist rule %d" % (rel, len(DENY_RES) + n + 1))
            cmp_copy = html_compare_copy(s)
            for n, rx in enumerate(HTML_DENY_RES):
                if rx.search(cmp_copy):
                    errors.append("%s: text matches html rule %d" % (rel, n + 1))
    names = []
    for rel, obj in files.items():
        if rel != "index.json":
            meta = obj.get("_changelog", {})
            names += [meta.get("project", ""), meta.get("pillar", ""), obj.get("title", "")]
        else:
            for pr in obj.get("projects", []):
                names += [pr.get("project", ""), pr.get("pillar", ""), pr.get("title", "")]
    for n in names:
        if has_forbidden_name(n):
            errors.append("a project or pillar carries a forbidden name")
    return sorted(set(errors))


# ------------------------------------------------------------- output

def dumps(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_files(out_dir, files, remove=()):
    """Move staged bytes into place. Called only after validation."""
    os.makedirs(out_dir, exist_ok=True)
    for rel, data in files.items():
        dest = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = "%s.tmp-%d" % (dest, os.getpid())
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    for rel in remove:
        try:
            os.remove(os.path.join(out_dir, rel))
        except OSError:
            pass


def check_output_paths(out_dir, rels):
    """Refuse if the output dir, a pillar dir or a target file is or passes through a
    symlink, or if a resolved write path is not inside the resolved output dir."""
    if os.path.islink(out_dir):
        raise GenError("refused: the output directory is a symlink")
    real_out = os.path.realpath(out_dir)
    for rel in rels:
        cur = out_dir
        for part in rel.split("/"):
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                raise GenError("refused: an output path is or passes through a symlink")
        real = os.path.realpath(os.path.join(out_dir, rel))
        if not real.startswith(real_out + os.sep):
            raise GenError("refused: an output path resolves outside the output directory")


def existing_project_feeds(out_dir):
    """Every project feed file already present: {relpath: object}."""
    found = {}
    for pillar in sorted(os.listdir(out_dir)):
        d = os.path.join(out_dir, pillar)
        if pillar.startswith(".") or not SLUG_RE.match(pillar):
            continue
        if os.path.islink(d):
            raise GenError("refused: a pillar directory in the output is a symlink")
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(d, name)
            if os.path.islink(path):
                raise GenError("refused: a project file in the output is a symlink")
            try:
                with open(path, encoding="utf-8") as f:
                    obj = json.load(f)
            except (OSError, ValueError):
                raise GenError("refused: an existing project file is unreadable: %s/%s" % (pillar, name))
            if isinstance(obj, dict) and obj.get("version") == FEED_VERSION and "_changelog" in obj:
                found["%s/%s" % (pillar, name)] = obj
    return found


def run_public(args):
    allow = load_allowlist()
    check_slug(args.project, "project")
    check_slug(args.pillar, "pillar")
    if not SHA_RE.match(args.sha or ""):
        raise GenError("refused: --sha must be 7 to 64 lowercase hex characters")
    if not args.title or len(args.title) > 120 or "\n" in args.title:
        raise GenError("refused: --title must be one line of 1 to 120 characters")
    if not os.path.isdir(args.out):
        raise GenError("refused: --out must be an existing directory (a checkout of the feed repo)")
    text = read_source(args.source[0], args.out)
    entries = parse_entries(text, args.project)
    if not entries:
        raise GenError("refused: the source has no entries at all; the last good feed is kept")
    items = build_items(entries, args.project, False, set(allow["link_hosts"]))
    rel = "%s/%s.json" % (args.pillar, args.project)
    feeds = existing_project_feeds(args.out)
    feeds[rel] = project_feed(args.project, args.pillar, args.title, items, args.sha)
    ordered = [feeds[k] for k in sorted(feeds)]
    files = dict(feeds)
    files["all.json"] = merge_all(ordered)
    files["index.json"] = build_index(ordered)
    errors = validate_public(files, allow)
    if errors:
        raise GenError("validate_public failed, nothing written:\n  " + "\n  ".join(errors))
    check_output_paths(args.out, list(files))
    write_files(args.out, {k: dumps(v) for k, v in files.items()})
    print("wrote %d file(s): %s (%d public item(s) in %s)"
          % (len(files), ", ".join(sorted(files)), len(items), rel))


def _git_config_names_feed(dot_git):
    """True if the git config behind dot_git (a dir or a worktree file) names changelog-feed."""
    try:
        gitdir = dot_git
        if os.path.isfile(dot_git):
            with open(dot_git, encoding="utf-8", errors="replace") as f:
                line = f.read().strip()
            if not line.startswith("gitdir:"):
                return False
            gitdir = os.path.join(os.path.dirname(dot_git), line[len("gitdir:"):].strip())
        cands = [os.path.join(gitdir, "config")]
        cd = os.path.join(gitdir, "commondir")
        if os.path.isfile(cd):
            with open(cd, encoding="utf-8") as f:
                cands.append(os.path.join(gitdir, f.read().strip(), "config"))
        for c in cands:
            if os.path.isfile(c):
                with open(c, encoding="utf-8", errors="replace") as f:
                    if "changelog-feed" in f.read():
                        return True
    except OSError:
        pass
    return False


def inside_feed_checkout(path):
    """True if path, or any ancestor, looks like a checkout of the public feed repo."""
    d = os.path.realpath(path)
    while True:
        if (os.path.isfile(os.path.join(d, "allowlist.json"))
                and os.path.isfile(os.path.join(d, "gen", "changelog-gen.py"))):
            return True
        if _git_config_names_feed(os.path.join(d, ".git")):
            return True
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


def run_internal(args):
    allow = load_allowlist()
    if inside_feed_checkout(args.out):
        raise GenError("refused: internal output may not go into a checkout of the public feed repo")
    titles = {}
    for t in args.title or []:
        if "=" not in t:
            raise GenError("refused: --title in internal mode is PROJECT=TEXT")
        k, v = t.split("=", 1)
        titles[k] = v
    specs = []
    for s in args.source:
        if "=" not in s or "/" not in s.split("=", 1)[0]:
            raise GenError("refused: internal --source must be PILLAR/PROJECT=PATH")
        key, path = s.split("=", 1)
        pillar, project = key.split("/", 1)
        check_slug(pillar, "pillar")
        check_slug(project, "project")
        specs.append((pillar, project, path))
    if len({(p, j) for p, j, _ in specs}) != len(specs):
        raise GenError("refused: the same pillar/project twice")
    generated_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    feeds = {}
    for pillar, project, path in specs:
        text = read_source(path, args.out)
        entries = parse_entries(text, project)
        items = build_items(entries, project, True, set(allow["link_hosts"]))
        feeds["%s/%s.json" % (pillar, project)] = project_feed(
            project, pillar, titles.get(project, project), items, None, generated_at)
    ordered = [feeds[k] for k in sorted(feeds)]
    files = dict(feeds)
    files["all.json"] = merge_all(ordered, generated_at)
    files["index.json"] = build_index(ordered, generated_at)
    stale = []
    if os.path.isdir(args.out):
        stale = [k for k in existing_project_feeds(args.out) if k not in feeds]
    check_output_paths(args.out, list(files) + stale)
    write_files(args.out, {k: dumps(v) for k, v in files.items()}, stale)
    print("wrote %d file(s): %s" % (len(files), ", ".join(sorted(files))))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--internal", action="store_true", help="internal mode: every entry, several sources")
    ap.add_argument("--source", action="append", required=True,
                    help="public: FILE; internal: PILLAR/PROJECT=FILE (repeatable)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--project")
    ap.add_argument("--pillar")
    ap.add_argument("--title", action="append", help="public: TEXT; internal: PROJECT=TEXT (repeatable)")
    ap.add_argument("--sha", help="public: source commit SHA")
    args = ap.parse_args(argv)
    try:
        if args.internal:
            run_internal(args)
        else:
            if len(args.source) != 1 or not (args.project and args.pillar and args.title and args.sha):
                raise GenError("refused: public mode needs exactly one --source and --project, --pillar, --title, --sha")
            args.title = args.title[0] if len(args.title) == 1 else ""
            run_public(args)
    except GenError as e:
        sys.stderr.write("changelog-gen: %s\n" % e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
