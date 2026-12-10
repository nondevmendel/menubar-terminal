"""Docs browser/editor backend for the gs-docs repo (Gearsupply-com/gs-docs).

Every path the page sends is relative to ROOT and checked by _safe(): no
absolute paths, no '..', no .git, and the resolved real path (symlinks
followed) must stay inside ROOT. Saves commit that one file; only push()
pushes, and only when the page's Push button is clicked.

MENUBAR_DOCS_ROOT overrides the repo location (used for tests on a clone).
"""
import hashlib, json, os, re, subprocess, threading, time, urllib.parse

ROOT = os.path.realpath(os.path.expanduser(os.environ.get("MENUBAR_DOCS_ROOT", "~/Code/gs-docs")))
_IMG_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
              ".svg": "image/svg+xml", ".webp": "image/webp"}
_lock = threading.Lock()           # one save/commit/push at a time
_tree_cache = {"at": 0.0, "data": None}


class DocsError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def _safe(rel, exts=(".md",)):
    """Repo-relative path -> absolute path inside ROOT, or DocsError."""
    rel = (rel or "").strip().replace("\\", "/")
    parts = rel.split("/")
    if not rel or rel.startswith("/") or ".." in parts or ".git" in parts or "" in parts:
        raise DocsError("bad path")
    if os.path.splitext(rel)[1].lower() not in exts:
        raise DocsError("not an allowed file type")
    full = os.path.realpath(os.path.join(ROOT, rel))
    if not full.startswith(ROOT + os.sep):
        raise DocsError("path leaves the docs repo")
    return full


def _git(*args, timeout=30):
    r = subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def _frontmatter_title(full):
    try:
        with open(full, encoding="utf-8", errors="replace") as f:
            head = f.read(2048)
    except OSError:
        return None
    if head.startswith("---"):
        m = re.search(r"^title:\s*(.+?)\s*$", head.split("\n---", 1)[0], re.M)
        if m:
            return m.group(1).strip("'\"")
    m = re.search(r"^#\s+(.+)$", head, re.M)
    return m.group(1).strip() if m else None


# ── tree ──────────────────────────────────────────────────────────────────────

def _parse_summary():
    """SUMMARY.md (GitBook table of contents) -> [{title, children:[node]}] sections."""
    path = os.path.join(ROOT, "SUMMARY.md")
    sections, cur, stack = [], None, []
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return sections
    for line in lines:
        h = re.match(r"^##\s+(.+)$", line)
        if h:
            cur = {"title": h.group(1).strip(), "children": []}
            sections.append(cur); stack = []
            continue
        m = re.match(r"^(\s*)[*-]\s+\[(.+?)\]\((.+?)\)", line)
        if not m:
            continue
        if cur is None:
            cur = {"title": "", "children": []}; sections.append(cur)
        depth = len(m.group(1).expandtabs(2)) // 2
        node = {"title": m.group(2), "path": m.group(3).split("#")[0], "children": []}
        stack = stack[:depth]
        (stack[-1]["children"] if stack else cur["children"]).append(node)
        stack.append(node)
    return sections


def _all_md():
    out = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
        for f in files:
            if f.endswith(".md"):
                out.append(os.path.relpath(os.path.join(base, f), ROOT))
    return sorted(out)


def tree():
    """{sections, titles}: SUMMARY.md order first, then docs missing from it, by folder."""
    if _tree_cache["data"] and time.time() - _tree_cache["at"] < 30:
        return _tree_cache["data"]
    sections = _parse_summary()
    listed, titles = set(), {}

    def walk(nodes):
        for n in nodes:
            listed.add(n["path"]); titles[n["path"]] = n["title"]; walk(n["children"])
    for s in sections:
        walk(s["children"])
    extra = {}
    for rel in _all_md():
        if rel in listed or rel in ("SUMMARY.md",):
            continue
        t = _frontmatter_title(os.path.join(ROOT, rel)) or os.path.basename(rel)
        titles[rel] = t
        folder = os.path.dirname(rel) or "(top level)"
        extra.setdefault(folder, []).append({"title": t, "path": rel, "children": []})
    if extra:
        sections.append({"title": "Not in table of contents", "extra": True, "children": [
            {"title": folder, "folder": True, "children": sorted(docs, key=lambda d: d["title"].lower())}
            for folder, docs in sorted(extra.items())]})
    data = {"sections": sections, "titles": titles, "root": ROOT}
    _tree_cache.update(at=time.time(), data=data)
    return data


# ── search ────────────────────────────────────────────────────────────────────

def search(q, limit=60):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    titles = tree()["titles"]
    ql = q.lower()
    hits, seen = [], set()
    for path, t in titles.items():
        if path == "SUMMARY.md":
            continue
        if ql in t.lower() or ql in path.lower():
            hits.append({"path": path, "title": t, "snippet": "", "line": 0}); seen.add(path)
    try:
        r = subprocess.run(["rg", "-i", "-F", "-n", "-m", "6", "--no-heading", "-g", "*.md",
                            "-g", "!.git", "-g", "!SUMMARY.md", "--", q, "."], cwd=ROOT, capture_output=True,
                           text=True, timeout=10)
        lines = r.stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        lines = []
    for ln in lines:
        m = re.match(r"^\./(.+?):(\d+):(.*)$", ln)
        if not m:
            continue
        path, line, text = m.group(1), int(m.group(2)), m.group(3).strip()
        if (line <= 25 and re.match(r"^[\w-]+:\s", text)) or text.startswith("# ") or text == "---":
            if path not in seen:          # frontmatter / H1: counts as a hit, but no snippet
                seen.add(path)
                hits.append({"path": path, "title": titles.get(path) or path, "snippet": "", "line": 0})
            continue
        i = text.lower().find(ql)
        snip = (("…" if i > 60 else "") + text[max(0, i - 60):i + len(q) + 80]) if i >= 0 else text[:140]
        if path in seen:
            for h in hits:
                if h["path"] == path and not h["snippet"]:
                    h.update(snippet=snip, line=line)
            continue
        seen.add(path)
        hits.append({"path": path, "title": titles.get(path) or path, "snippet": snip, "line": line})
    return hits[:limit]


# ── read / save / push ────────────────────────────────────────────────────────

def _hash(b):
    return hashlib.sha1(b).hexdigest()


def status():
    _, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    code, ahead = _git("rev-list", "--count", "@{u}..HEAD")
    return {"branch": branch, "ahead": int(ahead) if code == 0 and ahead.isdigit() else None,
            "upstream": code == 0}


def read(rel):
    full = _safe(rel)
    if not os.path.isfile(full):
        raise DocsError("not found", 404)
    with open(full, "rb") as f:
        raw = f.read()
    return {"path": rel, "text": raw.decode("utf-8", errors="replace"), "hash": _hash(raw),
            "title": tree()["titles"].get(rel) or _frontmatter_title(full) or os.path.basename(rel)}


def raw_file(rel):
    full = _safe(rel, tuple(_IMG_TYPES))
    with open(full, "rb") as f:
        return f.read(), _IMG_TYPES[os.path.splitext(full)[1].lower()]


def _normalize(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    if text.lstrip().startswith("---"):
        text = text.lstrip()               # frontmatter must start on line 1
    return text.rstrip("\n") + "\n"


def save(rel, text, base_hash):
    full = _safe(rel)
    with _lock:
        if not os.path.isfile(full):
            raise DocsError("not found", 404)
        with open(full, "rb") as f:
            cur = f.read()
        if _hash(cur) != base_hash:
            raise DocsError("This file changed on disk since you opened it. Not saved. "
                            "Copy your text, reload the doc, then re-apply.", 409)
        new = _normalize(text).encode("utf-8")
        if new == cur:
            return {"hash": base_hash, "commit": None, "message": "No changes", **status()}
        tmp = full + ".menubar-tmp"
        with open(tmp, "wb") as f:
            f.write(new)
        os.chmod(tmp, os.stat(full).st_mode & 0o777)
        os.replace(tmp, full)
        code, out = _git("add", "--", rel)
        if code == 0:
            code, out = _git("commit", "-m", f"docs: edit {rel} (menubar)", "--only", "--", rel)
        _tree_cache["at"] = 0
        if code != 0:
            return {"hash": _hash(new), "commit": None, "error": f"Saved, but git commit failed: {out[-400:]}", **status()}
        _, sha = _git("rev-parse", "--short", "HEAD")
        return {"hash": _hash(new), "commit": sha, "message": f"Saved and committed {sha}", **status()}


def push():
    with _lock:
        code, out = _git("push", timeout=90)
    return {"ok": code == 0, "output": out[-800:], **status()}


# ── HTTP glue (server.py calls these) ─────────────────────────────────────────

def _call(fn):
    try:
        res = fn()
        if isinstance(res, tuple):
            return (200, res[1], res[0])
        return (200, "application/json", json.dumps(res).encode())
    except DocsError as e:
        return (e.code, "application/json", json.dumps({"error": str(e)}).encode())
    except FileNotFoundError:
        return (404, "application/json", b'{"error":"not found"}')
    except Exception as e:
        return (500, "application/json", json.dumps({"error": f"{type(e).__name__}: {e}"}).encode())


def http_get(path):
    u = urllib.parse.urlparse(path)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    routes = {"/api/docs/tree": tree, "/api/docs/status": status,
              "/api/docs/search": lambda: search(q.get("q", "")),
              "/api/docs/read": lambda: read(q.get("path", "")),
              "/api/docs/raw": lambda: raw_file(q.get("path", ""))}
    if u.path not in routes:
        return (404, "application/json", b'{"error":"unknown docs endpoint"}')
    return _call(routes[u.path])


def http_post(path, data):
    if path == "/api/docs/save":
        return _call(lambda: save(str(data.get("path", "")), str(data.get("text", "")), str(data.get("hash", ""))))
    if path == "/api/docs/push":
        return _call(push)
    return (404, "application/json", b'{"error":"unknown docs endpoint"}')
