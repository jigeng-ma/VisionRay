import threading

import pytest

from studio.errors import WaitTimeout
from stress_plan import build_plan
from stress_runner import Runner, import_timeout
from stress_specs import image_spec, video_spec


class FakeDevice:
    def __init__(self, *, pending=0, counts_available=True):
        self.pending_count = pending
        self.media_counts = {'image': 0, 'video': 0}
        self.generated = []
        self.captured = []
        self.counts_available = counts_available
        self.files = {}
        self.next_id = 1

    def prepare(self):
        return self.pending_count

    def pending(self):
        return self.pending_count

    def generate(self, spec):
        self.generated.append(spec)
        self.pending_count += 1

    def wait_pending(self, expected, timeout):
        assert self.pending_count == expected, (self.pending_count, expected)
        return self.pending_count

    def import_pending(self, timeout):
        size = self.pending_count
        for spec in self.generated[-size:]:
            self.media_counts[spec.kind] += 1
            identifier = self.next_id
            self.next_id += 1
            self.files[identifier] = {
                'id': identifier, 'kind': spec.kind, 'name': f'IMAG{identifier:04d}',
                'bytes': 1024, 'duration_ms': spec.duration * 1000 if spec.duration else None,
                'width': spec.width, 'height': spec.height,
                'path': f'/fake/{identifier}'}
        self.pending_count = 0
        return size

    def counts(self):
        if not self.counts_available:
            raise AssertionError('本用例不应读取媒资库')
        return dict(self.media_counts)

    def media_snapshot(self):
        return {key: dict(value) for key, value in self.files.items()}

    def describe_media(self, row):
        return dict(row)

    def capture(self, label):
        self.captured.append(label)


class MiscountDevice(FakeDevice):
    def import_pending(self, timeout):
        size = self.pending_count
        self.pending_count = 0
        return size


class FailingDevice(FakeDevice):
    def generate(self, spec):
        raise AssertionError('模拟拍摄失败')


SPECS = [video_spec(1920, 1080, 30, 30), image_spec('Default')]


def run(steps, device, **kwargs):
    return Runner(device, **kwargs).run(steps, {'mode': 'test'})


def test_per_round_run_imports_and_verifies_counts():
    device = FakeDevice()
    outcome = run(build_plan(SPECS, 2, 'per_round'), device)
    assert outcome.status == 'COMPLETED'
    assert outcome.totals['media_generated'] == 4
    assert outcome.totals['media_failed'] == 0
    assert outcome.totals['media_imported'] == 4
    assert outcome.totals['batches'] == 2
    assert [batch['size'] for batch in outcome.batches] == [2, 2]
    assert [batch['verified'] for batch in outcome.batches] == [True, True]
    assert [batch['delta'] for batch in outcome.batches] == [
        {'image': 1, 'video': 1}, {'image': 1, 'video': 1}]
    assert device.media_counts == {'image': 2, 'video': 2}
    assert device.pending_count == 0
    assert len(outcome.files) == 4
    assert outcome.files[0]['name'] == 'IMAG0001'
    kinds = [event['kind'] for event in outcome.events]
    assert kinds.count('media') == 4
    assert kinds.count('batch') == 2
    assert outcome.failure is None


def test_after_all_run_uses_single_large_batch():
    device = FakeDevice()
    outcome = run(build_plan(SPECS, 3, 'after_all'), device)
    assert outcome.status == 'COMPLETED'
    assert [batch['size'] for batch in outcome.batches] == [6]
    assert outcome.batches[0]['image'] == 3
    assert outcome.batches[0]['video'] == 3


def test_per_media_run_imports_after_every_media():
    device = FakeDevice()
    outcome = run(build_plan(SPECS, 2, 'per_media'), device)
    assert [batch['size'] for batch in outcome.batches] == [1, 1, 1, 1]
    assert outcome.totals['media_imported'] == 4


def test_existing_pending_media_blocks_start():
    device = FakeDevice(pending=2)
    outcome = run(build_plan(SPECS, 1, 'per_round'), device)
    assert outcome.status == 'FAILED'
    assert '2 个待导入媒资' in outcome.failure['message']
    assert outcome.media == []


def test_import_count_mismatch_warns_and_continues():
    device = MiscountDevice()
    outcome = run(build_plan(SPECS, 1, 'per_round'), device)
    assert outcome.status == 'COMPLETED'
    assert outcome.batches[0]['verified'] is False
    assert any('增量与计划不符' in warning for warning in outcome.warnings)


def test_one_media_missing_records_failed_and_continues():
    class OneFailure(FakeDevice):
        def generate(self, spec):
            if spec.kind == 'video':
                raise AssertionError('视频没有出现在待导入列表')
            super().generate(spec)

    device = OneFailure()
    outcome = run(build_plan(SPECS, 1, 'per_round'), device)
    assert outcome.status == 'PARTIAL'
    assert outcome.totals['media_generated'] == 1
    assert outcome.totals['media_failed'] == 1
    assert [item['status'] for item in outcome.media] == ['Failed', 'Passed']
    assert '视频没有出现在待导入列表' in outcome.media[0]['error']
    assert [batch['size'] for batch in outcome.batches] == [1]
    assert [event['kind'] for event in outcome.events].count('media_failed') == 1


def test_wait_timeout_records_failed_and_continues():
    class SlowVideo(FakeDevice):
        def generate(self, spec):
            if spec.kind == 'video':
                # 录制动作执行了，但待导入列表没有新增。
                self.generated.append(spec)
                return
            super().generate(spec)

        def wait_pending(self, expected, timeout):
            if self.generated and self.generated[-1].kind == 'video':
                raise WaitTimeout('待导入媒资数量未增加')
            return super().wait_pending(expected, timeout)

    outcome = run(build_plan(SPECS, 1, 'per_round'), SlowVideo())
    assert outcome.status == 'PARTIAL'
    assert [item['status'] for item in outcome.media] == ['Failed', 'Passed']
    assert outcome.totals['media_failed'] == 1
    assert [batch['size'] for batch in outcome.batches] == [1]


def test_all_specs_missing_skips_import_and_completes_partial():
    device = FailingDevice()
    outcome = run(build_plan(SPECS, 1, 'per_round'), device)
    assert outcome.status == 'PARTIAL'
    assert outcome.totals['media_failed'] == 2
    assert outcome.batches == []
    assert outcome.warnings == []


def test_verify_counts_disabled_skips_database():
    device = FakeDevice(counts_available=False)
    outcome = run(build_plan(SPECS, 1, 'per_round'), device, verify_counts=False)
    assert outcome.status == 'COMPLETED'
    assert [batch['verified'] for batch in outcome.batches] == [None]


def test_missing_database_degrades_to_card_check():
    class NoDatabase(FakeDevice):
        def counts(self):
            return None

    outcome = run(build_plan(SPECS, 1, 'per_round'), NoDatabase())
    assert outcome.status == 'COMPLETED'
    assert outcome.batches[0]['verified'] is False
    assert any('媒资数据库' in warning for warning in outcome.warnings)


def test_database_disappearing_after_import_degrades_to_card_check():
    class Dropping(FakeDevice):
        def __init__(self):
            super().__init__()
            self.reads = 0

        def counts(self):
            self.reads += 1
            return dict(self.media_counts) if self.reads == 1 else None

    outcome = run(build_plan(SPECS, 1, 'per_round'), Dropping())
    assert outcome.status == 'COMPLETED'
    assert outcome.batches[0]['verified'] is False
    assert any('导入后无法再读取' in warning for warning in outcome.warnings)


def test_stop_before_start_reports_interrupted():
    stop = threading.Event()
    stop.set()
    device = FakeDevice()
    outcome = run(build_plan(SPECS, 1, 'per_round'), device, stop=stop)
    assert outcome.status == 'INTERRUPTED'
    assert outcome.media == []


def test_import_timeout_scales_with_video_duration():
    assert import_timeout([video_spec(1920, 1080, 30, 30)]) == 300
    assert import_timeout([video_spec(1920, 1080, 30, 720)]) == 1560
    assert import_timeout([video_spec(1920, 1080, 30, 720)] * 3) == 3600
