# Cursor Jiggler & App Switcher

A lightweight, zero-dependency Windows utility that simulates natural human activity on your PC:

1. **Human-like Cursor Movement:** Every **10 seconds** (configurable), slowly glides the mouse cursor (`0.8s`) from point A to point B **5 to 10 cm** away in a random direction with curved, ease-in-out motion (does not snap back).
2. **Natural Alternating Page Scroll:** On one cycle, smoothly scrolls **UP** by half to one page (`4–8` wheel notches); on the next cycle, scrolls **DOWN** by the **exact same amount** so your screen stays balanced.
3. **Automatic App Switching:** Every **3 minutes** (configurable), cycles focus through your open applications one by one (automatically skipping **TeamLogger**, **TeamViewer** / **TimeViewer**, the **Cursor Jiggler** UI, and the terminal/CMD running it).

Built with Python's standard library and Win32 APIs (`SendInput`, `EnumWindows`, `SetForegroundWindow`).

---

## Requirements

- **Windows 10 / 11**
- **Python 3.10+** (standard library only — no `pip install` required)

---

## How to Use

### Option 1: Silent Background Mode (Recommended)
Runs completely in the background with no visible window or terminal.

- **Start:** Double-click `Start_Background.bat`
  *(or from the project folder in PowerShell:)*
  ```powershell
  Start-Process pythonw -ArgumentList 'cursor_jiggler.py --background'
  ```
- **Stop:** Double-click `Stop_Background.bat`
  *(or run in PowerShell:)*
  ```powershell
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*cursor_jiggler.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  ```

### Option 2: Desktop App (GUI)
Shows live countdowns, open app count, idle timer, and controls to adjust settings on the fly.

- **Start:** Double-click `Start_Cursor_Jiggler.bat`, or run:
  ```powershell
  python cursor_jiggler.py
  ```
- **GUI Controls:**
  - **Jiggle interval:** Set interval in `seconds` or `minutes` and click **Apply**.
  - **Distance (cm):** Set `Min`, `Max`, and `Speed (s)` (seconds per glide, `0.02`–`5.0`).
  - **Switch open apps every:** Enable/disable or change the app-switching interval.
  - **Only jiggle if already idle for full interval:** Skip jiggling while you are actively using the PC.
  - **Also scroll half/one page (alternates up & down):** Toggle alternating scroll on/off.
  - **Pause / Start**, **Jiggle Now**, **Switch App Now** buttons.

### Option 3: Terminal / Command Mode (CLI)
Runs in your terminal and accepts live commands while running.

- **Start with defaults (`10s`, `5–10 cm`, `0.8s` speed, `3m` app switch):**
  ```powershell
  .\jiggle.bat
  ```
  *(or `python cursor_jiggler.py --cli`)*
- **Start with custom options:**
  ```powershell
  python cursor_jiggler.py --cli --interval 10s --min-cm 5 --max-cm 10 --speed 0.8 --switch-interval 3m
  python cursor_jiggler.py --cli --no-switch --no-scroll
  ```
- **Interactive Commands (type while `--cli` is running):**
  - `jiggle` — glide the cursor right now
  - `switch` — switch to the next open application right now
  - `apps` — list all detected open applications
  - `interval 15s` or `interval 9m` — change the jiggle interval
  - `switch-interval 3m` or `switch-interval off` — change or pause app switching
  - `distance 5 10` — change min/max distance in cm
  - `speed 0.8` — change glide duration in seconds
  - `scroll on` / `scroll off` — toggle alternating page scrolling
  - `pause` / `start` — pause or resume both jiggler and app switcher
  - `status` — show current state and countdowns
  - `quit` — stop and exit (or press `Ctrl+C`)

### Option 4: Single Immediate Jiggle
Moves the cursor once and exits immediately:
```powershell
python cursor_jiggler.py --once --min-cm 5 --max-cm 10 --speed 0.8
```

---

## All CLI Options

| Flag | Default | Description |
|---|---|---|
| `--interval` | `10` | Interval between jiggles (`10s`, `9m`, or a number) |
| `--unit` | `seconds` | `seconds` or `minutes` (when `--interval` has no suffix) |
| `--min-cm` | `5` | Minimum jiggle distance in centimeters |
| `--max-cm` | `10` | Maximum jiggle distance in centimeters |
| `--speed` | `0.8` | Move duration in seconds (`0.02`–`5.0`) |
| `--switch-interval` | `3` | Interval to switch open apps (`3m`, `180s`, or `0` to disable) |
| `--switch-unit` | `minutes` | `minutes` or `seconds` (when `--switch-interval` has no suffix) |
| `--no-switch` | `false` | Disable automatic app switching |
| `--no-scroll` | `false` | Disable alternating mouse wheel scrolling |
| `--idle-only` | `false` | Only jiggle if system idle time >= interval |
| `--background` | `false` | Run silently in the background with no GUI or terminal output |
| `--cli` | `false` | Run in terminal with live interactive commands |
| `--once` | `false` | Jiggle once immediately and exit |

---

## Run Tests

```powershell
python -m unittest test_cursor_jiggler.py -v
```

---

## Docker

> Note: Moving the Windows mouse cursor (`SendInput`) and switching Windows desktop apps require running natively on Windows. The Docker image packages the CLI and unit test suite in a portable Python 3.12 container.

```bash
docker pull therahulpatil/cursor-jiggler:latest
docker run --rm therahulpatil/cursor-jiggler:latest --help
docker run --rm --entrypoint python therahulpatil/cursor-jiggler:latest -m unittest test_cursor_jiggler.py -v
```
