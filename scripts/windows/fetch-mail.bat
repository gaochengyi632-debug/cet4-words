@echo off
chcp 65001 >nul
rem ============================================================
rem  Read the mailbox: apply replies (forgot / all remembered),
rem  "new words:" mails and words recognized from attached photos.
rem  Double-click to run it manually.
rem ============================================================
setlocal
set "ROOT=%~dp0..\.."

set "PY=python"
where python >nul 2>nul || set "PY=py"

"%PY%" "%ROOT%\vocab.py" mail

echo.
pause
endlocal
