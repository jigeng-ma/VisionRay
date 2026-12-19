@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "ROOT=%~dp0..\.."
set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
set "VISIONRAY_NO_PAUSE=1"
set "PYTHONIOENCODING=utf-8"

if not exist "%ROOT%\setup_environment.cmd" (
  echo 未找到 %ROOT%\setup_environment.cmd
  echo 请拷贝完整 VisionRay 目录，不能只拷贝 媒资导入压测 子目录。
  pause
  exit /b 1
)

if /i "%~1"=="-CheckOnly" (
  echo 只检查环境，不安装组件...
  call "%ROOT%\setup_environment.cmd" -CheckOnly
) else (
  echo 正在配置环境。首次运行会安装 Python 依赖、Appium、UiAutomator2、ADB 等，
  echo 下载量较大，请保持网络连接，期间不要关闭窗口...
  call "%ROOT%\setup_environment.cmd"
)
set "SETUP_RC=%ERRORLEVEL%"

if not exist "%ROOT%\configs\auth_private.json" (
  if exist "%ROOT%\configs\auth_private.example.json" (
    copy /y "%ROOT%\configs\auth_private.example.json" "%ROOT%\configs\auth_private.json" >nul
    echo 已创建 configs\auth_private.json 占位配置。APP 未登录时请替换为自己的测试账号。
  )
)
if not exist "%ROOT%\configs\mail_private.json" (
  if exist "%ROOT%\configs\mail_private.example.json" (
    copy /y "%ROOT%\configs\mail_private.example.json" "%ROOT%\configs\mail_private.json" >nul
    echo 已创建 configs\mail_private.json 占位配置。
  )
)
if not "%SETUP_RC%"=="0" (
  echo.
  echo 完整工作台环境配置返回错误码 %SETUP_RC%。
  echo 下面继续检查本工具需要的组件；缺失项会单独列出。
)

echo.
if not exist "%PYTHON%" (
  echo 未找到 %PYTHON%
  echo 请先成功运行本脚本完成环境配置。
  pause
  exit /b 1
)
"%PYTHON%" "%~dp0环境检查.py"
set "CHECK_RC=%ERRORLEVEL%"

echo.
if "%CHECK_RC%"=="0" (
  if not "%SETUP_RC%"=="0" (
    echo 本工具所需组件检查通过。
    echo 但完整工作台环境配置返回错误码 %SETUP_RC%，如只使用媒资导入压测可继续；否则请处理上面的缺失项。
  ) else (
    echo 环境配置完成。下一步：连接手机并授权 USB 调试，然后双击 启动媒资导入压测.cmd。
  )
) else (
  echo 仍有未通过项，请按上面的提示处理后重新运行本脚本。
)
pause
exit /b %CHECK_RC%
