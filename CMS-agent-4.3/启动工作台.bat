@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0" || exit /b 1
if exist "CMS_Diagnosis_Workbench.exe" (
  if /i "%~1"=="--self-test" (
    start "" /wait "%~dp0CMS_Diagnosis_Workbench.exe" %*
  ) else (
    start "" "%~dp0CMS_Diagnosis_Workbench.exe" %*
  )
  exit /b
)

if exist ".venv\Scripts\python.exe" goto local_python
py -3.12 -c "import struct; raise SystemExit(struct.calcsize('P') != 8)" >nul 2>nul
if not errorlevel 1 goto python312
py -3.11 -c "import struct; raise SystemExit(struct.calcsize('P') != 8)" >nul 2>nul
if not errorlevel 1 goto python311

echo CMS-agent V4.3 requires 64-bit Python 3.12 or 3.11.
echo Run py -0p to list the Python versions registered on this PC.
echo See the workbench guide in this folder to create .venv and install dependencies.
if "%~1"=="" pause
exit /b 1

:local_python
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0launch_workbench.py" %*
goto finish

:python312
py -3.12 -X utf8 "%~dp0launch_workbench.py" %*
goto finish

:python311
py -3.11 -X utf8 "%~dp0launch_workbench.py" %*

:finish
set "CMS_START_EXIT=%ERRORLEVEL%"
if "%CMS_START_EXIT%"=="0" exit /b 0
echo Workbench failed. See the error above or reports\workbench.log.
if "%~1"=="" pause
exit /b %CMS_START_EXIT%
