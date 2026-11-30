@echo off
chcp 65001 >nul
powershell -Command "Start-Process -FilePath '%~dp0run_student.bat' -Verb RunAs"
