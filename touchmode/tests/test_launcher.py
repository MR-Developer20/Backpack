"""Manifest command lines, the package-list generator, the output pane's text, Wi-Fi through a fake
nmcli, saved settings, and the launcher's form (offscreen Qt)."""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("BACKPACK_MANIFEST", str(ROOT / "manifest" / "tools.yaml"))

import yaml
from PySide6.QtCore import Q_ARG, QMetaObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

from backpack_touch import __main__ as M
from backpack_touch import manifest, runner as R, settings as SET, sysmon
from backpack_touch.deck import Deck

app = QGuiApplication.instance() or QGuiApplication([])


def wait_for(cond, ms=8000):
    for _ in range(ms // 20):
        if cond():
            return True
        QTest.qWait(20)
    return cond()


class CommandLines(unittest.TestCase):
    def test_shown_line_is_the_one_that_runs(self):
        for t in manifest.load():
            for c in t["commands"]:
                values = {a["name"]: a["default"] if a["type"] in ("flag", "choice", "fixed")
                          else 7 if a["type"] == "int" else "it's a \"b\" $c" for a in c["args"]}
                for v in (values, {}):
                    argv, err = manifest.build_argv(c, v)
                    if not err:
                        self.assertEqual(manifest.display(argv), manifest.preview(c, v), t["id"])

    def test_errors_name_the_field_as_the_form_does(self):
        hash_ = next(t for t in manifest.load() if t["id"] == "socat")["commands"][0]
        self.assertEqual(manifest.build_argv(hash_, {"stdio": ""})[1], "'Local end' is required")

    def test_verify_runs_in_the_folder(self):
        c = next(t for t in manifest.load() if t["id"] == "hash")["commands"][1]
        argv, _ = manifest.build_argv(c, {"folder": "/mnt/a b"})
        self.assertEqual(argv[:4], ["env", "-C", "/mnt/a b", "sha256sum"])

    def test_interfaces(self):
        with tempfile.TemporaryDirectory() as d:
            def iface(name, typ="1", state="down", flags="0x1002", *extra):
                p = Path(d, name)
                p.mkdir()
                for f, v in (("type", typ), ("operstate", state), ("flags", flags)):
                    (p / f).write_text(v + "\n")
                for e in extra:
                    (p / e).mkdir()
            iface("lo", "772", "unknown", "0x9")
            iface("enp3s0", "1", "down", "0x1003", "device")
            iface("wlp2s0", "1", "up", "0x1003", "device", "wireless")
            iface("wlan0mon", "803", "unknown", "0x1003", "device", "phy80211")
            iface("tun0")
            Path(d, "bonding_masters").write_text("\n")
            names = lambda kind: [i["name"] for i in manifest.interfaces(kind, d)]
            self.assertEqual(sorted(names("any")), ["enp3s0", "tun0", "wlan0mon", "wlp2s0"])
            self.assertEqual(names("wired"), ["enp3s0"])
            self.assertEqual(sorted(names("wifi")), ["wlan0mon", "wlp2s0"])


class Generator(unittest.TestCase):
    GEN = str(ROOT / "scripts" / "gen-package-list.py")
    GOOD = {"version": 1, "tools": [{"id": "x", "name": "X", "description": "d", "category": "files", "packages": ["x"],
            "commands": [{"label": "Go", "cmd": "x", "needs_root": False,
                          "args": [{"name": "n", "type": "int", "default": 1}]}]}]}

    def check(self, doc):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
            yaml.safe_dump(doc, f)
            f.flush()
            return subprocess.run([sys.executable, self.GEN, "--check", "--manifest", f.name], capture_output=True, text=True)

    def test_bad_manifests_are_named_not_crashed_on(self):
        self.assertEqual(self.check(self.GOOD).returncode, 0)

        def tool(**kw):
            return {"version": 1, "tools": [dict(self.GOOD["tools"][0], **kw)]}

        def arg(*args):
            return tool(commands=[dict(self.GOOD["tools"][0]["commands"][0], args=list(args))])
        n = {"name": "n", "type": "string"}
        for doc in (None, [1], {"version": 1, "tools": ["x"]}, tool(id=5), tool(packages=["a b"]), tool(source="u"),
                    tool(category=["files"]), tool(gu=True), arg(n, n), arg(dict(n, requird=True)), arg(dict(n, required="no")),
                    arg({"name": "n", "type": "int", "default": True}), arg({"name": "n", "type": "fixed"}),
                    arg({"name": "n", "type": "interface", "options": None}),
                    tool(commands=[dict(self.GOOD["tools"][0]["commands"][0], cmd="")])):
            r = self.check(doc)
            self.assertEqual(r.returncode, 1, doc)
            self.assertIn("manifest error:", r.stderr, doc)
            self.assertNotIn("Traceback", r.stderr, doc)


class PaneText(unittest.TestCase):
    def show(self, chunks):
        """What the pane ends up holding (OutputPane.append's rule for a leading \\r)."""
        p, out = SimpleNamespace(held=""), ""
        for c in chunks:
            s = R._pane_text(p, c)
            if s.startswith("\r"):
                out, s = out[:out.rfind("\n") + 1], s[1:]
            out += s
        return out

    def test_escapes_and_redrawn_lines(self):
        text = ("\x1b[2J\x1b[1mKISMET\x1b[0m\r\nstart\n 10%\r 20%\r100%\ndone\x1b]0;title\x07!\n")
        want = "KISMET\nstart\n100%\ndone!\n"
        self.assertEqual(self.show([text]), want)
        self.assertEqual(self.show(list(text)), want)   # cut at every character
        for i in range(len(text)):
            self.assertEqual(self.show([text[:i], text[i:]]), want, i)


NMCLI = r"""#!/bin/sh
echo "$@" >> "$FAKE_NMCLI/log"
case "$*" in
"radio wifi") echo enabled;;
"-t -f NAME,TYPE con show") echo 'Home:802-11-wireless'; echo 'Corp:802-11-wireless';;
"-t -f NAME,TYPE,DEVICE con show --active") [ -e "$FAKE_NMCLI/down" ] || echo 'Home:802-11-wireless:wlan0';;
"-t -f DEVICE,TYPE,STATE dev") echo 'wlan0:wifi:connected';;
*"dev wifi list"*) cat "$FAKE_NMCLI/scan";;
"dev disconnect wlan0") touch "$FAKE_NMCLI/down";;
esac
"""
SCAN = r""" :Home:90:WPA2
*:Home:41:WPA2
 :Cafe:70:OWE-TM
 :Pure:60:OWE
 :Corp:55:WPA2 802.1X
 :a\:b\\c:50:
 ::40:WPA2
 :<img src="http\://127.0.0.1\:1/a">:30:WPA2
"""


class FakeNmcli:
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        (d / "nmcli").write_text(NMCLI)
        (d / "nmcli").chmod(0o755)
        (d / "scan").write_text(SCAN)
        self.env = mock.patch.dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE_NMCLI=str(d))
        self.env.start()

    def log(self):
        return Path(self.dir.name, "log").read_text().splitlines()

    def close(self):
        self.env.stop()
        self.dir.cleanup()


class WifiBackend(unittest.TestCase):
    def setUp(self):
        self.fake = FakeNmcli()
        self.w = R.Wifi()
        self.w.scan()
        self.assertTrue(wait_for(lambda: self.w.networks and self.w.hasDevice and self.w.status.startswith("Connected")))
        self.nets = {n["ssid"]: n for n in self.w.networks}

    def tearDown(self):
        wait_for(lambda: not self.w.busy and not self.w._procs)
        self.fake.close()

    def test_scan(self):
        self.assertEqual(set(self.nets), {"Home", "Cafe", "Pure", "Corp", "a:b\\c", '<img src="http://127.0.0.1:1/a">'})
        home = self.nets["Home"]   # connected through the weaker of two access points
        self.assertTrue(home["inUse"] and home["known"])
        self.assertEqual(home["signal"], 90)
        self.assertEqual(self.w.networks[0]["ssid"], "Home")
        self.assertFalse(self.nets["Cafe"]["secured"] or self.nets["Pure"]["secured"] or self.nets["a:b\\c"]["secured"])
        self.assertTrue(self.nets["Corp"]["secured"])

    def test_disconnect_clears_the_mark(self):
        self.w.disconnect()
        self.assertTrue(wait_for(lambda: not any(n["inUse"] for n in self.w.networks)))

    def test_connect_lines(self):
        for args, line in ((("Corp", "", "WPA2 802.1X"), "con up id Corp"), (("Cafe", "", "OWE"), "dev wifi connect Cafe"),
                           (("Home", "new", "WPA2"), "dev wifi connect Home password new")):
            self.w.connectTo(*args)
            self.assertTrue(wait_for(lambda: not self.w.busy))
            self.assertIn(line, self.fake.log())
        said = []
        self.w.message.connect(said.append)
        self.w.connectTo("Other", "x", "WPA3 802.1X")
        self.assertIn("nmtui", said[0])


class SavedSettings(unittest.TestCase):
    def test_odd_config_files_do_not_stop_the_launcher(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, XDG_CONFIG_HOME=d):
            f = Path(d, "backpack", "gui.json")
            f.parent.mkdir()
            for text in ("null", "[]", "3", '"x"', "", "{", '{"rotation": []}', '{"rotation": {}, "uiScale": []}'):
                f.write_text(text)
                s = SET.Settings()
                self.assertEqual((s.uiScale, s.rotation), (1.0, "normal"), text)

    def test_ram_module_speed(self):
        mod = sysmon.parse_dmidecode_memory("Memory Device\n\tSize: 16 GB\n\tType: DDR5\n\tSpeed: 5600 MT/s\n"
                                            "\tConfigured Memory Speed: Unknown\n")
        self.assertEqual(mod[0]["speed"], "5600 MT/s")


class Launcher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeNmcli()
        cls.warnings = []
        tools = manifest.load()
        cls.engine = QQmlApplicationEngine()
        cls.engine.warnings.connect(lambda ws: cls.warnings.extend(w.toString() for w in ws))
        cls.runner, cls.system = R.Runner(tools), R.System()
        cls.props = dict(manifest=M.Manifest(tools), runner=cls.runner, system=cls.system, wifi=R.Wifi(), settings=SET.Settings(),
                         deck=Deck(tools, cls.runner, cls.system), sysmon=sysmon.SysMonitor(), demoTool="", demoWifi=False,
                         demoSettings=False, demoSection="", demoMonitor=False, demoAsk="", demoWifiSelect="", windows=None)
        for k, v in cls.props.items():
            cls.engine.rootContext().setContextProperty(k, v)
        cls.tools = {t["id"]: t for t in tools}
        cls.engine.load(QUrl.fromLocalFile(str(Path(M.__file__).parent / "qml" / "Main.qml")))
        cls.win = cls.engine.rootObjects()[0]
        cls.win.setVisibility(QQuickWindow.Windowed)
        cls.win.resize(1280, 800)
        QTest.qWait(500)

    @classmethod
    def tearDownClass(cls):
        cls.runner.shutdown()
        cls.fake.close()

    def items(self, pred):
        stack, out = [self.win.contentItem()], []
        while stack:
            it = stack.pop()
            if it.isVisible():
                if pred(it):
                    out.append(it)
                stack.extend(it.childItems())
        return out

    def open(self, tool_id, cmd=0):
        self.win.setProperty("tool", self.tools[tool_id])
        self.win.setProperty("cmdIndex", cmd)
        QTest.qWait(60)

    def button(self, text):
        return self.items(lambda it: it.property("text") == text and it.property("command") is not None)[0]

    def test_every_action_starts_from_its_own_defaults(self):
        """Switching action chips without editing anything runs each action's manifest defaults."""
        self.open("nmap")
        self.items(lambda it: it.objectName() == "toolForm")[0].setProperty("memory", {})
        for t in self.tools.values():
            self.win.setProperty("cmdIndex", 0)
            for i, c in enumerate(t["commands"]):
                self.open(t["id"], i)
                picked = {a["name"]: next((x["name"] for x in manifest.interfaces(a["kind"])), "")
                          if a["type"] == "interface" and a["required"] and a["default"] == "" else a["default"] for a in c["args"]}
                if any(a["type"] == "interface" for a in c["args"]):
                    continue   # depends on this machine's interfaces
                self.assertEqual(self.win.property("runLine"), manifest.preview(c, picked), f"{t['id']}/{i}")

    def test_an_edited_value_follows_to_the_other_action(self):
        self.open("nmap", 0)
        field = self.items(lambda it: it.inherits("QQuickTextInput"))[0]
        field.setProperty("text", "10.0.0.5")
        QTest.qWait(30)
        self.open("nmap", 1)
        self.assertTrue(self.win.property("runLine").endswith(" 10.0.0.5"))
        self.items(lambda it: it.inherits("QQuickTextInput"))[0].setProperty("text", "192.168.1.1")

    def test_enter_runs(self):
        self.open("lsblk")
        run = self.button("Run")
        run.forceActiveFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(self.win, Qt.Key.Key_Return)
        self.assertTrue(wait_for(lambda: str(self.win.property("runState")).startswith(("EXIT", "ERROR"))))

    def test_tab_stays_in_an_open_sheet(self):
        self.open("nmap")
        run = self.button("Run")
        run.forceActiveFocus(Qt.FocusReason.TabFocusReason)
        self.win.setProperty("settingsOpen", True)
        QTest.qWait(200)
        sheet = self.win.property("sheetItem")
        for _ in range(30):
            QTest.keyClick(self.win, Qt.Key.Key_Tab)
            it = self.win.activeFocusItem()
            while it is not None and it != sheet:
                it = it.parentItem()
            self.assertIsNotNone(it, "focus left the sheet")
        self.win.setProperty("settingsOpen", False)
        QTest.qWait(100)
        self.assertEqual(self.win.activeFocusItem(), run)

    def test_closing_a_question_leaves_no_hidden_button_focused(self):
        """Enter would press it: the hidden button is Shut down."""
        sheet = lambda: self.win.property("sheetItem")
        self.open("nmap")
        self.items(lambda it: it.inherits("QQuickTextInput"))[0].forceActiveFocus()
        for _ in range(2):
            self.win.setProperty("settingsOpen", True)
            QTest.qWait(200)
            s = sheet()
            while s is not None and s.property("ask") is None:
                s = s.parentItem() or s.parent()
            settings = s or next(o for o in self.win.findChildren(type(sheet())) if o.property("ask") is not None)
            settings.setProperty("ask", "poweroff")
            QTest.qWait(100)
            button = self.items(lambda it: it.property("text") == "Shut down" and it.property("command") is not None)[-1]
            button.forceActiveFocus(Qt.FocusReason.TabFocusReason)
            self.win.setProperty("settingsOpen", False)
            QTest.qWait(200)
            it = self.win.activeFocusItem()
            self.assertIsNotNone(it)
            self.assertTrue(it.isVisible())
            self.assertFalse(it.property("text") == "Shut down")

    def test_a_tapped_button_gets_no_focus_ring_back(self):
        self.open("nmap")
        for reason, ring in ((Qt.FocusReason.MouseFocusReason, False), (Qt.FocusReason.TabFocusReason, True)):
            run = self.button("Run")
            self.items(lambda it: it.objectName() == "toolPane")[0].forceActiveFocus()
            run.forceActiveFocus(reason)
            self.win.setProperty("settingsOpen", True)
            QTest.qWait(150)
            self.win.setProperty("settingsOpen", False)
            QTest.qWait(150)
            self.assertEqual(self.win.activeFocusItem(), run)
            self.assertEqual(run.property("visualFocus"), ring)

    def test_output_follows_until_someone_scrolls(self):
        self.open("nmap")
        pane = self.items(lambda it: it.objectName() == "outputPane")[0]
        flick = next(i for i in self.items(lambda it: it.inherits("QQuickFlickable")) if i.parentItem() == pane)
        at_end = lambda: abs(flick.property("contentY") - max(0, flick.property("contentHeight") - flick.height())) < 2
        add = lambda n: (QMetaObject.invokeMethod(pane, "append", Q_ARG("QVariant", "line\n" * n)), QTest.qWait(50))
        QMetaObject.invokeMethod(pane, "clear")
        add(200)
        self.assertTrue(at_end())
        self.win.resize(1280, 600)   # Split and the on-screen keyboard shorten the pane
        QTest.qWait(150)
        self.assertTrue(at_end())
        add(5)
        self.assertTrue(at_end())
        self.win.resize(1280, 800)
        QTest.qWait(150)
        pane.setProperty("follow", False)
        flick.setProperty("contentY", 0)
        add(5)
        self.assertEqual(flick.property("contentY"), 0)
        for _ in range(12):   # past the point where the text is assigned anew
            add(20000)
        self.assertLessEqual(len(pane.property("text")), 150000 + 100000)
        self.assertLess(pane.property("written"), 1000000)
        QMetaObject.invokeMethod(pane, "clear")

    def test_output_follows_again_from_the_end_while_lines_arrive(self):
        self.open("nmap")
        pane = self.items(lambda it: it.objectName() == "outputPane")[0]
        flick = next(i for i in self.items(lambda it: it.inherits("QQuickFlickable")) if i.parentItem() == pane)
        left = lambda: flick.property("contentHeight") - flick.height() - flick.property("contentY")
        self.added = 0

        def add(n=1):
            self.added += n
            QMetaObject.invokeMethod(pane, "append", Q_ARG("QVariant", "line\n" * n))

        def lines(ms):
            for _ in range(ms // 100):
                add()
                QTest.qWait(100)

        def drag(start, stop, hold):
            at = lambda f: bar.mapToScene(QPointF(bar.width() / 2, 3 + (bar.height() - 6) * f)).toPoint()
            QTest.mousePress(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(start))
            for i in range(1, 9):
                QTest.mouseMove(self.win, at(start + (stop - start) * i / 8))
                QTest.qWait(15)
            lines(hold)
            QTest.mouseRelease(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(stop))

        QMetaObject.invokeMethod(pane, "clear")
        add(200)
        QTest.qWait(50)
        bar = next(i for i in self.items(lambda it: it.inherits("QQuickScrollBar")) if i.parentItem() == flick)
        drag(0.98, 0.3, 200)
        lines(300)
        self.assertGreater(left(), 500)   # reading further up: left there
        self.assertFalse(pane.property("follow"))
        drag(0.3 + 0.02, 1.0, 400)
        lines(500)
        self.assertLess(left(), 2)
        self.assertTrue(pane.property("follow"))

        def wheel(y, notches):
            pos = flick.mapToScene(QPointF(flick.width() / 2, flick.height() / 2))
            for _ in range(notches):
                ev = QWheelEvent(pos, self.win.mapToGlobal(pos), QPoint(), QPoint(0, 120 * y), Qt.MouseButton.NoButton,
                                 Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
                ev.setTimestamp(int(time.monotonic() * 1000))   # Qt ignores a second notch at the same time
                QGuiApplication.sendEvent(self.win, ev)
                add(3)   # taller than the wheel gets in this time, whatever the font
                QTest.qWait(40)
        wheel(1, 6)
        lines(500)
        self.assertGreater(left(), 100)
        wheel(-1, 40)
        lines(1500)
        self.assertLess(left(), 2)
        self.assertEqual(pane.property("text").count("line"), self.added)   # nothing that waited is lost
        QMetaObject.invokeMethod(pane, "clear")

    def test_ssid_is_shown_literally(self):
        self.win.setProperty("wifiOpen", True)
        ssid = '<img src="http://127.0.0.1:1/a">'
        self.assertTrue(wait_for(lambda: self.items(lambda it: it.property("text") == ssid)))
        self.win.setProperty("wifiOpen", False)

    def test_every_text_is_plain(self):
        """Names from outside (an SSID, a page title) must not be read as markup: `<img src=...>` would be fetched."""
        for f in (Path(M.__file__).parent / "qml").glob("*.qml"):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if re.search(r"(?<![\w.])Text \{", line):
                    self.assertIn("textFormat: Text.PlainText", line, f"{f.name}:{n}")

    def test_no_qml_warnings(self):
        for size in ((800, 480), (1024, 600), (1920, 1080), (800, 1280)):
            self.win.resize(*size)
            QTest.qWait(150)
        self.win.resize(1280, 800)
        self.assertEqual(self.warnings, [])


if __name__ == "__main__":
    unittest.main()
