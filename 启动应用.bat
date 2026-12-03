@echo off
setlocal
set "APP_DIR=%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%APP_DIR%launch_app.pyw" %*
    exit /b 0
)
python "%APP_DIR%launch_app.pyw" %*
