"""把压测结果写成 Excel：汇总、媒资明细、导入视频、导入批次和失败明细。"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

STATUS_LABELS = {'COMPLETED': '完成', 'PARTIAL': '完成（有失败）',
                 'FAILED': '失败', 'INTERRUPTED': '已停止'}
HEADER_FILL = PatternFill('solid', fgColor='DDE7F3')
HEADER_FONT = Font(bold=True)
FAILED_FILL = PatternFill('solid', fgColor='F8D7DA')
PASSED_FILL = PatternFill('solid', fgColor='D9EAD3')


def _write_table(sheet, headers, rows, widths=None):
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal='center', vertical='center')
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = 'A2'
    for index, header in enumerate(headers, 1):
        values = [header] + [row[index - 1] for row in rows]
        width = max(len(str(value or '')) for value in values)
        sheet.column_dimensions[get_column_letter(index)].width = min(
            max(width + 2, 10), widths[index - 1] if widths else 60)


def _summary_rows(outcome, meta):
    totals = outcome.totals or {}
    plan = meta.get('plan') or {}
    return [
        ('状态', STATUS_LABELS.get(outcome.status, outcome.status)),
        ('运行方式', '真机' if meta.get('mode') == 'device' else '无设备模拟'),
        ('手机', meta.get('phone', '')),
        ('眼镜', meta.get('glasses_name', '')),
        ('型号', meta.get('model', 'G7')),
        ('遍历次数', meta.get('rounds', '')),
        ('导入时机', meta.get('policy_label', '')),
        ('计划媒资数', plan.get('media', '')),
        ('计划视频时长（秒）', plan.get('video_seconds', '')),
        ('实际尝试', totals.get('media_attempted', 0)),
        ('生成成功', totals.get('media_generated', 0)),
        ('生成失败', totals.get('media_failed', 0)),
        ('实际导入', totals.get('media_imported', 0)),
        ('导入批次', totals.get('batches', 0)),
        ('记录文件', totals.get('files', 0)),
        ('总用时（秒）', outcome.seconds),
        ('导入速率（个/小时）', totals.get('media_per_hour', 0)),
        ('开始时间', outcome.started),
        ('结束时间', outcome.finished),
    ]


def _media_rows(outcome):
    rows = []
    for index, item in enumerate(outcome.media, 1):
        rows.append((index, item.get('round'), '视频' if item.get('kind') == 'video' else '图片',
                     item.get('label'), '通过' if item.get('status') == 'Passed' else '失败',
                     item.get('generate_seconds'), item.get('sync_seconds'),
                     item.get('pending') if item.get('pending') is not None else '',
                     item.get('error', '')))
    return rows


def _video_rows(outcome):
    rows = []
    for item in outcome.files:
        if item.get('kind') != 'video':
            continue
        seconds = item.get('seconds')
        if seconds is None and item.get('duration_ms') is not None:
            seconds = round(item['duration_ms'] / 1000, 2)
        size = item.get('bytes')
        rows.append((item.get('batch'), item.get('round'), item.get('name'),
                     round(size / 1024 / 1024, 2) if size is not None else '',
                     item.get('width') or '', item.get('height') or '',
                     seconds if seconds is not None else '',
                     item.get('fps') or '', item.get('path')))
    return rows


def _batch_rows(outcome):
    rows = []
    for index, item in enumerate(outcome.batches, 1):
        delta = item.get('delta')
        change = (f"图片 {delta['image']}、视频 {delta['video']}" if delta else '未读取')
        verified = {True: '已核对媒资库', False: '未完全核对', None: '未校验'}[
            item.get('verified')]
        rows.append((index, item.get('round'), item.get('size'),
                     item.get('planned_size'), item.get('image'), item.get('video'),
                     item.get('seconds'), change, verified, item.get('files')))
    return rows


def save_workbook(path, outcome, meta):
    workbook = Workbook()
    summary = workbook.active
    summary.title = '汇总'
    summary.append(['项目', '内容'])
    for cell in summary[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for key, value in _summary_rows(outcome, meta):
        summary.append([key, value])
    summary.column_dimensions['A'].width = 24
    summary.column_dimensions['B'].width = 60
    summary.freeze_panes = 'A2'

    detail = workbook.create_sheet('媒资明细')
    _write_table(detail, ('序号', '轮次', '类型', '计划规格', '状态', '生成耗时(秒)',
                          '同步耗时(秒)', '待导入数', '错误'),
                 _media_rows(outcome),
                 widths=(6, 6, 8, 26, 8, 14, 14, 12, 60))
    for row in detail.iter_rows(min_row=2, max_row=detail.max_row):
        row[4].fill = PASSED_FILL if row[4].value == '通过' else FAILED_FILL

    videos = workbook.create_sheet('导入视频')
    _write_table(videos, ('批次', '轮次', '文件名', '大小(MB)', '宽度', '高度',
                          '时长(秒)', '帧率', '路径'),
                 _video_rows(outcome),
                 widths=(6, 6, 32, 12, 8, 8, 10, 8, 80))

    batches = workbook.create_sheet('导入批次')
    _write_table(batches, ('批次', '轮次', '实际数量', '计划数量', '图片', '视频',
                           '耗时(秒)', '媒资库增量', '校验', '文件数'),
                 _batch_rows(outcome),
                 widths=(6, 6, 10, 10, 8, 8, 10, 24, 16, 8))

    failures = workbook.create_sheet('失败明细')
    _write_table(failures, ('序号', '轮次', '类型', '计划规格', '错误'),
                 [(index, item.get('round'),
                   '视频' if item.get('kind') == 'video' else '图片',
                   item.get('label'), item.get('error', ''))
                  for index, item in enumerate(outcome.media, 1)
                  if item.get('status') != 'Passed'],
                 widths=(6, 6, 8, 26, 80))

    workbook.save(Path(path))
    return Path(path)
