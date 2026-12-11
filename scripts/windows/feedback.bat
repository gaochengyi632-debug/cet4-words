@echo off
chcp 65001 >nul
rem ============================================================
rem  Feedback: list today's words and ask which ones you forgot.
rem  Double-click after reading the review mail.
rem ============================================================
setlocal
set "ROOT=%~dp0..\.."

set "PY=python"
where python >nul 2>nul || set "PY=py"

"%PY%" "%ROOT%\vocab.py" feedback --ask

echo.
pause
endlocal
