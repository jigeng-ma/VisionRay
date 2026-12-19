@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "ROOT=%~dp0..\.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"

if not exist "%PY%" (
  echo 未找到运行环境：%PY%
  echo 请先双击 压测\媒资导入压测\环境配置.cmd 完成环境配置。
  echo 如果是从别人电脑拷过来的 .venv，请删除后重新运行 环境配置.cmd。
  pause
  exit /b 1
)

"%PY%" -c "import tkinter, openpyxl, appium, selenium, PIL" >nul 2>&1
if errorlevel 1 (
  echo 运行依赖不完整，正在显示缺失项：
  "%PY%" -c "import tkinter, openpyxl, appium, selenium, PIL"
  echo.
  echo 请重新运行 环境配置.cmd，等它完成后再启动压测。
  pause
  exit /b 1
)

"%PY%" launcher_check.py
if errorlevel 1 (
  echo.
  echo 启动检查失败。请把上面的错误或 runs\启动错误.log 发给开发。
  pause
  exit /b 1
)

if exist "%PYW%" (
  start "" "%PYW%" "%~dp0媒资导入压测.py"
) else (
  "%PY%" "%~dp0媒资导入压测.py"
)
