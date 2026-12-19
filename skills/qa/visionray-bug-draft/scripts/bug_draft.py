#!/usr/bin/env python3
"""收集 VisionRay 失败证据，并按固定格式生成/校验禅道 Bug 标题。

只用标准库，不依赖 studio 包，也不会调用禅道接口。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TITLE_RE = re.compile(
    r'^【(?P<product>[^】\-]+)-(?P<platform>[^】\-]+)-(?P<version>\d+(?:\.\d+){1,2})】'
    r'(?P<summary>\S.*)$'
)
VERSION_RE = re.compile(r'^\d+(?:\.\d+){1,2}$')
AUTOMATION_RE = re.compile(r'^VisionRay_\d{4}$')
SUMMARY_LIMIT = 40


def repo_root() -> Path:
    """scripts/bug_draft.py -> skills/qa/visionray-bug-draft/scripts"""
    return Path(__file__).resolve().parents[4]


def read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def load_registry(root: Path) -> list[dict]:
    entries: list[dict] = []
    for path in sorted((root / 'cases').glob('*/registry.json')):
        try:
            data = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(data, list):
            entries.extend(entry for entry in data if isinstance(entry, dict))
    return entries


def resolve_run(root: Path, value: str) -> Path:
    direct = Path(value)
    if direct.is_dir():
        return direct
    candidate = root / 'runs' / value
    if candidate.is_dir():
        return candidate
    runs = sorted((root / 'runs').glob('*/'), reverse=True)
    raise SystemExit(f'找不到轮次目录：{value}\n最近的轮次：'
                     + ', '.join(path.name for path in runs[:5]))


def strip_version(app_version: str) -> str:
    """1.2.52-Occident-debug -> 1.2.52"""
    head = (app_version or '').split('-')[0].strip()
    return head


def guess_product(glasses_name: str) -> str:
    """DPVR G7_CC2A -> G7；无法判断时返回空串。"""
    text = (glasses_name or '').strip()
    if not text:
        return ''
    text = re.sub(r'^DPVR\s+', '', text, flags=re.IGNORECASE)
    token = re.split(r'[_\s]', text)[0]
    match = re.match(r'^(?:Pro\s+)?([A-Za-z]+\d*)$', token)
    return match.group(1).upper() if match else token


def pick_case(results: list[dict], case: str) -> dict:
    """同一编号可能出现在多个 Sheet，优先取真正失败的条目。"""
    matches = [item for item in results if item.get('id') == case]
    if matches:
        matches.sort(key=lambda item: (item.get('status') in ('FAIL', 'ERROR'),
                                       float(item.get('duration') or 0)), reverse=True)
        return matches[0]
    raise SystemExit(f'本轮没有用例编号 {case}。失败/异常用例：'
                     + ', '.join(f"{i.get('id')}({i.get('status')})" for i in results
                                if i.get('status') in ('FAIL', 'ERROR')))


def pick_automation(entries: list[dict], case_id: str, sheet: str) -> str:
    matches = [e for e in entries if e.get('id') == case_id]
    if len(matches) > 1:
        same_sheet = [e for e in matches if e.get('sheet') == sheet]
        matches = same_sheet or matches
    if not matches:
        return ''
    return str(matches[0].get('automation_id') or '')


def tail(path: Path, lines: int = 40) -> str:
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    return '\n'.join(text.strip().splitlines()[-lines:])


def collect(root: Path, run_arg: str, case: str, product: str | None) -> dict:
    run = resolve_run(root, run_arg)
    context = read_json(run / 'context.json') if (run / 'context.json').is_file() else {}
    manifest = read_json(run / 'manifest.json') if (run / 'manifest.json').is_file() else {}
    results = read_json(run / 'results.json') if (run / 'results.json').is_file() else []

    merged = {**manifest, **context}
    app_version = merged.get('app_version') or manifest.get('config', {}).get('app_version') or ''
    item = pick_case(results, case)
    automation_id = pick_automation(load_registry(root), item.get('id', case), item.get('sheet', ''))

    evidence_dir = run / 'evidence' / (automation_id or item.get('id', case))
    files = []
    if evidence_dir.is_dir():
        for path in sorted(evidence_dir.rglob('*')):
            if path.is_file():
                files.append({'name': str(path.relative_to(evidence_dir)),
                              'bytes': path.stat().st_size})

    log_tail = ''
    for name in ('pytest.log', 'worker.log', 'logcat.txt'):
        if (evidence_dir / name).is_file():
            log_tail = tail(evidence_dir / name)
            break
    result_json = {}
    if (evidence_dir / 'result.json').is_file():
        try:
            result_json = read_json(evidence_dir / 'result.json')
        except ValueError:
            result_json = {}

    return {
        'run': {'name': run.name, 'path': str(run)},
        'env': {
            'phone': merged.get('phone') or '',
            'glasses_name': merged.get('glasses_name') or '',
            'product': product or guess_product(merged.get('glasses_name') or ''),
            'product_source': 'argument' if product else 'guessed-from-glasses-name',
            'app_version': app_version,
            'title_version': strip_version(app_version),
            'system_locale': merged.get('system_locale') or '',
        },
        'case': {
            'id': item.get('id', case),
            'sheet': item.get('sheet', ''),
            'status': item.get('status', ''),
            'duration_seconds': round(float(item.get('duration') or 0), 1),
            'automation_id': automation_id,
            'detail': item.get('detail', ''),
        },
        'evidence': {
            'dir': str(evidence_dir) if evidence_dir.is_dir() else '',
            'files': files,
            'log_tail': log_tail,
            'result_json': result_json,
        },
    }


def render_facts(facts: dict) -> str:
    env, case, evidence = facts['env'], facts['case'], facts['evidence']
    lines = [
        f"# 失败事实 · {case['id']}（{case['status']}）",
        '',
        f"- 轮次：{facts['run']['name']}",
        f"- 用例：{case['id']} / {case['sheet']} / {case['automation_id'] or '未登记'}",
        f"- 耗时：{case['duration_seconds']} 秒",
        f"- 手机：{env['phone'] or '未记录'}",
        f"- 眼镜：{env['glasses_name'] or '未记录'}",
        f"- 型号推断：{env['product'] or '未识别'}（{env['product_source']}）",
        f"- APP：{env['app_version'] or '未记录'} → 标题版本 {env['title_version'] or '未知'}",
        f"- 系统语言：{env['system_locale'] or '未记录'}",
        '',
        '## 失败原因（results.json 原样）',
        '',
        '```text',
        (case['detail'] or '（空）')[:2000],
        '```',
    ]
    if evidence['dir']:
        lines += ['', '## 证据目录', '', f"`{evidence['dir']}`", '']
        for row in evidence['files']:
            lines.append(f"- {row['name']}（{row['bytes']} 字节）")
    if evidence['log_tail']:
        lines += ['', '## 日志末尾', '', '```text', evidence['log_tail'][:4000], '```']
    return '\n'.join(lines)


def build_title(product: str, platform: str, version: str, summary: str) -> str:
    summary = ' '.join(summary.split())
    return f'【{product}-{platform}-{version}】{summary}'


def inspect_title(title: str) -> tuple[list[str], list[str]]:
    """返回（必须修的问题, 建议）。"""
    match = TITLE_RE.match(title)
    if not match:
        return ['标题不符合【型号-平台-版本】现象 的格式，或版本号不是两到三段数字。'], []
    summary = match.group('summary')
    problems: list[str] = []
    notices: list[str] = []
    if title.count('【') != 1 or title.count('】') != 1:
        problems.append('标题里只应有一对【】。')
    if len(summary) > SUMMARY_LIMIT:
        notices.append(f'现象 {len(summary)} 字，建议不超过 {SUMMARY_LIMIT} 字。')
    if summary.endswith('。'):
        notices.append('现象末尾不要加句号。')
    if match.group('platform') != 'Android':
        notices.append(f'VisionRay 只覆盖 Android；当前平台是 {match.group("platform")}，'
                       '确认这批素材确实不是 Android 再继续。')
    return problems, notices


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='VisionRay 失败证据与 Bug 标题工具')
    parser.add_argument('--root', help='VisionRay 仓库根目录，默认从脚本位置推断')
    sub = parser.add_subparsers(dest='command', required=True)

    p_collect = sub.add_parser('collect', help='汇总一轮失败证据')
    p_collect.add_argument('--run', required=True, help='runs/ 下的轮次名或完整路径')
    p_collect.add_argument('--case', required=True, help='用例编号或自动化编号')
    p_collect.add_argument('--product', help='眼镜型号，覆盖自动推断')
    p_collect.add_argument('--json', action='store_true', help='输出 JSON 而不是 Markdown')
    p_collect.add_argument('--out', help='写入文件；Windows 控制台是 GBK，中文建议落盘后读文件')

    p_title = sub.add_parser('title', help='生成或校验 Bug 标题')
    p_title.add_argument('--parse', help='校验一个已有标题')
    p_title.add_argument('--product')
    p_title.add_argument('--platform', default='Android')
    p_title.add_argument('--version')
    p_title.add_argument('--summary')

    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else repo_root()

    if args.command == 'collect':
        facts = collect(root, args.run, args.case, args.product)
        text = json.dumps(facts, ensure_ascii=False, indent=2) if args.json else render_facts(facts)
        if args.out:
            target = Path(args.out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text + '\n', encoding='utf-8')
            print(f'已写入 {target}（{len(facts["evidence"]["files"])} 个证据文件）')
        else:
            print(text)
        return 0

    if args.parse:
        problems, notices = inspect_title(args.parse)
        match = TITLE_RE.match(args.parse)
        if match:
            print(json.dumps(match.groupdict(), ensure_ascii=False, indent=2))
        for problem in problems:
            print(f'问题：{problem}')
        for notice in notices:
            print(f'提醒：{notice}')
        print('标题格式 OK。' if not problems else '标题需要修改。')
        return 0 if not problems else 1

    if not (args.product and args.version and args.summary):
        parser.error('title 需要 --parse，或同时给出 --product/--version/--summary')
    if not VERSION_RE.match(args.version):
        parser.error(f'版本号必须是两到三段数字，收到 {args.version}')
    title = build_title(args.product, args.platform, args.version, args.summary)
    problems, notices = inspect_title(title)
    print(title)
    for problem in problems:
        print(f'问题：{problem}')
    for notice in notices:
        print(f'提醒：{notice}')
    return 0 if not problems else 1


if __name__ == '__main__':
    sys.exit(main())
