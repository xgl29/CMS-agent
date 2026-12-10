@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if exist "CMS_Diagnosis_Workbench.exe" (
  start "" /wait "%~dp0CMS_Diagnosis_Workbench.exe" --self-test
) else (
  py -3.12 -c "import sys; assert sys.maxsize>2**32" >nul 2>nul
  if errorlevel 1 (
    py -3.11 "%~dp0launch_workbench.py" --self-test
  ) else (
    py -3.12 "%~dp0launch_workbench.py" --self-test
  )
)
if exist "reports\运行自检结果.json" start "" notepad "%~dp0reports\运行自检结果.json"
