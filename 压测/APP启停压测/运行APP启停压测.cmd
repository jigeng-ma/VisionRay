@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "ROOT=%~dp0..\.."
set "PY=%ROOT%\.venv\Scripts\python.exe"

if not exist "%PY%" (
  echo 未找到运行环境：%PY%
  echo 请先双击 压测\媒资导入压测\环境配置.cmd 完成环境配置。
  pause
  exit /b 1
)

echo ============================================
echo   G7 App 启停压测（强杀 App 再启动）
echo =============================================
echo.
echo   轮次和手机请在 config.txt 里改，不要改本文件。
echo   测试期间不要操作手机。
echo.
"%PY%" app_restart_stress.py run --out runs %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo   本次没有全部通过（退出码 %RC%），请看上面的每轮输出和 runs 里的报告。
) else (
  echo   本次全部通过。
)
if exist "runs" start "" "runs"
echo.
pause
exit /b %RC%
