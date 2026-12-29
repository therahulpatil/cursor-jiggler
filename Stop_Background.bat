@echo off
setlocal
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*cursor_jiggler.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
