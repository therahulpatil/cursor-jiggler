# AGENTS.md

Guide for AI coding assistants working in this repository (`therahulpatil/cursor-jiggler`).

## Project Overview

Zero-dependency Python (3.10+, tested on 3.12) Windows utility that simulates natural user activity through Win32 APIs (`ctypes` bindings to `user32`, `kernel32`, `gdi32`, and `dwmapi`):
- **Human-like Cursor Movement:** Every `10s` (default), glides the cursor slowly (`0.8s`, `24` steps) from point A to point B `5–10 cm` away in a random 2D direction using smoothstep easing and a subtle quadratic arc, without returning to point A.
- **Alternating Page Scrolling:** When enabled (default `True`), scrolls in one direction per cycle—`4–8` wheel notches UP on one cycle, then the exact same notch count DOWN on the next cycle.
- **Open App Switching:** Every `3m` (default), cycles foreground focus round-robin across visible Alt-Tab-style application windows while excluding `"Program Manager"`, `"Cursor Jiggler"`, any title matching `IGNORED_TITLE_SUBSTRINGS` (`"teamlogger"`, `"teamviewer"`, `"timeviewer"`, `"cursor jiggler"`, `"cursor_jiggler"`, `"jiggle.bat"`, `"start_cursor_jiggler"`, `"start_background"`, `"stop_background"`), the app's own PID/HWND, and its launching console/terminal HWND.
- **Four Execution Modes:** Silent background (`--background`), Tkinter desktop UI (default), interactive terminal (`--cli`), and single shot (`--once`).

## Repository Files

- `cursor_jiggler.py` — Single-file application containing Win32 `ctypes` structures/APIs, movement & scroll helpers, window enumeration/focus logic, background schedulers, Tkinter GUI, CLI handler, and argument parser.
- `test_cursor_jiggler.py` — `unittest` suite covering helpers, Win32 struct sizes, mocked `SendInput` paths, schedulers, app switching, GUI initialization, and CLI commands.
- `Start_Background.bat` — Launches `cursor_jiggler.py --background` via `pythonw` (falls back to `python`).
- `Stop_Background.bat` — Terminates any running `python`/`pythonw` process whose command line contains `cursor_jiggler.py`.
- `Start_Cursor_Jiggler.bat` — Launches the Tkinter GUI via `pythonw` (falls back to `python`).
- `jiggle.bat` — Launches interactive `--cli` mode in a terminal.
- `Dockerfile` & `.dockerignore` — Packages the CLI and unit tests into `python:3.12-slim` (Linux container; Windows-only tests are skipped there).
- `README.md` — End-user documentation.

## Architecture & Key Symbols (`cursor_jiggler.py`)

### Defaults & Configuration Constants
- `DEFAULT_INTERVAL_VALUE = 10.0`, `DEFAULT_INTERVAL_UNIT = "seconds"`
- `DEFAULT_SWITCH_INTERVAL_VALUE = 3.0`, `DEFAULT_SWITCH_INTERVAL_UNIT = "minutes"`
- `DEFAULT_MIN_CM = 5.0`, `DEFAULT_MAX_CM = 10.0`
- `DEFAULT_STEPS = 24`, `DEFAULT_MOVE_DURATION = 0.8`, `DEFAULT_HOLD_DELAY = 0.08`
- `DEFAULT_SCROLL_ENABLED = True`, `DEFAULT_SCROLL_MIN_NOTCHES = 4`, `DEFAULT_SCROLL_MAX_NOTCHES = 8`, `DEFAULT_SCROLL_STEP_DELAY = 0.05`
- `IGNORED_WINDOW_TITLES`, `IGNORED_TITLE_SUBSTRINGS`

### Win32 Input, Display & Window Helpers
- `INPUT`, `MOUSEINPUT`, `KEYBDINPUT`, `HARDWAREINPUT`, `LASTINPUTINFO` — `ctypes` structs matching Win32 layout (`sizeof(INPUT) == 40` on 64-bit, `28` on 32-bit; `KEYBDINPUT` and `HARDWAREINPUT` must remain in `_INPUT_UNION` so `INPUT` size matches Win32).
- `_load_win32_apis()` — Binds `user32`, `kernel32`, `gdi32` and calls `_enable_dpi_awareness()`. Raises `OSError` off Windows.
- `get_pixels_per_cm()`, `cm_to_pixels()` — Computes physical screen scale via `GetDeviceCaps(HORZRES, HORZSIZE)` (falls back to `96 / 2.54` px/cm).
- `_pick_random_target()`, `_move_cursor_smooth_absolute()`, `jiggle_cursor()` — Picks a random in-bounds 2D target `5–10 cm` away and glides there via `MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK` (with relative `MOUSEEVENTF_MOVE` fallback if `GetCursorPos` fails).
- `scroll_cursor()` — Sends `MOUSEEVENTF_WHEEL` events one `WHEEL_DELTA` (`120`) notch at a time in a single direction (`1`=up, `-1`=down).
- `AppWindow`, `list_open_windows()`, `select_next_window()`, `focus_window()`, `switch_to_next_app()` — Enumerates visible, uncloaked (`DWMWA_CLOAKED`), non-tool windows sorted stably by `hwnd`, selects round-robin, restores minimized windows (`SW_RESTORE`), and focuses via `AttachThreadInput` + `SetForegroundWindow`.
- `get_idle_seconds()` — Computes system idle time using `GetLastInputInfo` and `GetTickCount`.

### Schedulers & Interfaces
- `_PeriodicTaskRunner` — Thread-safe base runner (`Lock` + `Event` wakeup in `<= 1.0s` slices, `start`, `pause`, `stop`, `trigger_now`, `_snapshot`, `_run_loop`).
- `JigglerScheduler(_PeriodicTaskRunner)` — Runs `jiggle_fn` and alternating `scroll_fn` (`_scroll_direction` flips `1` -> `-1` while preserving `_pending_down_notches`). Reports `JiggleStatus`.
- `AppSwitcherScheduler(_PeriodicTaskRunner)` — Runs `switch_fn` and tracks `_last_hwnd`. Reports `SwitchStatus`.
- `CursorJigglerApp` — Tkinter desktop UI (`tkinter` import is optional so CLI/Docker works without Tk). Polls schedulers every `250 ms`.
- `handle_cli_command()`, `run_cli()`, `run_background()`, `parse_args()`, `main()`.

## Important Constraints & Gotchas

1. **Zero external dependencies:** Keep `cursor_jiggler.py` pure Python standard library (`tkinter` must remain guarded in `try/except ImportError`).
2. **Cross-platform test compatibility:** Never call `ctypes.WinError` or `ctypes.get_last_error()` without checking `hasattr(ctypes, "WinError")`—unit tests run inside the Linux Docker image where those Windows-only `ctypes` attributes do not exist.
3. **Agent / non-interactive shell limitations:**
   - `SendInput` returns `[WinError 5] Access is denied` when run from non-interactive/sandboxed agent shells or when an elevated/UAC window is focused. Always mock `_load_win32_apis`, `jiggle_fn`, `scroll_fn`, and `switch_fn` in unit tests instead of relying on live `SendInput` or `SetForegroundWindow`.
   - Background processes launched from an agent shell may be terminated when the tool's job object closes; users should launch `Start_Background.bat` or `Start_Process pythonw` from their interactive session.
4. **Do not regress `AppSwitcher` filtering:** Keep `"teamlogger"` excluded in `IGNORED_TITLE_SUBSTRINGS` and keep windows sorted stably by `hwnd` (sorting by Z-order causes ping-ponging between the top two windows).

## Testing & Verification

Run the full test suite on Windows:
```powershell
python -m unittest test_cursor_jiggler.py -v
```

Verify CLI argument parsing:
```powershell
python cursor_jiggler.py --help
```

Build and test inside Docker (via WSL on Windows):
```bash
docker build -t therahulpatil/cursor-jiggler:latest .
docker run --rm --entrypoint python therahulpatil/cursor-jiggler:latest -m unittest test_cursor_jiggler.py -v
```
