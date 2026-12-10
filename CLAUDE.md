# Menubar Terminal

macOS menu bar terminal with tabs. Click ⌨ in the menu bar → floating xterm.js terminal. Sessions persist across popover-close and app crashes via dtach; empty shells are recreated on reboot.

## Files
- `menubar_terminal.py` — entry point; single-instance lock on 127.0.0.1:57230
- `ui.py` — NSStatusBar item, NSPopover, WKWebView, clipboard bridge
- `server.py` — HTTP (port 57331+) serves `terminal.html`; WebSocket (port 57231+) bridges xterm.js ↔ PTY
- `session.py` — dtach session lifecycle: create/attach/kill/persist
- `projects.py` — project bookmarks sidebar (reads `~/.claude/projects`)
- `stats.py` — daily usage stats; token count parser scraping xterm output
- `terminal.html` — xterm.js frontend
- `taskchat.py` + `bin/taskchat.sh` — the Tasks chat (dtach session `tasks-chat`), shown in a floating bottom-right panel toggled by the round chat button at the bottom right or ⌘J — not in the tab bar: one long-running Claude conversation in `~/Code/gs-tasks` with gh/git/file tools pre-approved (`--allowedTools`, accept-edits mode) and task-filing rules in an appended system prompt. Fixed session id in `~/.menubar_terminal/taskchat.json`, so it resumes after exit, restart or reboot. Started by `POST /api/taskchat` on popover load
- `board.py` — kanban board data: gs-tasks issues (`gh`, 60 s cache), email cards (Kanban Code `~/.kanban-code/links.json`, read-only), open Claude app sessions (mtime-cached), Working/Waiting from `~/.kanban-code/hook-events.jsonl`, Start Work
- `docs.py` + `docs.js` / `docs.css` — gs-docs browser/editor. **Docs ▾** (next to Projects ▾) opens a dropdown with search (titles + `rg` full text, snippet shown) and the tree from gs-docs' `SUMMARY.md` (docs missing from it are listed under "Not in table of contents" by folder, titled from frontmatter). Opening a doc shows it in the left pane over the board ("← Board" returns); several docs open as small tabs, remembered in localStorage along with unsaved drafts. Edit → textarea; Save (or ⌘S) writes the file (frontmatter kept on line 1, one trailing newline) and commits only that file as `docs: edit <path> (menubar)` on whatever branch gs-docs has checked out. A save is refused if the file changed on disk since it was opened (sha1). **Push** is the only thing that runs `git push`. Markdown is rendered with marked + DOMPurify (cached like xterm.js). Repo root `~/Code/gs-docs`, override with `MENUBAR_DOCS_ROOT` (use a scratch clone for tests)
- `board.js` / `board.css` — board UI, always shown in the left half of the popover; the active terminal is the right half, collapsible with the panel icon at the top right or ⌘\ (remembered in localStorage). Sessions ▾ and Projects ▾ (top left) open as dropdowns over the board. Served from disk, no restart needed for edits

## Key details
- dtach replaced tmux — pure byte passthrough, no clipboard interception, paste-from-web works correctly
- Sessions: sockets in `~/.menubar_terminal/sockets/`, saved state in `~/.menubar_terminal/saved_sessions.json`
- LaunchAgent: `~/Library/LaunchAgents/com.user.menubar-terminal.plist`
- Logs: `/tmp/menubar-terminal.log`
- dtach binary: `DtachLauncher.app/Contents/MacOS/dtach` (wrapper .app — see "TCC wrapper" below)

## Board endpoints
- `GET /api/board` (`?refresh=1` forces a gh refresh) → `{cards, error, issuesAt}`
- `POST /api/board/start {id}` → opens a `tab-N` dtach session running `claude --session-id <uuid> "<card text>"` in `~/Code/gs-tasks` (issues) or `~/Code/email-cards` (emails); link saved in `~/.menubar_terminal/board_links.json`
- `GET/POST /api/board/prefs` → sort + filters, `~/.menubar_terminal/board_prefs.json`
- `GET /api/board/tabs` → tab names started from board cards; those are hidden from the tab bar and Sessions list (open them from their card)
- `POST /api/board/labels {numbers, group, value}` → bulk label edit on gs-tasks issues (drops that group's labels, adds `group:value`; empty value removes). The board's only write to GitHub, triggered from the bulk "Set ▾" menu
- `POST /api/board/note {id, note}` → per-card note (empty clears), `~/.menubar_terminal/board_notes.json`; the note is put first in the Start Work prompt as Mendel's instruction
- Filters: a two-level "Filter ▾" menu (label type → value), shown as removable chips. Multi-select issue cards (checkbox or ⌘/⇧-click) to bulk-set a label. Tab names: card title for board tabs, else the shell's folder name (session.tab_title)
- `/?board` opens the page without auto-attaching tabs — for testing the layout in a browser
- The board only reads outside data; it never writes to GitHub, Gmail, Kanban Code or the Claude app (apart from the bulk label edit). The docs view writes only to the gs-docs checkout, and pushes only on the Push button.

## Docs endpoints
- `GET /api/docs/tree` → `{sections, titles, root}`; `GET /api/docs/search?q=` → `[{path,title,snippet,line}]`; `GET /api/docs/read?path=` → `{path,text,hash,title}`; `GET /api/docs/raw?path=` → images only; `GET /api/docs/status` → `{branch, ahead, upstream}`
- `POST /api/docs/save {path,text,hash}` → 409 if the file's hash changed; else write + `git add` + `git commit --only` that file. `POST /api/docs/push` → `git push`
- Every path is repo-relative and checked in `docs._safe()`: no absolute paths, `..`, `.git`; `.md` only (images for raw); the real path (symlinks followed) must stay inside the repo
- Test copy of the HTTP server: `MENUBAR_DOCS_ROOT=<clone> python3 -c 'import server, http.server as h; h.ThreadingHTTPServer(("127.0.0.1",57391), server._HTMLHandler).serve_forever()'` then open `http://127.0.0.1:57391/?board`. Never use ports 57230–57332 (the live app)

## TCC wrapper (DtachLauncher.app)
When a child shell inside a dtach session runs `osascript` (e.g. AppleScript-using commands, or Claude Code's terminal helpers), macOS asks for App Management permission. The TCC responsibility chain ends at dtach — and the System Settings + button refuses raw CLI binaries — so the prompt could not be permanently dismissed. `DtachLauncher.app` is a thin .app bundle containing a copy of the dtach binary (`bundle id com.user.menubar-terminal.dtach`, ad-hoc signed). `session.py` launches the wrapper's executable so TCC attributes prompts to the .app, which can be added once via System Settings → Privacy & Security → App Management → +. If dtach is upgraded via Homebrew, refresh the copy: `cp /opt/homebrew/bin/dtach DtachLauncher.app/Contents/MacOS/dtach && codesign --force --deep --sign - --identifier com.user.menubar-terminal.dtach DtachLauncher.app`.

## Running
```bash
python3 "/Applications/Claude Applications/menubar-terminal/menubar_terminal.py" &
# Auto-start via LaunchAgent:
launchctl load ~/Library/LaunchAgents/com.user.menubar-terminal.plist
```

## Location
Lives at `/Applications/Claude Applications/menubar-terminal/` — outside `~/Desktop/` so launchd-spawned python3 isn't blocked by macOS TCC (Files & Folders permissions). Source projects you *open* in the terminal still live under `~/Desktop/Claude/Current/`; the project sidebar scans there.
