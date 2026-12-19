#!/usr/bin/env python3
"""G7 App 启停压测：每轮强杀 App、重新启动，检查首页设备状态和电量。

不依赖 Appium：直接用 adb + uiautomator dump，避免与工作台抢 UiAutomator。
手机、眼镜不写死：手机从 adb 设备列表选，眼镜从首页实际显示读取。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONFIG = HERE / 'config.txt'
CREATE_NO_WINDOW = 0x08000000 if sys.platform == 'win32' else 0

STATUS_PASS, STATUS_FAIL = 'PASS', 'FAIL'
STATUS_ERROR, STATUS_INTERRUPTED = 'ERROR', 'INTERRUPTED'
BATTERY_RE = re.compile(r'^(\d{1,3})%$')


class TestError(Exception):
    pass


def read_config():
    values = {}
    try:
        text = CONFIG.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        values[key.strip().lower()] = value.strip()
    return values


def load_package():
    try:
        data = json.loads((ROOT / 'configs' / 'catalog.json').read_text(encoding='utf-8'))
        return data['common']['package']
    except (OSError, ValueError, KeyError) as error:
        raise TestError('无法读取 configs/catalog.json 的 APP 包名：%s' % error) from error


def find_adb():
    candidates = []
    try:
        data = json.loads((ROOT / 'configs' / 'environment.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    sdk = data.get('android_sdk')
    if sdk:
        candidates.append(str(Path(sdk) / 'platform-tools' / 'adb.exe'))
    candidates.append(str(ROOT / '.tools' / 'android-sdk' / 'platform-tools' / 'adb.exe'))
    local = os.environ.get('LOCALAPPDATA')
    if local:
        candidates.append(str(Path(local) / 'Android' / 'Sdk' / 'platform-tools' / 'adb.exe'))
    candidates.append(shutil.which('adb'))
    return next((path for path in candidates if path and Path(path).is_file()), None)


class Adb:
    def __init__(self, serial=None):
        self.bin = find_adb()
        if not self.bin:
            raise TestError('找不到 adb：请先运行环境配置，或把 platform-tools 加入 PATH。')
        self.serial = serial

    def base(self):
        return [self.bin] + (['-s', self.serial] if self.serial else [])

    def run(self, args, timeout=30, check=True, retries=1):
        last = ''
        for attempt in range(retries + 1):
            try:
                process = subprocess.run(self.base() + args, capture_output=True, text=True,
                                         encoding='utf-8', errors='replace', timeout=timeout,
                                         creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired) as error:
                last = str(error)
                continue
            if process.returncode == 0 or not check:
                return process.stdout
            last = 'adb 失败：%s | %s' % (' '.join(args), (process.stderr or process.stdout).strip())
            time.sleep(0.5)
        raise TestError(last)

    def shell(self, command, timeout=30, check=True):
        return self.run(['shell', command], timeout=timeout, check=check)

    def devices(self):
        output = self.run(['devices'])
        return [line.split()[0] for line in output.splitlines()[1:]
                if len(line.split()) >= 2 and line.split()[1] == 'device']

    def resolve(self):
        devices = self.devices()
        if not devices:
            raise TestError('没有在线的 ADB 设备，请连接手机并允许 USB 调试。')
        if self.serial:
            if self.serial not in devices:
                raise TestError('指定手机 %s 不在线。' % self.serial)
            return self.serial
        if len(devices) > 1:
            raise TestError('多台手机在线，请在 config.txt 的 device= 填序列号：%s'
                            % ', '.join(devices))
        self.serial = devices[0]
        return self.serial

    def installed(self, package):
        return ('package:' + package) in self.shell('pm list packages %s' % package)

    def pids(self, package):
        return self.run(['shell', 'pidof %s' % package], check=False).split()

    def pid(self, package):
        pids = self.pids(package)
        return pids[0] if pids else None

    def kill_app(self, package, wait=6):
        self.shell('am force-stop %s' % package)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not self.pid(package):
                return 'force-stop'
            time.sleep(0.25)
        pids = self.pids(package)
        if pids:
            self.shell('kill -9 %s' % ' '.join(pids[:10]))
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not self.pid(package):
                return 'kill-9'
            time.sleep(0.25)
        raise TestError('无法杀掉 App 进程 %s。' % package)

    def wake(self):
        self.shell('input keyevent 224', check=False)
        self.shell('wm dismiss-keyguard', check=False)

    def stop_uiautomator_helpers(self):
        # Appium 的 UiAutomator2 服务会占用 uiautomator dump；本工具不用 Appium。
        self.shell('am force-stop io.appium.uiautomator2.server', check=False)
        self.shell('am force-stop io.appium.settings', check=False)

    def launch(self, package):
        self.shell('monkey -p %s -c android.intent.category.LAUNCHER 1' % package)

    def dump_ui(self):
        last = ''
        for _ in range(3):
            try:
                output = self.run(['exec-out', 'uiautomator', 'dump', '/dev/tty'],
                                  timeout=20, check=False, retries=1)
            except TestError as error:
                last = str(error)
                continue
            if '<hierarchy' in output:
                return output
            last = 'UI dump 无内容：' + (output.strip()[:80] or '空')
            time.sleep(0.5)
        return last

    def ui_state(self):
        output = self.dump_ui()
        if '<hierarchy' not in output:
            return {'state': 'unknown', 'title': None, 'battery': None,
                    'percent': None, 'reason': output}
        return parse_ui_state(output)

    def screenshot(self, path):
        try:
            data = subprocess.run(self.base() + ['exec-out', 'screencap', '-p'],
                                  capture_output=True, timeout=30,
                                  creationflags=CREATE_NO_WINDOW).stdout
            if data:
                Path(path).write_bytes(data)
        except (OSError, subprocess.TimeoutExpired):
            pass


def node_texts(root, key):
    for node in root.iter('node'):
        if key not in (node.get('resource-id') or ''):
            continue
        own = node.get('text')
        if own:
            yield own
        for child in node.iter('node'):
            if child is not node and child.get('text'):
                yield child.get('text')


def parse_ui_state(xml):
    result = {'state': 'unknown', 'title': None, 'battery': None,
              'percent': None, 'reason': ''}
    matched = re.search(r'<hierarchy.*?</hierarchy>', xml, re.S)
    if not matched:
        result['reason'] = 'UI dump 没有 hierarchy'
        return result
    try:
        root = ET.fromstring(matched.group(0))
    except ET.ParseError:
        result['reason'] = 'UI dump 不完整'
        return result
    texts = [node.get('text') for node in root.iter('node') if node.get('text')]
    title = next((text.strip() for text in node_texts(root, 'devices_title')
                  if text.strip()), None)
    batteries = [text.strip() for text in node_texts(root, 'tv_battery_percent')
                 if BATTERY_RE.match(text.strip())]
    result['title'] = title
    result['battery'] = batteries[0] if batteries else None
    if result['battery']:
        result['percent'] = int(BATTERY_RE.match(result['battery']).group(1))
    if any('connecting' in text.lower() or '连接中' in text for text in texts):
        result['state'] = 'connecting'
        result['reason'] = '首页显示 Connecting / 连接中'
        return result
    if title and result['battery']:
        result['state'] = 'connected'
        return result
    if title:
        result['state'] = 'connecting'
        result['reason'] = '首页有眼镜名但没有电量'
        return result
    result['state'] = 'disconnected'
    result['reason'] = '首页没有眼镜名'
    return result


def glasses_match(title, keywords):
    if not keywords:
        return True
    low = (title or '').lower()
    return any(word.lower() in low for word in keywords)


def out_dir(base):
    root = Path(base).resolve()
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = root / stamp
    suffix = 1
    while folder.exists():
        suffix += 1
        folder = root / ('%s_%02d' % (stamp, suffix))
    folder.mkdir()
    return folder


def write_excel(path, records, manifest):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return False
    workbook = Workbook()
    summary = workbook.active
    summary.title = '汇总'
    summary.append(['项目', '内容'])
    for key, value in (('手机', manifest['phone']), ('APP', manifest['package']),
                       ('轮次', manifest['rounds']), ('开始', manifest['started']),
                       ('结束', manifest['finished']), ('通过', manifest['pass']),
                       ('失败', manifest['fail']), ('错误', manifest['error']),
                       ('最短回连(ms)', manifest['min_ms']), ('最长回连(ms)', manifest['max_ms']),
                       ('平均回连(ms)', manifest['avg_ms'])):
        summary.append([key, value])
    for cell in summary[1]:
        cell.fill = PatternFill('solid', fgColor='DDE7F3')
        cell.font = Font(bold=True)
    summary.column_dimensions['A'].width = 20
    summary.column_dimensions['B'].width = 40

    sheet = workbook.create_sheet('每轮结果')
    headers = ('轮次', '状态', '杀进程方式', '回连耗时(ms)', '设备名', '电量',
               '首页状态', '进程存活', '错误')
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='DDE7F3')
        cell.font = Font(bold=True)
    for record in records:
        sheet.append((record['round'], record['status'], record['kill_mode'],
                      record['reconnect_ms'], record['device'], record['battery'],
                      record['ui_state'], '是' if record['process_alive'] else '否',
                      record.get('reason', '')))
    for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row):
        if row[1].value != STATUS_PASS:
            row[1].fill = PatternFill('solid', fgColor='F8D7DA')
    sheet.freeze_panes = 'A2'
    widths = (6, 8, 14, 14, 24, 8, 12, 10, 60)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    workbook.save(path)
    return True


def summary(records, manifest):
    durations = [record['reconnect_ms'] for record in records
                 if record['reconnect_ms'] is not None]
    manifest['finished'] = datetime.now().isoformat(timespec='seconds')
    manifest['pass'] = sum(1 for record in records if record['status'] == STATUS_PASS)
    manifest['fail'] = sum(1 for record in records if record['status'] == STATUS_FAIL)
    manifest['error'] = sum(1 for record in records if record['status'] == STATUS_ERROR)
    manifest['min_ms'] = min(durations) if durations else None
    manifest['max_ms'] = max(durations) if durations else None
    manifest['avg_ms'] = int(sum(durations) / len(durations)) if durations else None
    return manifest


def cmd_run(args):
    config = read_config()
    try:
        rounds = args.rounds or int(config.get('rounds') or 3)
        timeout = args.timeout or float(config.get('timeout_seconds') or 60)
        poll = args.poll or float(config.get('poll_seconds') or 0.5)
        cooldown = args.cooldown or float(config.get('cooldown_seconds') or 1)
    except ValueError as error:
        raise TestError('config.txt 里的数字格式不正确：%s' % error) from error
    if rounds < 1:
        raise TestError('rounds 必须大于 0。')
    device = args.device or config.get('device') or None
    keywords = args.glasses or [item for item in re.split(r'[,，\s]+', config.get('glasses', '')) if item]

    adb = Adb(device)
    serial = adb.resolve()
    adb.stop_uiautomator_helpers()
    package = load_package()
    if not adb.installed(package):
        raise TestError('手机没有安装 APP：%s' % package)
    folder = out_dir(args.out)
    manifest = {
        'started': datetime.now().isoformat(timespec='seconds'),
        'finished': '', 'phone': serial, 'package': package,
        'rounds': rounds, 'glasses': keywords, 'output': str(folder),
        'success_criteria': 'APP 首页显示眼镜名(devices_title)+电量(tv_battery_percent)',
    }
    (folder / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                          encoding='utf-8')
    print('手机：%s' % serial)
    print('APP：%s' % package)
    print('目标：首页出现眼镜名 + 电量；%d 轮，超时 %.0f 秒' % (rounds, timeout))
    print('测试期间不要操作手机。')
    records = []
    try:
        for index in range(1, rounds + 1):
            evidence = folder / 'evidence' / ('round_%02d' % index)
            evidence.mkdir(parents=True)
            record = {'round': index, 'status': STATUS_ERROR, 'kill_mode': None,
                      'reconnect_ms': None, 'device': None, 'battery': None,
                      'ui_state': 'unknown', 'process_alive': False, 'reason': ''}
            try:
                record['kill_mode'] = adb.kill_app(package, args.kill_wait)
                adb.wake()
                time.sleep(cooldown)
                started = time.monotonic()
                adb.launch(package)
                last = {'state': 'unknown', 'title': None, 'battery': None, 'reason': ''}
                states = []
                scrolled = False
                while time.monotonic() - started < timeout:
                    last = adb.ui_state()
                    states.append(last['state'])
                    if last['state'] == 'connected':
                        break
                    if (not scrolled and last['state'] != 'connected'
                            and time.monotonic() - started > 3):
                        size = None
                        try:
                            size = adb.shell('wm size').strip()
                        except TestError:
                            pass
                        match = re.search(r'(\d+)x(\d+)', size or '')
                        if match:
                            width, height = int(match.group(1)), int(match.group(2))
                            # 手指向下滑，把首页滚回顶部，避免 G7 保留上次滚动位置。
                            adb.shell('input swipe %d %d %d %d 300'
                                     % (width // 2, int(height * .3),
                                        width // 2, int(height * .8)))
                        scrolled = True
                    time.sleep(poll)
                record['ui_state'] = last['state']
                record['device'] = last.get('title')
                record['battery'] = last.get('battery')
                record['process_alive'] = adb.pid(package) is not None
                final_xml = adb.dump_ui()
                (evidence / 'last_ui.xml').write_text(
                    final_xml if '<hierarchy' in (final_xml or '') else '', encoding='utf-8')
                if (last['state'] == 'connected'
                        and glasses_match(last.get('title'), keywords)):
                    record['status'] = STATUS_PASS
                    record['reconnect_ms'] = int((time.monotonic() - started) * 1000)
                else:
                    record['status'] = STATUS_FAIL
                    record['reason'] = last.get('reason') or (
                        '首页设备与 config 的 glasses 不匹配' if keywords else '首页未显示已连接')
                    adb.screenshot(evidence / 'last_screen.png')
            except TestError as error:
                record['status'] = STATUS_ERROR
                record['reason'] = str(error)
                adb.screenshot(evidence / 'last_screen.png')
            except KeyboardInterrupt:
                record['status'] = STATUS_INTERRUPTED
                raise
            records.append(record)
            (evidence / 'round.json').write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
            battery = record['battery'] or '-'
            print('第 %d 轮：%s | 杀进程 %s | 回连 %s ms | 设备 %s | 电量 %s | %s'
                  % (index, record['status'], record['kill_mode'] or '-',
                     record['reconnect_ms'] if record['reconnect_ms'] is not None else '-',
                     record['device'] or '-', battery, record.get('reason', '')))
    except KeyboardInterrupt:
        print('已中断，保存已完成结果。')
    finally:
        manifest = summary(records, manifest)
        (folder / 'report.json').write_text(
            json.dumps({'manifest': manifest, 'rounds': records}, ensure_ascii=False, indent=2),
            encoding='utf-8')
        with (folder / 'report.csv').open('w', encoding='utf-8-sig', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['轮次', '状态', '杀进程方式', '回连耗时(ms)', '设备名',
                             '电量', '首页状态', '进程存活', '错误'])
            for record in records:
                writer.writerow([record['round'], record['status'], record['kill_mode'],
                                 record['reconnect_ms'], record['device'], record['battery'],
                                 record['ui_state'], record['process_alive'],
                                 record.get('reason', '')])
        write_excel(folder / 'report.xlsx', records, manifest)
        print('\n汇总：%d/%d 通过 | 回连 min %s / max %s / avg %s ms'
              % (manifest['pass'], len(records), manifest['min_ms'],
                 manifest['max_ms'], manifest['avg_ms']))
        print('报告：%s' % folder)
    return 0 if manifest['pass'] == len(records) and records else 1


def cmd_scan(args):
    adb = Adb(args.device or read_config().get('device') or None)
    adb.resolve()
    adb.stop_uiautomator_helpers()
    adb.wake()
    package = load_package()
    adb.launch(package)
    time.sleep(2)
    state = adb.ui_state()
    print('手机：%s' % adb.serial)
    print('首页设备：%s' % (state.get('title') or '-'))
    print('电量：%s' % (state.get('battery') or '-'))
    print('状态：%s %s' % (state.get('state'), state.get('reason') or ''))
    return 0


def cmd_check(args):
    adb = Adb(args.device or read_config().get('device') or None)
    adb.resolve()
    adb.stop_uiautomator_helpers()
    adb.wake()
    package = load_package()
    adb.launch(package)
    time.sleep(2)
    print('手机：%s' % adb.serial)
    print('APP：%s %s' % (package, '已安装' if adb.installed(package) else '未安装'))
    state = adb.ui_state()
    print('首页：设备 %s，电量 %s，状态 %s'
          % (state.get('title') or '-', state.get('battery') or '-', state.get('state')))
    return 0 if adb.installed(package) else 1


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--device', help='手机序列号；多台时必填')
    common.add_argument('--glasses', nargs='*', help='眼镜名称或尾号关键字')
    command = argparse.ArgumentParser(description='G7 App 启停压测（强杀 + 启动 + 检查首页设备/电量）')
    sub = command.add_subparsers(dest='command', required=True)
    run = sub.add_parser('run', parents=[common], help='执行压测')
    run.add_argument('--rounds', type=int)
    run.add_argument('--timeout', type=float)
    run.add_argument('--poll', type=float)
    run.add_argument('--cooldown', type=float)
    run.add_argument('--kill-wait', type=float, default=6)
    run.add_argument('--out', default=str(HERE / 'runs'))
    sub.add_parser('scan', parents=[common], help='查看当前首页设备/电量')
    sub.add_parser('check', parents=[common], help='检查 adb/手机/APP')
    return command


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == 'run':
            return cmd_run(args)
        if args.command == 'scan':
            return cmd_scan(args)
        return cmd_check(args)
    except TestError as error:
        print('错误：%s' % error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
