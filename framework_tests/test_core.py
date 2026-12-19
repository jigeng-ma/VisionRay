import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import re
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape
from studio.workbook import Mapping, inspect, export, automation_count
from studio.config import merge
from studio.runner import execute, RunLock, ordered_plan, pairing_result
from studio.ui import summarize_selected
from studio.service import android_sdk


def fixture(path, sheets):
    """小型工作簿测试夹具，不涉及用户模板改写。"""
    with ZipFile(path, 'w', ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' + ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets)+1)) + '</Types>')
        z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' + ''.join(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>' for i, name in enumerate(sheets, 1)) + '</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets)+1)) + '</Relationships>')
        for i, (name, rows) in enumerate(sheets.items(), 1):
            xml = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            for n, values in enumerate(rows, 1):
                xml += f'<row r="{n}">' + ''.join(f'<c r="{col}{n}" t="inlineStr"><is><t>{escape(text)}</t></is></c>' for col, text in values.items()) + '</row>'
            z.writestr(f'xl/worksheets/sheet{i}.xml', xml + '</sheetData></worksheet>')
        z.writestr('custom/preserved.bin', b'unchanged-object')


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / 'input.xlsx'
        self.rows = [{'A': '用例编号', 'F': '用例标题', 'M': '实际结果'}, {'A': '001', 'F': '测试', 'M': 'Passed'}]

    def test_header_rows_duplicates_and_id_only(self):
        fixture(self.file, {'模块': self.rows + [{'A': '001', 'F': '重复'}, {'A': '999'}], '第二行表头': [{'A': '说明'}] + self.rows, '空表': []})
        data = inspect(self.file, Mapping())
        self.assertEqual(data['第二行表头']['header'], 2)
        self.assertEqual(data['模块']['cases'][0]['id'], '001')
        self.assertEqual(len(data['模块']['warnings']), 1)
        self.assertEqual(data['模块']['ignored_id_only'], 1)
        self.assertEqual(data['空表']['cases'], [])

    def test_automation_count_uses_workbook_ids(self):
        fixture(self.file, {'G7': [
            {'A': '用例编号', 'B': '自动化编号', 'F': '用例标题', 'M': '实际结果'},
            {'A': 'Cam_011', 'B': 'VisionRay_0154', 'F': '录制'},
            {'A': 'Cam_012', 'F': '尚未编号'},
            {'A': 'Cam_013', 'B': '错误编号', 'F': '无效编号'},
        ]})
        module = inspect(self.file, Mapping())['G7']
        self.assertEqual([case['automation_id'] for case in module['cases']],
                         ['VisionRay_0154', '', '错误编号'])
        self.assertEqual(automation_count(module), 1)

    @patch('studio.service.environment', return_value=None)
    @patch('studio.service.shutil.which', return_value=None)
    def test_project_local_android_sdk_is_found(self, *_):
        adb = self.root / '.tools' / 'android-sdk' / 'platform-tools' / 'adb.exe'
        adb.parent.mkdir(parents=True)
        adb.touch()
        self.assertEqual(android_sdk(self.root), str(adb.parent.parent.resolve()))

    def test_export_includes_ota_downgrade_warning_in_passed_result(self):
        fixture(self.file, {'模块': self.rows})
        detail = '降级已达到目标。备注：APP 提示失败，后台任务配置是否异常待人工核对。'
        target = self.root / 'ota-result.xlsx'
        export(self.file, target, Mapping(), [
            {'sheet': '模块', 'id': self.rows[1]['A'], 'status': 'PASS', 'detail': detail}])
        with ZipFile(target) as z:
            xml = z.read('xl/worksheets/sheet1.xml').decode()
            self.assertIn('Passed\n' + detail, xml)

    def test_export_matches_ids_preserves_source_and_clears_unselected(self):
        fixture(self.file, {'模块': self.rows + [{'A': '002', 'F': '另一条', 'M': 'Failed'}], '未选': self.rows})
        original = self.file.read_bytes()
        target = self.root / 'result.xlsx'
        export(self.file, target, Mapping(), [{'sheet': '模块', 'id': '002', 'status': 'PASS'}])
        self.assertEqual(original, self.file.read_bytes())
        with ZipFile(target) as z:
            self.assertIn('Passed', z.read('xl/worksheets/sheet1.xml').decode())
            self.assertNotIn('Passed', z.read('xl/worksheets/sheet2.xml').decode())
            self.assertEqual(z.read('custom/preserved.bin'), b'unchanged-object')
        with self.assertRaises(ValueError):
            export(self.file, target, Mapping(), [])
        with self.assertRaises(ValueError):
            export(self.file, self.root/'bad.xlsx', Mapping(result_col='A'), [])

    def test_result_column_is_detected_per_sheet(self):
        fixture(self.file, {
            '模块': [{'A': '用例编号', 'F': '用例标题', 'M': '实际结果'}, {'A': '001', 'F': '测试'}],
            '会议纪要': [{'A': '用例编号', 'F': '用例标题', 'L': '实际结果', 'M': '备注'},
                         {'A': '002', 'F': '会议'}],
            '别名': [{'A': '用例编号', 'F': '用例标题', 'K': '测试结果'}, {'A': '004', 'F': '别'}],
            '无结果表头': [{'A': '用例编号', 'F': '用例标题'}, {'A': '003', 'F': '兜底'}],
        })
        data = inspect(self.file, Mapping(result_col='L'))
        self.assertEqual(data['模块']['result_col'], 'M')
        self.assertEqual(data['会议纪要']['result_col'], 'L')
        self.assertEqual(data['别名']['result_col'], 'K')
        self.assertEqual(data['无结果表头']['result_col'], 'L')

    def test_result_column_same_as_id_column_is_rejected(self):
        fixture(self.file, {
            '模块': [{'A': '实际结果', 'F': '用例标题'}, {'A': '001', 'F': '测试'}],
        })
        with self.assertRaisesRegex(ValueError, '与编号列相同'):
            inspect(self.file, Mapping(header_row=1))

    def test_export_uses_each_sheet_result_column(self):
        fixture(self.file, {
            '模块': [{'A': '用例编号', 'F': '用例标题', 'M': '实际结果'},
                     {'A': '001', 'F': '测试', 'M': '旧值'}],
            '会议纪要': [{'A': '用例编号', 'F': '用例标题', 'L': '实际结果', 'M': '备注'},
                         {'A': '002', 'F': '会议', 'L': '旧值', 'M': '保留备注'}],
            '无结果表头': [{'A': '用例编号', 'F': '用例标题'}, {'A': '003', 'F': '兜底'}],
        })
        target = self.root / 'result.xlsx'
        export(self.file, target, Mapping(), [
            {'sheet': '模块', 'id': '001', 'status': 'PASS'},
            {'sheet': '会议纪要', 'id': '002', 'status': 'FAIL'},
            {'sheet': '无结果表头', 'id': '003', 'status': 'PASS'},
        ])

        def cell(xml, address):
            match = re.search(r'<c r="' + address + r'"[^>]*?(?:/>|>.*?</c>)', xml, re.S)
            return match.group() if match else ''

        with ZipFile(target) as z:
            first = z.read('xl/worksheets/sheet1.xml').decode()
            second = z.read('xl/worksheets/sheet2.xml').decode()
            third = z.read('xl/worksheets/sheet3.xml').decode()
        self.assertIn('Passed', cell(first, 'M2'))
        self.assertIn('Failed', cell(second, 'L2'))
        self.assertIn('保留备注', cell(second, 'M2'))
        self.assertIn('Passed', cell(third, 'M2'))

    def test_merge_isolated_overrides(self):
        base = {'capabilities': {'photo': True, 'video': False}, 'values': [1]}
        result = merge(base, {'capabilities': {'video': True}, 'values': [2]})
        self.assertTrue(result['capabilities']['photo'])
        self.assertTrue(result['capabilities']['video'])
        self.assertFalse(base['capabilities']['video'])
        self.assertEqual(result['values'], [2])

    @patch('studio.pgyer.install')
    @patch('studio.pgyer.download', return_value=Path('fake.apk'))
    @patch('studio.pgyer.resolve_build', return_value='build')
    @patch('studio.runner.Adb')
    def test_selection_persistence_and_no_fabricated_pass(self, adb, *_):
        fixture(self.file, {'选择': self.rows, '未选择': self.rows})
        (self.root/'cases').mkdir()
        (self.root/'cases/registry.json').write_text('[]')
        adb.return_value.preflight.return_value = {}
        adb.return_value.shell.return_value = 'versionName=1.2.39-Occident-debug'
        context = {'phone': 'p', 'glasses': 'g', 'glasses_name': '测试眼镜', 'app_version': '1.2.39-Occident-debug', 'config': {'package': 'test.app', 'model': 'test'}}
        out = execute(self.root, self.file, Mapping(), ['选择'], context, threading.Event(), lambda *a: None)
        self.assertEqual(out['summary']['选择'], {'NOT_IMPLEMENTED': 1})
        self.assertEqual(out['summary']['未选择'], {'NOT_RUN': 1})
        folder = Path(out['folder'])
        self.assertTrue((folder/'results.sqlite').exists())
        self.assertTrue((folder/'results.xlsx').exists())
        second = execute(self.root, self.file, Mapping(), ['选择'], context, threading.Event(), lambda *a: None)
        self.assertNotEqual(out['folder'], second['folder'])
        with RunLock(self.root):
            with self.assertRaises(RuntimeError):
                with RunLock(self.root):
                    pass

    @patch('studio.pgyer.install')
    @patch('studio.pgyer.download', return_value=Path('fake.apk'))
    @patch('studio.pgyer.resolve_build', return_value='build')
    @patch('studio.runner.Adb')
    def test_stop_preserves_not_run(self, adb, *_):
        fixture(self.file, {'选择': self.rows})
        (self.root/'cases').mkdir()
        (self.root/'cases/registry.json').write_text('[]')
        adb.return_value.preflight.return_value = {}
        stop = threading.Event()
        stop.set()
        adb.return_value.shell.return_value = 'versionName=1.2.39-Occident-debug'
        context = {'phone': 'p', 'glasses': 'g', 'glasses_name': '测试', 'app_version': '1.2.39-Occident-debug', 'config': {'package': 'test.app', 'model': 'test'}}
        out = execute(self.root, self.file, Mapping(), ['选择'], context, stop, lambda *a: None)
        self.assertEqual(out['manifest']['state'], 'INTERRUPTED')
        self.assertEqual(out['summary']['选择'], {'NOT_RUN': 1})

    @patch('studio.pgyer.install')
    @patch('studio.pgyer.download', return_value=Path('fake.apk'))
    @patch('studio.pgyer.resolve_build', return_value='build')
    @patch('studio.runner.subprocess.Popen')
    @patch('studio.runner.Adb')
    def test_stop_terminates_current_case_and_persists_interrupted(self, adb, popen, *_):
        fixture(self.file, {'选择': self.rows + [{'A': '002', 'F': '后续用例'}]})
        (self.root/'cases').mkdir()
        (self.root/'cases/test_fake.py').write_text('def test_case(): pass')
        (self.root/'cases/registry.json').write_text(json.dumps([{'sheet':'选择','id':'001','automation_id':'VisionRay_0001','node':'cases/test_fake.py::test_case','diagnostic':True}]), encoding='utf-8')
        adb.return_value.preflight.return_value = {}
        adb.return_value.online.return_value = True
        popen.return_value.poll.side_effect = [None, 0]
        class StopDuringCase(threading.Event):
            def wait(self, timeout=None):
                self.set()
                return True
        adb.return_value.shell.return_value = 'versionName=1.2.39-Occident-debug'
        context = {'phone':'p','glasses':'g','glasses_name':'测试','app_version':'1.2.39-Occident-debug','config':{'package':'test.app','model':'test'}}
        out = execute(self.root, self.file, Mapping(), ['选择'], context, StopDuringCase(), lambda *a: None)
        popen.return_value.terminate.assert_called_once()
        self.assertEqual(out['summary']['选择'], {'INTERRUPTED':1,'NOT_RUN':1})
        self.assertTrue((Path(out['folder'])/'evidence'/'VisionRay_0001').is_dir())

    def test_execution_order_keeps_guide_begin_and_done_contiguous(self):
        cases = [{'sheet': 'G02_使用引导', 'id': 'UG_001', 'row': 2},
                 {'sheet': 'G02_使用引导', 'id': 'UG_002', 'row': 3},
                 {'sheet': 'G02_使用引导', 'id': 'UG_003', 'row': 4}]
        entries = {('G02_使用引导', 'UG_001'): {'execution_order': 10},
                   ('G02_使用引导', 'UG_003'): {'execution_order': 20},
                   ('G02_使用引导', 'UG_002'): {'execution_order': 30}}
        self.assertEqual([c['id'] for c in ordered_plan(cases, ['G02_使用引导'], entries)],
                         ['UG_001', 'UG_003', 'UG_002'])

    def test_selected_modules_follow_excel_sheet_order(self):
        fixture(self.file, {'G00_登录注册': self.rows, 'G01_配对': self.rows,
                            'G02_使用引导': self.rows})
        # 输入模拟 UI 集合的任意枚举顺序；执行器应按工作簿顺序恢复。
        modules = inspect(self.file, Mapping())
        selected = [name for name in modules if name in {'G02_使用引导', 'G00_登录注册'}]
        self.assertEqual(selected, ['G00_登录注册', 'G02_使用引导'])

    def test_changed_workbook_rejected(self):
        fixture(self.file, {'选择': self.rows})
        with self.assertRaisesRegex(ValueError, '已发生变化'):
            execute(self.root, self.file, Mapping(), ['选择'], {'input_sha256':'old'}, threading.Event(), lambda *a:None)

    def test_final_top_statistics_use_selected_summary(self):
        summary = {'已选': {'PASS': 1, 'FAIL': 2, 'NOT_IMPLEMENTED': 3, 'SKIPPED': 4},
                   '未选': {'NOT_RUN': 9}}
        counts = summarize_selected(summary, {'已选'})
        self.assertEqual(counts['PASS'], 1)
        self.assertEqual(counts['FAIL'], 2)
        self.assertEqual(counts['NOT_IMPLEMENTED'], 3)
        self.assertEqual(counts['SKIPPED'], 4)
        self.assertEqual(counts['NOT_RUN'], 0)

    def test_missing_pairing_target_is_execution_error(self):
        case_dir = self.root / 'evidence'
        case_dir.mkdir()
        steps = case_dir / 'steps.jsonl'
        self.assertEqual(pairing_result('SKIPPED', 'Skipped: APP 连续两次搜索不到目标眼镜 DPVR G6_2831',
                                        case_dir, 'DPVR G6_2831'),
                         ('ERROR', '搜索不到目标眼镜 DPVR G6_2831'))
        self.assertEqual(pairing_result('FAIL', 'WaitTimeout: 等待超时：搜索目标眼镜 DPVR G6_2831（45 秒）',
                                        case_dir, 'DPVR G6_2831'),
                         ('ERROR', '搜索不到目标眼镜 DPVR G6_2831'))
        steps.write_text('{"event":"search-started"}\n{"event":"pair-search-retry"}\n', encoding='utf-8')
        self.assertEqual(pairing_result('ERROR', '用例超时（90 秒）。', case_dir, 'DPVR G6_2831'),
                         ('ERROR', '搜索不到目标眼镜 DPVR G6_2831'))
        steps.write_text('{"event":"search-started"}\n{"event":"target-found"}\n', encoding='utf-8')
        self.assertEqual(pairing_result('ERROR', '用例超时（90 秒）。', case_dir, 'DPVR G6_2831'),
                         ('ERROR', '用例超时（90 秒）。'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
