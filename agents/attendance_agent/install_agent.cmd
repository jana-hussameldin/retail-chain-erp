@echo off
rem Retail Chain attendance agent: one double-click on the branch PC, once.
rem Installs the Python packages the agent needs and the task that keeps it running (as SYSTEM,
rem at startup, at logon, on waking and every 15 minutes), then shows that it has started.
rem config.ini must already be beside this file (the branch's own, kept from before).

net session >nul 2>&1
if errorlevel 1 (
    echo Asking for administrator rights...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"
if not exist config.ini (
    echo config.ini is missing beside install_agent.cmd. Keep the branch's config.ini here and run again.
    pause
    exit /b 1
)

echo Installing the agent's Python packages...
python -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo pip failed: check the internet connection and run this again.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_scheduled_task.ps1"
echo.
pause
