from pathlib import Path

import app_restart_stress as stress


def ui(title=None, battery=None, extra=''):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', '<hierarchy rotation="0">']
    if title:
        parts.append(f'<node resource-id="pkg:id/devices_title" text="{title}" />')
    if battery:
        parts.append(f'<node resource-id="pkg:id/tv_battery_percent" text="{battery}" />')
    if extra:
        parts.append(extra)
    parts.append('</hierarchy>')
    return ''.join(parts)


def test_connected_requires_title_and_battery():
    state = stress.parse_ui_state(ui('DPVR G7_CC2A', '87%'))
    assert state['state'] == 'connected'
    assert state['title'] == 'DPVR G7_CC2A'
    assert state['battery'] == '87%'
    assert state['percent'] == 87


def test_title_without_battery_is_connecting():
    state = stress.parse_ui_state(ui('DPVR G7_CC2A'))
    assert state['state'] == 'connecting'
    assert '电量' in state['reason']


def test_connecting_text_wins():
    state = stress.parse_ui_state(ui('DPVR G7_CC2A', '87%', '<node text="Connecting" />'))
    assert state['state'] == 'connecting'


def test_missing_title_is_disconnected():
    state = stress.parse_ui_state(ui())
    assert state['state'] == 'disconnected'


def test_broken_xml_reports_unknown():
    state = stress.parse_ui_state('<hierarchy><node></hierarchy>')
    assert state['state'] == 'unknown'
    assert '不完整' in state['reason']


def test_glasses_keyword_match():
    assert stress.glasses_match('DPVR G7_CC2A', [])
    assert stress.glasses_match('DPVR G7_CC2A', ['CC2A'])
    assert not stress.glasses_match('DPVR G7_CC2A', ['ABCD'])


def test_read_config_keeps_values(tmp_path, monkeypatch):
    config = tmp_path / 'config.txt'
    config.write_text('# x\nrounds=5\ndevice=ABC\nglasses=CC2A\n', encoding='utf-8')
    monkeypatch.setattr(stress, 'CONFIG', config)
    values = stress.read_config()
    assert values['rounds'] == '5'
    assert values['device'] == 'ABC'
    assert values['glasses'] == 'CC2A'


def test_summary_calculates_durations():
    records = [
        {'status': 'PASS', 'reconnect_ms': 1000},
        {'status': 'FAIL', 'reconnect_ms': None},
        {'status': 'PASS', 'reconnect_ms': 3000},
    ]
    manifest = stress.summary(records, {})
    assert manifest['pass'] == 2
    assert manifest['fail'] == 1
    assert manifest['min_ms'] == 1000
    assert manifest['max_ms'] == 3000
    assert manifest['avg_ms'] == 2000
