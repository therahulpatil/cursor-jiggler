# Cursor Jiggler & App Switcher

A lightweight Windows utility that:
1. Smoothly glides your mouse cursor **5 to 10 cm** in any random direction (human-like curved & eased motion) and back every **10 seconds** (configurable).
2. Cycles focus through your **open applications one by one** every **3 minutes** (configurable).

Uses Win32 `SendInput` and `EnumWindows` / `SetForegroundWindow` with zero external dependencies.

## Quick Start

- **Desktop App (GUI):** Double-click `Start_Cursor_Jiggler.bat`, or run:
  ```powershell
  python cursor_jiggler.py
  ```
- **Command / Terminal Mode (CLI):**
  ```powershell
  .\jiggle.bat
  ```
  Or with custom settings (supports `10s`, `3m`, etc.):
  ```powershell
  python cursor_jiggler.py --cli --interval 10s --min-cm 3 --max-cm 10 --switch-interval 3m
  python cursor_jiggler.py --cli --no-switch
  ```
- **Single Immediate Jiggle Command:**
  ```powershell
  python cursor_jiggler.py --once --min-cm 3 --max-cm 10
  ```

## Interactive Commands (Inside `--cli` Mode)

While running in terminal mode, you can type commands directly:
- `jiggle` — jiggle the cursor right now
- `switch` — switch to the next open application right now
- `apps` — list all detected open applications
- `interval 15s` or `interval 9m` — change the jiggle interval
- `switch-interval 3m` or `switch-interval off` — change or pause app switching
- `distance 3 10` — change the min/max distance in cm
- `pause` / `start` — pause or resume both jiggler and app switcher
- `status` — show current state and countdowns
- `quit` — stop and exit

## Options

| Flag | Default | Description |
|---|---|---|
| `--interval` | `10` | Interval between jiggles (`10s`, `9m`, or a number) |
| `--unit` | `seconds` | `seconds` or `minutes` (when `--interval` has no suffix) |
| `--min-cm` | `5` | Minimum jiggle distance in centimeters |
| `--max-cm` | `10` | Maximum jiggle distance in centimeters |
| `--switch-interval` | `3` | Interval to switch open apps (`3m`, `180s`, or `0` to disable) |
| `--switch-unit` | `minutes` | `minutes` or `seconds` (when `--switch-interval` has no suffix) |
| `--no-switch` | `false` | Disable automatic app switching |
| `--idle-only` | `false` | Only jiggle if system idle time >= interval |
| `--cli` | `false` | Run in terminal with live interactive commands |
| `--once` | `false` | Jiggle once immediately and exit |

## Run Tests

```powershell
python -m unittest test_cursor_jiggler.py -v
```

## Docker

> Note: Moving the Windows mouse cursor (`SendInput`) and switching Windows desktop apps require running directly on Windows. The Docker image packages the CLI/test suite in a portable Python 3.12 container.

```bash
docker build -t therahulpatil/cursor-jiggler:latest .
docker run --rm therahulpatil/cursor-jiggler:latest --help
docker run --rm --entrypoint python therahulpatil/cursor-jiggler:latest -m unittest test_cursor_jiggler.py -v
```
