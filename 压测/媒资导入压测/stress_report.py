"""保存压测结果：summary.json、events.jsonl、report.html 和 report.xlsx。"""
import html
import json
from pathlib import Path

from stress_excel import save_workbook

STATUS_LABELS = {'COMPLETED': '完成', 'PARTIAL': '完成（有失败）',
                 'FAILED': '失败', 'INTERRUPTED': '已停止'}
MODE_LABELS = {'device': '真机', 'simulate': '无设备模拟'}


def save_report(folder, outcome, meta=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    meta = outcome.meta if meta is None else meta
    summary = {'meta': meta, 'outcome': outcome.to_dict()}
    (folder / 'summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (folder / 'events.jsonl').open('w', encoding='utf-8') as file:
        for event in outcome.events:
            file.write(json.dumps(event, ensure_ascii=False) + '\n')
    (folder / 'report.html').write_text(_html(outcome, meta), encoding='utf-8')
    save_workbook(folder / 'report.xlsx', outcome, meta)
    return folder


def _e(value):
    return html.escape('' if value is None else str(value))


def _seconds(value):
    value = float(value or 0)
    if value >= 60:
        return f'{value:.0f} 秒（{value / 60:.1f} 分钟）'
    return f'{value:.2f} 秒'


def _table(headers, rows):
    head = ''.join(f'<th>{_e(header)}</th>' for header in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{_e(cell)}</td>' for cell in row) + '</tr>'
                   for row in rows)
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _video_rows(outcome):
    rows = []
    for item in outcome.files:
        if item.get('kind') != 'video':
            continue
        size = item.get('bytes')
        seconds = item.get('seconds')
        if seconds is None and item.get('duration_ms') is not None:
            seconds = round(item['duration_ms'] / 1000, 2)
        resolution = ''
        if item.get('width') and item.get('height'):
            resolution = f"{item['width']}×{item['height']}"
        rows.append((item.get('batch'), item.get('round'), item.get('name'),
                     f'{size / 1024 / 1024:.1f}' if size is not None else '',
                     resolution, seconds or '', item.get('fps') or ''))
    return rows


def _html(outcome, meta):
    totals = outcome.totals or {}
    status = STATUS_LABELS.get(outcome.status, outcome.status)
    failure = ''
    if outcome.failure:
        step = outcome.failure.get('step') or {}
        failure = (f'<section class="failure"><h2>失败原因</h2>'
                   f'<p class="step">{_e(step.get("label", "运行准备阶段"))}</p>'
                   f'<pre>{_e(outcome.failure.get("message", ""))}</pre>'
                   f'<details><summary>完整堆栈</summary>'
                   f'<pre>{_e(outcome.failure.get("traceback", ""))}</pre></details></section>')
    warnings = ''
    if outcome.warnings:
        items = ''.join(f'<li>{_e(item)}</li>' for item in outcome.warnings)
        warnings = f'<section><h2>运行提示</h2><ul>{items}</ul></section>'
    specs = meta.get('specs') or []
    spec_rows = [('视频' if spec.get('kind') == 'video' else '图片', spec.get('label', ''))
                 for spec in specs]
    batch_rows = []
    for batch in outcome.batches:
        verified = {True: '已核对媒资库', False: '未完全核对', None: '未校验'}[
            batch.get('verified')]
        delta = batch.get('delta')
        change = (f'图片 {delta["image"]}、视频 {delta["video"]}' if delta else '未读取')
        batch_rows.append((batch.get('round'), batch.get('size'), batch.get('planned_size'),
                           batch.get('image'), batch.get('video'),
                           _seconds(batch.get('seconds')), change, verified))
    media_rows = [(item.get('round'), '视频' if item.get('kind') == 'video' else '图片',
                   item.get('label'), '通过' if item.get('status') == 'Passed' else '失败',
                   _seconds(item.get('seconds')), item.get('pending'),
                   item.get('error', ''))
                  for item in outcome.media]
    info_rows = [
        ('运行方式', MODE_LABELS.get(meta.get('mode'), meta.get('mode', ''))),
        ('手机序列号', meta.get('phone', '')),
        ('眼镜名称', meta.get('glasses_name', '')),
        ('型号', meta.get('model', 'G7')),
        ('遍历次数', meta.get('rounds', '')),
        ('导入时机', meta.get('policy_label', '')),
        ('开始时间', outcome.started),
        ('结束时间', outcome.finished),
        ('总用时', _seconds(outcome.seconds)),
        ('Excel 明细', 'report.xlsx'),
    ]
    return f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>G7 媒资导入压测报告</title>
<style>
body{{font-family:"Microsoft YaHei",Arial,sans-serif;margin:24px;color:#1f2d3d;background:#f4f7fb}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:24px 0 8px}}
.badge{{display:inline-block;padding:2px 10px;border-radius:10px;color:#fff;font-size:13px;background:#3d8bfd}}
.badge.FAILED{{background:#d64545}} .badge.INTERRUPTED{{background:#c98a00}}
.badge.PARTIAL{{background:#c98a00}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin-top:16px}}
.card{{background:#fff;border-radius:8px;padding:12px 18px;min-width:120px;box-shadow:0 1px 3px #dfe6ef}}
.card b{{display:block;font-size:20px;margin-top:4px}}
section,table{{background:#fff;border-radius:8px}}
table{{border-collapse:collapse;width:100%;margin-top:8px;overflow:hidden}}
th,td{{border-bottom:1px solid #edf1f6;padding:8px 10px;text-align:left;font-size:13px}}
th{{background:#f7f9fc;color:#5b6b7f;font-weight:600}}
.failure{{border-left:4px solid #d64545;padding:4px 16px 12px;margin-top:16px}}
.failure .step{{color:#d64545;font-weight:600}}
pre{{white-space:pre-wrap;word-break:break-all;background:#f7f9fc;padding:10px;border-radius:6px;font-size:12px}}
details summary{{cursor:pointer;color:#5b6b7f;font-size:12px}}
</style></head><body>
<h1>G7 媒资导入压测报告</h1>
<span class="badge {_e(outcome.status)}">{_e(status)}</span>
<div class="cards">
<div class="card">生成成功<b>{totals.get('media_generated', 0)}</b></div>
<div class="card">生成失败<b>{totals.get('media_failed', 0)}</b></div>
<div class="card">导入媒资<b>{totals.get('media_imported', 0)}</b></div>
<div class="card">导入批次<b>{totals.get('batches', 0)}</b></div>
<div class="card">记录文件<b>{totals.get('files', 0)}</b></div>
<div class="card">总用时<b>{_seconds(outcome.seconds)}</b></div>
<div class="card">速率<b>{totals.get('media_per_hour', 0)} 个/小时</b></div>
</div>
{failure}
<section><h2>运行信息</h2>{_table(('项目', '内容'), info_rows)}</section>
<section><h2>本次覆盖的规格</h2>{_table(('类型', '规格'), spec_rows)}</section>
<section><h2>导入批次</h2>{_table(('轮次', '实际数量', '计划数量', '图片', '视频', '耗时', '媒资库增量', '校验'), batch_rows)}</section>
<section><h2>逐个媒资</h2>{_table(('轮次', '类型', '规格', '状态', '生成并同步耗时', '待导入数', '错误'), media_rows)}</section>
<section><h2>导入视频</h2>{_table(('批次', '轮次', '文件名', '大小(MB)', '分辨率', '时长(秒)', '帧率'), _video_rows(outcome))}</section>
{warnings}
</body></html>'''
