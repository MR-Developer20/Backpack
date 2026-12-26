"""Run manifest commands and stream their output to QML; session controls (split, keyboard, Wi-Fi)."""
import codecs
import os
import re
import shlex
import signal
import subprocess
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QProcess, QTimer, Property, Signal, Slot
from PySide6.QtGui import QInputDevice

from . import manifest

TERMINAL = os.environ.get("BACKPACK_TERMINAL", "foot")
SPLIT_APP_ID = "backpack-split"   # the one foot window the Split button owns
TERM_APP_ID = "backpack-term"     # Terminal button: fullscreen foot (sway rule in sway.config)
KEYBOARD_PROC = "wvkbd-mobintl"


STOP_GRACE_MS = 1500   # Stop: SIGTERM to the tool's process group, SIGKILL if it is still there after this


def _pid_file(pid):
    """Names the running tool for bin/backpack-touch, which stops it when the launcher dies without
    quitting (sway gone, a crash): the tool leads its own session, so nothing else would. 0 = none."""
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    path = os.path.join(base, "backpack-tool.pid")
    try:
        if pid:
            with open(path, "w") as f:
                f.write(f"{pid}\n")
        else:
            os.remove(path)
    except OSError:
        pass


def _proc_table():
    """{pid: (ppid, pgid)} for every process, from /proc (readable for root processes too)."""
    table = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as f:
                stat = f.read()
        except OSError:
            continue
        fields = stat[stat.rindex(")") + 2:].split()   # after "pid (comm) ": state ppid pgrp ...
        table[int(d)] = (int(fields[1]), int(fields[2]))
    return table


def _kill_targets(pid):
    """What to signal to reach everything a streamed tool started: `-<pgid>` for its process group
    (it runs in its own session, so pgid == pid), plus any descendant that left the group, e.g. the
    command sudo runs in its own pty session (Debian's default `use_pty`). If the tool somehow is
    not a group leader, only it and its descendants: never the launcher's own group."""
    table = _proc_table()
    pgid = table.get(pid, (0, 0))[1]
    group = pgid == pid
    children = {}
    for p, (ppid, _g) in table.items():
        children.setdefault(ppid, []).append(p)
    out, todo = [], list(children.get(pid, []))
    while todo:
        p = todo.pop()
        todo += children.get(p, [])
        if not (group and table[p][1] == pgid):
            out.append(str(p))
    return ([f"-{pid}"] if group else [str(pid)]) + out


_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_])")   # colours, cursor moves, titles
_CUT_SHORT = re.compile(r"(?:\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b\n]{0,200}\x1b?)?|\r+)\Z")   # needs the next read to be understood


def _pane_text(p, text):
    """Tool output as the pane can show it: no escape sequences, and a line redrawn with a carriage
    return (rsync --info=progress2, curl) only in its last state. Text starting with \\r replaces the
    pane's current last line (OutputPane.append)."""
    text = p.held + text
    m = _CUT_SHORT.search(text)
    p.held = m.group() if m else ""
    text = _ANSI.sub("", text[:m.start()] if m else text)
    lines = re.sub(r"\r+\n", "\n", text).split("\n")
    for i, line in enumerate(lines):
        if "\r" in line:
            lines[i] = ("" if i else "\r") + line[line.rindex("\r") + 1:]
    return "\n".join(lines)


class _ToolProc(QProcess):
    """One streamed run: its own UTF-8 decoder (a character can be split across two reads), whether
    it runs through sudo (then only `sudo -n kill` can signal it) and whether Stop was pressed."""

    def __init__(self, argv, parent):
        super().__init__(parent)
        self.argv = argv
        self.sudo = argv[0] == "sudo"
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.held = ""   # an escape sequence or \\r cut off at the end of a read (_pane_text)
        self.stop_requested = False
        self.escalate = QTimer(self)   # a child: it dies with the process object, never fires late
        self.escalate.setSingleShot(True)
        self.escalate.setInterval(STOP_GRACE_MS)
        try:   # its own session + process group, so Stop reaches its children (Qt >= 6.6)
            params = QProcess.UnixProcessParameters()
            params.flags = QProcess.UnixProcessFlag.CreateNewSession
            self.setUnixProcessParameters(params)
        except AttributeError:
            self.setChildProcessModifier(os.setsid)


def _signal_tool(p, sig, wait=False):
    """Send SIGTERM/SIGKILL (`sig` = "TERM" / "KILL") to a tool's whole process group."""
    pid = int(p.processId())
    if pid <= 0:
        return
    targets = _kill_targets(pid)
    if p.sudo:   # a root process: the live user's passwordless sudo signals it
        argv = ["sudo", "-n", "kill", f"-{sig}", "--"] + targets
        if wait:
            try:
                subprocess.run(argv, timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass
        else:
            QProcess.startDetached(argv[0], argv[1:])
        return
    signum = signal.SIGTERM if sig == "TERM" else signal.SIGKILL
    for t in targets:
        try:
            if t.startswith("-"):
                os.killpg(int(t[1:]), signum)
            else:
                os.kill(int(t), signum)
        except OSError:
            pass


class Runner(QObject):
    output = Signal(str)
    started = Signal(str)
    launched = Signal(str)   # a GUI/terminal tool was started detached: the line for the pane + LAUNCHED
    finished = Signal(int)
    stopped = Signal()       # the run ended because Stop was pressed (instead of finished(code))
    runningChanged = Signal()
    error = Signal(str)

    def __init__(self, tools, parent=None):
        super().__init__(parent)
        self._tools = {t["id"]: t for t in tools}
        self._proc = None
        app = QCoreApplication.instance()
        if app is not None:   # before __main__'s aboutToQuit -> stop(): the event loop is ending
            app.aboutToQuit.connect(self.shutdown)

    @Property(bool, notify=runningChanged)
    def running(self):
        return self._proc is not None and self._proc.state() != QProcess.NotRunning

    @Property(int, notify=runningChanged)
    def pid(self):
        """The running tool's pid (0 when idle), so Stop can show `kill -TERM <pid>`. The tool leads
        its own process group, so this is also the group Stop signals."""
        return int(self._proc.processId()) if self.running else 0

    @Property(str, notify=runningChanged)
    def stopCommand(self):
        """What Stop runs, as a shell line: SIGTERM to the tool's process group (SIGKILL follows
        after STOP_GRACE_MS)."""
        pid = self.pid
        prefix = "sudo -n " if self._proc is not None and self._proc.sudo else ""
        return f"{prefix}kill -TERM -- -{pid if pid else '<pid>'}"

    @Slot(str, int, "QVariantMap", result=str)
    def commandLine(self, tool_id, cmd_index, values):
        """The line run() would execute as the form stands, with `<name>` for an empty required field."""
        cmd = self._tools[tool_id]["commands"][cmd_index]
        return manifest.preview(cmd, dict(values))

    @Slot(str, int, "QVariantMap")
    def run(self, tool_id, cmd_index, values):
        tool = self._tools[tool_id]
        cmd = tool["commands"][cmd_index]
        argv, err = manifest.build_argv(cmd, dict(values))
        if err:
            self.error.emit(err)
            return
        if tool["gui"]:
            # like openTerminal: leave fullscreen first or the app opens behind the launcher
            self.started.emit(manifest.display(argv))
            QProcess.startDetached("sh", ["-c", "swaymsg fullscreen disable; exec " + shlex.join(argv)])
            self.launched.emit(f"launched {manifest.display(argv)}")
            return
        if cmd["tty"]:
            script = manifest.display(argv) + '; echo; echo "[press Enter to close]"; read _'
            # like openTerminal/toggleSplit: leave fullscreen first or foot opens behind the launcher
            self.started.emit(manifest.display(argv))
            QProcess.startDetached("sh", ["-c", "swaymsg fullscreen disable; exec "
                                          + shlex.join([TERMINAL, "sh", "-c", script])])
            self.launched.emit(f"opened in terminal: {manifest.display(argv)}")
            return
        self.stop()   # a previous run (if any) dies in the background; its signals are ignored from here
        p = _ToolProc(argv, self)
        p.setProcessChannelMode(QProcess.MergedChannels)
        # slots find their process with sender(): no closure holds the Runner (a reference cycle
        # through a child would let Python free the Runner while that child is being deleted)
        p.readyReadStandardOutput.connect(self._on_output)
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(self._on_error)
        p.escalate.timeout.connect(self._on_escalate)
        p.started.connect(self._on_started)   # the pid is known only once it has started
        p.setProgram(argv[0])
        p.setArguments(argv[1:])
        self._proc = p
        self.started.emit(manifest.display(argv))
        p.start()
        self.runningChanged.emit()

    @Slot()
    def _on_output(self):
        self._read(self.sender())

    @Slot(int, "QProcess::ExitStatus")
    def _on_finished(self, code, status):
        self._finished(self.sender(), code, status)

    @Slot("QProcess::ProcessError")
    def _on_error(self, e):
        self._error(self.sender(), e)

    @Slot()
    def _on_escalate(self):
        self._escalate(self.sender().parent())

    @Slot()
    def _on_started(self):
        p = self.sender()
        if p.stop_requested:   # Stop was pressed (or a new run replaced it) before it had started
            self._term(p)
        if p is self._proc:
            _pid_file(int(p.processId()))
            self.runningChanged.emit()

    def _read(self, p):
        text = _pane_text(p, p.decoder.decode(bytes(p.readAllStandardOutput().data())))
        if text and p is self._proc:
            self.output.emit(text)

    def _error(self, p, e):
        if e == QProcess.ProcessError.FailedToStart and p is not self._proc:
            p.deleteLater()   # replaced already; no finished() follows
        if p is not self._proc:
            return
        if e == QProcess.ProcessError.Crashed and p.stop_requested:
            return   # our own SIGTERM/SIGKILL: finished() reports it as "stopped"
        self.error.emit(f"{p.argv[0]}: {e.name if hasattr(e, 'name') else e}")
        if e == QProcess.ProcessError.FailedToStart:   # no finished() follows: release the Run button
            self._proc = None
            self.runningChanged.emit()
            p.deleteLater()

    def _finished(self, p, code, status):
        self._read(p)
        tail = p.decoder.decode(b"", final=True)
        p.escalate.stop()
        if p is self._proc:
            _pid_file(0)
            if tail:
                self.output.emit(tail)
            self._proc = None
            if p.stop_requested:
                self.stopped.emit()
            else:
                self.finished.emit(code)
            self.runningChanged.emit()
        p.deleteLater()

    def _escalate(self, p):
        if p.state() != QProcess.NotRunning:
            _signal_tool(p, "KILL")

    @Slot()
    def stop(self):
        """SIGTERM the running tool's process group and return at once; SIGKILL follows after
        STOP_GRACE_MS if it is still running (a second Stop sends it now). Never blocks the UI."""
        p = self._proc
        if p is None or p.state() == QProcess.NotRunning:
            return
        if p.stop_requested:
            p.escalate.stop()
            self._escalate(p)
            return
        p.stop_requested = True
        if p.state() == QProcess.Starting:   # no pid yet: _on_started signals the group
            return
        self._term(p)

    def _term(self, p):
        _signal_tool(p, "TERM")
        p.escalate.start()

    @Slot()
    def shutdown(self):
        """The app is quitting (no event loop left for the timer): stop the tool with short waits."""
        p = self._proc
        if p is None or p.state() == QProcess.NotRunning:
            return
        p.stop_requested = True
        _signal_tool(p, "TERM", wait=True)
        if not p.waitForFinished(1000):
            _signal_tool(p, "KILL", wait=True)
            p.waitForFinished(500)


def _sway_tree_has_app_id(app_id):
    try:
        out = subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True, timeout=2).stdout
        return f'"app_id": "{app_id}"' in out
    except Exception:
        return False


def _pkill_signal(proc_name, sig):
    try:
        subprocess.run(["pkill", f"-{sig}", "-x", proc_name], timeout=2)
    except Exception:
        pass


_TOUCH_DEVICES = (QInputDevice.DeviceType.TouchScreen, QInputDevice.DeviceType.Stylus,
                  QInputDevice.DeviceType.Airbrush)
_PRESSES = (QEvent.Type.TouchBegin, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
            QEvent.Type.TabletPress)


def pressed_by_touch(event):
    """True when this press came from a finger or pen, False for a mouse or touchpad, None if it
    is not a press. Qt hands touchscreen input to the window as TouchBegin; a mouse press that Qt
    synthesised from touch still names the touchscreen as its device."""
    if event.type() not in _PRESSES:
        return None
    if event.type() in (QEvent.Type.TouchBegin, QEvent.Type.TabletPress):
        return True
    dev = event.device()
    return dev is not None and dev.type() in _TOUCH_DEVICES


class System(QObject):
    """Terminal / split / keyboard / power buttons. Split state is polled from the sway tree so the
    button stays correct even if the user closes the terminal with `exit`.
    It also watches the window's presses (watchInput) so a text field opens the on-screen keyboard
    only when it was tapped with a finger or pen, not clicked with a mouse or touchpad."""
    splitActiveChanged = Signal()
    keyboardVisibleChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._split = False
        self._kbd = False
        self._touch = False   # was the last press a touch?
        self._poll = QTimer(self)
        self._poll.setInterval(1500)
        self._poll.timeout.connect(self._refresh)
        self._poll.start()
        QTimer.singleShot(300, self._refresh)

    def _refresh(self):
        s = _sway_tree_has_app_id(SPLIT_APP_ID)
        if s != self._split:
            self._split = s
            self.splitActiveChanged.emit()

    @Property(bool, notify=splitActiveChanged)
    def splitActive(self):
        return self._split

    @Property(bool, notify=keyboardVisibleChanged)
    def keyboardVisible(self):
        return self._kbd

    @Slot()
    def openTerminal(self):
        # fullscreen foot over everything (sway for_window rule); `exit` returns to the launcher
        QProcess.startDetached("sh", ["-c",
            f"swaymsg fullscreen disable; swaymsg exec '{TERMINAL} --app-id {TERM_APP_ID}'"])

    @Slot(bool)
    def toggleSplit(self, portrait):
        if self._split:
            # shown as `pkill -f backpack-split` under Exit split; the only process with that app id
            QProcess.startDetached("pkill", ["-f", SPLIT_APP_ID])
            self._split = False
            self.splitActiveChanged.emit()
            return
        direction = "splitv" if portrait else "splith"   # portrait: terminal below; landscape: beside
        QProcess.startDetached("sh", ["-c",
            f"swaymsg fullscreen disable; swaymsg {direction}; swaymsg exec '{TERMINAL} --app-id {SPLIT_APP_ID}'"])
        QTimer.singleShot(800, self._refresh)

    def watchInput(self, window):
        window.installEventFilter(self)

    def eventFilter(self, obj, event):
        t = pressed_by_touch(event)
        if t is not None:
            self._touch = t
        return False

    @Slot()
    def fieldFocused(self):
        """A text field took focus: show the on-screen keyboard if a finger or pen put it there."""
        if self._touch:
            self.showKeyboard()

    @Slot()
    def showKeyboard(self):
        _pkill_signal(KEYBOARD_PROC, "USR2")
        self._kbd = True
        self.keyboardVisibleChanged.emit()

    @Slot()
    def hideKeyboard(self):
        _pkill_signal(KEYBOARD_PROC, "USR1")
        self._kbd = False
        self.keyboardVisibleChanged.emit()

    @Slot()
    def toggleKeyboard(self):
        self.hideKeyboard() if self._kbd else self.showKeyboard()

    # Power: one string each, shown under the button and executed as shown. The live user has
    # passwordless sudo (live-config), so `sudo -n` is the command when not root.
    @Property(str, constant=True)
    def poweroffCommand(self):
        return _as_root("systemctl poweroff")

    @Property(str, constant=True)
    def rebootCommand(self):
        return _as_root("systemctl reboot")

    @Slot()
    def poweroff(self):
        QProcess.startDetached("sh", ["-c", self.poweroffCommand])

    @Slot()
    def reboot(self):
        QProcess.startDetached("sh", ["-c", self.rebootCommand])


def _as_root(command):
    """`command` as this process would have to run it to be root: itself, or behind `sudo -n`."""
    return command if os.geteuid() == 0 else "sudo -n " + command


def _nmcli_fields(line):
    """Split one `nmcli -t` line into fields; nmcli escapes ':' and '\\' inside values as '\\:' and '\\\\'."""
    fields, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    fields.append("".join(cur))
    return fields


class Wifi(QObject):
    """Wi-Fi discovery/connection via NetworkManager (nmcli). The live user is in `netdev`."""
    networksChanged = Signal()
    statusChanged = Signal()
    busyChanged = Signal()
    message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._networks = []
        self._status = "Checking Wi-Fi…"
        self._device = ""
        self._busy = False
        self._procs = []
        self._known = set()   # SSIDs with a saved NetworkManager profile: Connect needs no password

    @Property("QVariantList", notify=networksChanged)
    def networks(self):
        return self._networks

    @Property(str, notify=statusChanged)
    def status(self):
        return self._status

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self._busy

    @Property(bool, notify=statusChanged)
    def hasDevice(self):
        return bool(self._device)

    @Property(str, notify=statusChanged)
    def device(self):
        return self._device

    def _run(self, args, done):
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.MergedChannels)
        self._procs.append(p)
        def _fin(code, _status):
            if p not in self._procs:   # errorOccurred (e.g. Crashed) may precede finished
                return
            out = bytes(p.readAllStandardOutput().data()).decode("utf-8", "replace")
            self._procs.remove(p)
            p.deleteLater()
            done(code, out)
        p.finished.connect(_fin)
        # FailedToStart never gets a finished(); any other error (e.g. Crashed) does, with the real output
        p.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and _fin(-1, "nmcli not available"))
        p.start("nmcli", args)

    def _set_busy(self, b):
        self._busy = b
        self.busyChanged.emit()

    def _set_status(self, s):
        self._status = s
        self.statusChanged.emit()

    @Slot()
    def refreshStatus(self):
        def done_dev(code, out):
            dev = ""
            state = ""
            for line in out.splitlines():
                parts = _nmcli_fields(line)
                if len(parts) >= 3 and parts[1] == "wifi":
                    dev, state = parts[0], parts[2]
                    break
            self._device = dev
            if not dev:
                self._set_status("No Wi-Fi device found (monitor mode, or missing driver/firmware)")
                return
            if state == "unavailable":
                self._set_status(f"{dev} unavailable: Wi-Fi is switched off or blocked (rfkill)")
                return
            if state == "unmanaged":
                self._set_status(f"{dev} is not managed by NetworkManager (monitor mode? run airmon-ng stop)")
                return
            def done_act(code2, out2):
                for line in out2.splitlines():
                    p = _nmcli_fields(line)
                    if len(p) >= 3 and p[2] == dev:
                        self._set_status(f"Connected to {p[0]} on {dev}")
                        return
                self._set_status(f"Not connected ({dev}: {state})")
            self._run(["-t", "-f", "NAME,TYPE,DEVICE", "con", "show", "--active"], done_act)
        self._run(["-t", "-f", "DEVICE,TYPE,STATE", "dev"], done_dev)

    @Slot()
    def scan(self):
        if self._busy:
            return
        self._set_busy(True)
        def done(code, out):
            self.refreshStatus()
            best = {}
            for line in out.splitlines():
                # IN-USE:SSID:SIGNAL:SECURITY  (SSID may contain escaped ":" and "\\")
                parts = _nmcli_fields(line)
                if len(parts) < 4:
                    continue
                inuse, ssid, signal_, sec = parts[0], parts[1], parts[2], parts[3]
                if not ssid:
                    continue
                try:
                    sig = int(signal_)
                except ValueError:
                    sig = 0
                sec = "" if sec.strip() == "--" else sec.strip()
                cur = best.get(ssid)
                # one row per name: the strongest access point, connected if any of them is
                used = inuse.strip() == "*" or (cur is not None and cur["inUse"])
                if cur is None or sig > cur["signal"]:
                    # OWE ("Enhanced Open") encrypts without a password
                    cur = best[ssid] = {"ssid": ssid, "signal": sig, "security": sec or "open",
                                        "secured": bool(set(sec.split()) - {"OWE", "OWE-TM"})}
                cur["inUse"] = used
            for n in best.values():
                n["known"] = n["ssid"] in self._known
            self._networks = sorted(best.values(), key=lambda n: (-int(n["inUse"]), -n["signal"]))
            self.networksChanged.emit()
            self._set_busy(False)
            if code != 0 and not self._networks:
                self.message.emit(out.strip().splitlines()[-1] if out.strip() else "scan failed")
        def done_known(code, out):
            self._known = set()
            for line in out.splitlines():
                p = _nmcli_fields(line)
                if len(p) >= 2 and p[1] == "802-11-wireless":
                    self._known.add(p[0])
            self._run(["-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"], done)
        def do_scan(*_):
            self._run(["-t", "-f", "NAME,TYPE", "con", "show"], done_known)
        def done_radio(code, out):
            # A soft-blocked/disabled radio makes the adapter "unavailable" and the list empty.
            if out.strip() == "disabled":
                self._run(["radio", "wifi", "on"], lambda *_: QTimer.singleShot(2000, do_scan))
            else:
                do_scan()
        self._run(["radio", "wifi"], done_radio)

    @Slot(str, str, str)
    def connectTo(self, ssid, password, security=""):
        if self._busy:
            return
        saved = not password and ssid in self._known
        if "802.1X" in security and not saved:
            # `nmcli dev wifi connect` cannot build an 802.1X (WPA-Enterprise) profile.
            self.message.emit("Enterprise (802.1X) networks need a profile made in the terminal: nmtui")
            return
        self._set_busy(True)
        self._set_status(f"Connecting to {ssid}…")
        if saved:
            args = ["con", "up", "id", ssid]   # saved profile: its stored password
        else:
            args = ["dev", "wifi", "connect", ssid]
            if password:
                args += ["password", password]
        def done(code, out):
            self._set_busy(False)
            msg = out.strip().splitlines()[-1] if out.strip() else ("connected" if code == 0 else "failed")
            self.message.emit(msg)
            self.refreshStatus()
            QTimer.singleShot(1500, self.scan)
        self._run(args, done)

    @Slot()
    def disconnect(self):
        if not self._device:
            return
        def done(code, out):
            self.message.emit("disconnected" if code == 0 else out.strip())
            if code == 0:
                self._networks = [dict(n, inUse=False) for n in self._networks]
                self.networksChanged.emit()
            self.refreshStatus()
        self._run(["dev", "disconnect", self._device], done)

    @Slot(str)
    def forget(self, ssid):
        def done(code, out):
            self.message.emit(f"forgot {ssid}" if code == 0 else out.strip())
            if code == 0:
                self._known.discard(ssid)
                self._networks = [dict(n, known=False, inUse=False) if n["ssid"] == ssid else n for n in self._networks]
                self.networksChanged.emit()
            self.refreshStatus()
        self._run(["con", "delete", "id", ssid], done)
