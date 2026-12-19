"""无设备模拟设备：按真实语义维护待导入数量、媒资库和文件元数据。

用于在没有手机和眼镜时验证规格遍历、导入时机、失败继续和报告，不访问 Appium。
"""
import time

from stress_specs import IMAGE


class SimulatedDevice:
    def __init__(self, *, media_seconds=0.15, import_seconds=0.25):
        self.media_seconds = media_seconds
        self.import_seconds = import_seconds
        self.pending_count = 0
        self.counts_by_kind = {'image': 0, 'video': 0}
        self.generated = []
        self.files = {}
        self.next_id = 1

    def prepare(self):
        return self.pending_count

    def pending(self):
        return self.pending_count

    def generate(self, spec):
        time.sleep(self.media_seconds)
        self.pending_count += 1
        self.generated.append(spec)

    def wait_pending(self, expected, timeout):
        deadline = time.monotonic() + min(timeout, 30)
        while time.monotonic() < deadline:
            if self.pending_count == expected:
                return self.pending_count
            time.sleep(0.02)
        raise AssertionError(f'模拟等待超时：待导入媒资 {self.pending_count}，期望 {expected}。')

    def import_pending(self, timeout):
        if not self.pending_count:
            raise AssertionError('模拟导入失败：没有待导入媒资。')
        size = self.pending_count
        time.sleep(self.import_seconds)
        for spec in self.generated[-size:]:
            self.counts_by_kind[spec.kind] = self.counts_by_kind.get(spec.kind, 0) + 1
            identifier = self.next_id
            self.next_id += 1
            suffix = 'MP4' if spec.kind != IMAGE else 'JPG'
            if spec.kind == IMAGE:
                row = {'id': identifier, 'kind': 'image',
                       'name': f'IMAG{identifier:04d}.{suffix}', 'bytes': 2_000_000,
                       'duration_ms': None, 'width': 4000, 'height': 3000,
                       'path': f'/simulated/IMAG{identifier:04d}.{suffix}'}
            else:
                row = {'id': identifier, 'kind': 'video',
                       'name': f'IMAG{identifier:04d}.{suffix}',
                       'bytes': spec.width * spec.height * spec.duration // 2,
                       'duration_ms': spec.duration * 1000, 'width': spec.width,
                       'height': spec.height, 'fps': spec.fps,
                       'seconds': spec.duration,
                       'path': f'/simulated/IMAG{identifier:04d}.{suffix}'}
            self.files[identifier] = row
        self.pending_count = 0
        return size

    def counts(self):
        return dict(self.counts_by_kind)

    def media_snapshot(self):
        return {key: dict(value) for key, value in self.files.items()}

    def describe_media(self, row):
        return dict(row)

    def capture(self, label):
        pass
