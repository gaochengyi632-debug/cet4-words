@echo off
rem ============================================================
rem  Send today's review mail now (also used by the Windows
rem  Scheduled Task "CET4-Word-Review").
rem
rem  Double-click to run. Log goes to logs\daily.log.
rem  ASCII-only on purpose: .bat files are read in the OEM code
rem  page, so Chinese comments here can break cmd.exe.
rem ============================================================
setlocal
set "ROOT=%~dp0..\.."

rem pythonw = no console window; fall back to python
set "PY=pythonw"
where pythonw >nul 2>nul || set "PY=python"

"%PY%" "%ROOT%\vocab.py" daily
endlocal
