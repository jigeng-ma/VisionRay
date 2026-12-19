import json
from pathlib import Path

import pytest

from stress_plan import build_plan, plan_totals
from stress_session import build_context, run_folder, run_simulated
from stress_specs import image_spec, video_spec

ROOT = Path(__file__).resolve().parents[3]
SPECS = [video_spec(1920, 1080, 30, 30), image_spec('Default')]


def meta_for(specs, rounds=1, policy='per_round'):
    steps = build_plan(specs, rounds, policy)
    return steps, {'mode': 'simulate', 'model': 'G7', 'phone': '',
                   'glasses_name': '未连接设备（模拟）', 'policy': policy,
                   'policy_label': '每遍历一遍导入一次', 'rounds': rounds,
                   'specs': [spec.to_dict() for spec in specs],
                   'plan': plan_totals(steps), 'verify_counts': True}


def test_simulated_run_writes_report(tmp_path):
    steps, meta = meta_for(SPECS, 2)
    folder = tmp_path / 'run'
    outcome = run_simulated(steps, meta, folder)
    assert outcome.status == 'COMPLETED'
    for name in ('summary.json', 'events.jsonl', 'report.html', 'report.xlsx'):
        assert (folder / name).is_file()
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
    assert summary['meta']['mode'] == 'simulate'
    assert summary['outcome']['totals']['media_imported'] == 4
    assert len((folder / 'events.jsonl').read_text(encoding='utf-8').splitlines()) >= 6
    html = (folder / 'report.html').read_text(encoding='utf-8')
    assert 'G7 媒资导入压测报告' in html
    assert '每遍历一遍导入一次' in html
    assert '已核对媒资库' in html
    from openpyxl import load_workbook
    workbook = load_workbook(folder / 'report.xlsx')
    assert workbook.sheetnames == ['汇总', '媒资明细', '导入视频', '导入批次', '失败明细']
    assert workbook['导入视频'].max_row >= 2
    summary = {row[0].value: row[1].value for row in workbook['汇总'].iter_rows(min_row=2)}
    assert summary['生成成功'] == 4
    assert summary['导入批次'] == 2


def test_simulation_honors_verify_counts_flag(tmp_path):
    steps, meta = meta_for(SPECS, 1)
    meta['verify_counts'] = False
    folder = tmp_path / 'run'
    outcome = run_simulated(steps, meta, folder)
    assert outcome.status == 'COMPLETED'
    assert outcome.batches[0]['verified'] is None
    assert '未校验' in (folder / 'report.html').read_text(encoding='utf-8')


def test_run_folder_is_unique(tmp_path):
    first = run_folder(tmp_path)
    second = run_folder(tmp_path)
    assert first.is_dir() and second.is_dir()
    assert first != second


def test_device_setup_failure_writes_report_and_events(tmp_path, monkeypatch):
    import studio.android
    import studio.locale
    import studio.service
    from stress_session import run_device

    class BrokenAndroid:
        def __init__(self, context):
            self.context = context
            self.driver = None

        def connect(self):
            raise RuntimeError('无法连接手机')

        def close(self):
            pass

    monkeypatch.setattr(studio.service, 'status', lambda: True)
    monkeypatch.setattr(studio.android, 'Android', BrokenAndroid)
    monkeypatch.setattr(studio.locale, 'ensure_system_english',
                        lambda adb, phone, emit: None)
    import stress_session
    monkeypatch.setattr(stress_session, 'ensure_app_english', lambda *_: False)
    steps, meta = meta_for(SPECS, 1)
    meta['mode'] = 'device'
    folder = tmp_path / 'run'
    outcome = run_device(ROOT, 'phone-serial', 'DPVR G7_3EB4', steps, meta, folder,
                         emit=lambda kind, detail: None)
    assert outcome.status == 'FAILED'
    assert '无法连接手机' in outcome.failure['message']
    assert any(event['kind'] == 'error' for event in outcome.events)
    assert (folder / 'report.html').is_file()
    assert (folder / 'evidence').is_dir()


def test_prepare_failure_captures_setup_screenshot(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import studio.android
    import studio.locale
    import studio.preconditions
    import studio.service
    from stress_session import run_device

    instances = []

    class ConnectedAndroid:
        def __init__(self, context):
            self.context = context
            self.driver = Mock()
            self.captured = []
            instances.append(self)

        def connect(self):
            return self

        def capture(self, label):
            self.captured.append(label)

        def close(self):
            pass

    monkeypatch.setattr(studio.service, 'status', lambda: True)
    monkeypatch.setattr(studio.android, 'Android', ConnectedAndroid)
    monkeypatch.setattr(studio.locale, 'ensure_system_english',
                        lambda adb, phone, emit: None)
    import stress_session
    monkeypatch.setattr(stress_session, 'ensure_app_english', lambda *_: False)

    def broken_prepare(android):
        raise RuntimeError('登录或绑定准备失败')

    monkeypatch.setattr(studio.preconditions, 'prepare_business', broken_prepare)
    steps, meta = meta_for(SPECS, 1)
    meta['mode'] = 'device'
    folder = tmp_path / 'run'
    outcome = run_device(ROOT, 'phone-serial', 'DPVR G7_3EB4', steps, meta, folder,
                         emit=lambda kind, detail: None)
    assert outcome.status == 'FAILED'
    assert '登录或绑定准备失败' in outcome.failure['message']
    assert instances[0].captured == ['stress-failure-setup']
    assert (folder / 'report.html').is_file()


def test_device_missing_configs_reports_clear_error(tmp_path):
    from stress_session import run_device

    steps, meta = meta_for(SPECS, 1)
    meta['mode'] = 'device'
    folder = tmp_path / 'run'
    outcome = run_device(tmp_path, 'phone-serial', 'DPVR G7_3EB4', steps, meta, folder,
                         emit=lambda kind, detail: None)
    assert outcome.status == 'FAILED'
    assert 'auth_private.json' in outcome.failure['message']
    assert '环境配置.cmd' in outcome.failure['message']
    assert (folder / 'report.html').is_file()


def test_build_context_uses_g7_catalog():
    context = build_context(ROOT, 'phone-serial', 'DPVR G7_3EB4')
    assert context['phone'] == 'phone-serial'
    assert context['config']['package'] == 'com.dpvr.android.app.Occident'
    assert context['config']['pairing']['skip_tutorial'] is True


def test_build_context_rejects_wrong_glasses_name():
    with pytest.raises(ValueError, match='G7'):
        build_context(ROOT, 'phone-serial', 'DPVR G5-0791')
