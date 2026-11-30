@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

:: Auto-elevate to Administrator
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Requesting Administrator privileges...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"
echo ============================================================
echo   Smart Lab AI - Student PC 1-Click Installer
echo ============================================================
echo.

set "INSTALL_DIR=C:\ProgramData\SmartLabControl"
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"

:: Optional fixed teacher IP prompt (press Enter for Auto-Discovery)
set "TEACHER_IP="
set /p TEACHER_IP="Teacher PC IP (press Enter for Auto-Discovery on LAN/Wi-Fi): "

:: Write student_config.json
powershell -NoProfile -ExecutionPolicy Bypass -Command "$cfg=@{server='%TEACHER_IP%';port=8765;discovery_port=8766;lab_key='lab-control-2026'}; $cfg | ConvertTo-Json | Set-Content -Path '%INSTALL_DIR%\student_config.json' -Encoding UTF8"

set "AGENT_BIN="
set "AGENT_ARGS="
if exist "%~dp0StudentAgent.exe" (
    echo [1/3] Copying StudentAgent.exe to %INSTALL_DIR% ...
    copy /Y "%~dp0StudentAgent.exe" "%INSTALL_DIR%\StudentAgent.exe" >nul
    set "AGENT_BIN=%INSTALL_DIR%\StudentAgent.exe"
) else if exist "%~dp0dist\StudentAgent.exe" (
    echo [1/3] Copying dist\StudentAgent.exe to %INSTALL_DIR% ...
    copy /Y "%~dp0dist\StudentAgent.exe" "%INSTALL_DIR%\StudentAgent.exe" >nul
    set "AGENT_BIN=%INSTALL_DIR%\StudentAgent.exe"
) else (
    echo [1/3] Copying Python project files to %INSTALL_DIR% ...
    xcopy /E /I /Y "%~dp0common" "%INSTALL_DIR%\common" >nul
    xcopy /E /I /Y "%~dp0student" "%INSTALL_DIR%\student" >nul
    copy /Y "%~dp0student_main.py" "%INSTALL_DIR%\student_main.py" >nul

    set "PYW_EXE="
    for /f "delims=" %%p in ('where pythonw 2^>nul') do (
        if not defined PYW_EXE set "PYW_EXE=%%p"
    )
    if not defined PYW_EXE (
        for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
            if exist "%%d\pythonw.exe" set "PYW_EXE=%%d\pythonw.exe"
        )
    )
    if not defined PYW_EXE (
        for /d %%d in ("C:\Python*") do (
            if exist "%%d\pythonw.exe" set "PYW_EXE=%%d\pythonw.exe"
        )
    )
    if not defined PYW_EXE (
        for /f "delims=" %%p in ('where python 2^>nul') do (
            if not defined PYW_EXE set "PYW_EXE=%%p"
        )
    )
    if not defined PYW_EXE (
        echo [ERROR] Python not found and StudentAgent.exe not found!
        echo Please compile StudentAgent.exe with build_exe.bat or install Python 3.10+.
        pause
        exit /b 1
    )
    "!PYW_EXE!" -c "import aiohttp" >nul 2>&1
    if errorlevel 1 (
        echo Installing aiohttp...
        python -m pip install aiohttp
    )
    set "AGENT_BIN=!PYW_EXE!"
    set "AGENT_ARGS=%INSTALL_DIR%\student_main.py"
)

:: Create silent VBS launcher so there are no quote issues or console flashes
powershell -NoProfile -ExecutionPolicy Bypass -Command "$bin='%AGENT_BIN%'; $arg='%AGENT_ARGS%'; $cmd='\"' + $bin + '\"'; if($arg -ne ''){$cmd += ' \"' + $arg + '\"'}; $vbs=\"Set sh = CreateObject(`\"WScript.Shell`\")`r`nsh.CurrentDirectory = `\"%INSTALL_DIR%`\"`r`nsh.Run `\"\" + $cmd.Replace('\"','\"\"') + \"`\", 0, False\"; Set-Content -Path '%INSTALL_DIR%\start_agent.vbs' -Value $vbs -Encoding ASCII"

:: 2. Open Firewall & register Auto-Start Scheduled Task with Admin privileges
echo [2/3] Setting up Auto-Start on Windows Logon (with Admin rights)...
netsh advfirewall firewall delete rule name="SmartLab_Student_Agent" >nul 2>&1
netsh advfirewall firewall add rule name="SmartLab_Student_Agent" dir=in action=allow protocol=UDP localport=8766 >nul

schtasks /delete /tn "SmartLabStudentAgent" /f >nul 2>&1
schtasks /create /tn "SmartLabStudentAgent" /tr "wscript.exe C:\ProgramData\SmartLabControl\start_agent.vbs" /sc ONLOGON /rl HIGHEST /f >nul

:: 3. Start Student Agent immediately
echo [3/3] Starting Student Agent now...
schtasks /run /tn "SmartLabStudentAgent" >nul 2>&1
if errorlevel 1 (
    wscript.exe "%INSTALL_DIR%\start_agent.vbs"
)

echo.
echo ============================================================
echo   Student PC Installed Successfully!
echo   - Auto-starts silently on every login
echo   - Runs as Administrator (Internet/Site blocking ready)
echo ============================================================
timeout /t 4 >nul
exit /b
