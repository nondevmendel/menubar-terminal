import asyncio, json, os, socket, threading, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer as HTTPServer, BaseHTTPRequestHandler

import websockets
import session
import projects
import stats as _stats
import board, taskchat

_DIR = os.path.dirname(os.path.abspath(__file__))
_HTML_PATH = os.path.join(_DIR, "terminal.html")
_LOCAL_FILES = {"board.js": "text/javascript", "board.css": "text/css"}  # served from disk, never cached

# ── port helpers ──────────────────────────────────────────────────────────────

def _free_port(start: int) -> int:
    for p in range(start, start + 200):
        with socket.socket() as s:
            try:   s.bind(("127.0.0.1", p)); return p
            except OSError: pass
    raise RuntimeError("No free port")

WS_PORT   = _free_port(57231)
HTTP_PORT = _free_port(57331)

# ── local asset cache ─────────────────────────────────────────────────────────

_CDN = {
    "xterm.js":           "https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.js",
    "xterm-fit.js":       "https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js",
    "xterm.css":          "https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.css",
    "xterm-web-links.js": "https://cdn.jsdelivr.net/npm/xterm-addon-web-links@0.9.0/lib/xterm-addon-web-links.js",
}
_assets: dict = {}

def _load_assets() -> None:
    for name, url in _CDN.items():
        path = os.path.join(session._CACHE_DIR, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                _assets[name] = f.read()
        else:
            print(f"[menubar-terminal] Downloading {name} …")
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    data = r.read()
                with open(path, "wb") as f:
                    f.write(data)
                _assets[name] = data
            except Exception as e:
                print(f"[menubar-terminal] WARNING: could not fetch {name}: {e}")

_load_assets()

# ── state ─────────────────────────────────────────────────────────────────────

_sessions: dict = {}

# ── WebSocket handlers ────────────────────────────────────────────────────────

def _ws_path(ws) -> str:
    if hasattr(ws, "request") and hasattr(ws.request, "path"):
        return ws.request.path
    return getattr(ws, "path", "/new")


async def pty_handler(ws, *_) -> None:
    raw = _ws_path(ws)
    parsed = urllib.parse.urlparse(raw)
    path = parsed.path.strip("/")
    qs = urllib.parse.parse_qs(parsed.query)
    cwd = urllib.parse.unquote(qs.get("cwd", [""])[0]) or None

    if path.startswith("attach/"):
        attach_to = path[len("attach/"):]
        # retire earlier viewers of this tab nobody is watching any more,
        # so its output is logged once and stale dtach clients don't pile up
        for k, old in list(_sessions.items()):
            if old.name == attach_to and not old.clients:
                old.close()
                _sessions.pop(k, None)
        s = session.PTYSession(attach_to=attach_to)
        key = f"attach-{id(s)}"
        _sessions[key] = s
    else:
        key = str(len(_sessions) + 1)
        _sessions[key] = session.PTYSession(cwd=cwd)

    s = _sessions[key]
    await ws.send(json.dumps({"type": "init", "name": s.name}))
    hist = session.hist_read(s.name)
    if hist:
        # replay what this tab printed before, then reset colours so the live redraw starts clean
        await ws.send(hist + b"\x1b[0m\r\n")
    s.clients.add(ws)   # live output only after the replay, so the order is right
    s.start_loop()

    watcher = asyncio.ensure_future(session._title_watcher(ws, s.name))
    try:
        async for msg in ws:
            if isinstance(msg, bytes):
                s.write(msg)
            else:
                try:
                    cmd = json.loads(msg)
                    if cmd.get("type") == "resize":
                        s.resize(int(cmd["rows"]), int(cmd["cols"]))
                except Exception:
                    s.write(msg.encode() if isinstance(msg, str) else msg)
    except Exception:
        pass
    finally:
        watcher.cancel()
        s.clients.discard(ws)


async def control_handler(ws, *_) -> None:
    try:
        async for msg in ws:
            try:
                cmd = json.loads(msg)
                action = cmd.get("action")
                if action == "list":
                    sessions_list = await asyncio.get_running_loop().run_in_executor(
                        None, session._list_sessions)
                    await ws.send(json.dumps({"type": "sessions", "data": sessions_list}))
                elif action == "kill":
                    name = cmd.get("name", "")
                    await asyncio.get_running_loop().run_in_executor(
                        None, lambda: session._kill_session(name))
                    await asyncio.get_running_loop().run_in_executor(None, session._save_sessions)
            except Exception:
                pass
    except Exception:
        pass


async def ws_router(ws, *args) -> None:
    path = _ws_path(ws)
    if path.startswith("/control"):
        await control_handler(ws, *args)
    else:
        await pty_handler(ws, *args)

# ── HTTP server ───────────────────────────────────────────────────────────────

# The default listen backlog is 5. A page load fires ~8 requests at once (plus
# the board and stats polls), and on macOS the overflow is a connection reset:
# board.js would sometimes fail to load and the board stayed blank.
HTTPServer.request_queue_size = 128
HTTPServer.daemon_threads = True


class _HTMLHandler(BaseHTTPRequestHandler):
    _types = {".js": "text/javascript", ".css": "text/css"}

    def do_GET(self):
        if self.path == "/api/status":
            body = json.dumps({
                "restored": session._sessions_were_restored,
                "sessions": [s["name"] for s in session._list_sessions()],
            }).encode()
            self._send(200, "application/json", body)
            return
        if self.path == "/api/projects":
            projects.sync_claude_projects()
            projects.sync_git_repos()
            body = json.dumps(projects.load()).encode()
            self._send(200, "application/json", body)
            return
        if self.path == "/api/stats":
            body = json.dumps(_stats.get()).encode()
            self._send(200, "application/json", body)
            return
        if self.path.startswith("/api/board/tabs"):
            # tab names started from board cards: hidden from the tab bar and Sessions list
            tabs_ = sorted({l.get("tab") for l in board.load_links().values() if l.get("tab")})
            self._send(200, "application/json", json.dumps(tabs_).encode(), no_cache=True)
            return
        if self.path.startswith("/api/board/prefs"):
            self._send(200, "application/json", json.dumps(board.get_prefs()).encode())
            return
        if self.path.startswith("/api/board"):
            force = "refresh=1" in self.path
            try:
                body = json.dumps(board.get_board(force=force)).encode()
            except Exception as e:
                body = json.dumps({"cards": [], "error": f"board error: {e}"}).encode()
            self._send(200, "application/json", body, no_cache=True)
            return
        name = self.path.lstrip("/").split("?")[0]
        if name in _LOCAL_FILES:
            try:
                with open(os.path.join(_DIR, name), "rb") as f:
                    self._send(200, _LOCAL_FILES[name], f.read(), no_cache=True)
            except OSError:
                self._send(404, "text/plain", b"")
            return
        if name in _assets:
            body = _assets[name]
            ct   = self._types.get(os.path.splitext(name)[1], "application/octet-stream")
            self._send(200, ct, body)
        else:
            try:
                with open(_HTML_PATH, "rb") as f:
                    body = f.read().replace(b"%%WS_PORT%%", str(WS_PORT).encode())
            except OSError as e:
                body = f"terminal.html not found: {e}".encode()
            self._send(200, "text/html; charset=utf-8", body, no_cache=True)

    def _send(self, code, ct, body, no_cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            return json.loads(self.rfile.read(length))
        except Exception:
            return {}

    def do_POST(self):
        data = self._read_json_body()
        if self.path == "/api/stats/reset-tokens":
            _stats.reset_tokens()
            self._send(200, "text/plain", b"")
            return
        if self.path == "/api/board/prefs":
            board.set_prefs(data)
            self._send(200, "text/plain", b"")
            return
        if self.path == "/api/taskchat":
            try:
                self._send(200, "application/json", json.dumps({"name": taskchat.ensure()}).encode())
            except Exception as e:
                self._send(500, "application/json", json.dumps({"error": str(e)}).encode())
            return
        if self.path == "/api/board/due":
            res = board.set_due(str(data.get("id", "")), str(data.get("date", "")))
            self._send(200, "application/json", json.dumps(res).encode())
            return
        if self.path == "/api/board/move":
            res = board.move_card(str(data.get("id", "")), str(data.get("group", "")), str(data.get("value", "")))
            self._send(200, "application/json", json.dumps(res).encode())
            return
        if self.path == "/api/board/labels":
            res = board.set_label(data.get("numbers") or [], str(data.get("group", "")), str(data.get("value", "")))
            self._send(200, "application/json", json.dumps(res).encode())
            return
        if self.path == "/api/board/note":
            board.set_note(str(data.get("id", "")), str(data.get("note", "")))
            self._send(200, "text/plain", b"")
            return
        if self.path == "/api/board/import":
            card = next((c for c in board.get_board()["cards"] if c["id"] == data.get("id")), None)
            if not card or card["source"] != "session":
                self._send(404, "application/json", b'{"error":"session card not found"}')
                return
            try:
                self._send(200, "application/json", json.dumps(board.import_session(card)).encode())
            except Exception as e:
                self._send(500, "application/json", json.dumps({"error": str(e)}).encode())
            return
        if self.path == "/api/board/start":
            card = next((c for c in board.get_board()["cards"] if c["id"] == data.get("id")), None)
            if not card or card["source"] not in ("issue", "email"):
                self._send(404, "application/json", b'{"error":"card not found"}')
                return
            try:
                res = board.start_work(card)
                self._send(200, "application/json", json.dumps(res).encode())
            except Exception as e:
                self._send(500, "application/json", json.dumps({"error": str(e)}).encode())
            return
        if self.path == "/api/projects":
            path = data.get("path", "").strip()
            if path:
                projects.add(path)
        self._send(200, "text/plain", b"")

    def do_DELETE(self):
        data = self._read_json_body()
        if self.path == "/api/projects":
            path = data.get("path", "").strip()
            if path:
                projects.remove(path)
        self._send(200, "text/plain", b"")

    def log_message(self, *_): pass

# ── server thread ─────────────────────────────────────────────────────────────

def _run_ws_server() -> None:
    async def _periodic_save():
        while True:
            await asyncio.sleep(300)
            await asyncio.get_running_loop().run_in_executor(None, session._save_sessions)

    async def _main():
        session._restore_sessions()
        threading.Thread(target=board.warm, daemon=True).start()  # gh + session records
        projects.sync_claude_projects()
        projects.sync_git_repos()
        http = HTTPServer(("127.0.0.1", HTTP_PORT), _HTMLHandler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        async with websockets.serve(ws_router, "127.0.0.1", WS_PORT):
            print(f"[menubar-terminal] http://127.0.0.1:{HTTP_PORT}  ws://127.0.0.1:{WS_PORT}")
            asyncio.ensure_future(_periodic_save())
            await asyncio.Future()

    asyncio.run(_main())
