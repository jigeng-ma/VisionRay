import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]


def load_gui():
    spec = importlib.util.spec_from_file_location('stress_gui', HERE / '媒资导入压测.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_specs_accepts_video_and_image_tokens():
    gui = load_gui()
    args = type('Args', (), {'all_specs': False,
                             'specs': '1920x1080@60fps:30s,image:Default'})()
    specs = gui.parse_specs(args)
    assert [(spec.kind, spec.label) for spec in specs] == [
        ('video', '1920×1080 · 60fps · 30秒'), ('image', '默认照片')]


def test_parse_specs_rejects_unknown_token():
    gui = load_gui()
    args = type('Args', (), {'all_specs': False, 'specs': '4k'})()
    with pytest.raises(ValueError, match='无法识别规格'):
        gui.parse_specs(args)


def test_gui_builds_with_default_selection(tmp_path):
    tk = pytest.importorskip('tkinter')
    try:
        probe = tk.Tk()
        probe.destroy()
    except tk.TclError:
        pytest.skip('当前环境没有图形界面')
    gui = load_gui()
    app = gui.StressApp(tmp_path)
    try:
        app.update()
        specs = app.selected_specs()
        assert len(specs) == 4
        assert [spec.kind for spec in specs] == ['video', 'video', 'video', 'image']
        assert '计划：4 个媒资' in app.plan_info.get()
        assert '1 次导入' in app.plan_info.get()
        assert app.rounds_value() == 1
        assert app.glasses_name.get() == ''
    finally:
        app.destroy()
