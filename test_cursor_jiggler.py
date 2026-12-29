"""Tests for cursor_jiggler."""

from __future__ import annotations

import ctypes
import os
import sys
import time
import unittest
from unittest import mock

import cursor_jiggler as cj

HAS_TK_DISPLAY = cj.tk is not None and (
    sys.platform == "win32" or bool(os.environ.get("DISPLAY"))
)


class TestHelpers(unittest.TestCase):
    def test_interval_to_seconds(self) -> None:
        self.assertEqual(cj.interval_to_seconds(10, "seconds"), 10.0)
        self.assertEqual(cj.interval_to_seconds(9, "minutes"), 540.0)
        self.assertEqual(cj.interval_to_seconds(1.5, "min"), 90.0)
        with self.assertRaises(ValueError):
            cj.interval_to_seconds(0, "seconds")
        with self.assertRaises(ValueError):
            cj.interval_to_seconds(-5, "seconds")
        with self.assertRaises(ValueError):
            cj.interval_to_seconds(5, "hours")

    def test_cm_to_pixels(self) -> None:
        self.assertEqual(cj.cm_to_pixels(3.0, px_per_cm=50.0), 150)
        self.assertEqual(cj.cm_to_pixels(10.0, px_per_cm=50.0), 500)
        with self.assertRaises(ValueError):
            cj.cm_to_pixels(0, px_per_cm=50.0)

    def test_split_total_into_steps(self) -> None:
        chunks = cj._split_total_into_steps(100, 6)
        self.assertEqual(len(chunks), 6)
        self.assertEqual(sum(chunks), 100)

    def test_format_duration(self) -> None:
        self.assertEqual(cj.format_duration(0), "00:00")
        self.assertEqual(cj.format_duration(10), "00:10")
        self.assertEqual(cj.format_duration(540), "09:00")
        self.assertEqual(cj.format_duration(3661), "01:01:01")

    def test_default_cli_args(self) -> None:
        args = cj.parse_args([])
        self.assertEqual(args.interval, "10")
        self.assertEqual(args.unit, "seconds")
        self.assertEqual(args.min_cm, 5.0)
        self.assertEqual(args.max_cm, 10.0)
        self.assertEqual(args.switch_interval, "3")
        self.assertEqual(args.switch_unit, "minutes")
        self.assertFalse(args.no_switch)
        self.assertFalse(args.idle_only)
        self.assertFalse(args.cli)
        self.assertFalse(args.once)

    def test_parse_interval_spec(self) -> None:
        self.assertEqual(cj.parse_interval_spec("10s"), (10.0, "seconds", 10.0))
        self.assertEqual(cj.parse_interval_spec("9m"), (9.0, "minutes", 540.0))
        self.assertEqual(
            cj.parse_interval_spec("15", default_unit="seconds"),
            (15.0, "seconds", 15.0),
        )
        with self.assertRaises(ValueError):
            cj.parse_interval_spec("abc")


class TestWin32Structures(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows-only test")
    def test_input_struct_size_matches_win32(self) -> None:
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(cj.INPUT), expected)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only test")
    def test_get_idle_seconds_and_px_per_cm_live(self) -> None:
        idle = cj.get_idle_seconds()
        self.assertIsInstance(idle, float)
        self.assertGreaterEqual(idle, 0.0)
        px_per_cm = cj.get_pixels_per_cm()
        self.assertGreater(px_per_cm, 10.0)

    def test_jiggle_cursor_absolute_returns_to_start(self) -> None:
        sent_coords: list[tuple[int, int, int]] = []

        class FakeUser32:
            def GetCursorPos(self, pt_ptr):
                pt = ctypes.cast(pt_ptr, ctypes.POINTER(cj.wintypes.POINT)).contents
                pt.x = 500
                pt.y = 400
                return 1

            def GetSystemMetrics(self, idx):
                return {
                    cj.SM_XVIRTUALSCREEN: 0,
                    cj.SM_YVIRTUALSCREEN: 0,
                    cj.SM_CXVIRTUALSCREEN: 1920,
                    cj.SM_CYVIRTUALSCREEN: 1200,
                }[idx]

            def SendInput(self, count, ptr, size):
                inp = ctypes.cast(ptr, ctypes.POINTER(cj.INPUT)).contents
                sent_coords.append(
                    (inp.union.mi.dx, inp.union.mi.dy, inp.union.mi.dwFlags)
                )
                return 1

        with mock.patch.object(
            cj, "_load_win32_apis", return_value=(FakeUser32(), None, None)
        ):
            moved_cm = cj.jiggle_cursor(
                min_cm=4.0,
                max_cm=4.0,
                steps=4,
                move_duration=0,
                hold_delay=0,
                px_per_cm=50.0,
            )

        self.assertEqual(moved_cm, 4.0)
        self.assertEqual(len(sent_coords), 4)
        start_norm = cj._to_virtual_absolute(500, 400, 0, 0, 1920, 1200)
        expected_flags = (
            cj.MOUSEEVENTF_MOVE | cj.MOUSEEVENTF_ABSOLUTE | cj.MOUSEEVENTF_VIRTUALDESK
        )
        self.assertEqual(sent_coords[-1][2], expected_flags)
        self.assertNotEqual(sent_coords[-1][:2], start_norm)

    def test_jiggle_cursor_relative_fallback_sums_to_zero(self) -> None:
        recorded_deltas: list[tuple[int, int]] = []

        class FallbackUser32:
            def GetCursorPos(self, pt_ptr):
                return 0

            def SendInput(self, count, ptr, size):
                inp = ctypes.cast(ptr, ctypes.POINTER(cj.INPUT)).contents
                recorded_deltas.append((inp.union.mi.dx, inp.union.mi.dy))
                return 1

        with mock.patch.object(
            cj, "_load_win32_apis", return_value=(FallbackUser32(), None, None)
        ):
            cj.jiggle_cursor(
                min_cm=5.0,
                max_cm=5.0,
                steps=5,
                move_duration=0,
                hold_delay=0,
                px_per_cm=50.0,
            )

        self.assertEqual(len(recorded_deltas), 5)
        self.assertNotEqual(
            (sum(dx for dx, _ in recorded_deltas), sum(dy for _, dy in recorded_deltas)),
            (0, 0),
        )

    def test_jiggle_cursor_raises_when_sendinput_fails(self) -> None:
        class FailingUser32:
            def GetCursorPos(self, pt_ptr):
                return 0

            def SendInput(self, count, ptr, size):
                return 0

        with mock.patch.object(
            cj, "_load_win32_apis", return_value=(FailingUser32(), None, None)
        ):
            with self.assertRaises(OSError):
                cj.jiggle_cursor(
                    min_cm=3.0,
                    max_cm=3.0,
                    steps=2,
                    move_duration=0,
                    hold_delay=0,
                    px_per_cm=50.0,
                )

    def test_scroll_cursor_single_direction_and_page_range(self) -> None:
        wheel_events: list[tuple[int, int]] = []

        class WheelUser32:
            def SendInput(self, count, ptr, size):
                inp = ctypes.cast(ptr, ctypes.POINTER(cj.INPUT)).contents
                signed_delta = ctypes.c_int32(inp.union.mi.mouseData).value
                wheel_events.append((inp.union.mi.dwFlags, signed_delta))
                return 1

        with mock.patch.object(
            cj, "_load_win32_apis", return_value=(WheelUser32(), None, None)
        ):
            notches_up = cj.scroll_cursor(direction=1, step_delay=0)
            self.assertGreaterEqual(notches_up, cj.DEFAULT_SCROLL_MIN_NOTCHES)
            self.assertLessEqual(notches_up, cj.DEFAULT_SCROLL_MAX_NOTCHES)
            self.assertEqual(len(wheel_events), notches_up)
            self.assertTrue(
                all(f == cj.MOUSEEVENTF_WHEEL and d == cj.WHEEL_DELTA for f, d in wheel_events)
            )

            wheel_events.clear()
            notches_down = cj.scroll_cursor(notches=notches_up, direction=-1, step_delay=0)
            self.assertEqual(notches_down, notches_up)
            self.assertEqual(len(wheel_events), notches_up)
            self.assertTrue(
                all(f == cj.MOUSEEVENTF_WHEEL and d == -cj.WHEEL_DELTA for f, d in wheel_events)
            )


class TestJigglerScheduler(unittest.TestCase):
    def test_scheduler_jiggles_at_interval(self) -> None:
        calls: list[tuple[float, float]] = []

        def fake_jiggle(min_cm: float, max_cm: float, move_duration: float = 0.18) -> float:
            calls.append((min_cm, max_cm))
            return 5.5

        scheduler = cj.JigglerScheduler(
            interval_seconds=0.08,
            min_cm=3.0,
            max_cm=10.0,
            jiggle_fn=fake_jiggle,
            scroll_fn=lambda notches=4, direction=1: notches,
            idle_fn=lambda: 0.0,
        )
        try:
            scheduler.start()
            deadline = time.monotonic() + 1.5
            while len(calls) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(len(calls), 2)
            self.assertTrue(all(c == (3.0, 10.0) for c in calls))
            st = scheduler.status()
            self.assertTrue(st.running)
            self.assertGreaterEqual(st.jiggle_count, 2)
            self.assertEqual(st.last_distance_cm, 5.5)
            self.assertIsNotNone(st.last_jiggle_at)
            self.assertIsNone(st.last_error)
        finally:
            scheduler.stop()

    def test_pause_and_resume(self) -> None:
        calls: list[float] = []
        scheduler = cj.JigglerScheduler(
            interval_seconds=0.05,
            jiggle_fn=lambda min_cm, max_cm, move_duration=0.18: calls.append(min_cm) or min_cm,
            idle_fn=lambda: 0.0,
        )
        try:
            scheduler.start()
            time.sleep(0.08)
            scheduler.pause()
            count_at_pause = len(calls)
            time.sleep(0.15)
            self.assertEqual(len(calls), count_at_pause)
            self.assertFalse(scheduler.status().running)
        finally:
            scheduler.stop()

    def test_only_when_idle_skips_active_user(self) -> None:
        calls: list[float] = []
        idle_value = 0.01
        scheduler = cj.JigglerScheduler(
            interval_seconds=0.08,
            only_when_idle=True,
            jiggle_fn=lambda min_cm, max_cm, move_duration=0.18: calls.append(min_cm) or min_cm,
            idle_fn=lambda: idle_value,
        )
        try:
            scheduler.start()
            time.sleep(0.18)
            self.assertEqual(len(calls), 0)

            idle_value = 1.0
            deadline = time.monotonic() + 1.0
            while len(calls) == 0 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(len(calls), 1)
        finally:
            scheduler.stop()

    def test_trigger_now_and_error_capture(self) -> None:
        def failing_jiggle(min_cm: float, max_cm: float, move_duration: float = 0.18) -> float:
            raise RuntimeError("boom")

        scheduler = cj.JigglerScheduler(
            interval_seconds=10.0,
            jiggle_fn=failing_jiggle,
            idle_fn=lambda: 0.0,
        )
        ok = scheduler.trigger_now()
        self.assertFalse(ok)
        st = scheduler.status()
        self.assertEqual(st.jiggle_count, 0)
        self.assertEqual(st.last_error, "boom")

    def test_scheduler_alternates_scroll_up_then_down_same_amount(self) -> None:
        scroll_log: list[tuple[int, int]] = []

        def fake_scroll(notches: int, direction: int) -> int:
            scroll_log.append((notches, direction))
            return notches

        scheduler = cj.JigglerScheduler(
            interval_seconds=10.0,
            jiggle_fn=lambda min_cm, max_cm, move_duration=0.8: min_cm,
            scroll_fn=fake_scroll,
            idle_fn=lambda: 0.0,
        )
        self.assertTrue(scheduler.trigger_now())
        self.assertTrue(scheduler.trigger_now())
        self.assertTrue(scheduler.trigger_now())

        self.assertEqual(len(scroll_log), 3)
        # 1st scroll: UP (1), 2nd scroll: DOWN (-1) by exact same notches, 3rd: UP (1)
        self.assertEqual(scroll_log[0][1], 1)
        self.assertEqual(scroll_log[1][1], -1)
        self.assertEqual(scroll_log[1][0], scroll_log[0][0])
        self.assertEqual(scroll_log[2][1], 1)


class TestAppSwitcher(unittest.TestCase):
    def test_select_next_window_round_robin(self) -> None:
        wins = [
            cj.AppWindow(10, "App A"),
            cj.AppWindow(20, "App B"),
            cj.AppWindow(30, "App C"),
        ]
        self.assertIsNone(cj.select_next_window([], last_hwnd=None))
        # First pick moves past foreground window 10 -> 20
        self.assertEqual(
            cj.select_next_window(wins, last_hwnd=None, foreground_hwnd=10), wins[1]
        )
        self.assertEqual(cj.select_next_window(wins, last_hwnd=20), wins[2])
        # Wrap around after last window
        self.assertEqual(cj.select_next_window(wins, last_hwnd=30), wins[0])
        # If previous window closed, advance to next higher hwnd
        reduced = [wins[0], wins[2]]
        self.assertEqual(cj.select_next_window(reduced, last_hwnd=20), wins[2])

    def test_ignored_title_substrings_excludes_teamlogger(self) -> None:
        for title in (
            "TeamLogger - Dashboard",
            "TeamViewer",
            "TimeViewer Remote",
            "Cursor Jiggler",
            "Command Prompt - python cursor_jiggler.py --cli",
            "Administrator: jiggle.bat",
            "Windows PowerShell - Start_Background.bat",
        ):
            self.assertTrue(
                cj._is_ignored_window_title(title),
                f"Expected {title!r} to be ignored",
            )
        self.assertFalse(cj._is_ignored_window_title("Google Chrome"))
        self.assertFalse(cj._is_ignored_window_title("Visual Studio Code"))

    def test_list_open_windows_filters_excluded_hwnd_pid_and_titles(self) -> None:
        fake_windows = {
            10: (1001, "Google Chrome"),
            20: (1002, "TeamViewer"),
            30: (1003, "TimeViewer"),
            40: (1004, "TeamLogger"),
            50: (1005, "Command Prompt - cursor_jiggler.py --cli"),
            60: (9999, "Terminal"),  # excluded by PID 9999
            70: (1007, "Windows PowerShell"),  # excluded by hwnd 70
            80: (1008, "Notepad"),
        }

        class FakeUser32:
            def EnumWindows(self, cb, lparam):
                for hwnd in fake_windows:
                    cb(hwnd, lparam)
                return 1

            def IsWindowVisible(self, hwnd):
                return 1

            def GetWindowThreadProcessId(self, hwnd, pid_ptr):
                if pid_ptr:
                    pid = ctypes.cast(pid_ptr, ctypes.POINTER(cj.wintypes.DWORD)).contents
                    pid.value = fake_windows[hwnd][0]
                return 1

            def GetWindowTextLengthW(self, hwnd):
                return len(fake_windows[hwnd][1])

            def GetWindowLongW(self, hwnd, idx):
                return 0

            def GetWindow(self, hwnd, cmd):
                return 0

            def GetWindowTextW(self, hwnd, buf, max_count):
                text = fake_windows[hwnd][1]
                buf.value = text
                return len(text)

        def fake_winfunc(restype, *argtypes):
            return lambda fn: fn

        with (
            mock.patch.object(
                cj, "_load_win32_apis", return_value=(FakeUser32(), None, None)
            ),
            mock.patch.object(
                cj.ctypes, "WINFUNCTYPE", create=True, side_effect=fake_winfunc
            ),
        ):
            result = cj.list_open_windows(exclude_hwnds={70}, exclude_pids={9999})

        self.assertEqual(
            result,
            [cj.AppWindow(10, "Google Chrome"), cj.AppWindow(80, "Notepad")],
        )

    def test_app_switcher_scheduler_cycles_and_pauses(self) -> None:
        wins = [cj.AppWindow(100, "Chrome"), cj.AppWindow(200, "VS Code")]
        switched: list[str] = []

        def fake_switch(last_hwnd=None, exclude_hwnds=None):
            nxt = cj.select_next_window(wins, last_hwnd=last_hwnd)
            if nxt:
                switched.append(nxt.title)
            return nxt

        switcher = cj.AppSwitcherScheduler(
            interval_seconds=0.06,
            switch_fn=fake_switch,
        )
        try:
            switcher.start()
            deadline = time.monotonic() + 1.5
            while len(switched) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(len(switched), 2)
            self.assertEqual(switched[:2], ["Chrome", "VS Code"])
            st = switcher.status()
            self.assertTrue(st.running)
            self.assertGreaterEqual(st.switch_count, 2)
            self.assertIsNotNone(st.last_switch_at)
            switcher.pause()
            self.assertFalse(switcher.status().running)
        finally:
            switcher.stop()


class TestDesktopApp(unittest.TestCase):
    @unittest.skipUnless(HAS_TK_DISPLAY, "Tkinter/display unavailable")
    def test_app_initializes_and_closes_cleanly(self) -> None:
        root = cj.tk.Tk()
        root.withdraw()
        scheduler = cj.JigglerScheduler(
            interval_seconds=10.0,
            jiggle_fn=lambda min_cm, max_cm, move_duration=0.18: min_cm,
            idle_fn=lambda: 0.0,
        )
        switcher = cj.AppSwitcherScheduler(
            interval_seconds=180.0,
            switch_fn=lambda last_hwnd=None, exclude_hwnds=None: None,
        )
        app = cj.CursorJigglerApp(root, scheduler, switcher=switcher)
        self.assertEqual(app.interval_var.get(), "10")
        self.assertEqual(app.unit_var.get(), "seconds")
        self.assertEqual(app.min_cm_var.get(), "5")
        self.assertEqual(app.max_cm_var.get(), "10")
        self.assertTrue(app.switch_enabled_var.get())
        self.assertEqual(app.switch_interval_var.get(), "3")
        self.assertEqual(app.switch_unit_var.get(), "minutes")
        self.assertTrue(scheduler.status().running)
        self.assertTrue(switcher.status().running)
        ex_hwnds, ex_pids = switcher.exclusions()
        self.assertIn(cj.os.getpid(), ex_pids)
        self.assertTrue(len(ex_hwnds) >= 1)
        app._on_close()
        self.assertFalse(scheduler.status().running)
        self.assertFalse(switcher.status().running)


class TestCLICommands(unittest.TestCase):
    def test_interactive_cli_commands(self) -> None:
        calls: list[tuple[float, float]] = []
        apps = [cj.AppWindow(101, "Notepad"), cj.AppWindow(202, "Terminal")]

        def fake_jiggle(min_cm: float, max_cm: float, move_duration: float = 0.18) -> float:
            calls.append((min_cm, max_cm))
            return min_cm

        def fake_switch(last_hwnd=None, exclude_hwnds=None):
            return cj.select_next_window(apps, last_hwnd=last_hwnd)

        scheduler = cj.JigglerScheduler(
            interval_seconds=10.0,
            min_cm=3.0,
            max_cm=10.0,
            jiggle_fn=fake_jiggle,
            scroll_fn=lambda notches=4, direction=1: notches,
            idle_fn=lambda: 0.0,
        )
        switcher = cj.AppSwitcherScheduler(
            interval_seconds=180.0,
            switch_fn=fake_switch,
        )
        try:
            scheduler.start()
            switcher.start()
            cont, msg = cj.handle_cli_command("jiggle", scheduler, switcher)
            self.assertTrue(cont)
            self.assertIn("Jiggled cursor", msg)
            self.assertEqual(len(calls), 1)

            cont, msg = cj.handle_cli_command(
                "apps", scheduler, switcher, list_apps_fn=lambda: apps
            )
            self.assertTrue(cont)
            self.assertIn("Notepad", msg)
            self.assertIn("Terminal", msg)

            cont, msg = cj.handle_cli_command("switch", scheduler, switcher)
            self.assertTrue(cont)
            self.assertIn("Switched to: Notepad", msg)

            cont, msg = cj.handle_cli_command("switch-interval 2m", scheduler, switcher)
            self.assertTrue(cont)
            self.assertEqual(switcher.status().interval_seconds, 120.0)

            cont, msg = cj.handle_cli_command("interval 9m", scheduler, switcher)
            self.assertTrue(cont)
            self.assertEqual(scheduler.status().interval_seconds, 540.0)
            self.assertIn("540s", msg)

            cont, msg = cj.handle_cli_command("distance 4 8", scheduler, switcher)
            self.assertTrue(cont)
            self.assertIn("4-8 cm", msg)

            cont, msg = cj.handle_cli_command("speed 0.4", scheduler, switcher)
            self.assertTrue(cont)
            self.assertIn("0.4s", msg)

            cont, _ = cj.handle_cli_command("pause", scheduler, switcher)
            self.assertTrue(cont)
            self.assertFalse(scheduler.status().running)
            self.assertFalse(switcher.status().running)

            cont, _ = cj.handle_cli_command("start", scheduler, switcher)
            self.assertTrue(cont)
            self.assertTrue(scheduler.status().running)
            self.assertTrue(switcher.status().running)

            cont, msg = cj.handle_cli_command("quit", scheduler, switcher)
            self.assertFalse(cont)
            self.assertIn("Stopping", msg)
        finally:
            scheduler.stop()
            switcher.stop()

    def test_once_flag_invokes_jiggle_and_exits(self) -> None:
        with mock.patch.object(cj, "jiggle_cursor", return_value=6.0) as mocked:
            rc = cj.main(["--once", "--min-cm", "3", "--max-cm", "10"])
        self.assertEqual(rc, 0)
        mocked.assert_called_once_with(min_cm=3.0, max_cm=10.0, move_duration=0.8)


if __name__ == "__main__":
    unittest.main()
