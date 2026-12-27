"""Stream Deck support, without a deck: the library's dummy transport stands in for USB.

Run from the repo root (CI does):
  QT_QPA_PLATFORM=offscreen BACKPACK_MANIFEST=manifest/tools.yaml PYTHONPATH=touchmode \
    python3 -m unittest discover -s touchmode/tests
"""
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
os.environ.setdefault("BACKPACK_MANIFEST", str(Path(__file__).resolve().parents[2] / "manifest" / "tools.yaml"))

from PySide6.QtCore import QEventLoop, QMetaObject, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

app = QGuiApplication.instance() or QGuiApplication(sys.argv)

import backpack_touch.__main__ as M  # noqa: E402
from backpack_touch import deck as D, deckkeys as K, manifest  # noqa: E402
from backpack_touch.runner import Runner, System, Wifi  # noqa: E402
from backpack_touch.settings import Settings  # noqa: E402
from backpack_touch.sysmon import SysMonitor  # noqa: E402

KEYS = {"6": 6, "8": 8, "15": 15, "32": 32}


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class Layouts(unittest.TestCase):
    def test_every_screen_fills_its_deck(self):
        for name, layout in D.LAYOUTS.items():
            for screen, grid in layout.items():
                pages = grid if screen == "keypad" else [grid]
                for g in pages:
                    toks = [t for row in g for t in row.split()]
                    self.assertEqual(len(toks), KEYS[name], (name, screen, g))

    def test_layout_choice(self):
        self.assertEqual(D.layout_for(6), "6")
        self.assertEqual(D.layout_for(8), "8")
        self.assertEqual(D.layout_for(15), "15")
        self.assertEqual(D.layout_for(32), "32")

    def test_keypad_has_every_character(self):
        for name, layout in D.LAYOUTS.items():
            toks = {t for page in layout["keypad"] for row in page for t in row.split()}
            self.assertTrue(set(D.CHARS) | {"del", "done"} <= toks, name)

    def test_faces_render(self):
        for face in ({"kind": "app", "label": "Angry IP Scanner", "sub": "Discovery", "color": K.ACID},
                     {"kind": "icon", "icon": "settings", "label": "Settings"},
                     {"kind": "text", "label": "Select", "fill": True},
                     {"kind": "digit", "label": "7"},
                     {"kind": "tab", "label": "Network", "sub": "SEC.01 // 26"}):
            for size in (72, 80, 96, 120):
                img = K.render_key(face, size)
                self.assertEqual((img.width(), img.height()), (size, size))
                fmt = {"size": (size, size), "format": "JPEG", "flip": (True, True), "rotation": 90}
                self.assertTrue(K.to_native(img, fmt).startswith(b"\xff\xd8"))


class Driving(unittest.TestCase):
    """The launcher with a dummy 15-key deck: open a tool, move, type an address, use a dropdown."""

    @classmethod
    def setUpClass(cls):
        cls._saved_deck_env = os.environ.get("BACKPACK_DECK")
        os.environ["BACKPACK_DECK"] = "dummy-15"
        tools = manifest.load()
        cls.engine = QQmlApplicationEngine()
        ctx = cls.engine.rootContext()
        cls.runner, cls.system = Runner(tools), System()
        cls.deck = D.Deck(tools, cls.runner, cls.system)
        props = dict(manifest=M.Manifest(tools), runner=cls.runner, system=cls.system, wifi=Wifi(), settings=Settings(),
                     deck=cls.deck, sysmon=SysMonitor(), demoTool="", demoWifi=False, demoSettings=False,
                     demoSection="", demoMonitor=False, demoAsk="", demoWifiSelect="", windows=None)
        cls.props = props   # the context objects must outlive this method
        for k, v in props.items():
            ctx.setContextProperty(k, v)
        cls.engine.load(QUrl.fromLocalFile(str(Path(M.__file__).parent / "qml" / "Main.qml")))
        cls.win = cls.engine.rootObjects()[0]
        cls.win.setVisibility(QQuickWindow.Windowed)
        cls.win.resize(1280, 800)
        cls.deck.attach(cls.win)
        wait(800)

    @classmethod
    def tearDownClass(cls):
        cls.deck.stop()
        if cls._saved_deck_env is None:
            os.environ.pop("BACKPACK_DECK", None)
        else:
            os.environ["BACKPACK_DECK"] = cls._saved_deck_env

    def setUp(self):
        if not self.deck.connected:
            self.deck._hotplug()
        self.assertTrue(self.deck.connected)
        self.press("home")
        self.deck.request.emit("section", "network")   # test_flow ends on the Data tab
        wait(100)

    def find(self, pred, root=None):
        stack = [root or self.win.contentItem()]
        while stack:
            it = stack.pop()
            if it.isVisible() and pred(it):
                return it
            stack.extend(it.childItems())
        return None

    def elsewhere(self):
        """Focus the Run button (as a tap would), so the next focus change is a real one."""
        run = self.find(lambda it: it.property("text") == "Run" and it.property("command") is not None)
        run.forceActiveFocus(Qt.FocusReason.MouseFocusReason)
        wait(50)
        self.assertFalse(D.role_of(self.focus()) == "ip")

    def ip_field(self):
        f = self.find(lambda it: it.property("deckRole") == "ip" and it.metaObject().className().startswith("QQuickTextInput"))
        self.assertIsNotNone(f)
        return f

    def open_tool(self, tid):
        self.press("tool:" + tid)
        wait(300)
        self.assertEqual(self.deck._tool, tid)

    def press(self, tok):
        acts = self.deck._actions
        for i, a in enumerate(acts):
            if a == tok or (isinstance(a, tuple) and ":".join(a) == tok):
                self.deck.press(i)
                wait(250)
                return
        self.fail("no %r key on the %s screen: %s" % (tok, self.deck.screen(), acts))

    def focus(self):
        return self.win.activeFocusItem()

    def test_flow(self):
        d = self.deck
        self.assertTrue(d.connected)
        self.press("home")
        self.assertEqual(d.screen(), "apps")

        # an app key opens the tool and focuses its first control
        self.press("tool:nmap")
        wait(300)
        self.assertEqual(d._tool, "nmap")   # Main.qml told the deck which tool is open
        self.assertEqual(d.screen(), "nav")
        self.assertIsNotNone(self.focus())

        # down to the target field: the keypad; digits replace the default, then Done
        for _ in range(6):
            if D.role_of(self.focus()) == "ip":
                break
            self.press("down")
        self.assertEqual(d.screen(), "keypad")
        for t in ["1", "0", "dot", "0", "dot", "0", "dot", "0", "slash", "8"]:
            self.press(t)
        self.assertEqual(self.focus().property("text"), "10.0.0.0/8")
        self.press("del")
        self.assertEqual(self.focus().property("text"), "10.0.0.0/")
        self.press("done")
        self.assertEqual(d.screen(), "nav")

        # a dropdown opens when focus lands on it; down + select picks the next entry
        self.press("home")
        self.press("tool:arp-scan")
        wait(400)
        self.assertEqual(d.screen(), "list")
        self.press("down")
        self.press("select")
        wait(300)
        self.assertEqual(d.screen(), "nav")
        self.assertEqual(D.role_of(self.focus()), "dropdown")

        # Settings opens the sheet; Back closes it; Home returns to the apps
        self.press("settings")
        wait(300)
        self.assertTrue(self.win.property("settingsOpen"))
        self.press("back")
        wait(300)
        self.assertFalse(self.win.property("settingsOpen"))
        self.press("home")
        self.assertEqual(d.screen(), "apps")
        self.assertEqual(self.win.property("section"), "network")
        self.press("section")
        wait(200)
        self.assertEqual(self.win.property("section"), "data")

    # ---------------------------------------------------------------- regressions (review 2026-12-08)
    def test_home_over_an_app_shows_the_launcher_then_the_app(self):
        class Apps:   # windows.Windows
            up, calls = False, []
            def covered(self): return not self.up
            def raised(self): return self.up
            def raiseLauncher(self): self.up = True; self.calls.append("launcher")
            def showApps(self): self.up = False; self.calls.append("app")
        apps, saved = Apps(), self.deck._windows
        self.assertEqual(self.deck.screen(), "apps")
        self.deck._windows = apps
        try:
            self.press("home")
            self.assertEqual(apps.calls, ["launcher"])
            self.press("home")
            self.assertEqual(apps.calls, ["launcher", "app"])
        finally:
            self.deck._windows = saved

    def test_tap_does_not_select_all(self):
        """A finger or mouse in an address field leaves its text alone; only deck focus selects it."""
        self.open_tool("nmap")
        f = self.ip_field()
        self.elsewhere()
        wait(50)
        c = f.mapToScene(f.boundingRect().center())
        QTest.mouseClick(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(c.x()), int(c.y())))
        wait(100)
        self.assertTrue(f.hasActiveFocus())
        self.assertEqual(f.property("selectedText"), "")
        self.assertNotEqual(self.deck.screen(), "keypad")
        # the window coming back to the front gives focus back the same way: still no select-all
        self.elsewhere()
        f.forceActiveFocus(Qt.FocusReason.ActiveWindowFocusReason)
        wait(50)
        self.assertEqual(f.property("selectedText"), "")
        # the deck moving focus there does select it (the keypad's first digit replaces the text)
        self.elsewhere()
        self.deck._focus(f)
        wait(50)
        self.assertEqual(f.property("selectedText"), f.property("text"))
        self.assertEqual(self.deck.screen(), "keypad")
        self.press("done")

    def test_no_deck_no_select_all(self):
        self.open_tool("nmap")
        f = self.ip_field()
        self.deck._close()
        self.elsewhere()
        f.forceActiveFocus(Qt.FocusReason.TabFocusReason)
        wait(50)
        self.assertEqual(f.property("selectedText"), "")

    def test_select_stays_inside_sheet(self):
        """After Settings opens, focus is in the sheet; Select never presses what the sheet covers."""
        self.open_tool("nmap")
        run = self.find(lambda it: it.property("text") == "Run" and it.property("command") is not None)
        self.assertIsNotNone(run)
        self.deck._focus(run)
        self.press("settings")
        wait(300)
        self.assertTrue(self.win.property("settingsOpen"))
        scope, skip = self.deck._scope()
        self.assertIsNone(skip)   # a sheet is the scope
        self.assertTrue(self.deck._inside(self.focus(), scope), "focus did not move into the sheet")
        # a sheet a finger opened while focus stayed on Run: Select moves focus in, does not run
        run.forceActiveFocus(Qt.FocusReason.TabFocusReason)
        state = self.win.property("runState")
        self.press("select")
        wait(300)
        self.assertTrue(self.win.property("settingsOpen"))
        self.assertEqual(self.win.property("runState"), state)
        self.assertFalse(self.runner.running)
        self.assertTrue(self.deck._inside(self.focus(), scope))
        self.press("back")
        wait(200)
        self.assertFalse(self.win.property("settingsOpen"))

    def test_close_stops_held_keys(self):
        """Unplugged with an arrow held: no repeat timer keeps moving focus."""
        self.open_tool("nmap")
        idx = self.deck._actions.index("down")
        self.deck._on_key(idx, True)
        self.assertTrue(self.deck._repeat_wait.isActive())
        wait(REPEAT_WAIT := D.REPEAT_DELAY_MS + 150)
        self.assertTrue(self.deck._repeat.isActive())
        self.deck._close()
        for t in (self.deck._repeat, self.deck._repeat_wait, self.deck._hold):
            self.assertFalse(t.isActive())
        self.assertIsNone(self.deck._pressed)
        self.assertIsNone(self.deck._pressed_action)
        before = self.focus()
        self.deck._repeat_tick()   # a tick already queued does nothing without a deck
        wait(REPEAT_WAIT)
        self.assertTrue(D.same(before, self.focus()))

    def test_reopen_after_read_error(self):
        """Still plugged in but closed by the library after a read error: the scan opens it again."""
        old = self.deck._deck
        old.is_open = lambda: False
        self.deck._hotplug()
        self.assertTrue(self.deck.connected)
        self.assertIsNot(self.deck._deck, old)

    def test_open_error_logged_once(self):
        class Bad:
            def deck_type(self):
                return "Stream Deck"

            def id(self):
                return "/dev/hidraw9"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for _ in range(3):
                self.deck._log_open_error(Bad(), PermissionError("denied"))
        self.assertEqual(err.getvalue().count("cannot open"), 1)
        self.deck._open_errors.clear()

    def test_output_stays_with_its_tool(self):
        """Output and status of a run go to the tool it was started in, not the next tool opened."""
        self.open_tool("nmap")
        pane = self.find(lambda it: it.objectName() == "outputPane")
        QMetaObject.invokeMethod(self.win, "runCurrent")
        wait(300)
        self.assertNotEqual(pane.property("text"), "")
        self.press("home")
        self.open_tool("arp-scan")
        self.assertEqual(pane.property("text"), "")
        self.assertEqual(self.win.property("runState"), "")
        self.runner.output.emit("late line\n")   # nmap still talking
        wait(50)
        self.assertEqual(pane.property("text"), "")
        self.press("back")   # closes the interface list the deck opened
        self.press("home")
        self.open_tool("nmap")
        self.assertIn("late line", pane.property("text"))

    def test_action_chips_keep_typed_values(self):
        self.open_tool("nmap")
        f = self.ip_field()
        f.setProperty("text", "10.9.8.0/24")
        self.win.setProperty("cmdIndex", 1)
        wait(100)
        self.win.setProperty("cmdIndex", 0)
        wait(100)
        self.assertEqual(self.ip_field().property("text"), "10.9.8.0/24")

    def test_path_is_not_an_address(self):
        """ncdu's Path "/" is text (on-screen keyboard), not the digits keypad."""
        self.deck.request.emit("tool", "ncdu")
        wait(500)
        f = self.find(lambda it: it.metaObject().className().startswith("QQuickTextInput") and it.property("text") == "/")
        self.assertIsNotNone(f)
        self.assertEqual(f.property("deckRole"), "text")


if __name__ == "__main__":
    unittest.main()
