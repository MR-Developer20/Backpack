"""App window frames for GUI Mode (sway).

Every app window (a GUI tool such as Angry IP Scanner, a tty tool's foot, an Extra app) opens
maximized as a floating frame: one floating sway container holding a WindowBar.qml window on top and
the app below. Sway draws the bar's own 5px title strip above it, which drags the whole frame
(sway moves the floating ancestor of a titlebar that is pressed). The bar has Close, Maximize
(toggle maximized / the app's own size) and Split (left or right half; top or bottom in portrait).

Sway is followed through `swaymsg -t subscribe` (window + output events) and driven with
`swaymsg` commands by container id. The bars are windows of this process, so a new window with our
pid is the bar asked for last: bars are created one at a time.
"""
import json
import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Property, QObject, QProcess, QTimer, QUrl, Signal, Slot
from PySide6.QtQml import QQmlComponent

from .runner import SPLIT_APP_ID, TERM_APP_ID

# Backpack's own terminals are not framed: the Terminal button's is fullscreen (sway.config), the
# Split button's tiles beside the launcher
UNFRAMED_APP_IDS = {TERM_APP_ID, SPLIT_APP_ID}
# the launcher's window (its bars share its app_id), marked so strays can be moved next to it
LAUNCHER = '[app_id="^backpack-touch$" title="^Backpack Live$"]'
PARKED = "_bp_apps"   # the workspace that holds the app frames while the launcher is in front of them
LAUNCHER_MARK = "_bp_launcher"
SWAY_MIN_H = 60   # sway's MIN_SANE_H for a tiled container
DEBUG = bool(os.environ.get("BACKPACK_WINDOWS_DEBUG"))


def swaymsg(*commands):
    """Run sway commands (joined with `;`); returns the parsed reply list, or [] when sway is not there."""
    line = "; ".join(commands)
    try:
        out = subprocess.run(["swaymsg", line], capture_output=True, text=True, timeout=3).stdout
        replies = json.loads(out or "[]")
    except Exception:
        return []
    if DEBUG or not all(r.get("success") for r in replies):
        print(f"backpack windows: swaymsg {line} -> {[r.get('error', 'ok') for r in replies]}", flush=True)
    return replies


def sway_get(kind):
    try:
        out = subprocess.run(["swaymsg", "-t", kind], capture_output=True, text=True, timeout=3).stdout
        return json.loads(out)
    except Exception:
        return None


def find_parent(node, con_id, parent=None):
    """The container that holds con_id (its frame), or None."""
    if node.get("id") == con_id:
        return parent
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        found = find_parent(child, con_id, node)
        if found is not None:
            return found
    return None


def find_ancestors(node, con_id):
    """The ids of the containers above con_id, innermost first ([] when not found)."""
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        if child.get("id") == con_id:
            return [node.get("id")]
        found = find_ancestors(child, con_id)
        if found:
            return found + [node.get("id")]
    return []


def find_node(node, con_id):
    if node.get("id") == con_id:
        return node
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        found = find_node(child, con_id)
        if found is not None:
            return found
    return None


def app_key(con):
    """The app's id for matching: Wayland app_id, else the X11 class, lower-case."""
    return (con.get("app_id") or (con.get("window_properties") or {}).get("class") or "").lower()


def split_rect(ws, side):
    """The half of workspace rect `ws` for side "a" (left, or top in portrait) or "b"."""
    x, y, w, h = ws["x"], ws["y"], ws["width"], ws["height"]
    if h > w:   # portrait: top / bottom
        top = h // 2
        return (x, y, w, top) if side == "a" else (x, y + top, w, h - top)
    left = w // 2
    return (x, y, left, h) if side == "a" else (x + left, y, w - left, h)


def own_size_rect(ws, natural, bar_h):
    """The app at its own size (plus the bar), at most 90% of the workspace, centred; 60% of the
    workspace when sway never learned that size (LTris and other SDL programs report 1x1)."""
    nw, nh = natural
    if nw <= 1 or nh <= 1:
        nw, nh = int(ws["width"] * 0.6), int(ws["height"] * 0.6)
    w = min(max(nw, 320), int(ws["width"] * 0.9))
    h = min(max(nh, 200) + bar_h, int(ws["height"] * 0.9))
    return (ws["x"] + (ws["width"] - w) // 2, ws["y"] + (ws["height"] - h) // 2, w, h)


def other_side(side):
    return "b" if side == "a" else "a"


def choose_split(state, others):
    """Where Split sends a frame: its other side if it is split already, else the free side when
    one other frame holds a side; None = ask (no side taken, or both)."""
    if state in ("a", "b"):
        return other_side(state)
    taken = {s for s in others if s in ("a", "b")}
    if len(taken) == 1:
        return other_side(taken.pop())
    return None


class Frame:
    def __init__(self, app_con, pid, natural):
        self.app = app_con         # the app's container id
        self.pid = pid
        self.natural = natural     # (w, h) the app asked for
        self.state = "max"         # "max" | "own" | "a" | "b"
        self.bar = None            # WindowBar.qml window
        self.bar_con = None        # its sway container id
        self.frame_con = None      # the floating container holding both
        self.dialogs = []          # container ids of the app's other windows
        self.tool = ""             # the manifest tool it was opened as
        self.unfulled = False      # its fullscreen request at start has been undone


class Windows(QObject):
    """Frames app windows; the bars call back through the context property `windows`."""
    behindChanged = Signal()

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self._engine = engine
        self._component = QQmlComponent(engine, QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "WindowBar.qml")))
        self._frames = {}          # app container id -> Frame
        self._queue = []           # frames waiting for a bar (bars are made one at a time)
        self._pending = None       # the frame whose bar has been created but not seen by sway yet
        self._buf = b""
        self._proc = None
        self._deco = 5             # sway's title strip above the bar, measured once a bar is framed
        self._tool = ""            # the tool just launched, for the next frame
        self._raised = False       # the frames are parked on workspace PARKED, the launcher is in view
        self._parked = {}          # container id -> name of the workspace it came from
        self._behind = ""          # title of the app window it then hides

    def watch(self, window):
        """The launcher is tiled, so its size follows the workspace, which the on-screen keyboard shrinks
        without an IPC event: fit the frames again whenever it changes."""
        t = QTimer(self); t.setSingleShot(True); t.setInterval(150); t.timeout.connect(self._apply_all)
        window.heightChanged.connect(lambda *_: t.start())

    def start(self):
        if not os.environ.get("SWAYSOCK"):
            return
        p = QProcess(self)
        p.readyReadStandardOutput.connect(self._read)
        p.finished.connect(lambda *_: QTimer.singleShot(2000, self.start))   # sway restarted the IPC
        p.start("swaymsg", ["-m", "-r", "-t", "subscribe", '["window","output"]'])
        self._proc = p
        self._adopt_leftovers(20)

    def _adopt_leftovers(self, tries):
        """Windows that were open before this launcher: after a crash sway.config starts it again, and
        its window may even have opened inside an old frame. Frame them once our own window is there."""
        tree = sway_get("get_tree") or {}
        todo, windows = [tree], []
        while todo:
            node = todo.pop()
            todo += node.get("nodes", []) + node.get("floating_nodes", [])
            if node.get("pid") and node.get("type") in ("con", "floating_con"):
                windows.append(node)
        if not any(n["pid"] == os.getpid() and n.get("name") == "Backpack Live" for n in windows):
            if tries:
                QTimer.singleShot(300, lambda: self._adopt_leftovers(tries - 1))
            return
        known = {c for f in self._frames.values() for c in [f.app, *f.dialogs]}
        for n in sorted(windows, key=lambda n: n["id"]):
            if n["pid"] != os.getpid() and n["id"] not in known:
                if self._workspace_name(tree, n["id"]) == PARKED:
                    swaymsg(f"[con_id={n['id']}] move container to workspace current")
                self._new(dict(n, type="con"))

    def _read(self):
        self._buf += bytes(self._proc.readAllStandardOutput().data())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            try:
                self._event(ev)
            except Exception as e:   # one odd event must not stop the frames
                print(f"backpack windows: {e}", flush=True)

    def _event(self, ev):
        change = ev.get("change")
        con = ev.get("container")
        if con is None:   # an output event (a monitor or its rotation changed)
            QTimer.singleShot(300, self._apply_all)
            return
        cid = con.get("id")
        if change == "new":
            self._new(con)
        elif change == "close":
            self._closed(cid)
        elif change == "focus":
            for f in self._frames.values():
                if f.bar is not None:
                    f.bar.setProperty("active", f.app == cid or f.bar_con == cid)
                if cid in (f.app, f.bar_con):
                    self._raise_dialogs(f)
        elif change == "fullscreen_mode" and self._raised and con.get("fullscreen_mode") and cid in self._frames:
            self._refit_parked(self._frames[cid])
        elif change == "title" and cid in self._frames and self._frames[cid].bar is not None:
            self._frames[cid].bar.setProperty("appTitle", con.get("name") or "")

    def _out_of_frames(self, cid):
        """Sway opens a new window next to the focused one, and that can be inside a frame (an app's
        dialog, or anything opened while an app has focus). Move it out, tiled next to the launcher."""
        frames = {f.frame_con for f in self._frames.values()}
        if not frames.intersection(find_ancestors(sway_get("get_tree") or {}, cid)):
            return False
        swaymsg(f"{LAUNCHER} mark --add {LAUNCHER_MARK}", f"[con_id={cid}] move window to mark {LAUNCHER_MARK}")
        return True

    def _new(self, con):
        cid, pid = con.get("id"), con.get("pid")
        if con.get("type") != "con":
            return
        if pid == os.getpid():   # a bar we made (or the launcher's own window at start)
            if self._pending is not None:
                self._out_of_frames(cid)
                self._assemble(self._pending, cid)
                self._pending = None
            self._next_bar()
            return
        moved = self._out_of_frames(cid)
        if con.get("app_id") == SPLIT_APP_ID:
            # tiled beside the launcher (System.toggleSplit set the direction). Not a sway.config rule:
            # `floating disable` on a window that opened inside a frame would tile the whole frame
            swaymsg(f"[con_id={cid}] floating disable")
            return
        if con.get("app_id") in UNFRAMED_APP_IDS:
            return
        geo = con.get("geometry") or {}
        owner = next((f for f in self._frames.values() if pid and f.pid == pid), None)
        if owner is not None:
            owner.dialogs.append(cid)
            # another window of a framed app: a dialog; float it centred over its app at its own size,
            # or at 60% of the screen when it opened inside the frame (its size is then the frame's)
            ws = self._workspace() or {"width": 1280, "height": 800}
            w = int(ws["width"] * 0.6) if moved else min(geo.get("width") or 480, ws["width"])
            h = int(ws["height"] * 0.6) if moved else min(geo.get("height") or 320, ws["height"])
            place = (f"[con_id={cid}] floating enable, border pixel 2, resize set width {w} px height {h} px, "
                     "move position center")
            if self._raised:   # its app is parked behind the launcher: the dialog waits there with it
                swaymsg(place)
                self._park([cid])
                return
            swaymsg(place, f"[con_id={cid}] focus")   # framing its app may have taken the focus
            # again once it has drawn at its first size
            QTimer.singleShot(400, lambda: None if self._raised else swaymsg(place))
            return
        if self._raised:
            self.showApps()   # the new app comes to the front, with the others behind it as usual
        f = Frame(cid, pid, (geo.get("width", 0), geo.get("height", 0)))
        f.tool, self._tool = self._tool, ""
        self._frames[cid] = f
        # float it at once where the frame will be, so it never flashes up tiled beside the launcher
        ws = self._workspace()
        if ws:
            x, y, w, h = self._rect(f, ws)
            swaymsg(f"[con_id={cid}] floating enable, border none, resize set width {w} px height {h} px",
                    f"[con_id={cid}] move position {x - ws['x']} {y - ws['y']}")
        self._queue.append(f)
        self._next_bar()

    def _next_bar(self):
        while self._pending is None and self._queue:
            f = self._queue.pop(0)
            if f.app not in self._frames:   # closed before its bar came
                continue
            bar = self._component.create()
            if bar is None:
                print("backpack windows: " + self._component.errorString(), flush=True)
                return
            bar.setProperty("appTitle", self._title(f.app))
            bar.closeRequested.connect(lambda f=f: self.close(f))
            bar.maximizeRequested.connect(lambda f=f: self.toggle_maximize(f))
            bar.splitRequested.connect(lambda f=f: self.split(f))
            bar.sideChosen.connect(lambda side, f=f: self.place(f, side))
            f.bar = bar
            self._pending = f
            bar.show()

    def _assemble(self, f, bar_con):
        """Put the bar above the app in one container, float it, give the bar its 5px strip."""
        f.bar_con = bar_con
        mark = f"_bp_frame_{f.app}"
        swaymsg(f"[con_id={f.app}] fullscreen disable",   # LTris asks for it while it starts
                f"[con_id={f.app}] mark --add {mark}",
                f"[con_id={f.app}] split vertical",
                f"[con_id={bar_con}] floating disable",   # it opened floating (sway.config), like every window
                f"[con_id={bar_con}] move window to mark {mark}",
                f"[con_id={bar_con}] move up",
                f"[con_id={f.app}] unmark {mark}",
                f"[con_id={bar_con}] border normal 0, title_format \" \"",
                f"[con_id={f.app}] border none")
        tree = sway_get("get_tree") or {}
        parent = find_parent(tree, f.app)
        if parent is None or parent.get("type") != "floating_con":
            return
        f.frame_con = parent["id"]
        bar_node = find_node(tree, bar_con) or {}
        self._deco = (bar_node.get("deco_rect") or {}).get("height") or self._deco
        if self._raised:   # Home was pressed while the frame was made
            self._park_frame(f)
            swaymsg(f"{LAUNCHER} focus")
            return
        self._apply(f)
        # a dialog that opened while the frame was made keeps the keyboard, and stays on top
        swaymsg(f"[con_id={f.dialogs[-1] if f.dialogs else f.app}] focus")
        QTimer.singleShot(500, lambda: self._settle(f, 4))

    def _settle(self, f, tries):
        """A program that asks for fullscreen while it is being framed (SDL games) takes the whole frame
        there, or leaves the bar at half of it. Look again shortly after, and put both right. Only the
        first fullscreen is undone: a later one is the user's (F11, a video)."""
        if f.app not in self._frames or f.bar_con is None or self._raised:
            return
        tree = sway_get("get_tree") or {}
        full = [c for c in (f.app, f.frame_con) if (find_node(tree, c) or {}).get("fullscreen_mode")]
        bar = find_node(tree, f.bar_con) or {}
        height = (bar.get("rect") or {}).get("height", 0) + (bar.get("deco_rect") or {}).get("height", 0)
        if full and not f.unfulled:
            f.unfulled = True
            swaymsg(*(f"[con_id={c}] fullscreen disable" for c in full))
            self._apply(f)
        elif not full and abs(height - self._bar_h(f)) > 1:
            self._apply(f)
        if tries:
            QTimer.singleShot(700, lambda: self._settle(f, tries - 1))

    def _closed(self, cid):
        f = self._frames.pop(cid, None)
        if f is not None:
            if f.bar is not None:
                f.bar.close()
                f.bar.deleteLater()
                f.bar = None
            if self._pending is f:   # it closed before sway showed its bar: frame the next app
                self._pending = None
                self._next_bar()
            self._parked.pop(f.frame_con, None)
            for d in f.dialogs:   # one that outlives its app must not stay out of view
                if d in self._parked:
                    swaymsg(f"[con_id={d}] move container to workspace {json.dumps(self._parked.pop(d))}")
            if not self._frames:
                self._raised = False   # nothing left behind the launcher
            self._update_behind()
            QTimer.singleShot(500, lambda: self._adopt(f.pid, f.tool))
            if not self._frames and f'"app_id": "{TERM_APP_ID}"' in json.dumps(sway_get("get_tree")):
                # sway ends the Terminal button's fullscreen when an app opens over it (`wireshark &`)
                swaymsg(f'[app_id="^{TERM_APP_ID}$"] fullscreen enable')
            return
        for f in list(self._frames.values()):
            if cid in f.dialogs:
                f.dialogs.remove(cid)
            if f.bar_con == cid:   # Super+Shift+q while the bar had focus: it means the app
                f.bar, f.bar_con = None, None
                self.close(f)

    def _raise_dialogs(self, f):
        """Focusing a frame puts it on top of the app's own dialogs, a modal one included (the app then
        looks frozen). Floating a dialog again puts it back on top without taking the focus."""
        tree = sway_get("get_tree") if f.dialogs and not self._raised else None
        ws = self._workspace_of(f.app) if tree else None
        for d in f.dialogs if ws else []:
            node = find_node(tree, d)
            if node is not None:
                r = node["rect"]
                swaymsg(f"[con_id={d}] floating disable, floating enable, resize set width {r['width']} px "
                        f"height {r['height']} px, move position {r['x'] - ws['x']} {r['y'] - ws['y']}")

    def _adopt(self, pid, tool=""):
        """An app's framed window closed (a splash, the first of two windows) but another one is still
        open, floated as a dialog: frame that one."""
        if not pid or any(f.pid == pid for f in self._frames.values()):
            return
        todo = [sway_get("get_tree") or {}]
        while todo:
            node = todo.pop(0)
            if node.get("pid") == pid and node.get("type") in ("con", "floating_con"):
                self._tool = tool
                self._new(dict(node, type="con"))
                return
            todo += node.get("nodes", []) + node.get("floating_nodes", [])

    def _workspace(self):
        for ws in sway_get("get_workspaces") or []:
            if ws.get("focused"):
                return ws["rect"]
        return None

    def _title(self, cid):
        node = find_node(sway_get("get_tree") or {}, cid) or {}
        return node.get("name") or app_key(node)

    def _bar_h(self, f):
        h = (int(f.bar.property("contentH")) if f.bar is not None else 64) + self._deco
        return max(h, SWAY_MIN_H)   # sway refuses a smaller height and leaves the bar at half the frame

    def _rect(self, f, ws):
        if f.state in ("a", "b"):
            return split_rect(ws, f.state)
        if f.state == "own":
            return own_size_rect(ws, f.natural, self._bar_h(f))
        return ws["x"], ws["y"], ws["width"], ws["height"]

    def _workspace_of(self, con_id):
        """The rect of the workspace that holds con_id (not the focused one: there can be two monitors)."""
        tree = sway_get("get_tree") or {}
        for a in find_ancestors(tree, con_id):
            node = find_node(tree, a) or {}
            if node.get("type") == "workspace":
                return node["rect"]
        return None

    def _apply(self, f, ws=None):
        if f.frame_con is None or f.bar is None or f.bar_con is None:
            return   # not framed yet, or its bar went away
        if self._raised:
            return   # `move position` would pull it off its parking workspace; showApps() applies
        ws = ws or self._workspace_of(f.frame_con)
        if not ws:
            return
        x, y, w, h = self._rect(f, ws)
        swaymsg(f"[con_id={f.frame_con}] resize set width {w} px height {h} px",
                f"[con_id={f.frame_con}] move position {x - ws['x']} {y - ws['y']}",
                f"[con_id={f.bar_con}] resize set height {self._bar_h(f)} px")
        f.bar.setProperty("maximized", f.state == "max")
        f.bar.setProperty("side", f.state if f.state in ("a", "b") else "")
        f.bar.setProperty("portrait", ws["height"] > ws["width"])
        f.bar.setProperty("asking", False)

    def _apply_all(self):
        for f in list(self._frames.values()):
            self._apply(f)

    # the launcher in front of the apps (the Stream Deck works it while an app window is open)

    def covered(self):
        """Does an app window hide the launcher? (Split frames leave half of it in view.)"""
        return not self._raised and any(f.state in ("max", "own") for f in self._frames.values())

    def raised(self):
        return self._raised and bool(self._frames)

    @staticmethod
    def _workspace_name(tree, con_id):
        for a in find_ancestors(tree, con_id):
            node = find_node(tree, a) or {}
            if node.get("type") == "workspace":
                return node.get("name")
        return None

    def _park(self, cons):
        tree = sway_get("get_tree") or {}
        for c in cons:
            name = self._workspace_name(tree, c)
            if name and name != PARKED:
                self._parked[c] = name
                swaymsg(f"[con_id={c}] move container to workspace {PARKED}")

    def raiseLauncher(self):
        """Sway draws floating windows above tiled ones, so the frames go to a workspace out of view. (Not
        fullscreen for the launcher: that would also cover the on-screen keyboard.)"""
        self._raised = True
        self._update_behind()
        for f in self._frames.values():
            if f.frame_con is not None:   # else _assemble() parks it: the bar must find the app in place
                self._park_frame(f)
        swaymsg(f"{LAUNCHER} focus")

    def _park_frame(self, f):
        # sway (1.10.1) aborts when a container with a fullscreen child is moved to another workspace and back
        cons = [f.frame_con, *f.dialogs]
        swaymsg(*(f"[con_id={c}] fullscreen disable" for c in [f.app, *cons]))
        self._park(cons)

    def _refit_parked(self, f):
        """A parked app asked for fullscreen; for one that names a monitor, sway takes the app out of its
        frame and shows it over the launcher. Undo it and put the app back under its bar."""
        swaymsg(f"[con_id={f.app}] fullscreen disable")
        if f.frame_con is None or f.bar_con is None:
            return
        if f.frame_con not in find_ancestors(sway_get("get_tree") or {}, f.app):
            mark = f"_bp_frame_{f.app}"
            swaymsg(f"[con_id={f.bar_con}] mark --add {mark}",
                    f"[con_id={f.app}] move window to mark {mark}",
                    f"[con_id={f.bar_con}] unmark {mark}",
                    f"[con_id={f.app}] border none")
        swaymsg(f"{LAUNCHER} focus")

    def _update_behind(self):
        title = ""
        if self.raised():
            f = list(self._frames.values())[-1]
            title = (f.bar.property("appTitle") if f.bar is not None else "") or "app"
        if title != self._behind:
            self._behind = title
            self.behindChanged.emit()

    @Property(str, notify=behindChanged)
    def behind(self):
        """The app window hidden behind the launcher ("" = none): Main.qml offers the way back to it."""
        return self._behind

    @Slot(str)
    def launched(self, tool_id):
        """Open was pressed for a tool. One that runs already may not open a second window, nor come forward
        itself: show the window it has. A new window comes in front of that as usual."""
        known = [cid for cid, f in self._frames.items() if f.tool == tool_id]
        self._tool = "" if known else tool_id
        for cid in known:
            self._frames[cid] = self._frames.pop(cid)   # last = in front
        if known or self._raised:
            self.showApps()

    @Slot()
    def showApps(self):
        self._raised = False
        for f in self._frames.values():   # a dialog after its app: the last one moved lands on top
            for c in (f.frame_con, *f.dialogs):
                if c in self._parked:
                    swaymsg(f"[con_id={c}] move container to workspace {json.dumps(self._parked[c])}")
        self._parked = {}
        self._apply_all()
        for f in self._frames.values():
            QTimer.singleShot(500, lambda f=f: self._settle(f, 0))
        if self._frames:
            f = list(self._frames.values())[-1]
            swaymsg(f"[con_id={f.dialogs[-1] if f.dialogs else f.app}] focus")
        self._update_behind()

    # the bar's buttons

    def close(self, f):
        swaymsg(f"[con_id={f.app}] kill")

    def _frame_of(self, bar):
        return next((f for f in self._frames.values() if f.bar is bar), None)

    def toggle_maximize(self, f):
        self.place(f, "own" if f.state == "max" else "max")

    def split(self, f):
        side = choose_split(f.state, [g.state for g in self._frames.values() if g is not f])
        if side is None:
            ws = self._workspace()
            f.bar.setProperty("portrait", bool(ws) and ws["height"] > ws["width"])
            f.bar.setProperty("asking", not f.bar.property("asking"))
            swaymsg(f"[con_id={f.app}] focus")
            return
        self.place(f, side)

    def place(self, f, side):
        f.state = side
        self._apply(f)
        swaymsg(f"[con_id={f.app}] focus")

    @Slot(QObject)
    def refit(self, bar):   # the UI size slider changed the bar's height
        f = self._frame_of(bar)
        if f is not None:
            self._apply(f)
