"""Session manager using dtach for PTY persistence.

dtach is a minimal (~500 LOC C) attach/detach tool. Unlike tmux it does
no terminal multiplexing, no clipboard handling, no mouse interception —
it is a pure passthrough between the client PTY and the master shell PTY.

Architecture per session:
    dtach -N <socket> -E -z <shell> -l    ← master (foreground, runs shell)
    dtach -a <socket> -E                  ← client (one per WebSocket attach)

Persistence model (same as the previous tmux setup): on save we record
{name, cwd} pairs in saved_sessions.json; on next launch we recreate empty
detached masters at those cwds. Running state is not preserved across
reboots (this was the actual behavior with tmux too; tmux-resurrect was
mentioned in the README but never wired up in code).
"""

import os, json, subprocess, shutil, time, asyncio, pty, select, struct, fcntl, termios, signal
import socket as _socket
import stats as _stats

# Use the wrapper .app's dtach so macOS attributes TCC permission prompts
# (e.g. App Management when a child shell runs osascript) to a stable .app
# identity that the user can pin in System Settings → Privacy & Security →
# App Management via the + button. Raw /opt/homebrew/bin/dtach cannot be
# pinned there because the picker only accepts .app bundles.
_WRAPPER_DTACH = "/Applications/Claude Applications/menubar-terminal/DtachLauncher.app/Contents/MacOS/dtach"
_DTACH_BIN = _WRAPPER_DTACH if os.path.exists(_WRAPPER_DTACH) else (shutil.which("dtach") or "/opt/homebrew/bin/dtach")

_CACHE_DIR = os.path.expanduser("~/.menubar_terminal")
_SOCK_DIR  = os.path.join(_CACHE_DIR, "sockets")
os.makedirs(_SOCK_DIR, exist_ok=True)

_SAVED_SESSIONS_PATH = os.path.join(_CACHE_DIR, "saved_sessions.json")

# Foreground commands that are opaque to us: when one of these is the
# foreground process we only ever see the local proxy (e.g. `ssh`), never
# what's actually running on the far end. Reporting it as the tab title would
# overwrite the title the remote program sets via OSC (e.g. Claude Code's
# conversation topic), so we report "" and let that OSC title own the tab.
_OPAQUE_FG = {"ssh", "mosh", "mosh-client", "et", "sshpass", "telnet", "tmux", "screen"}

_sessions_were_restored: bool = False
_session_counter: int = 0
_master_pids: dict = {}  # name -> pid (in-memory cache, repopulated from .pid sidecar)
_tracked_pids: set = set()  # dtach masters we Popen'd; reaped on demand to prevent zombies


def _reap_tracked() -> None:
    """Non-blocking reap of any tracked dtach masters that have exited.

    Without this, killed dtach processes accumulate as <defunct> children of
    the Python process — invisible to users but slowly leaking PIDs.
    """
    for pid in list(_tracked_pids):
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done != 0:
                _tracked_pids.discard(pid)
        except ChildProcessError:
            _tracked_pids.discard(pid)
        except OSError:
            pass


def _sock_path(name: str) -> str:
    return os.path.join(_SOCK_DIR, f"{name}.sock")


def _pid_path(name: str) -> str:
    return os.path.join(_SOCK_DIR, f"{name}.pid")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def _is_alive(sock_path: str) -> bool:
    if not os.path.exists(sock_path):
        return False
    s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    s.settimeout(0.1)
    try:
        s.connect(sock_path)
        s.close()
        return True
    except OSError:
        try: os.unlink(sock_path)
        except OSError: pass
        return False


def _master_pid(name: str):
    pid = _master_pids.get(name)
    if pid and _pid_alive(pid):
        return pid
    try:
        with open(_pid_path(name)) as f:
            pid = int(f.read().strip())
        if _pid_alive(pid):
            _master_pids[name] = pid
            return pid
    except Exception:
        pass
    return None


_SHELLS = {"zsh", "bash", "fish", "sh", "login"}
_BOARD_LINKS_PATH = os.path.join(_CACHE_DIR, "board_links.json")


def _board_title(name: str) -> str:
    """Card title for a tab started from the board (Start Work / Go), else ""."""
    try:
        with open(_BOARD_LINKS_PATH) as f:
            links = json.load(f)
        for link in links.values():
            if link.get("tab") == name and link.get("title"):
                return link["title"]
    except Exception:
        pass
    return ""


def _proc_cwd(pid: str) -> str:
    try:
        r = subprocess.run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines():
            if line.startswith("n"):
                return line[1:]
    except Exception:
        pass
    return ""


def tab_title(name: str):
    """(title, fixed) for a tab. Board tabs keep their card title (fixed=True).
    A plain shell is named after its folder instead of "zsh"; other programs by
    their command name (and they may then set their own title over OSC)."""
    if name == "tasks-chat":
        return "Tasks chat", True
    t = _board_title(name)
    if t:
        return t, True
    fg, pid = _foreground_proc(name)
    if fg in _SHELLS and pid:
        cwd = _proc_cwd(pid)
        home = os.path.expanduser("~")
        if cwd:
            return ("~" if cwd == home else os.path.basename(cwd.rstrip("/")) or cwd), False
    return fg, False


def _foreground_command(name: str) -> str:
    return _foreground_proc(name)[0]


def _foreground_proc(name: str):
    """Return the name of the foreground process on this session's PTY (e.g. 'vim').

    Walks: dtach master → its shell child → that shell's tty → foreground proc on tty.
    """
    pid = _master_pid(name)
    if not pid:
        return "", ""
    try:
        r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=2)
        child = (r.stdout.strip().split("\n") or [""])[0]
        if not child:
            return "", ""
        r = subprocess.run(["ps", "-o", "tty=", "-p", child], capture_output=True, text=True, timeout=2)
        tty = r.stdout.strip()
        if not tty:
            return "", ""
        r = subprocess.run(["ps", "-t", tty, "-o", "stat=,pid=,comm="], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) == 3 and "+" in parts[0]:
                cmd = parts[2].split("/")[-1].lstrip("-")
                return ("", "") if cmd in _OPAQUE_FG else (cmd, parts[1])
        return "", ""
    except Exception:
        return "", ""


# Markers that identify an ssh connection to the gs_bot host, used to color
# the tab. Both the Tailscale IP and the ssh user/alias are checked.
_GS_BOT_MARKERS = ("100.71.105.125", "gs_bot")


def _session_host(name: str) -> str:
    """Return 'gs' if this session has an ssh connection to gs_bot anywhere in
    its process tree, else 'mbp'. Drives the per-host tab color, so it tracks
    the live state (a plain tab that sshes into gs_bot becomes 'gs' too)."""
    pid = _master_pid(name)
    if not pid:
        return "mbp"
    kids = _child_pids(pid)
    if not kids:
        return "mbp"
    try:
        r = subprocess.run(["ps", "-o", "command=", "-p", ",".join(map(str, kids))],
                           capture_output=True, text=True, timeout=1)
        out = r.stdout
        if "ssh" in out and any(m in out for m in _GS_BOT_MARKERS):
            return "gs"
    except OSError:
        pass
    return "mbp"


def _session_cwd(name: str) -> str:
    """Return the cwd of the session's shell (for save_sessions)."""
    pid = _master_pid(name)
    if not pid:
        return os.path.expanduser("~")
    try:
        r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=1)
        child = (r.stdout.strip().split("\n") or [""])[0]
        if not child:
            return os.path.expanduser("~")
        r = subprocess.run(["lsof", "-a", "-p", child, "-d", "cwd", "-Fn"],
                           capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines():
            if line.startswith("n"):
                return line[1:]
    except Exception:
        pass
    return os.path.expanduser("~")


def _list_sessions() -> list:
    _reap_tracked()
    sessions = []
    if not os.path.isdir(_SOCK_DIR):
        return sessions
    for f in sorted(os.listdir(_SOCK_DIR)):
        if not f.endswith(".sock"):
            continue
        name = f[:-5]
        if not _is_alive(_sock_path(name)):
            try: os.unlink(_pid_path(name))
            except OSError: pass
            _master_pids.pop(name, None)
            continue
        sessions.append({
            "name":     name,
            "windows":  1,
            "attached": False,
            "title":    tab_title(name)[0],
        })
    return sessions


def _list_sessions_fast() -> list:
    """Live session names only — no per-session ps/pgrep calls (for the board)."""
    out = []
    if not os.path.isdir(_SOCK_DIR):
        return out
    for f in sorted(os.listdir(_SOCK_DIR)):
        if f.endswith(".sock") and _is_alive(_sock_path(f[:-5])):
            out.append({"name": f[:-5]})
    return out


def start_command_session(cwd: str, command: str) -> str:
    """Start a new detached tab-N session whose shell runs `command` first.
    Returns the session name; the frontend attaches to it like any other tab."""
    global _session_counter
    _sync_session_counter()
    _session_counter += 1
    name = f"tab-{_session_counter}"
    _start_master(name, cwd, command)
    return name


def _sync_session_counter() -> None:
    global _session_counter
    for s in _list_sessions():
        name = s["name"]
        if name.startswith("tab-"):
            try:
                n = int(name[4:])
                if n > _session_counter:
                    _session_counter = n
            except ValueError:
                pass


def _start_master(name: str, cwd: str = None, command: str = None) -> int:
    """Start a dtach master in the background. Returns its PID."""
    sock = _sock_path(name)
    if _is_alive(sock):
        return _master_pid(name)
    shell = os.environ.get("SHELL", "/bin/zsh")
    start_dir = cwd if (cwd and os.path.isdir(cwd)) else os.path.expanduser("~")
    # TERM_PROGRAM=wezterm signals Claude Code that it's running in a
    # non-Apple terminal. Prepending our shim dir to PATH puts a no-op
    # osascript ahead of /usr/bin/osascript, which is what was actually
    # triggering the "DtachLauncher would like to access data from other
    # apps" TCC prompt. Ad-hoc-signed bundles can't persist user Allow
    # clicks for SystemPolicyAppData, so the only durable fix is to never
    # execute osascript in the first place. The shim logs each call to
    # /tmp/osascript-shim.log for visibility, then exits 0.
    _project_dir = "/Applications/Claude Applications/menubar-terminal"
    env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor",
           "TERM_PROGRAM": "wezterm",
           "ZDOTDIR": f"{_project_dir}/zdotdir",
           "PATH": f"{_project_dir}/bin:{os.environ.get('PATH', '')}"}
    # remove stale socket
    try: os.unlink(sock)
    except OSError: pass
    # -N keeps dtach as the foreground process (no second fork), so Popen.pid IS the master pid
    # -E disables the detach key (^\) since we drive attach/detach from the app
    # -z disables suspend-key handling
    proc = subprocess.Popen(
        [_DTACH_BIN, "-N", sock, "-E", "-z", shell, "-l"] +
        (["-i", "-c", command] if command else []),
        cwd=start_dir, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # wait briefly for socket to appear (dtach creates it after fork)
    for _ in range(100):
        if os.path.exists(sock):
            break
        time.sleep(0.02)
    _master_pids[name] = proc.pid
    _tracked_pids.add(proc.pid)
    try:
        with open(_pid_path(name), "w") as f:
            f.write(str(proc.pid))
    except OSError:
        pass
    return proc.pid


def _child_pids(pid: int) -> list[int]:
    """Return all descendant PIDs of pid."""
    try:
        r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=2)
        children = [int(p) for p in r.stdout.split() if p.strip()]
    except Exception:
        children = []
    result = []
    for child in children:
        result.append(child)
        result.extend(_child_pids(child))
    return result


def _kill_session(name: str) -> None:
    hist_drop(name)
    pid = _master_pid(name)
    if pid:
        # SIGTERM any SSH child processes first so the remote end gets a clean
        # hangup instead of an abrupt drop (which leaves tmux sessions orphaned).
        for child in _child_pids(pid):
            try:
                r = subprocess.run(["ps", "-o", "comm=", "-p", str(child)],
                                   capture_output=True, text=True, timeout=1)
                if "ssh" in r.stdout.lower():
                    os.kill(child, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.3)
        try: os.kill(pid, signal.SIGKILL)
        except OSError: pass
    try: os.unlink(_sock_path(name))
    except OSError: pass
    try: os.unlink(_pid_path(name))
    except OSError: pass
    _master_pids.pop(name, None)
    # Give the kernel a moment to finalize the exit, then reap any zombies
    # this kill (or any earlier kill) produced.
    time.sleep(0.05)
    _reap_tracked()


def _save_sessions() -> None:
    _reap_tracked()
    sessions = _list_sessions()
    if not sessions:
        return
    payload = [{"name": s["name"], "cwd": _session_cwd(s["name"])} for s in sessions]
    try:
        with open(_SAVED_SESSIONS_PATH, "w") as f:
            json.dump(payload, f)
    except Exception as e:
        print(f"[menubar-terminal] save-sessions error: {e}", flush=True)


def _migrate_from_tmux() -> None:
    """Kill the legacy tmux server from the previous tmux-based implementation.

    Saved-sessions JSON is forward-compatible (same {name, cwd} schema), so the
    next call to _restore_sessions will recreate the sessions as dtach masters.
    """
    # LaunchAgent runs with a stripped PATH that omits /opt/homebrew/bin, so
    # shutil.which("tmux") returns None even when tmux is installed. Try both.
    tmux_bin = shutil.which("tmux") or "/opt/homebrew/bin/tmux"
    if not os.path.exists(tmux_bin):
        return
    try:
        subprocess.run([tmux_bin, "-L", "menubar_terminal", "kill-server"],
                       capture_output=True, timeout=2)
    except Exception:
        pass


def _restore_sessions() -> None:
    global _sessions_were_restored
    _migrate_from_tmux()
    # already live? (e.g. server restarted but dtach masters survived)
    if _list_sessions():
        _sync_session_counter()
        return
    if not os.path.exists(_SAVED_SESSIONS_PATH):
        return
    try:
        with open(_SAVED_SESSIONS_PATH) as f:
            saved = json.load(f)
    except Exception:
        return
    restored = 0
    for s in saved:
        name = s.get("name", "")
        cwd  = s.get("cwd", os.path.expanduser("~"))
        if not name or name == "tasks-chat" or _is_alive(_sock_path(name)):
            continue  # tasks-chat is recreated with its command by taskchat.ensure()
        _start_master(name, cwd)
        restored += 1
    if restored:
        _sessions_were_restored = True
        print(f"[menubar-terminal] restored {restored} session(s)", flush=True)
    _sync_session_counter()


# ── scrollback: dtach keeps no history, so a re-attached tab would start blank.
# Every byte a tab prints is appended to history/<name>.log (trimmed to the
# last _HIST_MAX bytes) and replayed into the fresh screen on attach.
_HIST_DIR = os.path.join(_CACHE_DIR, "history")
_HIST_MAX = 2 * 1024 * 1024


def _hist_path(name: str) -> str:
    return os.path.join(_HIST_DIR, f"{name}.log")


def hist_append(name: str, data: bytes) -> None:
    try:
        os.makedirs(_HIST_DIR, exist_ok=True)
        p = _hist_path(name)
        with open(p, "ab") as f:
            f.write(data)
            size = f.tell()
        if size > _HIST_MAX * 1.5:
            with open(p, "rb") as f:
                f.seek(size - _HIST_MAX)
                keep = f.read()
            nl = keep.find(b"\n")  # start on a line boundary
            with open(p, "wb") as f:
                f.write(keep[nl + 1:] if 0 <= nl < 4096 else keep)
    except OSError:
        pass


def hist_read(name: str) -> bytes:
    try:
        with open(_hist_path(name), "rb") as f:
            return f.read()
    except OSError:
        return b""


def hist_drop(name: str) -> None:
    try:
        os.remove(_hist_path(name))
    except OSError:
        pass


class PTYSession:
    """One pseudo-terminal wrapping a `dtach -a` client attached to a master."""

    def __init__(self, attach_to: str = None, cwd: str = None) -> None:
        global _session_counter
        self.clients: set = set()
        self._loop_running = False
        self.retired = False
        _project_dir = "/Applications/Claude Applications/menubar-terminal"
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor",
               "TERM_PROGRAM": "wezterm",
               "ZDOTDIR": f"{_project_dir}/zdotdir",
               "PATH": f"{_project_dir}/bin:{os.environ.get('PATH', '')}"}

        if attach_to:
            self.name = attach_to
            if not _is_alive(_sock_path(attach_to)):
                _start_master(attach_to, cwd)
        else:
            _session_counter += 1
            self.name = f"tab-{_session_counter}"
            _start_master(self.name, cwd)

        sock = _sock_path(self.name)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.execve(_DTACH_BIN, [_DTACH_BIN, "-a", sock, "-E"], env)
            except Exception:
                os._exit(1)
        # Track the dtach -a client too — it exits on socket-EOF when the master
        # is killed, and would zombie otherwise.
        _tracked_pids.add(self.pid)
        fl = fcntl.fcntl(self.fd, fcntl.F_GETFL)
        fcntl.fcntl(self.fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)

    def resize(self, rows: int, cols: int) -> None:
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def write(self, data: bytes) -> None:
        # PTY fd is non-blocking (set in __init__); os.write may return EAGAIN
        # when the kernel input buffer (~1KB on macOS) fills. We must drain via
        # select() rather than dropping bytes, which previously silently
        # truncated multi-line pastes mid-stream.
        if b"\x1b[200~" in data or b"\x1b[201~" in data or len(data) > 200:
            head = data[:120].replace(b"\x1b", b"<ESC>")
            tail = data[-60:].replace(b"\x1b", b"<ESC>")
            print(f"[pty-write {self.name}] {len(data)}B head={head!r} tail={tail!r}", flush=True)
        n = 0
        while n < len(data):
            try:
                wrote = os.write(self.fd, data[n:])
                if wrote <= 0: break
                n += wrote
            except BlockingIOError:
                _, w, _ = select.select([], [self.fd], [], 5.0)
                if not w:
                    print(f"[pty-write {self.name}] write stalled at {n}/{len(data)}", flush=True)
                    return
            except OSError as e:
                print(f"[pty-write {self.name}] OSError at {n}/{len(data)}: {e}", flush=True)
                return
        if n != len(data):
            print(f"[pty-write {self.name}] SHORT {n}/{len(data)}", flush=True)

    async def _read_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                r, _, _ = await loop.run_in_executor(
                    None, select.select, [self.fd], [], [], 0.05)
                if r:
                    data = os.read(self.fd, 65536)
                    if not data:
                        break
                    _stats.scan_output(data)
                    if not self.retired:
                        hist_append(self.name, data)
                    dead: set = set()
                    for ws in list(self.clients):
                        try:    await ws.send(data)
                        except: dead.add(ws)
                    self.clients -= dead
            except (OSError, ValueError): break
            except: await asyncio.sleep(0.05)

    def close(self) -> None:
        """Drop this viewer (the dtach -a client); the tab's session keeps running."""
        self.retired = True
        try: os.kill(self.pid, signal.SIGTERM)
        except OSError: pass
        try: os.close(self.fd)
        except OSError: pass

    def start_loop(self) -> None:
        if not self._loop_running:
            self._loop_running = True
            asyncio.ensure_future(self._read_loop())


async def _title_watcher(ws, session_name: str) -> None:
    last = ""
    last_host = ""
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(1)
        try:
            title, fixed = await loop.run_in_executor(None, lambda: tab_title(session_name))
            if title and title != last:
                last = title
                await ws.send(json.dumps({"type": "title", "title": title, "fixed": fixed}))
            host = await loop.run_in_executor(None, lambda: _session_host(session_name))
            if host != last_host:
                last_host = host
                await ws.send(json.dumps({"type": "host", "host": host}))
        except Exception:
            return
