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
echo   Smart Lab AI - Teacher PC Installer
echo ============================================================
echo.

:: 1. Open Windows Firewall for Teacher Server (TCP 8765, UDP 8766)
echo [1/3] Configuring Windows Firewall ports (TCP 8765, UDP 8766)...
netsh advfirewall firewall delete rule name="SmartLab_Teacher_HTTP" >nul 2>&1
netsh advfirewall firewall delete rule name="SmartLab_Teacher_Discovery" >nul 2>&1
netsh advfirewall firewall add rule name="SmartLab_Teacher_HTTP" dir=in action=allow protocol=TCP localport=8765 >nul
netsh advfirewall firewall add rule name="SmartLab_Teacher_Discovery" dir=in action=allow protocol=UDP localport=8766 >nul

:: 2. Determine executable or Python launcher
set "TARGET_DIR=C:\ProgramData\SmartLabControl-Teacher"
set "LAUNCH_TARGET="
set "LAUNCH_ARGS="

if exist "%~dp0TeacherServer.exe" (
    echo [2/3] Installing TeacherServer.exe to %TARGET_DIR% ...
    if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"
    copy /Y "%~dp0TeacherServer.exe" "%TARGET_DIR%\TeacherServer.exe" >nul
    set "LAUNCH_TARGET=%TARGET_DIR%\TeacherServer.exe"
) else if exist "%~dp0dist\TeacherServer.exe" (
    echo [2/3] Installing dist\TeacherServer.exe to %TARGET_DIR% ...
    if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"
    copy /Y "%~dp0dist\TeacherServer.exe" "%TARGET_DIR%\TeacherServer.exe" >nul
    set "LAUNCH_TARGET=%TARGET_DIR%\TeacherServer.exe"
) else (
    echo [2/3] Using Python source in %~dp0 ...
    set "PY_EXE="
    for /f "delims=" %%p in ('where python 2^>nul') do (
        if not defined PY_EXE set "PY_EXE=%%p"
    )
    if not defined PY_EXE (
        for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
            if exist "%%d\python.exe" set "PY_EXE=%%d\python.exe"
        )
    )
    if not defined PY_EXE (
        for /d %%d in ("C:\Python*") do (
            if exist "%%d\python.exe" set "PY_EXE=%%d\python.exe"
        )
    )
    if not defined PY_EXE (
        echo [ERROR] Python not found and TeacherServer.exe not found.
        echo Please run build_exe.bat first or install Python 3.10+.
        pause
        exit /b 1
    )
    "!PY_EXE!" -c "import aiohttp" >nul 2>&1
    if errorlevel 1 (
        echo Installing aiohttp...
        "!PY_EXE!" -m pip install aiohttp
    )
    set "LAUNCH_TARGET=!PY_EXE!"
    set "LAUNCH_ARGS=%~dp0teacher_main.py"
    set "TARGET_DIR=%~dp0"
)

:: 3. Create Desktop shortcut
echo [3/3] Creating Desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $desk=[Environment]::GetFolderPath('Desktop'); $sc=$ws.CreateShortcut((Join-Path $desk 'Smart Lab AI (Teacher).lnk')); $sc.TargetPath='%LAUNCH_TARGET%'; if('%LAUNCH_ARGS%' -ne ''){$sc.Arguments='\"%LAUNCH_ARGS%\"'}; $sc.WorkingDirectory='%TARGET_DIR%'; $sc.Save()"

echo.
echo ============================================================
echo   Installation Complete! Starting Teacher Dashboard...
echo ============================================================
if "%LAUNCH_ARGS%"=="" (
    start "" "%LAUNCH_TARGET%"
) else (
    start "" "%LAUNCH_TARGET%" "%LAUNCH_ARGS%"
)
timeout /t 2 >nul
exit /b
