@echo off
setlocal
cd /d "%~dp0"
if exist "CMS_Diagnosis_Workbench.exe" (
  start "" "%~dp0CMS_Diagnosis_Workbench.exe" %*
  exit /b
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0launch_workbench.py" %*
  exit /b
)
set "CMS_START_PY=py -3.12"
%CMS_START_PY% -c "import sys; assert sys.maxsize>2**32" >nul 2>nul
if errorlevel 1 set "CMS_START_PY=py -3.11"
%CMS_START_PY% "%~dp0launch_workbench.py" %*
if errorlevel 1 pause
