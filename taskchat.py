"""The pinned "Tasks chat" tab: one long-running Claude conversation in
~/Code/gs-tasks with GitHub (gh) and file permissions pre-approved, for
creating, editing and bulk-updating tasks by chat.

The conversation keeps one session id (stored in ~/.menubar_terminal/taskchat.json),
so it resumes after Claude exits, the app restarts or the Mac reboots.
"""

import json, os, uuid

import session

NAME = "tasks-chat"
TITLE = "Tasks chat"
CWD = os.path.join(os.path.expanduser("~"), "Code", "gs-tasks")
_STATE = os.path.join(session._CACHE_DIR, "taskchat.json")
_PROMPT = os.path.join(session._CACHE_DIR, "taskchat-prompt.txt")
_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "taskchat.sh")

SYSTEM = """You are Mendel's running task chat, pinned in his menubar terminal.
You work in ~/Code/gs-tasks (repo Gearsupply-com/gs-tasks). Read AGENTS.md and README.md here before
your first change, and follow docs/library/rules/where-tasks-live.md in Gearsupply-com/gs-docs
(work that changes code goes in that code's repo; everything else in gs-tasks).

What he uses you for: creating tasks, editing them, and bulk changes (labels, assignees,
priorities, stakeholders, status, closing), plus questions about what is open. Use `gh`
(issue, label, project, api). He has pre-approved gh, git and file edits in this chat.

Rules for every new task: it gets a team: label and an assignee at creation, and is added to
its org-level GitHub Project board. Before creating, show the destination repo and the labels
you plan to use in one short line, unless he already gave them. For bulk edits, list what will
change (count + issue numbers) and then do it; don't ask twice. Keep replies short and plain.
"""

ALLOWED = ["Bash(gh:*)", "Bash(git:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(grep:*)",
           "Bash(jq:*)", "Read", "Edit", "Write", "Glob", "Grep"]


def _sid() -> str:
    try:
        with open(_STATE) as f:
            sid = json.load(f).get("sid")
            if sid:
                return sid
    except Exception:
        pass
    sid = str(uuid.uuid4())
    with open(_STATE, "w") as f:
        json.dump({"sid": sid}, f)
    return sid


def ensure() -> str:
    """Start the Tasks chat session if it isn't running. Returns its name."""
    if session._is_alive(session._sock_path(NAME)):
        return NAME
    with open(_PROMPT, "w") as f:
        f.write(SYSTEM)
    allowed = " ".join(f"'{a}'" for a in ALLOWED)
    cmd = f'exec /bin/zsh {json.dumps(_SCRIPT)} {_sid()} {json.dumps(_PROMPT)} {allowed}'
    session._start_master(NAME, CWD if os.path.isdir(CWD) else None, cmd)
    return NAME
