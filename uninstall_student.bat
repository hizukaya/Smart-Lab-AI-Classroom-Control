@echo off
chcp 65001 >nul

net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo Stopping and removing Smart Lab Control Student Agent...
taskkill /F /IM StudentAgent.exe >nul 2>&1
schtasks /delete /tn "SmartLabStudentAgent" /f >nul 2>&1
netsh advfirewall firewall delete rule name="LabControl_BlockInternet" >nul 2>&1
netsh advfirewall firewall delete rule name="SmartLab_Student_Agent" >nul 2>&1
rmdir /S /Q "C:\ProgramData\SmartLabControl" >nul 2>&1

echo Uninstall complete!
pause
