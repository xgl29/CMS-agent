@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0" || exit /b 1
call "%~dp0启动工作台.bat" --self-test
if errorlevel 1 (
  echo Self-test failed. See the error above and the results in reports.
  pause
  exit /b 1
)
set "CMS_SELF_TEST_RESULT=%~dp0reports\运行自检结果.json"
if defined CMS_WORKBENCH_HOME set "CMS_SELF_TEST_RESULT=%CMS_WORKBENCH_HOME%\reports\运行自检结果.json"
if exist "%CMS_SELF_TEST_RESULT%" start "" notepad "%CMS_SELF_TEST_RESULT%"
