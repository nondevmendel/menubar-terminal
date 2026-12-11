"""Kanban board data: cards from gs-tasks issues, starred-email cards and open
Claude app sessions, plus Start Work links between cards and terminal tabs.

Everything here is READ-ONLY with respect to outside data, with one exception:
  - gs-tasks issues come from `gh issue list`; the only edit is set_label(),
    which Mendel triggers from the board's bulk "Set" menu
  - email cards come from Kanban Code's ~/.kanban-code/links.json (never written)
  - sessions come from the Claude app's claude-code-sessions/*.json (never written)
  - Working/Waiting state comes from ~/.kanban-code/hook-events.jsonl (never written)
The only files this module writes live in ~/.menubar_terminal/.
"""

import datetime, glob, json, os, shutil, subprocess, threading, time, uuid

import session
import due

HOME = os.path.expanduser("~")
_LINKS_JSON   = os.path.join(HOME, ".kanban-code", "links.json")
_HOOK_EVENTS  = os.path.join(HOME, ".kanban-code", "hook-events.jsonl")
_CLAUDE_SESS  = os.path.join(HOME, "Library", "Application Support", "Claude", "claude-code-sessions")
_BOARD_LINKS  = os.path.join(session._CACHE_DIR, "board_links.json")
_BOARD_PREFS  = os.path.join(session._CACHE_DIR, "board_prefs.json")
_BOARD_NOTES  = os.path.join(session._CACHE_DIR, "board_notes.json")
_PROMPT_DIR   = os.path.join(session._CACHE_DIR, "prompts")

ISSUE_REPO = "Gearsupply-com/gs-tasks"
ISSUE_CWD  = os.path.join(HOME, "Code", "gs-tasks")
PERSONAL_REPO = "Gearsupply-com/mr-personal"   # Mendel's personal tasks (where-tasks-live.md)
PERSONAL_CWD  = os.path.join(HOME, "Code", "mr-personal")
REPO_CWD = {ISSUE_REPO: ISSUE_CWD, PERSONAL_REPO: PERSONAL_CWD}
EMAIL_CWD  = os.path.join(HOME, "Code", "email-cards")

# LaunchAgent PATH is stripped (/usr/bin:/bin…), so resolve tools explicitly.
_GH = shutil.which("gh") or "/opt/homebrew/bin/gh"
_CLAUDE = shutil.which("claude") or os.path.join(HOME, ".local", "bin", "claude")

_ISSUE_TTL = 60  # seconds between gh refreshes
_issue_cache = {"at": 0.0, "open": [], "closed": [], "error": ""}   # issues carry "_repo"
_issue_lock = threading.Lock()


# ── small helpers ─────────────────────────────────────────────────────────────

def _read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


_write_lock = threading.Lock()


def _write_json(path, data) -> None:
    # The HTTP server is threaded: two saves at once used to share one .tmp
    # file and leave garbage at the end of the JSON. Unique tmp + a lock fixes it.
    with _write_lock:
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)


def _iso_to_ms(s) -> int:
    if not s:
        return 0
    try:
        return int(datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return 0


def _today_start_ms() -> int:
    d = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp() * 1000)


def _label_value(labels, prefix):
    for l in labels:
        if l.startswith(prefix):
            return l[len(prefix):]
    return ""


# ── gs-tasks issues (gh, cached) ──────────────────────────────────────────────

def _gh_issues(extra: list, repo: str = ISSUE_REPO) -> list:
    # gs-tasks: only issues assigned to Mendel; mr-personal is all his.
    mine = ["--assignee", "@me"] if repo == ISSUE_REPO else []
    r = subprocess.run(
        [_GH, "issue", "list", "-R", repo, *mine, "--limit", "300",
         "--json", "number,title,body,labels,updatedAt,createdAt,url,closedAt", *extra],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300] or "gh failed")
    out = json.loads(r.stdout or "[]")
    for i in out:
        i["_repo"] = repo
    return out


def refresh_issues(force: bool = False) -> None:
    with _issue_lock:
        if not force and time.time() - _issue_cache["at"] < _ISSUE_TTL:
            return
        try:
            today = datetime.date.today().isoformat()
            res = {}
            def _get(key, extra, repo):
                try:
                    res[key] = _gh_issues(extra, repo)
                except Exception as e:
                    res[key + "_err"] = e
            closed = ["--state", "closed", "--search", f"closed:>={today}"]
            ts = [threading.Thread(target=_get, args=("open", ["--state", "open"], ISSUE_REPO)),
                  threading.Thread(target=_get, args=("closed", closed, ISSUE_REPO)),
                  threading.Thread(target=_get, args=("popen", ["--state", "open"], PERSONAL_REPO)),
                  threading.Thread(target=_get, args=("pclosed", closed, PERSONAL_REPO)),
                  threading.Thread(target=due.refresh, args=(force,))]
            for t in ts: t.start()
            for t in ts: t.join()
            if "open_err" in res:
                raise res["open_err"]
            _issue_cache["open"] = res["open"] + res.get("popen", [])
            _issue_cache["closed"] = res.get("closed", []) + res.get("pclosed", [])
            _issue_cache["error"] = ""
        except Exception as e:
            _issue_cache["error"] = str(e)
        _issue_cache["at"] = time.time()


def _issue_card(i: dict, closed: bool) -> dict:
    labels = [l["name"] for l in i.get("labels", [])]
    status = _label_value(labels, "status:")
    column = "done" if closed else {"in-progress": "working", "needs-review": "waiting"}.get(status, "backlog")
    repo = i.get("_repo", ISSUE_REPO)
    personal = repo == PERSONAL_REPO
    return {
        # gs-tasks keeps the original "issue:N" ids so existing notes/links still match
        "id": f"issue:mr-personal:{i['number']}" if personal else f"issue:{i['number']}",
        "source": "issue", "number": i["number"], "repo": repo,
        "scope": "personal" if personal else "work", "due": due.due_for(repo, i["number"]),
        "title": i.get("title", ""), "body": i.get("body", "") or "", "url": i.get("url", ""),
        "labels": labels, "priority": _label_value(labels, "priority:"), "team": _label_value(labels, "team:"),
        "created": _iso_to_ms(i.get("createdAt")), "updated": _iso_to_ms(i.get("updatedAt")),
        "column": column, "cwd": REPO_CWD.get(repo, ISSUE_CWD),
    }


# ── starred-email cards (Kanban Code's links.json, read-only) ─────────────────

def _email_cards() -> list:
    data = _read_json(_LINKS_JSON, {})
    links = data.get("links", []) if isinstance(data, dict) else data
    out = []
    for c in links or []:
        if not isinstance(c, dict) or c.get("source") != "manual":
            continue
        if not str(c.get("projectPath", "")).rstrip("/").endswith("email-cards"):
            continue
        if c.get("manuallyArchived"):
            continue
        out.append({
            "id": f"email:{c.get('id')}", "source": "email", "number": 0,
            "title": c.get("name", "") or "(email)", "body": c.get("promptBody", "") or "",
            "url": "", "labels": [], "priority": "", "team": "",
            "created": _iso_to_ms(c.get("createdAt")), "updated": _iso_to_ms(c.get("updatedAt")),
            "column": "done" if c.get("column") == "done" else "backlog", "cwd": EMAIL_CWD,
        })
    return out


# ── hook events → Working / Waiting ───────────────────────────────────────────

_hook_cache = {"mtime": 0.0, "size": 0, "last": {}}


def _hook_last_events() -> dict:
    """{claude session id: (event, ms)} — latest event per session."""
    try:
        st = os.stat(_HOOK_EVENTS)
    except OSError:
        return {}
    if st.st_mtime == _hook_cache["mtime"] and st.st_size == _hook_cache["size"]:
        return _hook_cache["last"]
    last = {}
    try:
        with open(_HOOK_EVENTS) as f:
            for line in f:
                try:
                    d = json.loads(line)
                    last[d["sessionId"]] = (d.get("event", ""), _iso_to_ms(d.get("timestamp")))
                except Exception:
                    continue
    except OSError:
        return _hook_cache["last"]
    _hook_cache.update(mtime=st.st_mtime, size=st.st_size, last=last)
    return last


def _column_from_event(ev, default: str) -> str:
    if not ev:
        return default
    name, ms = ev
    if name == "UserPromptSubmit":
        return "working"
    if name in ("Stop", "Notification"):
        return "waiting"
    if name == "SessionEnd":
        return "done" if ms >= _today_start_ms() else default
    return default


# ── open Claude app sessions (read-only) ──────────────────────────────────────

_KEEP = ("sessionId", "cliSessionId", "title", "cwd", "createdAt", "lastActivityAt")
_sess_cache: dict = {}  # path -> (mtime, slim record or None if hidden)
_sess_lock = threading.Lock()


def _open_sessions() -> list:
    """Non-archived, non-routine Claude app sessions. The folder holds thousands
    of large records (~10 s to parse all), so each is re-read only when its
    mtime changes."""
    with _sess_lock:
        return _open_sessions_locked()


def _open_sessions_locked() -> list:
    seen = set()
    out = []
    for path in glob.glob(os.path.join(_CLAUDE_SESS, "*", "*", "local_*.json")):
        seen.add(path)
        try:
            mt = os.stat(path).st_mtime
        except OSError:
            continue
        hit = _sess_cache.get(path)
        if not hit or hit[0] != mt:
            d = _read_json(path, None)
            keep = None
            if isinstance(d, dict) and not d.get("isArchived") and not d.get("scheduledTaskId"):
                keep = {k: d.get(k) for k in _KEEP}
            hit = _sess_cache[path] = (mt, keep)
        if hit[1]:
            out.append(hit[1])
    for gone in set(_sess_cache) - seen:
        _sess_cache.pop(gone, None)
    return out


def _session_cards(events: dict) -> list:
    out = []
    for d in _open_sessions():
        cli = d.get("cliSessionId", "")
        ev = events.get(cli)
        try:
            last = int(d.get("lastActivityAt") or 0)
        except (TypeError, ValueError):
            last = 0
        column = _column_from_event(ev, "waiting")
        if column == "done":  # app keeps it open; ended CLI process just means idle
            column = "waiting"
        out.append({
            "id": f"session:{d.get('sessionId', cli)}", "source": "session", "number": 0,
            "title": d.get("title", "") or "(untitled session)", "body": "",
            "url": "", "labels": [], "priority": "", "team": "",
            "created": int(d.get("createdAt") or 0) if str(d.get("createdAt", "")).isdigit() else 0,
            "updated": last, "column": column, "cwd": d.get("cwd", ""),
            "cliSessionId": cli,
        })
    return out


def warm() -> None:
    """Fill the slow caches at app start so the first board open is instant."""
    threading.Thread(target=refresh_issues, daemon=True).start()
    _open_sessions()


# ── board assembly ────────────────────────────────────────────────────────────

def load_links() -> dict:
    return _read_json(_BOARD_LINKS, {})


def _issues_soon() -> None:
    """First call blocks (nothing to show yet); later calls refresh in the
    background so the board never waits on gh (~5-10 s)."""
    if _issue_cache["at"] == 0:
        refresh_issues()
    elif time.time() - _issue_cache["at"] >= _ISSUE_TTL and not _issue_lock.locked():
        threading.Thread(target=refresh_issues, daemon=True).start()


_labels_cache = {"at": 0.0, "names": []}


def repo_labels() -> list:
    """Every label defined in gs-tasks (cached 10 min), so the bulk Set menu
    offers all statuses/priorities/etc., not only ones some card already has."""
    if time.time() - _labels_cache["at"] > 600:
        _labels_cache["at"] = time.time()
        def _get():
            try:
                r = subprocess.run([_GH, "label", "list", "-R", ISSUE_REPO, "--limit", "300", "--json", "name"],
                                   capture_output=True, text=True, timeout=30)
                if r.returncode == 0:
                    _labels_cache["names"] = sorted(l["name"] for l in json.loads(r.stdout or "[]"))
            except Exception:
                pass
        threading.Thread(target=_get, daemon=True).start()
    return _labels_cache["names"]


def get_board(force: bool = False) -> dict:
    if force:
        refresh_issues(force=True)
    else:
        _issues_soon()
    events = _hook_last_events()
    links = load_links()
    notes = get_notes()
    live = {s["name"] for s in session._list_sessions_fast()}
    cards = [_issue_card(i, False) for i in _issue_cache["open"]]
    cards += [_issue_card(i, True) for i in _issue_cache["closed"]]
    cards += _email_cards()
    cards += _session_cards(events)
    for c in cards:
        c["note"] = notes.get(c["id"], "")
        link = links.get(c["id"])
        if not link:
            continue
        c["tab"] = link.get("tab", "")
        c["tabAlive"] = c["tab"] in live
        ev = events.get(link.get("claudeSession"))
        ended = not c["tabAlive"] or bool(ev and ev[0] == "SessionEnd")
        if c["column"] != "done" and not ended:
            c["column"] = _column_from_event(ev, "working")
            if c["column"] == "done":
                c["column"] = "waiting"
        if c["source"] != "issue" or c["column"] == "done":
            continue
        if not ended:
            _set_status(c, "in-progress", keep=("in-progress", "needs-review"))
        elif not link.get("reviewed"):
            # the Claude session on this task has ended: hand it back for review, once
            link["reviewed"] = True
            _write_json(_BOARD_LINKS, links)
            if "status:in-progress" in (c.get("labels") or []):
                _set_status(c, "needs-review", keep=("needs-review",))
    return {"cards": cards, "error": _issue_cache["error"], "issuesAt": int(_issue_cache["at"] * 1000),
            "repoLabels": repo_labels()}


# ── automatic status: a task you're working on in Claude is In progress ──────
_auto_status: set = set()   # (card id, status) already set this run (cache may lag behind GitHub)


def _set_status(card: dict, status: str, keep: tuple) -> None:
    """Set an open issue's status:* label to `status` (dropping its other one),
    unless it already has one of the `keep` statuses. Live Claude session ->
    in-progress (needs-review left alone); session ended -> needs-review.
    Runs in the background; the card shows it right away."""
    labels = card.get("labels") or []
    key = (card["id"], status)
    if key in _auto_status or any(l in [f"status:{k}" for k in keep] for l in labels):
        return
    _auto_status.add(key)
    _auto_status.discard((card["id"], "needs-review" if status == "in-progress" else "in-progress"))
    new = [l for l in labels if not l.startswith("status:")] + [f"status:{status}"]
    repo, n = card_repo_num(card["id"])

    def _write():
        # set_label reads the cached labels to decide what to change, so the cache
        # is only brought in step after GitHub has the new label
        res = set_label([card["id"]], "status", status)
        if res.get("errors"):
            print(f"[auto-status] {card['id']}: {res['errors']}", flush=True)
            _auto_status.discard(key)
            return
        for i in _issue_cache["open"]:
            if i.get("_repo", ISSUE_REPO) == repo and i["number"] == n:
                i["labels"] = [{"name": l} for l in new]
    card["labels"] = new   # this response shows it right away
    threading.Thread(target=_write, daemon=True).start()


# ── Start Work ────────────────────────────────────────────────────────────────

def _prompt_for(card: dict) -> str:
    if card["source"] == "issue":
        text = (f"Work on {card.get('repo', ISSUE_REPO).split('/')[-1]} issue #{card['number']}: {card['title']}\n"
                f"{card['url']}\n\n{card['body']}").strip()
    else:
        text = f"{card['title']}\n\n{card['body']}".strip()
    note = (card.get("note") or "").strip()
    if note:
        text = (f"Mendel's note on this card (his instruction; do this first, and if it "
                f"settles the card, just do it and report back):\n{note}\n\n---\n\n{text}")
    return text


def start_work(card: dict) -> dict:
    """Open a dtach session running `claude` in the card's folder with the card
    text as its first message. Returns {"tab": session name}."""
    os.makedirs(_PROMPT_DIR, exist_ok=True)
    sid = str(uuid.uuid4())
    prompt_path = os.path.join(_PROMPT_DIR, f"{sid}.txt")
    with open(prompt_path, "w") as f:
        f.write(_prompt_for(card))
    # Prompt goes through a file so no shell quoting of the card text is needed.
    # After claude exits the tab drops to a normal interactive shell.
    cmd = (f'"{_CLAUDE}" --chrome --session-id {sid} "$(cat {json.dumps(prompt_path)})"; '
           f'exec "$SHELL" -l')
    cwd = card.get("cwd") or HOME
    if not os.path.isdir(cwd):
        cwd = HOME
    name = session.start_command_session(cwd, cmd)
    links = load_links()
    links[card["id"]] = {"tab": name, "claudeSession": sid, "started": int(time.time() * 1000),
                         "title": card.get("title", "")}
    _write_json(_BOARD_LINKS, links)
    return {"tab": name, "claudeSession": sid}


def import_session(card: dict) -> dict:
    """Continue a Claude app chat in a terminal tab (`claude --resume`), full history.
    The app keeps its own entry for the old chat, frozen at this point; the live one
    shows up in the app again through Remote Control. Archive the old one by hand —
    this app never edits the Claude app's files."""
    cli = card.get("cliSessionId") or ""
    if not cli:
        return {"error": "this chat has no session id to resume"}
    cmd = f'"{_CLAUDE}" --chrome --resume {cli}; exec "$SHELL" -l'
    cwd = card.get("cwd") or HOME
    if not os.path.isdir(cwd):
        cwd = HOME
    name = session.start_command_session(cwd, cmd)
    links = load_links()
    links[card["id"]] = {"tab": name, "claudeSession": cli, "started": int(time.time() * 1000),
                         "title": card.get("title", ""), "imported": True}
    _write_json(_BOARD_LINKS, links)
    return {"tab": name, "claudeSession": cli}


# ── bulk label edit (the one write to GitHub) ─────────────────────────────────

def set_label(numbers: list, group: str, value: str) -> dict:
    """For each issue: drop its `group:*` labels and add `group:value`
    (value "" just removes). group "other" means an unprefixed label."""
    group = (group or "").strip()
    value = (value or "").strip()
    if not group or not numbers:
        return {"ok": 0, "errors": ["nothing to change"]}
    by_key = {(i.get("_repo", ISSUE_REPO), i["number"]): i for i in _issue_cache["open"] + _issue_cache["closed"]}
    new = value if group == "other" else (f"{group}:{value}" if value else "")
    ok, errors = 0, []
    def _one(repo, n):
        nonlocal ok
        labels = [l["name"] for l in by_key.get((repo, n), {}).get("labels", [])]
        old = [l for l in labels if (l == value if group == "other" else l.startswith(group + ":")) and l != new]
        if group == "other" and not value:
            old = []
        args = [_GH, "issue", "edit", str(n), "-R", repo]
        if new and new not in labels:
            args += ["--add-label", new]
        for l in old:
            args += ["--remove-label", l]
        if len(args) == 6:
            ok += 1
            return
        r = subprocess.run(args, capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            ok += 1
        else:
            errors.append(f"#{n}: {r.stderr.strip()[:160]}")
    ts = [threading.Thread(target=_one, args=card_repo_num(n)) for n in numbers]
    for t in ts: t.start()
    for t in ts: t.join()
    refresh_issues(force=True)
    return {"ok": ok, "errors": errors}


def move_card(card_id: str, group: str, value: str) -> dict:
    """A card dragged to another column. value "done" closes the issue; moving a
    closed (done) issue anywhere else reopens it, then sets the label."""
    repo, n = card_repo_num(card_id)
    closed = any(i.get("_repo", ISSUE_REPO) == repo and i["number"] == n for i in _issue_cache["closed"])
    def gh(*a):
        r = subprocess.run([_GH, "issue", *a, str(n), "-R", repo], capture_output=True, text=True, timeout=30)
        return "" if r.returncode == 0 else f"#{n}: {r.stderr.strip()[:160]}"
    if value == "done":
        err = "" if closed else gh("close")
        refresh_issues(force=True)
        return {"ok": 0 if err else 1, "errors": [err] if err else []}
    if closed:
        err = gh("reopen")
        if err:
            return {"ok": 0, "errors": [err]}
        refresh_issues(force=True)
    return set_label([card_id], group, value)


def card_repo_num(x) -> tuple:
    """An issue card id ("issue:86", "issue:mr-personal:14") or bare number → (repo, number)."""
    x = str(x)
    if x.startswith("issue:mr-personal:"):
        return PERSONAL_REPO, int(x.rsplit(":", 1)[1])
    return ISSUE_REPO, int(x.rsplit(":", 1)[-1])


def set_due(card_id: str, date: str) -> dict:
    repo, n = card_repo_num(card_id)
    return due.set_due(repo, n, (date or "").strip())


# ── notes (Mendel's quick instruction per card) ────────────────────────────────

def get_notes() -> dict:
    return _read_json(_BOARD_NOTES, {})


def set_note(card_id: str, note: str) -> None:
    if not card_id:
        return
    notes = get_notes()
    note = (note or "").strip()
    if note:
        notes[card_id] = note[:2000]
    else:
        notes.pop(card_id, None)
    _write_json(_BOARD_NOTES, notes)


# ── prefs (sort / filters) ────────────────────────────────────────────────────

def get_prefs() -> dict:
    return _read_json(_BOARD_PREFS, {})


def set_prefs(p: dict) -> None:
    if isinstance(p, dict):
        _write_json(_BOARD_PREFS, p)
