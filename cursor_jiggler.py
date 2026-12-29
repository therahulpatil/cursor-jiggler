"""Windows Cursor Jiggler.

Moves the mouse cursor back and forth by a configurable physical distance
(default: 3 to 10 cm) on a configurable schedule (default: every 10 seconds)
using the Win32 SendInput API. Supports both a Tkinter GUI and a CLI mode.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import math
import os
import random
import sys
import threading
import time

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:
    tk = None
    messagebox = None
    ttk = None

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000
WHEEL_DELTA = 120

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

HORZSIZE_MM = 4
HORZRES_PX = 8

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
GW_OWNER = 4
GA_ROOT = 2
DWMWA_CLOAKED = 14
SW_RESTORE = 9

DEFAULT_INTERVAL_VALUE = 10.0
DEFAULT_INTERVAL_UNIT = "seconds"
DEFAULT_SWITCH_INTERVAL_VALUE = 3.0
DEFAULT_SWITCH_INTERVAL_UNIT = "minutes"
DEFAULT_MIN_CM = 5.0
DEFAULT_MAX_CM = 10.0
DEFAULT_PX_PER_CM = 96.0 / 2.54  # ~37.8 px/cm fallback at 96 DPI
DEFAULT_STEPS = 24
DEFAULT_MOVE_DURATION = 0.8
DEFAULT_HOLD_DELAY = 0.08
DEFAULT_SCROLL_ENABLED = True
DEFAULT_SCROLL_MIN_NOTCHES = 4
DEFAULT_SCROLL_MAX_NOTCHES = 8
DEFAULT_SCROLL_STEP_DELAY = 0.05
IGNORED_WINDOW_TITLES = frozenset({"Program Manager", "Cursor Jiggler"})
IGNORED_TITLE_SUBSTRINGS = (
    "teamlogger",
    "teamviewer",
    "timeviewer",
    "cursor jiggler",
    "cursor_jiggler",
    "jiggle.bat",
    "start_cursor_jiggler",
    "start_background",
    "stop_background",
)
TERMINAL_WINDOW_CLASSES = frozenset(
    {
        "ConsoleWindowClass",
        "CASCADIA_HOSTING_WINDOW_CLASS",
        "mintty",
    }
)

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    """Win32 MOUSEINPUT structure."""

    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    """Win32 KEYBDINPUT structure (included so INPUT union matches Win32 size)."""

    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    """Win32 HARDWAREINPUT structure (included so INPUT union matches Win32 size)."""

    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    """Win32 INPUT structure for SendInput."""

    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


class LASTINPUTINFO(ctypes.Structure):
    """Win32 LASTINPUTINFO structure for GetLastInputInfo."""

    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


_DPI_AWARENESS_INITIALIZED = False


def _enable_dpi_awareness(user32) -> None:
    """Opt into DPI awareness so pixel metrics match physical screen pixels."""
    global _DPI_AWARENESS_INITIALIZED
    if _DPI_AWARENESS_INITIALIZED:
        return
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    _DPI_AWARENESS_INITIALIZED = True


def _load_win32_apis():
    """Bind required Win32 user32/kernel32/gdi32 functions on Windows."""
    if sys.platform != "win32":
        raise OSError("Cursor Jiggler requires Windows (win32).")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT

    user32.GetLastInputInfo.argtypes = (ctypes.POINTER(LASTINPUTINFO),)
    user32.GetLastInputInfo.restype = wintypes.BOOL

    user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user32.GetCursorPos.restype = wintypes.BOOL

    user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    user32.GetSystemMetrics.restype = ctypes.c_int

    user32.GetDC.argtypes = (wintypes.HWND,)
    user32.GetDC.restype = wintypes.HDC

    user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    user32.ReleaseDC.restype = ctypes.c_int

    user32.SetProcessDPIAware.argtypes = ()
    user32.SetProcessDPIAware.restype = wintypes.BOOL

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    user32.GetWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = (wintypes.HWND,)
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user32.GetAncestor.restype = wintypes.HWND

    kernel32.GetTickCount.argtypes = ()
    kernel32.GetTickCount.restype = wintypes.DWORD
    kernel32.GetCurrentThreadId.argtypes = ()
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetConsoleWindow.argtypes = ()
    kernel32.GetConsoleWindow.restype = wintypes.HWND

    gdi32.GetDeviceCaps.argtypes = (wintypes.HDC, ctypes.c_int)
    gdi32.GetDeviceCaps.restype = ctypes.c_int

    _enable_dpi_awareness(user32)
    return user32, kernel32, gdi32


def get_pixels_per_cm() -> float:
    """Estimate physical pixels per centimeter for the primary display."""
    if sys.platform != "win32":
        return DEFAULT_PX_PER_CM
    try:
        user32, _, gdi32 = _load_win32_apis()
        hdc = user32.GetDC(None)
        if not hdc:
            return DEFAULT_PX_PER_CM
        try:
            width_px = gdi32.GetDeviceCaps(hdc, HORZRES_PX)
            width_mm = gdi32.GetDeviceCaps(hdc, HORZSIZE_MM)
            if width_px > 0 and width_mm > 0:
                return float(width_px) / (float(width_mm) / 10.0)
        finally:
            user32.ReleaseDC(None, hdc)
    except Exception:
        pass
    return DEFAULT_PX_PER_CM


def cm_to_pixels(cm: float, px_per_cm: float | None = None) -> int:
    """Convert a distance in centimeters to at least 1 pixel."""
    if cm <= 0:
        raise ValueError("Distance in cm must be greater than 0.")
    scale = px_per_cm if px_per_cm and px_per_cm > 0 else get_pixels_per_cm()
    return max(1, int(round(cm * scale)))


def _send_mouse_input(
    user32, dx: int, dy: int, flags: int, mouse_data: int = 0
) -> None:
    """Send a single mouse event via Win32 SendInput."""
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=dx,
                dy=dy,
                mouseData=wintypes.DWORD(mouse_data).value,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        if hasattr(ctypes, "WinError"):
            err = ctypes.get_last_error()
            raise ctypes.WinError(err)
        raise OSError("SendInput failed")


def _to_virtual_absolute(x: int, y: int, vx: int, vy: int, vw: int, vh: int) -> tuple[int, int]:
    """Map pixel coordinates onto Win32 0..65535 virtual desktop space."""
    norm_x = int(round((x - vx) * 65535 / max(1, vw - 1)))
    norm_y = int(round((y - vy) * 65535 / max(1, vh - 1)))
    return max(0, min(65535, norm_x)), max(0, min(65535, norm_y))


def _pick_random_target(
    start_x: int,
    start_y: int,
    distance_px: int,
    vx: int,
    vy: int,
    vw: int,
    vh: int,
    margin: int = 12,
) -> tuple[int, int]:
    """Pick a random 2D target point `distance_px` away within screen bounds."""
    min_x = vx + margin
    max_x = vx + vw - margin
    min_y = vy + margin
    max_y = vy + vh - margin

    for _ in range(24):
        angle = random.uniform(0.0, 2.0 * math.pi)
        tx = int(round(start_x + distance_px * math.cos(angle)))
        ty = int(round(start_y + distance_px * math.sin(angle)))
        if min_x <= tx <= max_x and min_y <= ty <= max_y:
            return tx, ty

    # Fallback: aim toward the center of the virtual screen with slight jitter.
    cx = vx + vw / 2.0
    cy = vy + vh / 2.0
    base_angle = math.atan2(cy - start_y, cx - start_x) + random.uniform(-0.4, 0.4)
    tx = int(round(start_x + distance_px * math.cos(base_angle)))
    ty = int(round(start_y + distance_px * math.sin(base_angle)))
    return max(min_x, min(max_x, tx)), max(min_y, min(max_y, ty))


def _move_cursor_smooth_absolute(
    user32,
    start_x: int,
    start_y: int,
    target_x: int,
    target_y: int,
    vx: int,
    vy: int,
    vw: int,
    vh: int,
    steps: int,
    duration: float,
    arc_px: float = 0.0,
) -> None:
    """Smoothly move the cursor along a human-like eased curve to target."""
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    step_delay = duration / max(1, steps)
    dx = target_x - start_x
    dy = target_y - start_y
    length = math.hypot(dx, dy) or 1.0
    perp_x = -dy / length
    perp_y = dx / length

    for i in range(1, steps + 1):
        u = i / steps
        # Smoothstep ease-in-out timing for natural acceleration/deceleration.
        t = u * u * (3.0 - 2.0 * u)
        # Quadratic Bezier-like arc peaking at midpoint and zero at endpoints.
        bend = 4.0 * u * (1.0 - u) * arc_px
        cur_x = int(round(start_x + dx * t + perp_x * bend))
        cur_y = int(round(start_y + dy * t + perp_y * bend))
        ax, ay = _to_virtual_absolute(cur_x, cur_y, vx, vy, vw, vh)
        _send_mouse_input(user32, ax, ay, flags)
        if step_delay > 0:
            time.sleep(step_delay * random.uniform(0.8, 1.2))


def _split_total_into_steps(total: int, steps: int) -> list[int]:
    """Split an integer pixel offset into `steps` chunks summing to `total`."""
    base, rem = divmod(abs(total), steps)
    sign = 1 if total >= 0 else -1
    return [sign * (base + (1 if i < rem else 0)) for i in range(steps)]


def jiggle_cursor(
    min_cm: float = DEFAULT_MIN_CM,
    max_cm: float = DEFAULT_MAX_CM,
    steps: int = DEFAULT_STEPS,
    move_duration: float = DEFAULT_MOVE_DURATION,
    hold_delay: float = DEFAULT_HOLD_DELAY,
    px_per_cm: float | None = None,
) -> float:
    """Move the cursor smoothly in a random direction by 5..10 cm and back.

    Uses Win32 SendInput with human-like easing and a subtle curve so Windows
    resets its input idle timer. Returns the chosen distance in centimeters.
    """
    if min_cm <= 0 or max_cm <= 0:
        raise ValueError("min_cm and max_cm must be greater than 0.")
    if min_cm > max_cm:
        raise ValueError("min_cm cannot be greater than max_cm.")

    chosen_cm = min_cm if min_cm == max_cm else random.uniform(min_cm, max_cm)
    distance_px = cm_to_pixels(chosen_cm, px_per_cm=px_per_cm)

    user32, _, _ = _load_win32_apis()

    pt = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

        target_x, target_y = _pick_random_target(
            pt.x, pt.y, distance_px, vx, vy, vw, vh
        )
        arc_out = random.uniform(-0.18, 0.18) * distance_px

        _move_cursor_smooth_absolute(
            user32,
            pt.x,
            pt.y,
            target_x,
            target_y,
            vx,
            vy,
            vw,
            vh,
            steps=steps,
            duration=move_duration,
            arc_px=arc_out,
        )
    else:
        angle = random.uniform(0.0, 2.0 * math.pi)
        total_dx = int(round(distance_px * math.cos(angle)))
        total_dy = int(round(distance_px * math.sin(angle)))
        step_delay = move_duration / max(1, steps)
        out_dx = _split_total_into_steps(total_dx, steps)
        out_dy = _split_total_into_steps(total_dy, steps)
        for dx, dy in zip(out_dx, out_dy):
            _send_mouse_input(user32, dx, dy, MOUSEEVENTF_MOVE)
            if step_delay > 0:
                time.sleep(step_delay)

    return chosen_cm


def scroll_cursor(
    notches: int | None = None,
    direction: int = 1,
    step_delay: float = DEFAULT_SCROLL_STEP_DELAY,
) -> int:
    """Scroll the mouse wheel in a single direction (`1`=up, `-1`=down).

    Defaults to a random half-to-one page scroll (4 to 8 wheel notches)
    sent smoothly one notch at a time. Returns the number of notches scrolled.
    """
    if notches is None:
        notches = random.randint(DEFAULT_SCROLL_MIN_NOTCHES, DEFAULT_SCROLL_MAX_NOTCHES)
    if notches < 1:
        raise ValueError("notches must be >= 1")
    if direction not in (-1, 1):
        raise ValueError("direction must be 1 (up) or -1 (down)")

    user32, _, _ = _load_win32_apis()
    delta = direction * WHEEL_DELTA
    for idx in range(notches):
        _send_mouse_input(user32, 0, 0, MOUSEEVENTF_WHEEL, mouse_data=delta)
        if step_delay > 0 and idx < notches - 1:
            time.sleep(step_delay * random.uniform(0.75, 1.25))
    return notches


@dataclass(frozen=True)
class AppWindow:
    """Represents a visible top-level application window."""

    hwnd: int
    title: str


def _is_window_cloaked(dwmapi, hwnd: int) -> bool:
    """Return True if DWM considers this window cloaked (hidden UWP/desktop frame)."""
    if dwmapi is None:
        return False
    cloaked = wintypes.DWORD()
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
    )
    return hr == 0 and cloaked.value != 0


def _is_ignored_window_title(title: str) -> bool:
    """Return True if a window title should be skipped by the app switcher."""
    cleaned = title.strip()
    if not cleaned or cleaned in IGNORED_WINDOW_TITLES:
        return True
    lowered = cleaned.lower()
    return any(sub in lowered for sub in IGNORED_TITLE_SUBSTRINGS)


def _get_self_excluded_hwnds(
    extra_hwnds: set[int] | None = None,
    include_foreground_terminal: bool = False,
) -> set[int]:
    """Collect window handles belonging to our own UI, console, or launching shell."""
    excluded: set[int] = set(extra_hwnds) if extra_hwnds else set()
    if sys.platform != "win32":
        return excluded
    try:
        user32, kernel32, _ = _load_win32_apis()
    except Exception:
        return excluded

    try:
        console_hwnd = int(kernel32.GetConsoleWindow() or 0)
        if console_hwnd:
            excluded.add(console_hwnd)
    except Exception:
        pass

    if include_foreground_terminal:
        try:
            fg_hwnd = int(user32.GetForegroundWindow() or 0)
            if fg_hwnd:
                cls_buf = ctypes.create_unicode_buffer(256)
                if user32.GetClassNameW(fg_hwnd, cls_buf, 256) > 0:
                    if cls_buf.value in TERMINAL_WINDOW_CLASSES:
                        excluded.add(fg_hwnd)
        except Exception:
            pass

    for hwnd in list(excluded):
        try:
            root_hwnd = int(user32.GetAncestor(hwnd, GA_ROOT) or 0)
            if root_hwnd:
                excluded.add(root_hwnd)
        except Exception:
            pass

    return excluded


def list_open_windows(
    exclude_hwnds: set[int] | None = None,
    exclude_pids: set[int] | None = None,
) -> list[AppWindow]:
    """Return visible Alt-Tab style application windows sorted stably by handle."""
    user32, _, _ = _load_win32_apis()
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmGetWindowAttribute.argtypes = (
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        dwmapi = None

    excluded = exclude_hwnds or set()
    excluded_pids = exclude_pids or set()
    windows: list[AppWindow] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if hwnd in excluded or not user32.IsWindowVisible(hwnd):
            return True
        if excluded_pids:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) in excluded_pids:
                return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        is_app_win = bool(ex_style & WS_EX_APPWINDOW)
        if (ex_style & WS_EX_TOOLWINDOW) and not is_app_win:
            return True
        if user32.GetWindow(hwnd, GW_OWNER) and not is_app_win:
            return True
        if _is_window_cloaked(dwmapi, hwnd):
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not _is_ignored_window_title(title):
            windows.append(AppWindow(hwnd=int(hwnd), title=title))
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    windows.sort(key=lambda w: w.hwnd)
    return windows


def select_next_window(
    windows: list[AppWindow],
    last_hwnd: int | None,
    foreground_hwnd: int | None = None,
) -> AppWindow | None:
    """Pick the next window in stable round-robin order."""
    if not windows:
        return None
    anchor = last_hwnd if last_hwnd is not None else foreground_hwnd
    if anchor is not None:
        for win in windows:
            if win.hwnd > anchor:
                return win
    return windows[0]


def focus_window(hwnd: int) -> None:
    """Restore (if minimized) and bring an application window to the foreground."""
    user32, kernel32, _ = _load_win32_apis()
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    fg_hwnd = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0

    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        ok = bool(user32.SetForegroundWindow(hwnd))
        user32.BringWindowToTop(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)

    if not ok:
        raise OSError(f"Could not focus window {hwnd}.")


def switch_to_next_app(
    last_hwnd: int | None = None,
    exclude_hwnds: set[int] | None = None,
    exclude_pids: set[int] | None = None,
) -> AppWindow | None:
    """Switch focus to the next open application window and return it."""
    windows = list_open_windows(
        exclude_hwnds=exclude_hwnds, exclude_pids=exclude_pids
    )
    if not windows:
        return None
    user32, _, _ = _load_win32_apis()
    fg_hwnd = user32.GetForegroundWindow()
    target = select_next_window(windows, last_hwnd=last_hwnd, foreground_hwnd=fg_hwnd)
    if target is None:
        return None
    focus_window(target.hwnd)
    return target


def get_idle_seconds() -> float:
    """Return seconds elapsed since the last OS keyboard or mouse input."""
    user32, kernel32, _ = _load_win32_apis()
    lii = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO), dwTime=0)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        raise ctypes.WinError(ctypes.get_last_error())
    elapsed_ms = (kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def interval_to_seconds(value: float, unit: str) -> float:
    """Convert an interval value and unit ('seconds' or 'minutes') to seconds."""
    if value <= 0:
        raise ValueError("Interval must be greater than 0.")
    normalized = unit.strip().lower()
    if normalized in ("s", "sec", "secs", "second", "seconds"):
        return float(value)
    if normalized in ("m", "min", "mins", "minute", "minutes"):
        return float(value) * 60.0
    raise ValueError(f"Unsupported interval unit: {unit!r}")


def parse_interval_spec(spec: str, default_unit: str = DEFAULT_INTERVAL_UNIT) -> tuple[float, str, float]:
    """Parse an interval string like '10', '10s', or '9m' into (value, unit, seconds)."""
    raw = spec.strip().lower()
    if not raw:
        raise ValueError("Interval cannot be empty.")
    unit = default_unit
    num_part = raw
    for suffix, mapped_unit in (
        ("seconds", "seconds"),
        ("second", "seconds"),
        ("secs", "seconds"),
        ("sec", "seconds"),
        ("s", "seconds"),
        ("minutes", "minutes"),
        ("minute", "minutes"),
        ("mins", "minutes"),
        ("min", "minutes"),
        ("m", "minutes"),
    ):
        if raw.endswith(suffix) and len(raw) > len(suffix):
            num_part = raw[: -len(suffix)].strip()
            unit = mapped_unit
            break
    try:
        value = float(num_part)
    except ValueError as exc:
        raise ValueError(f"Invalid interval: {spec!r}") from exc
    seconds = interval_to_seconds(value, unit)
    return value, unit, seconds


def format_duration(seconds: float) -> str:
    """Format a non-negative duration in seconds as HH:MM:SS or MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


@dataclass
class JiggleStatus:
    """Snapshot of jiggler scheduler state for UI/CLI reporting."""

    running: bool
    interval_seconds: float
    seconds_remaining: float
    jiggle_count: int
    last_jiggle_at: datetime | None
    last_distance_cm: float | None
    last_error: str | None


@dataclass
class SwitchStatus:
    """Snapshot of app-switcher scheduler state for UI/CLI reporting."""

    running: bool
    interval_seconds: float
    seconds_remaining: float
    switch_count: int
    last_switch_at: datetime | None
    last_window_title: str | None
    last_error: str | None


class _PeriodicTaskRunner:
    """Reusable thread-safe periodic background task runner."""

    def __init__(
        self,
        name: str,
        interval_seconds: float,
        only_when_idle: bool = False,
        idle_fn=get_idle_seconds,
        clock_fn=time.monotonic,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0.")
        self._name = name
        self._interval_seconds = float(interval_seconds)
        self._only_when_idle = bool(only_when_idle)
        self._idle_fn = idle_fn
        self._clock_fn = clock_fn

        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._stop_requested = False
        self._running = False
        self._next_run_at: float | None = None
        self._run_count = 0
        self._last_run_at: datetime | None = None
        self._last_result: object = None
        self._last_error: str | None = None
        self._thread: threading.Thread | None = None

    def _execute_task(self):
        raise NotImplementedError

    def start(self) -> None:
        """Start (or resume) the periodic background task."""
        with self._lock:
            self._stop_requested = False
            self._running = True
            self._next_run_at = self._clock_fn() + self._interval_seconds
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run_loop, name=self._name, daemon=True
                )
                self._thread.start()
        self._wakeup.set()

    def pause(self) -> None:
        """Pause the periodic task while keeping the worker available."""
        with self._lock:
            self._running = False
            self._next_run_at = None
        self._wakeup.set()

    def stop(self) -> None:
        """Stop the background worker thread."""
        with self._lock:
            self._running = False
            self._stop_requested = True
            self._next_run_at = None
        self._wakeup.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _set_interval_and_idle(
        self, interval_seconds: float, only_when_idle: bool | None = None
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0.")
        self._interval_seconds = float(interval_seconds)
        if only_when_idle is not None:
            self._only_when_idle = bool(only_when_idle)
        if self._running:
            self._next_run_at = self._clock_fn() + self._interval_seconds

    def trigger_now(self, reset_timer: bool = True) -> bool:
        """Execute the task immediately. Returns True on success."""
        try:
            result = self._execute_task()
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            return False

        with self._lock:
            self._run_count += 1
            self._last_run_at = datetime.now()
            self._last_result = result
            self._last_error = None
            if reset_timer and self._running:
                self._next_run_at = self._clock_fn() + self._interval_seconds
        self._wakeup.set()
        return True

    def _snapshot(self) -> tuple[bool, float, float, int, datetime | None, object, str | None]:
        with self._lock:
            remaining = 0.0
            if self._running and self._next_run_at is not None:
                remaining = max(0.0, self._next_run_at - self._clock_fn())
            return (
                self._running,
                self._interval_seconds,
                remaining,
                self._run_count,
                self._last_run_at,
                self._last_result,
                self._last_error,
            )

    def _run_loop(self) -> None:
        while True:
            self._wakeup.clear()
            with self._lock:
                if self._stop_requested:
                    return
                running = self._running
                next_run_at = self._next_run_at
                interval = self._interval_seconds
                only_when_idle = self._only_when_idle

            if not running or next_run_at is None:
                self._wakeup.wait()
                continue

            now = self._clock_fn()
            wait_for = next_run_at - now
            if wait_for > 0:
                self._wakeup.wait(timeout=min(wait_for, 1.0))
                continue

            should_run = True
            if only_when_idle:
                try:
                    idle_secs = self._idle_fn()
                    should_run = idle_secs >= interval
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)
                    should_run = False

            if should_run:
                try:
                    result = self._execute_task()
                    with self._lock:
                        self._run_count += 1
                        self._last_run_at = datetime.now()
                        self._last_result = result
                        self._last_error = None
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)

            with self._lock:
                if self._running:
                    self._next_run_at = self._clock_fn() + self._interval_seconds


class JigglerScheduler(_PeriodicTaskRunner):
    """Background timer that triggers cursor jiggles on a fixed interval."""

    def __init__(
        self,
        interval_seconds: float = DEFAULT_INTERVAL_VALUE,
        min_cm: float = DEFAULT_MIN_CM,
        max_cm: float = DEFAULT_MAX_CM,
        move_duration: float = DEFAULT_MOVE_DURATION,
        only_when_idle: bool = False,
        scroll_enabled: bool = DEFAULT_SCROLL_ENABLED,
        jiggle_fn=jiggle_cursor,
        scroll_fn=scroll_cursor,
        idle_fn=get_idle_seconds,
        clock_fn=time.monotonic,
    ) -> None:
        if min_cm <= 0 or max_cm <= 0 or min_cm > max_cm:
            raise ValueError("Invalid min_cm / max_cm range.")
        if move_duration <= 0:
            raise ValueError("move_duration must be greater than 0.")
        super().__init__(
            name="CursorJigglerWorker",
            interval_seconds=interval_seconds,
            only_when_idle=only_when_idle,
            idle_fn=idle_fn,
            clock_fn=clock_fn,
        )
        self._min_cm = float(min_cm)
        self._max_cm = float(max_cm)
        self._move_duration = float(move_duration)
        self._scroll_enabled = bool(scroll_enabled)
        self._scroll_direction = 1
        self._pending_down_notches: int | None = None
        self._jiggle_fn = jiggle_fn
        self._scroll_fn = scroll_fn

    def _execute_task(self):
        with self._lock:
            min_cm = self._min_cm
            max_cm = self._max_cm
            move_duration = self._move_duration
            scroll_enabled = self._scroll_enabled
            direction = self._scroll_direction
            pending_notches = self._pending_down_notches
        moved_cm = self._jiggle_fn(
            min_cm=min_cm, max_cm=max_cm, move_duration=move_duration
        )
        if scroll_enabled and self._scroll_fn is not None:
            if direction == 1:
                notches = random.randint(
                    DEFAULT_SCROLL_MIN_NOTCHES, DEFAULT_SCROLL_MAX_NOTCHES
                )
            else:
                notches = (
                    pending_notches
                    if pending_notches is not None
                    else random.randint(
                        DEFAULT_SCROLL_MIN_NOTCHES, DEFAULT_SCROLL_MAX_NOTCHES
                    )
                )
            scrolled = self._scroll_fn(notches=notches, direction=direction)
            actual_notches = scrolled if isinstance(scrolled, int) and scrolled >= 1 else notches
            with self._lock:
                if direction == 1:
                    self._pending_down_notches = actual_notches
                    self._scroll_direction = -1
                else:
                    self._pending_down_notches = None
                    self._scroll_direction = 1
        return moved_cm

    def configure(
        self,
        interval_seconds: float,
        min_cm: float | None = None,
        max_cm: float | None = None,
        move_duration: float | None = None,
        only_when_idle: bool | None = None,
        scroll_enabled: bool | None = None,
    ) -> None:
        """Update schedule settings and reset the countdown if running."""
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0.")
        with self._lock:
            new_min = self._min_cm if min_cm is None else float(min_cm)
            new_max = self._max_cm if max_cm is None else float(max_cm)
            new_dur = (
                self._move_duration if move_duration is None else float(move_duration)
            )
            if new_min <= 0 or new_max <= 0 or new_min > new_max:
                raise ValueError("Invalid min_cm / max_cm range.")
            if new_dur <= 0:
                raise ValueError("move_duration must be greater than 0.")
            self._min_cm = new_min
            self._max_cm = new_max
            self._move_duration = new_dur
            if scroll_enabled is not None:
                self._scroll_enabled = bool(scroll_enabled)
            self._set_interval_and_idle(interval_seconds, only_when_idle)
        self._wakeup.set()

    def status(self) -> JiggleStatus:
        """Return a thread-safe snapshot of current jiggler state."""
        running, interval, remaining, count, last_at, last_dist, last_err = self._snapshot()
        return JiggleStatus(
            running=running,
            interval_seconds=interval,
            seconds_remaining=remaining,
            jiggle_count=count,
            last_jiggle_at=last_at,
            last_distance_cm=last_dist,
            last_error=last_err,
        )


class AppSwitcherScheduler(_PeriodicTaskRunner):
    """Background timer that cycles focus through open applications."""

    def __init__(
        self,
        interval_seconds: float = DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
        exclude_hwnds: set[int] | None = None,
        exclude_pids: set[int] | None = None,
        switch_fn=switch_to_next_app,
        clock_fn=time.monotonic,
    ) -> None:
        super().__init__(
            name="AppSwitcherWorker",
            interval_seconds=interval_seconds,
            only_when_idle=False,
            clock_fn=clock_fn,
        )
        self._exclude_hwnds = set(exclude_hwnds) if exclude_hwnds else set()
        self._exclude_pids = set(exclude_pids) if exclude_pids else set()
        self._switch_fn = switch_fn
        self._last_hwnd: int | None = None

    def set_excluded_hwnds(self, hwnds: set[int]) -> None:
        """Update window handles excluded from app switching (e.g. our own GUI)."""
        with self._lock:
            self._exclude_hwnds = set(hwnds)

    def add_exclusions(
        self, hwnds: set[int] | None = None, pids: set[int] | None = None
    ) -> None:
        """Add window handles and/or PIDs excluded from app switching."""
        with self._lock:
            if hwnds:
                self._exclude_hwnds.update(hwnds)
            if pids:
                self._exclude_pids.update(pids)

    def exclusions(self) -> tuple[set[int], set[int]]:
        """Return a thread-safe copy of (excluded_hwnds, excluded_pids)."""
        with self._lock:
            return set(self._exclude_hwnds), set(self._exclude_pids)

    def _execute_task(self):
        with self._lock:
            last_hwnd = self._last_hwnd
            excluded = set(self._exclude_hwnds)
            excluded_pids = set(self._exclude_pids)
        if excluded_pids:
            try:
                win = self._switch_fn(
                    last_hwnd=last_hwnd,
                    exclude_hwnds=excluded,
                    exclude_pids=excluded_pids,
                )
            except TypeError:
                win = self._switch_fn(last_hwnd=last_hwnd, exclude_hwnds=excluded)
        else:
            win = self._switch_fn(last_hwnd=last_hwnd, exclude_hwnds=excluded)
        if win is not None:
            with self._lock:
                self._last_hwnd = win.hwnd
            return win.title
        return None

    def configure(self, interval_seconds: float) -> None:
        """Update switch interval and reset countdown if running."""
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0.")
        with self._lock:
            self._set_interval_and_idle(interval_seconds)
        self._wakeup.set()

    def status(self) -> SwitchStatus:
        """Return a thread-safe snapshot of current app-switcher state."""
        running, interval, remaining, count, last_at, last_title, last_err = self._snapshot()
        return SwitchStatus(
            running=running,
            interval_seconds=interval,
            seconds_remaining=remaining,
            switch_count=count,
            last_switch_at=last_at,
            last_window_title=last_title,
            last_error=last_err,
        )


class CursorJigglerApp:
    """Tkinter desktop UI for the Cursor Jiggler and App Switcher."""

    def __init__(
        self,
        root: tk.Tk,
        scheduler: JigglerScheduler,
        switcher: AppSwitcherScheduler | None = None,
        initial_interval: float = DEFAULT_INTERVAL_VALUE,
        initial_unit: str = DEFAULT_INTERVAL_UNIT,
        initial_min_cm: float = DEFAULT_MIN_CM,
        initial_max_cm: float = DEFAULT_MAX_CM,
        initial_move_duration: float = DEFAULT_MOVE_DURATION,
        initial_idle_only: bool = False,
        initial_scroll_enabled: bool = DEFAULT_SCROLL_ENABLED,
        initial_switch_enabled: bool = True,
        initial_switch_interval: float = DEFAULT_SWITCH_INTERVAL_VALUE,
        initial_switch_unit: str = DEFAULT_SWITCH_INTERVAL_UNIT,
    ) -> None:
        self.root = root
        self.scheduler = scheduler
        self.switcher = switcher or AppSwitcherScheduler(
            interval_seconds=interval_to_seconds(
                initial_switch_interval, initial_switch_unit
            )
        )
        self._px_per_cm = get_pixels_per_cm()
        self._tick_counter = 0

        self.root.title("Cursor Jiggler")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.interval_var = tk.StringVar(value=f"{initial_interval:g}")
        self.unit_var = tk.StringVar(value=initial_unit)
        self.min_cm_var = tk.StringVar(value=f"{initial_min_cm:g}")
        self.max_cm_var = tk.StringVar(value=f"{initial_max_cm:g}")
        self.speed_var = tk.StringVar(value=f"{initial_move_duration:g}")
        self.idle_only_var = tk.BooleanVar(value=initial_idle_only)
        self.scroll_enabled_var = tk.BooleanVar(value=initial_scroll_enabled)

        self.switch_enabled_var = tk.BooleanVar(value=initial_switch_enabled)
        self.switch_interval_var = tk.StringVar(value=f"{initial_switch_interval:g}")
        self.switch_unit_var = tk.StringVar(value=initial_switch_unit)

        self.state_var = tk.StringVar(value="Running")
        self.countdown_var = tk.StringVar(
            value=format_duration(scheduler.status().interval_seconds)
        )
        self.switch_countdown_var = tk.StringVar(
            value=format_duration(self.switcher.status().interval_seconds)
            if initial_switch_enabled
            else "Off"
        )
        self.open_apps_var = tk.StringVar(value="0")
        self.idle_var = tk.StringVar(value="00:00")
        self.count_var = tk.StringVar(value="0")
        self.last_jiggle_var = tk.StringVar(value="Never")
        self.last_switch_var = tk.StringVar(value="Never")
        self.scale_info_var = tk.StringVar(value="")
        self.error_var = tk.StringVar(value="")

        self._build_ui()
        self._update_scale_info(initial_min_cm, initial_max_cm)
        self.root.update_idletasks()
        gui_hwnds: set[int] = set()
        try:
            gui_hwnds.add(int(self.root.winfo_id()))
        except Exception:
            pass
        try:
            frame_id = self.root.wm_frame()
            if frame_id and frame_id != "0x0":
                gui_hwnds.add(int(frame_id, 16))
        except Exception:
            pass
        self.switcher.add_exclusions(
            hwnds=_get_self_excluded_hwnds(extra_hwnds=gui_hwnds),
            pids={os.getpid()},
        )
        self.scheduler.start()
        if initial_switch_enabled:
            self.switcher.start()
        self._refresh_ui()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=16)
        container.grid(row=0, column=0, sticky="nsew")

        header = ttk.Label(
            container,
            text="Cursor Jiggler & App Switcher",
            font=("Segoe UI", 13, "bold"),
        )
        header.grid(row=0, column=0, columnspan=3, sticky="w")

        subtitle = ttk.Label(
            container,
            text="Glides cursor 5-10 cm & switches open apps on schedule.",
            foreground="#555555",
        )
        subtitle.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 12))

        ttk.Label(container, text="Jiggle interval:").grid(
            row=2, column=0, sticky="w", pady=4
        )
        interval_frame = ttk.Frame(container)
        interval_frame.grid(row=2, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Entry(interval_frame, textvariable=self.interval_var, width=8).grid(
            row=0, column=0, padx=(0, 6)
        )
        ttk.Combobox(
            interval_frame,
            textvariable=self.unit_var,
            values=("seconds", "minutes"),
            state="readonly",
            width=9,
        ).grid(row=0, column=1, padx=(0, 6))
        ttk.Button(interval_frame, text="Apply", command=self._apply_settings).grid(
            row=0, column=2
        )

        ttk.Label(container, text="Distance (cm):").grid(
            row=3, column=0, sticky="w", pady=4
        )
        dist_frame = ttk.Frame(container)
        dist_frame.grid(row=3, column=1, columnspan=2, sticky="w", pady=4)

        ttk.Label(dist_frame, text="Min").grid(row=0, column=0, padx=(0, 4))
        ttk.Entry(dist_frame, textvariable=self.min_cm_var, width=6).grid(
            row=0, column=1, padx=(0, 10)
        )
        ttk.Label(dist_frame, text="Max").grid(row=0, column=2, padx=(0, 4))
        ttk.Entry(dist_frame, textvariable=self.max_cm_var, width=6).grid(
            row=0, column=3, padx=(0, 10)
        )
        ttk.Label(dist_frame, text="Speed (s)").grid(row=0, column=4, padx=(0, 4))
        ttk.Entry(dist_frame, textvariable=self.speed_var, width=6).grid(
            row=0, column=5
        )

        ttk.Label(
            container, textvariable=self.scale_info_var, foreground="#666666"
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 4))

        ttk.Checkbutton(
            container,
            text="Switch open apps every:",
            variable=self.switch_enabled_var,
            command=self._apply_settings,
        ).grid(row=5, column=0, sticky="w", pady=4)

        switch_frame = ttk.Frame(container)
        switch_frame.grid(row=5, column=1, columnspan=2, sticky="w", pady=4)
        ttk.Entry(switch_frame, textvariable=self.switch_interval_var, width=8).grid(
            row=0, column=0, padx=(0, 6)
        )
        ttk.Combobox(
            switch_frame,
            textvariable=self.switch_unit_var,
            values=("minutes", "seconds"),
            state="readonly",
            width=9,
        ).grid(row=0, column=1)

        ttk.Checkbutton(
            container,
            text="Only jiggle if already idle for full interval",
            variable=self.idle_only_var,
            command=self._apply_settings,
        ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 2))

        ttk.Checkbutton(
            container,
            text="Also scroll half/one page (alternates up & down)",
            variable=self.scroll_enabled_var,
            command=self._apply_settings,
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 10))

        ttk.Separator(container, orient="horizontal").grid(
            row=8, column=0, columnspan=3, sticky="ew", pady=6
        )

        status_grid = ttk.Frame(container)
        status_grid.grid(row=9, column=0, columnspan=3, sticky="ew", pady=4)

        rows = [
            ("Status:", self.state_var),
            ("Next jiggle in:", self.countdown_var),
            ("Next app switch in:", self.switch_countdown_var),
            ("Open apps detected:", self.open_apps_var),
            ("System idle time:", self.idle_var),
            ("Total jiggles:", self.count_var),
            ("Last jiggle:", self.last_jiggle_var),
            ("Last switched app:", self.last_switch_var),
        ]
        for idx, (label, var) in enumerate(rows):
            ttk.Label(status_grid, text=label).grid(
                row=idx, column=0, sticky="w", padx=(0, 12), pady=2
            )
            ttk.Label(
                status_grid, textvariable=var, font=("Segoe UI", 9, "bold")
            ).grid(row=idx, column=1, sticky="w", pady=2)

        ttk.Label(
            container, textvariable=self.error_var, foreground="#b00020", wraplength=340
        ).grid(row=10, column=0, columnspan=3, sticky="w", pady=(4, 8))

        btn_frame = ttk.Frame(container)
        btn_frame.grid(row=11, column=0, columnspan=3, sticky="ew")

        self.toggle_btn = ttk.Button(
            btn_frame, text="Pause", command=self._toggle_running
        )
        self.toggle_btn.grid(row=0, column=0, padx=(0, 8))

        ttk.Button(btn_frame, text="Jiggle Now", command=self._jiggle_now).grid(
            row=0, column=1, padx=(0, 8)
        )
        ttk.Button(btn_frame, text="Switch App Now", command=self._switch_now).grid(
            row=0, column=2
        )

    def _update_scale_info(self, min_cm: float, max_cm: float) -> None:
        min_px = cm_to_pixels(min_cm, self._px_per_cm)
        max_px = cm_to_pixels(max_cm, self._px_per_cm)
        self.scale_info_var.set(
            f"Screen scale: {self._px_per_cm:.1f} px/cm ({min_px}-{max_px} px)"
        )

    def _parse_settings(self) -> tuple[float, float, float, float, bool, bool, float]:
        try:
            raw_interval = float(self.interval_var.get().strip())
        except ValueError as exc:
            raise ValueError("Jiggle interval must be a positive number.") from exc
        interval_seconds = interval_to_seconds(raw_interval, self.unit_var.get())

        try:
            min_cm = float(self.min_cm_var.get().strip())
            max_cm = float(self.max_cm_var.get().strip())
        except ValueError as exc:
            raise ValueError("Min and Max distance must be positive numbers.") from exc
        if min_cm <= 0 or max_cm <= 0:
            raise ValueError("Distances must be greater than 0 cm.")
        if min_cm > max_cm:
            raise ValueError("Min distance cannot be greater than Max distance.")
        if max_cm > 30:
            raise ValueError("Max distance must be 30 cm or less.")

        try:
            move_duration = float(self.speed_var.get().strip())
        except ValueError as exc:
            raise ValueError("Speed (seconds per move) must be a positive number.") from exc
        if move_duration < 0.02 or move_duration > 5.0:
            raise ValueError("Speed must be between 0.02 and 5.0 seconds.")

        switch_enabled = self.switch_enabled_var.get()
        try:
            raw_switch = float(self.switch_interval_var.get().strip())
        except ValueError as exc:
            raise ValueError("App switch interval must be a positive number.") from exc
        switch_seconds = interval_to_seconds(raw_switch, self.switch_unit_var.get())

        return (
            interval_seconds,
            min_cm,
            max_cm,
            move_duration,
            self.idle_only_var.get(),
            switch_enabled,
            switch_seconds,
        )

    def _apply_settings(self) -> None:
        try:
            (
                interval_seconds,
                min_cm,
                max_cm,
                move_duration,
                only_when_idle,
                switch_enabled,
                switch_seconds,
            ) = self._parse_settings()
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", str(exc), parent=self.root)
            return

        self.scheduler.configure(
            interval_seconds=interval_seconds,
            min_cm=min_cm,
            max_cm=max_cm,
            move_duration=move_duration,
            only_when_idle=only_when_idle,
            scroll_enabled=self.scroll_enabled_var.get(),
        )
        self.switcher.configure(interval_seconds=switch_seconds)
        if self.scheduler.status().running and switch_enabled:
            if not self.switcher.status().running:
                self.switcher.start()
        else:
            self.switcher.pause()

        self._update_scale_info(min_cm, max_cm)
        self.error_var.set("")

    def _toggle_running(self) -> None:
        if self.scheduler.status().running:
            self.scheduler.pause()
            self.switcher.pause()
        else:
            try:
                (
                    interval_seconds,
                    min_cm,
                    max_cm,
                    move_duration,
                    only_when_idle,
                    switch_enabled,
                    switch_seconds,
                ) = self._parse_settings()
            except ValueError as exc:
                messagebox.showerror("Invalid Settings", str(exc), parent=self.root)
                return
            self.scheduler.configure(
                interval_seconds=interval_seconds,
                min_cm=min_cm,
                max_cm=max_cm,
                move_duration=move_duration,
                only_when_idle=only_when_idle,
            )
            self.switcher.configure(interval_seconds=switch_seconds)
            self._update_scale_info(min_cm, max_cm)
            self.scheduler.start()
            if switch_enabled:
                self.switcher.start()

    def _jiggle_now(self) -> None:
        try:
            _, min_cm, max_cm, move_duration, _, _, _ = self._parse_settings()
            self.scheduler.configure(
                interval_seconds=self.scheduler.status().interval_seconds,
                min_cm=min_cm,
                max_cm=max_cm,
                move_duration=move_duration,
            )
            self._update_scale_info(min_cm, max_cm)
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", str(exc), parent=self.root)
            return
        self.scheduler.trigger_now(reset_timer=True)

    def _switch_now(self) -> None:
        self.switcher.trigger_now(reset_timer=True)

    def _refresh_ui(self) -> None:
        st = self.scheduler.status()
        sw = self.switcher.status()

        if st.running:
            self.state_var.set("Running")
            self.toggle_btn.config(text="Pause")
            self.countdown_var.set(format_duration(st.seconds_remaining))
        else:
            self.state_var.set("Paused")
            self.toggle_btn.config(text="Start")
            self.countdown_var.set("--:--")

        if sw.running:
            self.switch_countdown_var.set(format_duration(sw.seconds_remaining))
        elif self.switch_enabled_var.get():
            self.switch_countdown_var.set("Paused")
        else:
            self.switch_countdown_var.set("Off")

        if self._tick_counter % 8 == 0 and sys.platform == "win32":
            try:
                ex_hwnds, ex_pids = self.switcher.exclusions()
                self.open_apps_var.set(
                    str(len(list_open_windows(exclude_hwnds=ex_hwnds, exclude_pids=ex_pids)))
                )
            except Exception:
                self.open_apps_var.set("Unavailable")
        self._tick_counter += 1

        try:
            self.idle_var.set(format_duration(get_idle_seconds()))
        except Exception:
            self.idle_var.set("Unavailable")

        self.count_var.set(str(st.jiggle_count))
        if st.last_jiggle_at:
            dist_note = (
                f" ({st.last_distance_cm:.1f} cm)"
                if st.last_distance_cm is not None
                else ""
            )
            self.last_jiggle_var.set(st.last_jiggle_at.strftime("%H:%M:%S") + dist_note)
        else:
            self.last_jiggle_var.set("Never")

        if sw.last_switch_at:
            title = sw.last_window_title or "No open apps"
            if len(title) > 34:
                title = title[:31] + "..."
            self.last_switch_var.set(f"{sw.last_switch_at.strftime('%H:%M:%S')} ({title})")
        else:
            self.last_switch_var.set("Never")

        err = st.last_error or sw.last_error
        self.error_var.set(f"Error: {err}" if err else "")

        self.root.after(250, self._refresh_ui)

    def _on_close(self) -> None:
        self.scheduler.stop()
        self.switcher.stop()
        self.root.destroy()


CLI_COMMANDS_HELP = (
    "Commands: jiggle | switch | apps | pause | start | interval <time[s|m]> | "
    "switch-interval <time[s|m]|off> | distance <min> [max] | speed <sec> | "
    "scroll <on|off> | status | help | quit"
)


def handle_cli_command(
    line: str,
    scheduler: JigglerScheduler,
    switcher: AppSwitcherScheduler | None = None,
    list_apps_fn=list_open_windows,
) -> tuple[bool, str]:
    """Process one interactive CLI command. Returns (should_continue, output)."""
    parts = line.strip().split()
    if not parts:
        return True, ""

    cmd = parts[0].lower()
    args = parts[1:]

    if cmd in ("quit", "exit", "q"):
        return False, "Stopping Cursor Jiggler..."
    if cmd in ("help", "?"):
        return True, CLI_COMMANDS_HELP
    if cmd in ("jiggle", "now"):
        ok = scheduler.trigger_now(reset_timer=True)
        st = scheduler.status()
        if not ok:
            return True, f"Jiggle failed: {st.last_error}"
        dist = f"{st.last_distance_cm:.1f} cm" if st.last_distance_cm else ""
        return True, f"Jiggled cursor {dist} (total: {st.jiggle_count})"
    if cmd == "switch":
        if switcher is None:
            return True, "App switcher is not configured."
        ok = switcher.trigger_now(reset_timer=True)
        sw = switcher.status()
        if not ok:
            return True, f"App switch failed: {sw.last_error}"
        if not sw.last_window_title:
            return True, "No open applications found to switch to."
        return True, f"Switched to: {sw.last_window_title} (switches: {sw.switch_count})"
    if cmd == "apps":
        try:
            if switcher is not None and list_apps_fn is list_open_windows:
                ex_hwnds, ex_pids = switcher.exclusions()
                wins = list_apps_fn(exclude_hwnds=ex_hwnds, exclude_pids=ex_pids)
            else:
                wins = list_apps_fn()
        except Exception as exc:
            return True, f"Could not list apps: {exc}"
        if not wins:
            return True, "No open applications detected."
        listing = "\n".join(f"  {i}. {w.title}" for i, w in enumerate(wins, 1))
        return True, f"Open apps ({len(wins)}):\n{listing}"
    if cmd == "pause":
        scheduler.pause()
        if switcher is not None:
            switcher.pause()
        return True, "Paused."
    if cmd in ("start", "resume"):
        scheduler.start()
        if switcher is not None:
            switcher.start()
        return True, "Resumed."
    if cmd == "status":
        st = scheduler.status()
        state = "Running" if st.running else "Paused"
        rem = format_duration(st.seconds_remaining) if st.running else "--:--"
        base = (
            f"Jiggler={state} (interval={st.interval_seconds:g}s, "
            f"next={rem}, total={st.jiggle_count})"
        )
        if switcher is not None:
            sw = switcher.status()
            sw_state = "Running" if sw.running else "Off/Paused"
            sw_rem = format_duration(sw.seconds_remaining) if sw.running else "--:--"
            base += (
                f" | Switcher={sw_state} (interval={sw.interval_seconds:g}s, "
                f"next={sw_rem}, switches={sw.switch_count})"
            )
        return True, base
    if cmd == "interval":
        if not args:
            return True, "Usage: interval <value[s|m]> [seconds|minutes]"
        try:
            if len(args) >= 2:
                val = float(args[0])
                secs = interval_to_seconds(val, args[1])
            else:
                _, _, secs = parse_interval_spec(args[0], DEFAULT_INTERVAL_UNIT)
            scheduler.configure(interval_seconds=secs)
        except ValueError as exc:
            return True, f"Invalid interval: {exc}"
        return True, f"Jiggle interval updated to {secs:g}s."
    if cmd == "switch-interval":
        if switcher is None:
            return True, "App switcher is not configured."
        if not args:
            return True, "Usage: switch-interval <value[s|m]|off> [seconds|minutes]"
        if args[0].lower() in ("off", "disable", "0"):
            switcher.pause()
            return True, "App switching paused."
        try:
            if len(args) >= 2:
                val = float(args[0])
                secs = interval_to_seconds(val, args[1])
            else:
                _, _, secs = parse_interval_spec(args[0], DEFAULT_SWITCH_INTERVAL_UNIT)
            switcher.configure(interval_seconds=secs)
            switcher.start()
        except ValueError as exc:
            return True, f"Invalid switch interval: {exc}"
        return True, f"App switch interval updated to {secs:g}s."
    if cmd == "distance":
        if not args:
            return True, "Usage: distance <min_cm> [max_cm]"
        try:
            min_cm = float(args[0])
            max_cm = float(args[1]) if len(args) >= 2 else min_cm
            if max_cm > 30:
                return True, "Max distance must be 30 cm or less."
            scheduler.configure(
                interval_seconds=scheduler.status().interval_seconds,
                min_cm=min_cm,
                max_cm=max_cm,
            )
        except ValueError as exc:
            return True, f"Invalid distance: {exc}"
        return True, f"Distance updated to {min_cm:g}-{max_cm:g} cm."
    if cmd == "speed":
        if not args:
            return True, "Usage: speed <seconds_per_move> (0.02 to 5.0)"
        try:
            dur = float(args[0])
            if dur < 0.02 or dur > 5.0:
                return True, "Speed must be between 0.02 and 5.0 seconds."
            scheduler.configure(
                interval_seconds=scheduler.status().interval_seconds,
                move_duration=dur,
            )
        except ValueError as exc:
            return True, f"Invalid speed: {exc}"
        return True, f"Jiggle speed updated to {dur:g}s per move."
    if cmd == "scroll":
        if not args or args[0].lower() not in ("on", "off"):
            return True, "Usage: scroll <on|off>"
        enabled = args[0].lower() == "on"
        scheduler.configure(
            interval_seconds=scheduler.status().interval_seconds,
            scroll_enabled=enabled,
        )
        return True, f"Mouse wheel scrolling {'enabled' if enabled else 'disabled'}."

    return True, f"Unknown command {cmd!r}. {CLI_COMMANDS_HELP}"


def run_cli(
    interval_seconds: float,
    min_cm: float,
    max_cm: float,
    move_duration: float,
    only_when_idle: bool,
    scroll_enabled: bool = DEFAULT_SCROLL_ENABLED,
    switch_seconds: float | None = DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
) -> int:
    """Run the cursor jiggler and app switcher in terminal mode."""
    scheduler = JigglerScheduler(
        interval_seconds=interval_seconds,
        min_cm=min_cm,
        max_cm=max_cm,
        move_duration=move_duration,
        only_when_idle=only_when_idle,
        scroll_enabled=scroll_enabled,
    )
    switcher = AppSwitcherScheduler(
        interval_seconds=switch_seconds
        if switch_seconds and switch_seconds > 0
        else DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
        exclude_hwnds=_get_self_excluded_hwnds(include_foreground_terminal=True),
        exclude_pids={os.getpid()},
    )
    switch_desc = (
        f"every {format_duration(switch_seconds)} ({switch_seconds:g}s)"
        if switch_seconds and switch_seconds > 0
        else "disabled"
    )
    print(
        f"Cursor Jiggler started: jiggle every {format_duration(interval_seconds)} "
        f"({interval_seconds:g}s), distance={min_cm:g}-{max_cm:g} cm, "
        f"app switch {switch_desc}, only_when_idle={only_when_idle}."
    )
    print(CLI_COMMANDS_HELP)
    scheduler.start()
    if switch_seconds and switch_seconds > 0:
        switcher.start()

    stop_event = threading.Event()
    print_lock = threading.Lock()

    def _stdin_reader() -> None:
        while not stop_event.is_set():
            try:
                line = sys.stdin.readline()
            except Exception:
                return
            if line == "":
                return
            keep_going, message = handle_cli_command(line, scheduler, switcher)
            if message:
                with print_lock:
                    print(message, flush=True)
            if not keep_going:
                stop_event.set()
                return

    if sys.stdin is not None:
        threading.Thread(target=_stdin_reader, name="CLIInput", daemon=True).start()

    last_jiggle_count = 0
    last_switch_count = 0
    last_jiggle_err: str | None = None
    last_switch_err: str | None = None
    try:
        while not stop_event.is_set():
            stop_event.wait(0.25)
            st = scheduler.status()
            sw = switcher.status()

            if st.jiggle_count != last_jiggle_count:
                last_jiggle_count = st.jiggle_count
                ts = st.last_jiggle_at.strftime("%H:%M:%S") if st.last_jiggle_at else ""
                dist = f"{st.last_distance_cm:.1f} cm" if st.last_distance_cm else ""
                with print_lock:
                    print(
                        f"[{ts}] Jiggled cursor {dist} (total: {st.jiggle_count})",
                        flush=True,
                    )

            if sw.switch_count != last_switch_count:
                last_switch_count = sw.switch_count
                ts = sw.last_switch_at.strftime("%H:%M:%S") if sw.last_switch_at else ""
                title = sw.last_window_title or "No open apps"
                with print_lock:
                    print(
                        f"[{ts}] Switched app -> {title} (total: {sw.switch_count})",
                        flush=True,
                    )

            if st.last_error and st.last_error != last_jiggle_err:
                last_jiggle_err = st.last_error
                with print_lock:
                    print(f"[jiggle error] {st.last_error}", file=sys.stderr, flush=True)

            if sw.last_error and sw.last_error != last_switch_err:
                last_switch_err = sw.last_error
                with print_lock:
                    print(f"[switch error] {sw.last_error}", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        print("\nStopping Cursor Jiggler...")
    finally:
        stop_event.set()
        scheduler.stop()
        switcher.stop()
    return 0


def run_background(
    interval_seconds: float,
    min_cm: float,
    max_cm: float,
    move_duration: float,
    only_when_idle: bool,
    scroll_enabled: bool = DEFAULT_SCROLL_ENABLED,
    switch_seconds: float | None = DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
) -> int:
    """Run the cursor jiggler and app switcher silently in the background."""
    scheduler = JigglerScheduler(
        interval_seconds=interval_seconds,
        min_cm=min_cm,
        max_cm=max_cm,
        move_duration=move_duration,
        only_when_idle=only_when_idle,
        scroll_enabled=scroll_enabled,
    )
    switcher = AppSwitcherScheduler(
        interval_seconds=switch_seconds
        if switch_seconds and switch_seconds > 0
        else DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
        exclude_hwnds=_get_self_excluded_hwnds(include_foreground_terminal=False),
        exclude_pids={os.getpid()},
    )
    scheduler.start()
    if switch_seconds and switch_seconds > 0:
        switcher.start()

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        scheduler.stop()
        switcher.stop()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Jiggle the Windows mouse cursor (default: every 10s, 5-10 cm) and "
            "cycle through open applications (default: every 3m)."
        )
    )
    parser.add_argument(
        "--interval",
        type=str,
        default=f"{DEFAULT_INTERVAL_VALUE:g}",
        help="Interval between jiggles, e.g. '10', '10s', or '9m' (default: 10).",
    )
    parser.add_argument(
        "--unit",
        choices=("seconds", "minutes"),
        default=DEFAULT_INTERVAL_UNIT,
        help="Unit for --interval when no suffix is given (default: seconds).",
    )
    parser.add_argument(
        "--min-cm",
        type=float,
        default=DEFAULT_MIN_CM,
        help="Minimum jiggle distance in centimeters (default: 5).",
    )
    parser.add_argument(
        "--max-cm",
        type=float,
        default=DEFAULT_MAX_CM,
        help="Maximum jiggle distance in centimeters (default: 10).",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=DEFAULT_MOVE_DURATION,
        help="Move duration in seconds (0.02-5.0, default: 0.8).",
    )
    parser.add_argument(
        "--switch-interval",
        type=str,
        default=f"{DEFAULT_SWITCH_INTERVAL_VALUE:g}",
        help="Interval to switch open apps, e.g. '3', '3m', '180s', or '0' to disable (default: 3).",
    )
    parser.add_argument(
        "--switch-unit",
        choices=("minutes", "seconds"),
        default=DEFAULT_SWITCH_INTERVAL_UNIT,
        help="Unit for --switch-interval when no suffix is given (default: minutes).",
    )
    parser.add_argument(
        "--no-switch",
        action="store_true",
        help="Disable automatic switching between open applications.",
    )
    parser.add_argument(
        "--no-scroll",
        action="store_true",
        help="Disable mouse wheel scrolling during each jiggle.",
    )
    parser.add_argument(
        "--idle-only",
        action="store_true",
        help="Only jiggle if OS idle time is already >= the interval.",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Run in terminal/CLI mode with live interactive commands.",
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="Run silently in the background with no GUI or terminal output.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Jiggle the cursor once immediately and exit.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        interval_value, interval_unit, interval_seconds = parse_interval_spec(
            args.interval, args.unit
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.min_cm <= 0 or args.max_cm <= 0 or args.min_cm > args.max_cm:
        print("Error: --min-cm and --max-cm must be > 0 and min <= max", file=sys.stderr)
        return 2
    if args.speed < 0.02 or args.speed > 5.0:
        print("Error: --speed must be between 0.02 and 5.0 seconds", file=sys.stderr)
        return 2

    switch_enabled = not args.no_switch and args.switch_interval.strip() != "0"
    switch_value = DEFAULT_SWITCH_INTERVAL_VALUE
    switch_unit = DEFAULT_SWITCH_INTERVAL_UNIT
    switch_seconds: float | None = None
    if switch_enabled:
        try:
            switch_value, switch_unit, switch_seconds = parse_interval_spec(
                args.switch_interval, args.switch_unit
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    else:
        switch_seconds = 0.0

    if args.once:
        try:
            moved_cm = jiggle_cursor(
                min_cm=args.min_cm, max_cm=args.max_cm, move_duration=args.speed
            )
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(f"Jiggled cursor {moved_cm:.1f} cm.")
        return 0

    if args.background:
        return run_background(
            interval_seconds=interval_seconds,
            min_cm=args.min_cm,
            max_cm=args.max_cm,
            move_duration=args.speed,
            only_when_idle=args.idle_only,
            scroll_enabled=not args.no_scroll,
            switch_seconds=switch_seconds,
        )

    if args.cli:
        return run_cli(
            interval_seconds=interval_seconds,
            min_cm=args.min_cm,
            max_cm=args.max_cm,
            move_duration=args.speed,
            only_when_idle=args.idle_only,
            scroll_enabled=not args.no_scroll,
            switch_seconds=switch_seconds,
        )

    if tk is None:
        print(
            "Error: tkinter is not available in this Python environment. Use --cli.",
            file=sys.stderr,
        )
        return 2

    scheduler = JigglerScheduler(
        interval_seconds=interval_seconds,
        min_cm=args.min_cm,
        max_cm=args.max_cm,
        move_duration=args.speed,
        only_when_idle=args.idle_only,
        scroll_enabled=not args.no_scroll,
    )
    switcher = AppSwitcherScheduler(
        interval_seconds=switch_seconds
        if switch_seconds and switch_seconds > 0
        else DEFAULT_SWITCH_INTERVAL_VALUE * 60.0,
        exclude_hwnds=_get_self_excluded_hwnds(include_foreground_terminal=True),
        exclude_pids={os.getpid()},
    )
    root = tk.Tk()
    CursorJigglerApp(
        root,
        scheduler,
        switcher=switcher,
        initial_interval=interval_value,
        initial_unit=interval_unit,
        initial_min_cm=args.min_cm,
        initial_max_cm=args.max_cm,
        initial_move_duration=args.speed,
        initial_idle_only=args.idle_only,
        initial_scroll_enabled=not args.no_scroll,
        initial_switch_enabled=switch_enabled,
        initial_switch_interval=switch_value,
        initial_switch_unit=switch_unit,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
