import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (makes rootObjects() return QQuickWindow)

from . import manifest
from .deck import Deck
from .runner import Runner, System, Wifi
from .settings import Settings
from .sysmon import SysMonitor
from .windows import Windows


class Manifest(QObject):
    def __init__(self, tools):
        super().__init__()
        self._tools = tools
        self._cats = manifest.categories(tools)
        self._sections = manifest.sections(tools)

    @Property("QVariantList", constant=True)
    def tools(self):
        return self._tools

    @Property("QVariantList", constant=True)
    def categories(self):
        return self._cats

    @Property("QVariantList", constant=True)
    def sections(self):
        return self._sections

    @Slot(str, result="QVariantList")
    def interfaces(self, kind):
        """Read again each time an interface list opens: adapters come and go (USB, monitor mode)."""
        return manifest.interfaces(kind)


def demo_tool():
    """backpack.demo[=tool-id] on the kernel command line, or BACKPACK_DEMO env: auto-open a tool."""
    val = os.environ.get("BACKPACK_DEMO")
    if val is None:
        try:
            for p in Path("/proc/cmdline").read_text().split():
                if p.startswith("backpack.demo"):
                    val = p.partition("=")[2] or "nmap"
        except OSError:
            pass
    return val


def main():
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    app = QGuiApplication(sys.argv)
    app.setApplicationName("Backpack Touch")
    app.setDesktopFileName("backpack-touch")   # the Wayland app_id sway.config tiles (not "python3")
    tools = manifest.load()
    engine = QQmlApplicationEngine()
    ctx = engine.rootContext()
    mf, runner, system, wifi, settings = Manifest(tools), Runner(tools), System(), Wifi(), Settings()
    ctx.setContextProperty("manifest", mf)
    ctx.setContextProperty("runner", runner)
    ctx.setContextProperty("system", system)
    ctx.setContextProperty("wifi", wifi)
    ctx.setContextProperty("settings", settings)
    deck = Deck(tools, runner, system)   # a Stream Deck, when one is plugged in (deck.py)
    ctx.setContextProperty("deck", deck)
    sysmon = SysMonitor()
    ctx.setContextProperty("sysmon", sysmon)
    ctx.setContextProperty("demoTool", demo_tool() or "")
    ctx.setContextProperty("demoWifi", bool(os.environ.get("BACKPACK_DEMO_WIFI")))
    ctx.setContextProperty("demoSettings", bool(os.environ.get("BACKPACK_DEMO_SETTINGS")))
    ctx.setContextProperty("demoSection", os.environ.get("BACKPACK_DEMO_SECTION", ""))
    ctx.setContextProperty("demoMonitor", bool(os.environ.get("BACKPACK_DEMO_MONITOR")))
    ctx.setContextProperty("demoAsk", os.environ.get("BACKPACK_DEMO_ASK", ""))   # reboot|poweroff|cli
    ctx.setContextProperty("demoWifiSelect", os.environ.get("BACKPACK_DEMO_WIFI_SELECT", ""))   # an SSID to select
    app.aboutToQuit.connect(runner.stop)
    app.aboutToQuit.connect(deck.stop)
    windows = Windows(engine)   # frames app windows (WindowBar.qml); needs sway, so not in screenshot runs
    ctx.setContextProperty("windows", windows)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parent / "qml" / "Main.qml")))
    if not engine.rootObjects():
        sys.exit(1)
    system.watchInput(engine.rootObjects()[0])   # touch vs mouse, for the on-screen keyboard
    shot = os.environ.get("BACKPACK_SCREENSHOT")
    if not shot or os.environ.get("BACKPACK_DECK"):
        deck.attach(engine.rootObjects()[0], windows)
    if shot:  # test hook: grab the window after the demo has run, then exit
        root = engine.rootObjects()[0]
        root.setVisibility(QQuickWindow.Windowed)
        w, _, h = os.environ.get("BACKPACK_SIZE", "1280x800").partition("x")
        root.resize(int(w), int(h))
        def grab():
            engine.rootObjects()[0].grabWindow().save(shot)
            app.quit()
        QTimer.singleShot(int(os.environ.get("BACKPACK_SCREENSHOT_DELAY", "6000")), grab)
    else:
        windows.start()
        windows.watch(engine.rootObjects()[0])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
