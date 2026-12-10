@echo off
setlocal
cd /d "%~dp0"
set "CMS_BUILD_PY=py -3.12"
%CMS_BUILD_PY% -c "import sys; assert sys.platform=='win32' and sys.maxsize>2**32"
if errorlevel 1 set "CMS_BUILD_PY=py -3.11"
%CMS_BUILD_PY% -c "import sys; assert sys.platform=='win32' and sys.maxsize>2**32"
if errorlevel 1 goto failed
%CMS_BUILD_PY% -m venv .venv
if errorlevel 1 goto failed
set "CMS_VENV_PY=%~dp0.venv\Scripts\python.exe"
"%CMS_VENV_PY%" -m pip install -r requirements.txt "pyinstaller==6.19.0"
if errorlevel 1 goto failed
"%CMS_VENV_PY%" -m PyInstaller --noconfirm --clean build_windows_x64.spec
if errorlevel 1 goto failed
"%CMS_VENV_PY%" packaging_tools\runtime_data.py dist\CMS_Diagnosis_Workbench
if errorlevel 1 goto failed
echo Built dist\CMS_Diagnosis_Workbench\CMS_Diagnosis_Workbench.exe
exit /b 0
:failed
echo Windows x64 build failed. See the messages above.
exit /b 1
