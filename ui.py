import json, shlex, subprocess

import objc
from Foundation import (
    NSObject, NSURL, NSMakeSize, NSURLRequest, NSMutableAttributedString,
)
from AppKit import (
    NSApplication, NSStatusBar, NSPopover, NSViewController, NSView,
    NSColor, NSMakeRect,
    NSVariableStatusItemLength, NSFont,
    NSForegroundColorAttributeName, NSFontAttributeName,
    NSFilenamesPboardType, NSDragOperationCopy,
    NSEventModifierFlagCommand, NSMenu, NSMenuItem,
)
from WebKit import WKWebView, WKWebViewConfiguration, WKUserContentController

import server
import session
import stats as _stats

NSPopoverBehaviorApplicationDefined = 0
NSRectEdgeMinY = 1

_app_delegate_ref = None


class _ClipboardBridge(NSObject):
    """Receives JS → native messages for copy, browse, openUrl, status.

    Paste is no longer routed through here — the DOM paste handler in the page
    sends the bracketed-paste sequence directly via WebSocket to the PTY. The
    old tmux load-buffer / paste-buffer detour was the source of the clipboard
    corruption when pasting from web-page "copy" buttons.
    """

    def setWebView_(self, wv):
        self._wv = wv

    def userContentController_didReceiveScriptMessage_(self, _ucc, msg):
        # CRITICAL: catch BaseException, not Exception. Any exception that
        # escapes this method is wrapped by PyObjC into an OC_PythonException
        # NSException and crashes the app. SystemExit / KeyboardInterrupt
        # (which only `BaseException` covers) can be raised by a signal
        # handler firing mid-callback.
        try:
            self._dispatch_message(msg)
        except BaseException as e:
            print(f"[bridge] {type(e).__name__}: {e}", flush=True)

    def _dispatch_message(self, msg):
        name = str(msg.name())
        if name == "copy":
            text = str(msg.body() or "")
            if text:
                try:
                    subprocess.run(["pbcopy"], input=text.encode("utf-8"),
                                   capture_output=True, timeout=3)
                except Exception as e:
                    print(f"[copy] error: {e}", flush=True)
        elif name == "browse":
            from AppKit import NSOpenPanel
            panel = NSOpenPanel.openPanel()
            panel.setCanChooseDirectories_(True)
            panel.setCanChooseFiles_(False)
            panel.setAllowsMultipleSelection_(False)
            panel.setPrompt_("Add Project")
            if panel.runModal() == 1:
                url = panel.URL()
                if url:
                    path = str(url.path())
                    js = f"addProject({json.dumps(path)})"
                    self._wv.evaluateJavaScript_completionHandler_(js, None)
        elif name == "openUrl":
            url = str(msg.body() or "")
            if url.startswith(("http://", "https://")):
                subprocess.run(["open", url])
        elif name == "status":
            state = str(msg.body() or "idle")
            try:
                color = {
                    "running":   NSColor.colorWithSRGBRed_green_blue_alpha_(0.18, 0.80, 0.44, 1.0),
                    "attention": NSColor.colorWithSRGBRed_green_blue_alpha_(1.00, 0.58, 0.00, 1.0),
                }.get(state, NSColor.colorWithSRGBRed_green_blue_alpha_(0.55, 0.57, 0.60, 1.0))
                astr = NSMutableAttributedString.alloc().initWithString_("⌨")
                rng = (0, astr.length())
                astr.addAttribute_value_range_(NSForegroundColorAttributeName, color, rng)
                astr.addAttribute_value_range_(NSFontAttributeName, NSFont.menuBarFontOfSize_(14), rng)
                if _app_delegate_ref is not None:
                    _app_delegate_ref._item.button().setAttributedTitle_(astr)
            except Exception as e:
                print(f"[STATUS] error: {e}", flush=True)


class TerminalWKWebView(WKWebView):
    """WKWebView subclass that drives ⌘V and ⌘C from native code.

    We don't trust WKWebView's native paste action to find the right target
    inside xterm.js (the textarea is a hidden overlay and focus can be flaky).
    Instead, on ⌘V we read NSPasteboard via pbpaste and inject the text into
    the page via `window._termPaste`, which sends bracketed-paste bytes via
    WebSocket. The DOM `paste` handler is kept as a secondary path for drag-
    drop and any case where this native path doesn't fire.
    """

    def acceptsFirstMouse_(self, event):
        return True

    def _jsFocus(self):
        self.evaluateJavaScript_completionHandler_(
            "(function(){if(window._downOutsideTerm)return;"   # clicks on the board keep their own focus
            "var t=tabs&&tabs.find&&tabs.find(function(t){return t.id===act;});"
            "if(t&&t.term)t.term.focus();})()", None)

    def mouseDown_(self, event):
        if self.window() and not self.window().isKeyWindow():
            self.window().makeKeyWindow()
        objc.super(TerminalWKWebView, self).mouseDown_(event)
        self._jsFocus()

    def otherMouseDown_(self, event):
        # Extra mouse buttons (gaming-mouse side buttons) fire this, not mouseDown_.
        if self.window() and not self.window().isKeyWindow():
            self.window().makeKeyWindow()
        objc.super(TerminalWKWebView, self).otherMouseDown_(event)
        self._jsFocus()

    def _do_paste(self):
        """Read pbpaste and inject into the active tab via window._termPaste."""
        try:
            r = subprocess.run(["pbpaste"], capture_output=True, timeout=2)
            text = r.stdout.decode("utf-8", errors="replace")
            if not text:
                text = self._clipboard_image_path()
            if text:
                js = "if(window._termPaste)window._termPaste(" + json.dumps(text) + ")"
                self.evaluateJavaScript_completionHandler_(js, None)
        except Exception as e:
            print(f"[paste] error: {e}", flush=True)

    def _clipboard_image_path(self, pb=None) -> str:
        """Clipboard holds an image (screenshot, copied picture)? Save it as a PNG
        and return its path, which Claude Code attaches as an image. Claude's own
        image paste can't work here: it shells out to osascript, which we stub."""
        import os, time
        from AppKit import NSPasteboard, NSBitmapImageRep
        pb = pb or NSPasteboard.generalPasteboard()
        data = pb.dataForType_("public.png")
        if data is None:
            tiff = pb.dataForType_("public.tiff")
            if tiff is None:
                return ""
            rep = NSBitmapImageRep.imageRepWithData_(tiff)
            data = rep.representationUsingType_properties_(4, {}) if rep else None  # 4 = PNG
            if data is None:
                return ""
        folder = os.path.expanduser("~/.menubar_terminal/pasted")
        os.makedirs(folder, exist_ok=True)
        for f in os.listdir(folder):  # keep a week of pastes
            fp = os.path.join(folder, f)
            try:
                if time.time() - os.path.getmtime(fp) > 7 * 86400:
                    os.remove(fp)
            except OSError:
                pass
        path = os.path.join(folder, time.strftime("paste-%Y%m%d-%H%M%S.png"))
        data.writeToFile_atomically_(path, True)
        return path + " "

    def _do_copy(self):
        """Ask JS for the current xterm selection; it postMessages it back to pbcopy."""
        self.evaluateJavaScript_completionHandler_(
            "if(window._termCopy)window._termCopy()",
            None)

    def performKeyEquivalent_(self, event):
        try:
            if event.modifierFlags() & NSEventModifierFlagCommand:
                key = event.charactersIgnoringModifiers() or ''
                if key == 'v':
                    self._do_paste()
                    return True
                if key == 'c':
                    self._do_copy()
                    return True
        except BaseException as e:
            print(f"[key] {type(e).__name__}: {e}", flush=True)
            return True
        return objc.super(TerminalWKWebView, self).performKeyEquivalent_(event)

    def draggingEntered_(self, sender):
        if NSFilenamesPboardType in (sender.draggingPasteboard().types() or []):
            return NSDragOperationCopy
        return objc.super(TerminalWKWebView, self).draggingEntered_(sender)

    def draggingUpdated_(self, sender):
        if NSFilenamesPboardType in (sender.draggingPasteboard().types() or []):
            return NSDragOperationCopy
        return objc.super(TerminalWKWebView, self).draggingUpdated_(sender)

    def prepareForDragOperation_(self, sender):
        if NSFilenamesPboardType in (sender.draggingPasteboard().types() or []):
            return True
        return objc.super(TerminalWKWebView, self).prepareForDragOperation_(sender)

    def performDragOperation_(self, sender):
        files = sender.draggingPasteboard().propertyListForType_(NSFilenamesPboardType)
        if files:
            text = ' '.join(shlex.quote(str(f)) for f in files) + ' '
            js = f"if(window._termPaste)window._termPaste({json.dumps(text)})"
            self.evaluateJavaScript_completionHandler_(js, None)
            return True
        return objc.super(TerminalWKWebView, self).performDragOperation_(sender)


class TerminalViewController(NSViewController):
    def loadView(self):
        frame = NSMakeRect(0, 0, 960, 620)
        view = NSView.alloc().initWithFrame_(frame)
        view.setWantsLayer_(True)

        ucc = WKUserContentController.alloc().init()
        self._bridge = _ClipboardBridge.alloc().init()
        ucc.addScriptMessageHandler_name_(self._bridge, "copy")
        ucc.addScriptMessageHandler_name_(self._bridge, "status")
        ucc.addScriptMessageHandler_name_(self._bridge, "browse")
        ucc.addScriptMessageHandler_name_(self._bridge, "openUrl")

        cfg = WKWebViewConfiguration.alloc().init()
        cfg.setUserContentController_(ucc)
        try: cfg.preferences().setValue_forKey_(True, "developerExtrasEnabled")
        except: pass

        wv = TerminalWKWebView.alloc().initWithFrame_configuration_(frame, cfg)
        wv.registerForDraggedTypes_([NSFilenamesPboardType])
        wv.setAutoresizingMask_(18)
        url = NSURL.URLWithString_(f"http://127.0.0.1:{server.HTTP_PORT}/")
        wv.loadRequest_(NSURLRequest.requestWithURL_(url))

        self._bridge.setWebView_(wv)
        view.addSubview_(wv)
        self.setView_(view)
        self._wv = wv


class AppDelegate(NSObject):
    def applicationDidFinishLaunching_(self, _notif):
        global _app_delegate_ref
        _app_delegate_ref = self
        self._popover = None
        sb = NSStatusBar.systemStatusBar()
        self._item = sb.statusItemWithLength_(NSVariableStatusItemLength)
        btn = self._item.button()
        btn.setTitle_("⌨")
        btn.setToolTip_("Menubar Terminal  —  click to toggle")
        btn.setTarget_(self)
        btn.setAction_("toggle:")
        btn.sendActionOn_(0x02 | 0x08)  # NSLeftMouseUpMask | NSRightMouseUpMask

    def toggle_(self, sender):
        event = NSApplication.sharedApplication().currentEvent()
        # Right-click → show context menu
        if event and event.type() == 3:  # NSEventTypeRightMouseUp
            self._show_context_menu()
            return
        if self._popover and self._popover.isShown():
            self._popover.close()
            _stats.popover_closed()
        else:
            self._open()

    def _show_context_menu(self):
        menu = NSMenu.alloc().init()
        restart_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Restart", "restartApp:", "")
        restart_item.setTarget_(self)
        menu.addItem_(restart_item)
        self._item.popUpStatusItemMenu_(menu)

    def restartApp_(self, _sender):
        import subprocess, os
        session._save_sessions()
        # Delegate to launchd via kickstart -k. Doing the relaunch ourselves
        # with sys.executable spawns the CommandLineTools Python directly,
        # which doesn't have TCC grants for ~/Desktop and fails to read our
        # own script. launchctl is a /bin system binary, and launchd uses
        # the plist's ProgramArguments (which sets /usr/bin/python3 — the
        # system stub that DOES have Desktop access).
        subprocess.Popen(
            ["/bin/launchctl", "kickstart", "-k",
             f"gui/{os.getuid()}/com.user.menubar-terminal"],
            close_fds=True, start_new_session=True,
        )
        os._exit(0)

    def _open(self):
        if not self._popover:
            self._build_popover()
        btn = self._item.button()
        self._popover.showRelativeToRect_ofView_preferredEdge_(
            btn.bounds(), btn, NSRectEdgeMinY)
        # Allow popover to appear on all spaces, including full-screen spaces
        win = self._vc.view().window()
        if win:
            win.setCollectionBehavior_(
                (1 << 0) |  # NSWindowCollectionBehaviorCanJoinAllSpaces
                (1 << 8)    # NSWindowCollectionBehaviorFullScreenAuxiliary
            )
        _stats.popover_opened()
        self._watch_outside_clicks()
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        wv = self._vc._wv
        if wv and wv.window():
            wv.window().makeFirstResponder_(wv)

    def _watch_outside_clicks(self):
        """Close the popover when the user clicks anywhere outside it.
        A global monitor only sees clicks that go to other apps / the desktop,
        so clicks inside the popover (and on our menu bar icon) are untouched."""
        if getattr(self, "_outside_mon", None):
            return
        from AppKit import NSEvent
        mask = (1 << 1) | (1 << 3) | (1 << 25)  # left / right / other mouse down

        def _h(_ev):
            if self._popover and self._popover.isShown():
                self._popover.close()
                _stats.popover_closed()
        self._outside_mon = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, _h)

    def _build_popover(self):
        vc = TerminalViewController.alloc().init()
        popover = NSPopover.alloc().init()
        popover.setContentSize_(NSMakeSize(960, 620))
        popover.setBehavior_(NSPopoverBehaviorApplicationDefined)
        popover.setAnimates_(True)
        popover.setContentViewController_(vc)
        self._popover = popover
        self._vc = vc
