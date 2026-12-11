@echo off
chcp 65001 >nul
rem ============================================================
rem  Import every word file dropped into the "inbox" folder.
rem  Double-click after saving your words.
rem ============================================================
setlocal
set "ROOT=%~dp0..\.."

set "PY=python"
where python >nul 2>nul || set "PY=py"

"%PY%" "%ROOT%\vocab.py" inbox

echo.
pause
endlocal
