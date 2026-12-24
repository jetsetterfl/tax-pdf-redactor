@echo off
rem Start Tax PDF Redactor and open it in the browser. Run it again to reopen the window.
setlocal
cd /d "%~dp0..\.."
set "PATH=%PATH%;%USERPROFILE%\.local\bin"
where uv >nul 2>nul
if errorlevel 1 goto nouv
uv run -q --frozen --no-dev python launch.py start
if errorlevel 1 goto failed
exit /b 0

:nouv
echo uv is needed. Install it: winget install --id astral-sh.uv
:failed
if not defined TAX_PDF_REDACTOR_NO_BROWSER pause
exit /b 1
