@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYINSTALLER="
for /f "delims=" %%p in ('where pyinstaller 2^>nul') do (
    if not defined PYINSTALLER set "PYINSTALLER=%%p"
)
if not defined PYINSTALLER (
    for /d %%d in ("%LOCALAPPDATA%\Programs\Python\Python*\Scripts") do (
        if exist "%%d\pyinstaller.exe" set "PYINSTALLER=%%d\pyinstaller.exe"
    )
)
if not defined PYINSTALLER (
    for /d %%d in ("C:\Python*\Scripts") do (
        if exist "%%d\pyinstaller.exe" set "PYINSTALLER=%%d\pyinstaller.exe"
    )
)
if not defined PYINSTALLER set "PYINSTALLER=pyinstaller"

echo [1/3] Building TeacherServer.exe ...
"%PYINSTALLER%" --noconfirm --onefile --name TeacherServer --add-data "teacher\static;teacher\static" teacher_main.py
if errorlevel 1 exit /b 1

echo [2/3] Building StudentAgent.exe ...
"%PYINSTALLER%" --noconfirm --onefile --noconsole --name StudentAgent student_main.py
if errorlevel 1 exit /b 1

echo [3/3] Preparing ready-to-deploy TeacherPackage & StudentPackage in dist\ ...
if not exist "dist\TeacherPackage" mkdir "dist\TeacherPackage"
if not exist "dist\StudentPackage" mkdir "dist\StudentPackage"

copy /Y "dist\TeacherServer.exe" "dist\TeacherPackage\TeacherServer.exe" >nul
copy /Y "install_teacher.bat" "dist\TeacherPackage\install_teacher.bat" >nul

copy /Y "dist\StudentAgent.exe" "dist\StudentPackage\StudentAgent.exe" >nul
copy /Y "install_student.bat" "dist\StudentPackage\install_student.bat" >nul
copy /Y "uninstall_student.bat" "dist\StudentPackage\uninstall_student.bat" >nul

echo.
echo ============================================================
echo   Build Complete!
echo   - Teacher USB folder : dist\TeacherPackage\
echo   - Student USB folder : dist\StudentPackage\
echo ============================================================
pause
