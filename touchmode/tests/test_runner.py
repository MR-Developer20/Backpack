"""Runner: streamed tools run in their own process group; Stop is asynchronous and reaches the whole
group (SIGTERM, then SIGKILL); output is decoded as UTF-8 across reads; window-frame bookkeeping.

Run from the repo root (CI does):
  QT_QPA_PLATFORM=offscreen BACKPACK_MANIFEST=manifest/tools.yaml PYTHONPATH=touchmode \
    python3 -m unittest discover -s touchmode/tests
"""
import os
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QProcess, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlEngine

app = QGuiApplication.instance() or QGuiApplication(sys.argv)

from backpack_touch import runner as R, windows as W  # noqa: E402

SH = {"id": "sh", "gui": False, "commands": [{"cmd": "sh", "needs_root": False, "tty": False, "args": [
    {"name": "c", "type": "flag", "flag": "-c", "default": True, "required": False, "sep": None},
    {"name": "script", "type": "string", "flag": None, "default": "", "required": True, "sep": None},
]}]}


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_for(cond, ms=5000):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        if cond():
            return True
        wait(20)
    return cond()


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Recorder:
    def __init__(self, r):
        self.out, self.finished, self.stopped, self.errors = [], [], [], []
        r.output.connect(self.out.append)
        r.finished.connect(self.finished.append)
        r.stopped.connect(lambda: self.stopped.append(True))
        r.error.connect(self.errors.append)

    @property
    def text(self):
        return "".join(self.out)


class RunnerStop(unittest.TestCase):
    def setUp(self):
        self.r = R.Runner([SH])
        self.rec = Recorder(self.r)

    def tearDown(self):
        self.r.shutdown()

    def start(self, script):
        self.r.run("sh", 0, {"script": script})
        self.assertTrue(wait_for(lambda: self.r.pid > 0))

    def pids_from_output(self, n):
        self.assertTrue(wait_for(lambda: len(self.rec.text.split()) >= n), self.rec.text)
        return [int(x) for x in self.rec.text.split()[:n]]

    def test_tool_leads_its_own_process_group(self):
        self.start("sleep 30")
        pid = self.r.pid
        self.assertEqual(os.getpgid(pid), pid)
        self.assertNotEqual(os.getpgid(pid), os.getpgrp())
        self.assertEqual(self.r.stopCommand, f"kill -TERM -- -{pid}")

    def test_stop_does_not_block_and_escalates_to_the_whole_group(self):
        # the shell ignores SIGTERM (and so does its sleep): only the SIGKILL escalation ends them
        self.start("trap '' TERM; sleep 30 & echo $$ $!; wait; wait; wait")
        sh, grandchild = self.pids_from_output(2)
        t = time.monotonic()
        self.r.stop()
        self.assertLess(time.monotonic() - t, 0.2, "Stop blocked the event loop")
        wait(300)
        self.assertTrue(alive(sh) and alive(grandchild), "SIGTERM is ignored: both still run")
        self.assertTrue(self.r.running)
        self.assertTrue(wait_for(lambda: not alive(grandchild) and not self.r.running, 4000))
        self.assertFalse(alive(sh))
        self.assertEqual(self.rec.stopped, [True])
        self.assertEqual(self.rec.finished, [])
        self.assertEqual(self.rec.errors, [], "a requested stop is not an error (Crashed)")

    def test_term_reaches_the_grandchild(self):
        # the shell survives SIGTERM (handler), its sleep does not: the signal went to the group
        self.start("trap 'echo term' TERM; sleep 30 & echo $$ $!; wait; wait")
        sh, grandchild = self.pids_from_output(2)
        self.r.stop()
        self.assertTrue(wait_for(lambda: not alive(grandchild), 1000), "SIGTERM did not reach the sleep")
        self.assertTrue(wait_for(lambda: not self.r.running, 3000))
        self.assertIn("term", self.rec.text)
        self.assertEqual(self.rec.stopped, [True])

    def test_normal_exit_is_finished_and_frees_the_process(self):
        self.start("exit 3")
        self.assertTrue(wait_for(lambda: not self.r.running))
        self.assertEqual(self.rec.finished, [3])
        self.assertEqual(self.rec.stopped, [])
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(self.r.findChildren(QProcess), [], "the QProcess was not deleted")

    def test_late_finish_of_a_replaced_run_does_not_clear_the_new_one(self):
        self.start("sleep 30")
        old = self.r.pid
        self.r.run("sh", 0, {"script": "sleep 30"})   # stops the old one in the background
        self.assertTrue(wait_for(lambda: not alive(old), 3000))
        wait(200)
        self.assertTrue(self.r.running)
        self.assertNotEqual(self.r.pid, old)
        self.assertEqual(self.rec.finished + self.rec.stopped, [])

    def test_shutdown_kills_the_group(self):
        self.start("trap '' TERM; sleep 30 & echo $$ $!; wait; wait")
        sh, grandchild = self.pids_from_output(2)
        self.r.shutdown()
        self.assertTrue(wait_for(lambda: not alive(grandchild) and not alive(sh), 1000))

    def test_root_tool_is_signalled_through_sudo(self):
        p = mock.Mock(sudo=True)
        p.processId.return_value = 4242
        with mock.patch.object(R, "_kill_targets", return_value=["-4242", "4250"]), \
             mock.patch.object(R.QProcess, "startDetached") as sd:
            R._signal_tool(p, "KILL")
        sd.assert_called_once_with("sudo", ["-n", "kill", "-KILL", "--", "-4242", "4250"])

    def test_kill_targets_never_name_the_launchers_group(self):
        import subprocess
        child = subprocess.Popen(["sleep", "30"])   # in our process group, not a leader
        try:
            self.assertEqual(R._kill_targets(child.pid), [str(child.pid)])
        finally:
            child.kill()
            child.wait()


class Utf8(unittest.TestCase):
    def test_character_split_across_reads(self):
        r = R.Runner([SH])
        rec = Recorder(r)
        r.run("sh", 0, {"script": r"printf '\303'; sleep 0.3; printf '\251\n'"})
        self.assertTrue(wait_for(lambda: rec.finished == [0]))
        self.assertEqual(rec.text, "é\n")
        self.assertGreaterEqual(len(rec.out), 1)


class Frames(unittest.TestCase):
    def setUp(self):
        self.engine = QQmlEngine()
        self.w = W.Windows(self.engine)
        self.w._component = mock.Mock()
        self.w._component.create.side_effect = lambda: mock.MagicMock()
        self.patches = [mock.patch.object(W, "swaymsg"), mock.patch.object(W, "sway_get", return_value={})]
        self.sway = self.patches[0].start()
        self.patches[1].start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_frame_closing_while_its_bar_is_pending_frames_the_next(self):
        a, b = W.Frame(1, 100, (0, 0)), W.Frame(2, 200, (0, 0))
        self.w._frames = {1: a, 2: b}
        self.w._queue = [a, b]
        self.w._next_bar()
        self.assertIs(self.w._pending, a)
        self.w._closed(1)
        self.assertIs(self.w._pending, b)
        self.assertIsNotNone(b.bar)
        b.bar.show.assert_called_once()

    def test_closing_the_bar_closes_the_app(self):
        f = W.Frame(1, 100, (0, 0))
        f.frame_con, f.bar_con, f.bar = 10, 11, mock.MagicMock()
        self.w._frames = {1: f}
        self.w._closed(11)   # the bar's own window closed
        self.assertIsNone(f.bar)
        self.w._apply(f, {"x": 0, "y": 0, "width": 1280, "height": 800})
        self.w._apply_all()   # nothing to place without a bar
        self.sway.assert_called_once_with("[con_id=1] kill")

    def test_a_second_window_is_framed_once_the_first_closed(self):
        f = W.Frame(1, 100, (0, 0))
        self.w._frames = {1: f}
        second = {"id": 5, "pid": 100, "type": "con", "app_id": "app", "geometry": {"width": 300, "height": 200}}
        self.w._new(second)
        self.assertEqual(f.dialogs, [5])
        self.w._closed(1)
        with mock.patch.object(W, "sway_get", return_value={"id": 0, "floating_nodes": [dict(second, type="floating_con")]}):
            with mock.patch.object(self.w, "_workspace", return_value={"x": 0, "y": 0, "width": 1280, "height": 800}):
                self.w._adopt(100)
        self.assertIn(5, self.w._frames)

    def test_bar_is_never_lower_than_sway_allows(self):
        f = W.Frame(1, 100, (0, 0))
        f.bar = mock.MagicMock()
        f.bar.property.return_value = 40   # a small UI size
        self.assertGreaterEqual(self.w._bar_h(f), 60)

    def test_own_size_falls_back_when_the_app_reported_none(self):
        ws = {"x": 0, "y": 0, "width": 1000, "height": 500}
        self.assertEqual(W.own_size_rect(ws, (1, 1), 60), (200, 70, 600, 360))

    def test_launcher_raised_over_an_app_and_back(self):
        f = W.Frame(1, 100, (0, 0))
        f.bar = mock.MagicMock()
        f.bar.property.return_value = "Zenmap"
        self.w._frames = {1: f}
        self.assertTrue(self.w.covered())
        self.w.raiseLauncher()
        self.assertFalse(self.w.covered())
        self.assertEqual(self.w.behind, "Zenmap")
        self.w.showApps()
        self.assertEqual(self.w.behind, "")
        f.state = "a"   # split: half of the launcher is in view
        self.assertFalse(self.w.covered())

    def commands(self):
        return [c for call in self.sway.call_args_list for c in call.args]

    def test_raising_parks_the_frames_and_leaves_them_there(self):
        """Not fullscreen (it hides the on-screen keyboard); `move position` would pull a parked frame back."""
        f = W.Frame(1, 100, (0, 0))
        f.frame_con, f.bar_con, f.bar, f.dialogs = 10, 11, mock.MagicMock(), [5]
        f.bar.property.return_value = 64
        self.w._frames = {1: f}
        rect = {"x": 0, "y": 0, "width": 1280, "height": 800}
        tree = {"id": 0, "nodes": [{"id": 2, "type": "workspace", "name": "1", "rect": rect,
                                    "floating_nodes": [{"id": 10, "nodes": [{"id": 11}, {"id": 1}]}, {"id": 5}]}]}
        with mock.patch.object(W, "sway_get", return_value=tree):
            self.w.raiseLauncher()
            cmds = self.commands()
            self.assertFalse([c for c in cmds if "fullscreen enable" in c])
            for c in (10, 5):
                self.assertIn(f"[con_id={c}] move container to workspace {W.PARKED}", cmds)
            self.sway.reset_mock()
            self.w._apply_all()
            self.assertEqual(self.commands(), [])
            self.w.showApps()
            cmds = self.commands()
        self.assertEqual(cmds[:2], ['[con_id=10] move container to workspace "1"', '[con_id=5] move container to workspace "1"'])
        self.assertEqual(cmds[-1], "[con_id=5] focus")   # the dialog, not the app under it

    def test_home_while_a_frame_is_being_made(self):
        f = W.Frame(1, 100, (0, 0))
        f.bar = mock.MagicMock()
        f.bar.property.return_value = 64
        self.w._frames = {1: f}
        self.w.raiseLauncher()
        self.assertFalse([c for c in self.commands() if "to workspace" in c])   # the bar must find it in place
        tree = {"id": 0, "nodes": [{"id": 2, "type": "workspace", "name": "1", "floating_nodes": [
            {"id": 10, "type": "floating_con", "nodes": [{"id": 11}, {"id": 1}]}]}]}
        with mock.patch.object(W, "sway_get", return_value=tree):
            self.w._assemble(f, 11)
        cmds = self.commands()
        self.assertLess(cmds.index("[con_id=1] fullscreen disable"), cmds.index(f"[con_id=10] move container to workspace {W.PARKED}"))
        self.assertEqual(cmds[-1], f"{W.LAUNCHER} focus")
        self.assertNotIn("[con_id=1] focus", cmds)

    def test_open_for_a_running_app_shows_its_own_window(self):
        self.w.launched("epiphany")
        for cid, pid in ((1, 100), (2, 200)):
            self.w._new({"id": cid, "pid": pid, "type": "con", "app_id": "a"})
        self.assertEqual([f.tool for f in self.w._frames.values()], ["epiphany", ""])
        self.w.raiseLauncher()
        self.sway.reset_mock()
        self.w.launched("epiphany")
        self.assertFalse(self.w.raised())
        self.assertEqual(self.commands()[-1], "[con_id=1] focus")
        self.w._new({"id": 3, "pid": 300, "type": "con", "app_id": "b"})   # not taken for a second Epiphany
        self.assertEqual(self.w._frames[3].tool, "")

    def test_nothing_is_raised_once_the_last_app_closed(self):
        self.w._frames = {1: W.Frame(1, 100, (0, 0))}
        self.w.raiseLauncher()
        self.w._closed(1)
        self.w._frames = {2: W.Frame(2, 200, (0, 0))}
        self.assertFalse(self.w.raised())
        self.assertTrue(self.w.covered())

    def test_windows_open_before_the_launcher_are_framed(self):
        import os
        tree = {"id": 0, "nodes": [{"id": 2, "type": "workspace", "name": "1", "floating_nodes": [
            {"id": 10, "type": "floating_con", "nodes": [
                {"id": 7, "type": "con", "pid": 100, "app_id": "app"},
                {"id": 8, "type": "con", "pid": os.getpid(), "name": "Backpack Live"}]}]}]}
        with mock.patch.object(W, "sway_get", return_value=tree), mock.patch.object(self.w, "_new") as new:
            self.w._adopt_leftovers(0)
        self.assertEqual([c.args[0]["id"] for c in new.call_args_list], [7])

    def test_a_program_that_went_fullscreen_is_put_back(self):
        f = W.Frame(1, 100, (0, 0))
        f.frame_con, f.bar_con, f.bar = 10, 11, mock.MagicMock()
        f.bar.property.return_value = 64
        self.w._frames = {1: f}
        tree = {"id": 10, "nodes": [{"id": 11, "rect": {"height": 400}}, {"id": 1, "fullscreen_mode": 1}]}
        with mock.patch.object(W, "sway_get", return_value=tree), mock.patch.object(self.w, "_apply") as apply:
            self.w._settle(f, 0)
            self.w._settle(f, 0)   # a second time it is the user's: F11, a video
        self.assertEqual(self.commands(), ["[con_id=1] fullscreen disable"])
        apply.assert_called_once_with(f)


if __name__ == "__main__":
    unittest.main()
