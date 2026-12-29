@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0cursor_jiggler.py" --background %*
) else (
    start /b "" python "%~dp0cursor_jiggler.py" --background %*
)
