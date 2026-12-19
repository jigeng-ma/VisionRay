@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "ROOT=%~dp0..\.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo 未找到 .venv，请先运行 压测\媒资导入压测\环境配置.cmd。
  pause
  exit /b 1
)
"%PY%" app_restart_stress.py check %*
echo.
pause
