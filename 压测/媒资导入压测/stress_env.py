"""定位本机 ADB、Appium 和 Node，并把设置脚本刚装好的目录补进当前进程 PATH。

需要发给不同同事的电脑使用：不写入任何手机序列号或眼镜名称。
"""
import json
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def find_adb():
    # 优先用环境配置安装的 platform-tools，PATH 里可能先命中 scrcpy 等其他 adb。
    candidates = []
    environment = read_json(ROOT / 'configs' / 'environment.json')
    sdk = (environment.get('android_sdk') or os.environ.get('ANDROID_SDK_ROOT')
           or os.environ.get('ANDROID_HOME'))
    if sdk:
        candidates.append(str(Path(sdk) / 'platform-tools' / 'adb.exe'))
    candidates.append(str(ROOT / '.tools' / 'android-sdk' / 'platform-tools' / 'adb.exe'))
    local = os.environ.get('LOCALAPPDATA')
    if local:
        candidates.append(str(Path(local) / 'Android' / 'Sdk' / 'platform-tools' / 'adb.exe'))
    candidates.append(shutil.which('adb'))
    return next((path for path in candidates if path and Path(path).is_file()), '')


def find_appium():
    candidates = [shutil.which('appium.cmd'), shutil.which('appium')]
    appdata = os.environ.get('APPDATA')
    if appdata:
        candidates.append(str(Path(appdata) / 'npm' / 'appium.cmd'))
    return next((path for path in candidates if path and Path(path).is_file()), '')


def find_node():
    candidates = [shutil.which('node')]
    for variable in ('ProgramFiles', 'ProgramFiles(x86)'):
        base = os.environ.get(variable)
        if base:
            candidates.append(str(Path(base) / 'nodejs' / 'node.exe'))
    return next((path for path in candidates if path and Path(path).is_file()), '')


def prepend_tool_paths():
    """刚跑完环境配置时，当前进程的 PATH 可能还是旧的；这里补上实际目录。"""
    parts = os.environ.get('PATH', '').split(os.pathsep)
    added = []
    for executable in (find_adb(), find_appium(), find_node()):
        if not executable:
            continue
        directory = str(Path(executable).parent)
        if directory not in parts and directory not in added:
            added.append(directory)
    if added:
        os.environ['PATH'] = os.pathsep.join(added + parts)
    return added
