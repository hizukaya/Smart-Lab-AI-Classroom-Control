@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY310=C:\Users\RyzeN5\AppData\Local\Programs\Python\Python310\python.exe
if exist "%PY310%" (
    "%PY310%" student_main.py %*
) else (
    python student_main.py %*
)
pause
