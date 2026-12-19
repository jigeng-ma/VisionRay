"""压测会话：准备运行环境、执行计划并保存结果。

真机入口会先确认 Appium、登录和目标眼镜绑定，再按计划生成和导入媒资；
模拟入口使用 SimulatedDevice，全程不连接手机。
"""
import os
import traceback
from datetime import datetime
from pathlib import Path

from stress_env import prepend_tool_paths
from stress_report import save_report
from stress_runner import Runner, failed_outcome
from stress_simulator import SimulatedDevice


def _event(kind, detail):
    return {'at': datetime.now().isoformat(timespec='seconds'), 'kind': kind, 'detail': detail}


def ensure_app_english(adb, phone, package):
    """Android 13+ 把 APP 单独切到英文，避免中文界面导致英文控件找不到。"""
    try:
        sdk = int(adb.shell(phone, 'getprop', 'ro.build.version.sdk').strip())
    except (ValueError, TypeError):
        sdk = 0
    if sdk < 33:
        return False
    try:
        adb.shell(phone, 'cmd', 'locale', 'set-app-locales', package,
                  '--locales', 'en-US')
        adb.shell(phone, 'am', 'force-stop', package)
    except Exception as error:
        raise RuntimeError(
            '无法把 APP 语言切到英文（Android 13+ 的 cmd locale 不可用）：'
            f'{error}。请手动把 APP 切到英文后重试。') from error
    return True


def build_context(root, phone, glasses_name):
    from studio.config import resolve_device
    config = resolve_device(root, 'G7', 'G7', glasses_name)
    config.setdefault('pairing', {})['skip_tutorial'] = True
    return {'phone': phone, 'glasses': None, 'glasses_name': glasses_name,
            'config': config, 'app_version': ''}


def run_folder(root, tag=''):
    base = Path(root) / '压测' / '媒资导入压测' / 'runs' / (
        f'媒资导入压测_{datetime.now():%Y%m%d_%H%M%S}' + (f'_{tag}' if tag else ''))
    folder = base
    suffix = 1
    while folder.exists():
        suffix += 1
        folder = base.with_name(f'{base.name}-{suffix}')
    folder.mkdir(parents=True)
    return folder


def run_simulated(steps, meta, folder, emit=None, stop=None):
    emit = emit or (lambda kind, detail: None)
    device = SimulatedDevice()
    outcome = Runner(device, emit=emit, stop=stop,
                     verify_counts=meta.get('verify_counts', True)).run(steps, meta)
    save_report(folder, outcome, meta)
    return outcome


def run_device(root, phone, glasses_name, steps, meta, folder, emit=None, stop=None,
               verify_counts=True):
    # 环境配置刚装好的 ADB/Appium/Node 可能还没进入当前进程 PATH。
    prepend_tool_paths()
    from studio.android import Android
    from studio.devices import Adb
    from studio.locale import ensure_system_english
    from studio.preconditions import prepare_business
    from studio.service import start, status
    from stress_device import G7MediaDevice

    notify = emit or (lambda kind, detail: None)
    session_events = []

    def emit(kind, detail):
        # 准备阶段的 Appium、系统语言、登录绑定信息也要进 events.jsonl。
        session_events.append(_event(kind, detail))
        notify(kind, detail)

    evidence = Path(folder) / 'evidence'
    evidence.mkdir(parents=True, exist_ok=True)
    os.environ['GLASSES_EVIDENCE_DIR'] = str(evidence)
    outcome = None
    android = None
    try:
        missing = [name for name in ('auth_private.json', 'mail_private.json')
                   if not (Path(root) / 'configs' / name).is_file()]
        if missing:
            raise RuntimeError(
                '缺少 configs/' + '、'.join(missing) +
                '；请先双击 压测\\媒资导入压测\\环境配置.cmd 完成配置，或按 configs/*.example.json 创建。')
        if not status():
            emit('info', {'message': 'Appium 未就绪，正在启动（最多等待 90 秒）…'})
            emit('info', {'message': start(root)})
        # 先校验眼镜名称，避免名称写错时手机已被切到英文。
        context = build_context(root, phone, glasses_name)
        adb = Adb()
        if ensure_app_english(adb, phone, context['config']['package']):
            emit('info', {'message': '已将 APP 语言切换为英文（Android 13+）。'})
        # 与工作台 runner 一致：Android 16 上再把系统语言切到英文。
        ensure_system_english(adb, phone,
                              lambda _kind, message: emit('info', {'message': message}))
        android = Android(context).connect()
        emit('info', {'message': '正在确认登录、目标眼镜绑定和首页状态…'})
        prepare_business(android)
        device = G7MediaDevice(android)
        outcome = Runner(device, emit=notify, stop=stop,
                         verify_counts=verify_counts).run(steps, meta)
    except Exception as error:
        detail = traceback.format_exc()
        emit('error', {'message': str(error), 'step': None})
        if android is not None:
            try:
                android.capture('stress-failure-setup')
            except Exception as capture_error:
                emit('warning', {'message': f'准备阶段失败截图未保存：{capture_error}'})
        outcome = failed_outcome(str(error), detail)
        outcome.meta = meta
    finally:
        if android is not None:
            try:
                android.close()
            except Exception as error:
                message = '关闭 Appium 会话失败：' + str(error)
                notify('warning', {'message': message})
                if outcome is not None:
                    outcome.warnings.append(message)
                    outcome.events.append(_event('warning', {'message': message}))
    outcome.events = session_events + outcome.events
    save_report(folder, outcome, meta)
    return outcome
