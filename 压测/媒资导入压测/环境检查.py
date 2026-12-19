"""检查 G7 媒资导入压测的运行环境，不修改系统或设备。

手机和眼镜不写死：手机从 adb 实时读取，眼镜名称由运行窗口填写。
"""
import json
import os
import shutil
import subprocess
import urllib.request
from pathlib import Path

from stress_env import (ROOT, find_adb, find_appium, prepend_tool_paths, read_json)

CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
FAILURES = []


def report(label, ok, detail='', required=True):
    mark = 'OK  ' if ok else ('缺失' if required else '提示')
    print(f'[{mark}] {label}' + (f'：{detail}' if detail else ''))
    if not ok and required:
        FAILURES.append(label)


def run(command, *args, timeout=30):
    try:
        return subprocess.run([str(command), *map(str, args)], capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout,
                              creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess([str(command), *map(str, args)], 1, '', str(error))


def run_command(command, *args, timeout=30):
    # appium 在 Windows 上是 .cmd，必须通过 cmd /c 执行。
    if os.name == 'nt' and str(command).lower().endswith(('.cmd', '.bat')):
        return run('cmd', '/c', command, *args, timeout=timeout)
    return run(command, *args, timeout=timeout)


def load_package():
    data = read_json(ROOT / 'configs' / 'catalog.json')
    package = (data.get('common') or {}).get('package')
    if not package:
        report('配置文件 configs/catalog.json', False, '缺少 common.package')
        return ''
    return package


def venv_python():
    path = ROOT / '.venv' / 'Scripts' / 'python.exe'
    return str(path) if path.is_file() else ''


def appium_driver_version(appium):
    result = run_command(appium, 'driver', 'list', '--installed', '--json', timeout=60)
    output = (result.stdout or '') + (result.stderr or '')
    if 'uiautomator2' not in output:
        return ''
    try:
        start = output.find('{')
        data = json.loads(output[start:]) if start >= 0 else {}
        driver = data.get('uiautomator2') or {}
        return str(driver.get('version') or '已安装')
    except (ValueError, AttributeError):
        return '已安装（版本未解析）'


def appium_ready():
    try:
        with urllib.request.urlopen('http://127.0.0.1:4723/status', timeout=2) as response:
            return bool(json.load(response).get('value', {}).get('ready'))
    except Exception:
        return False


def check_app(adb, serial, model, package):
    if not package:
        return False
    result = run(adb, '-s', serial, 'shell', 'pm', 'path', package, timeout=20)
    installed = result.returncode == 0 and result.stdout.strip().startswith('package:')
    report(f'APP 已安装（{model} / {serial}）', installed,
           package if installed else f'未安装 {package}', required=False)
    return installed


def main():
    prepend_tool_paths()
    print('G7 媒资导入压测 - 环境检查')
    print(f'仓库：{ROOT}')
    print()
    print('== 目录 ==')
    for relative in ('studio', 'vendor', 'cases', 'configs', 'setup_environment.cmd',
                     'requirements.txt'):
        exists = (ROOT / relative).exists()
        report(relative, exists, '' if exists else '请拷贝完整 VisionRay 目录')

    print()
    print('== Python ==')
    python = venv_python()
    report('.venv Python', bool(python), python or '未找到 .venv，先运行 环境配置.cmd')
    package = load_package()
    for name in ('auth_private.json', 'mail_private.json'):
        exists = (ROOT / 'configs' / name).is_file()
        report(f'配置 {name}', exists,
               '' if exists else '缺少时设备运行会在登录准备阶段失败；运行 环境配置.cmd 生成占位文件')
    if python:
        result = run(python, '-c',
                     'import tkinter, appium, selenium, PIL, pytest, openpyxl; print("ok")', timeout=60)
        detail = (result.stdout or result.stderr or '').strip().replace('\n', ' ')[:200]
        report('依赖 tkinter/appium/selenium/Pillow/pytest/openpyxl',
               result.returncode == 0, detail)

    print()
    print('== 手机与 ADB ==')
    adb = find_adb()
    report('ADB', bool(adb), adb or '未找到 adb，先运行 环境配置.cmd')
    if adb:
        result = run(adb, 'devices', '-l')
        if result.returncode != 0:
            report('ADB 设备列表', False, (result.stderr or result.stdout).strip()[:200])
        else:
            entries = []
            for line in result.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and not line.startswith('*'):
                    model = next((part.split(':', 1)[1] for part in parts[2:]
                                  if part.startswith('model:')), '未知型号')
                    entries.append((parts[0], parts[1], model))
            online = [entry for entry in entries if entry[1] == 'device']
            unauthorized = [entry[0] for entry in entries if entry[1] != 'device']
            detail = ('、'.join(f'{model} / {serial}' for serial, _, model in online)
                      or '未发现已授权手机')
            if unauthorized:
                detail += '；未授权：' + '、'.join(unauthorized)
            # 手机连接是运行压测的前提，但不影响环境配置本身完成。
            report('手机连接', bool(online), detail, required=False)
            if not online:
                print('  连接手机并授权 USB 调试后，重新运行 环境配置.cmd -CheckOnly '
                      '可检查 APP 安装。')
            if online and package:
                installed = [check_app(adb, serial, model, package)
                             for serial, _, model in online]
                report('至少一台手机已安装 APP', any(installed),
                       '所有在线手机都未安装被测 APP' if not any(installed) else '')

    print()
    print('== Appium ==')
    appium = find_appium()
    version = ''
    if appium:
        result = run_command(appium, '--version', timeout=60)
        output = (result.stdout or result.stderr or '').strip()
        version = output.splitlines()[0] if output else ''
    expected_appium = '3.3.0'
    report('Appium 命令', version == expected_appium,
           (f'{version}（需要 {expected_appium}）' if version
            else '未找到或无法执行，先运行 环境配置.cmd'))
    if appium and version:
        driver = appium_driver_version(appium)
        report('UiAutomator2 驱动', driver == '7.0.0',
               f'{driver or "未安装"}（需要 7.0.0）')
    ready = appium_ready()
    report('Appium 服务 4723', ready,
           '已就绪' if ready else '未启动；运行压测时会自动启动', required=False)

    ffprobe = shutil.which('ffprobe')
    report('ffprobe（可选）', bool(ffprobe),
           ffprobe or '压测不需要；现有 Cam 用例需要', required=False)

    print()
    print('== 眼镜 ==')
    print('  眼镜名称不写死，也不能从电脑自动读取。连接后在 APP 中查看完整蓝牙名称，')
    print('  例如 DPVR G7_XXXX，运行压测时填入窗口。')

    print()
    if FAILURES:
        print(f'检查未通过：{len(FAILURES)} 项')
        for item in FAILURES:
            print('  - ' + item)
        print('处理后重新运行 环境配置.cmd -CheckOnly。')
        return 1
    print('环境检查通过。下一步：连接手机并授权 USB 调试，双击 启动媒资导入压测.cmd。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
