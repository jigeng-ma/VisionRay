"""执行压测计划，记录每个媒资和每批导入的耗时与校验结果。

单条媒资没有出现在待导入列表时记录为 Failed 并继续后续规格，不中断整轮压测。
设备对象需实现：prepare()、pending()、generate(spec)、wait_pending(expected, timeout)、
import_pending(timeout)、counts()、media_snapshot()、describe_media(row)、capture(label)。
"""
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime

from stress_specs import IMAGE, VIDEO


def _now():
    return datetime.now().isoformat(timespec='seconds')


def import_timeout(batch):
    """导入等待时间随批次里的视频总时长增长，12 分钟录像不会卡在固定 300 秒。"""
    seconds = sum(spec.duration for spec in batch if spec.kind == VIDEO)
    return min(3600, max(300, 120 + 2 * seconds))


@dataclass
class Outcome:
    status: str
    started: str
    meta: dict = field(default_factory=dict)
    finished: str = ''
    seconds: float = 0.0
    media: list = field(default_factory=list)
    batches: list = field(default_factory=list)
    files: list = field(default_factory=list)
    events: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    failure: dict = None
    totals: dict = field(default_factory=dict)

    def to_dict(self):
        return {'status': self.status, 'started': self.started, 'finished': self.finished,
                'seconds': self.seconds, 'media': self.media, 'batches': self.batches,
                'files': self.files, 'warnings': self.warnings,
                'failure': self.failure, 'totals': self.totals}


def failed_outcome(message, detail='', started=''):
    outcome = Outcome(status='FAILED', started=started or _now(), finished=_now(),
                      failure={'message': message, 'traceback': detail, 'step': None})
    outcome.totals = {'media_attempted': 0, 'media_generated': 0, 'media_failed': 0,
                      'media_imported': 0, 'files': 0, 'batches': 0,
                      'media_seconds': 0, 'import_seconds': 0, 'media_per_hour': 0}
    return outcome


class Runner:
    def __init__(self, device, *, emit=None, stop=None, verify_counts=True):
        self.device = device
        self.emit = emit
        self.stop = stop
        self.verify_counts = verify_counts
        self._outcome = None
        self._emit = None
        self._current_step = None
        self._batch_specs = []

    def stopped(self):
        return bool(self.stop is not None and self.stop.is_set())

    def run(self, steps, meta=None):
        steps = list(steps)
        outcome = Outcome(status='COMPLETED', started=_now(), meta=meta or {})
        self._outcome = outcome

        def emit(kind, detail):
            outcome.events.append({'at': _now(), 'kind': kind, 'detail': detail})
            if self.emit:
                self.emit(kind, detail)

        self._emit = emit
        start = time.monotonic()
        try:
            if self.stopped():
                outcome.status = 'INTERRUPTED'
            else:
                pending = self.device.prepare()
                if pending:
                    raise AssertionError(
                        f'开始压测前已有 {pending} 个待导入媒资，请先在 APP 中导入或清空后再开始。')
                for index, step in enumerate(steps, 1):
                    if self.stopped():
                        outcome.status = 'INTERRUPTED'
                        break
                    self._current_step = {'index': index, 'label': step.label}
                    emit('step', {'index': index, 'total': len(steps), 'label': step.label})
                    if step.action == 'generate':
                        self._generate(step)
                    else:
                        self._import(step)
        except Exception as exc:
            detail = traceback.format_exc()
            outcome.status = 'FAILED'
            outcome.failure = {'message': str(exc), 'traceback': detail, 'step': self._current_step}
            emit('error', {'message': str(exc), 'step': self._current_step})
            try:
                self.device.capture('stress-failure')
            except Exception as capture_error:
                emit('warning', {'message': f'失败截图未保存：{capture_error}'})
        finally:
            outcome.finished = _now()
            outcome.seconds = round(time.monotonic() - start, 2)
            if outcome.status == 'COMPLETED' and any(
                    item.get('status') == 'Failed' for item in outcome.media):
                outcome.status = 'PARTIAL'
            outcome.totals = self._totals(outcome)
        return outcome

    def _totals(self, outcome):
        passed = sum(1 for item in outcome.media if item.get('status') == 'Passed')
        failed = sum(1 for item in outcome.media if item.get('status') == 'Failed')
        imported = sum(batch['size'] for batch in outcome.batches)
        seconds = outcome.seconds
        return {
            'media_attempted': len(outcome.media),
            'media_generated': passed,
            'media_failed': failed,
            'media_imported': imported,
            'files': len(outcome.files),
            'batches': len(outcome.batches),
            'media_seconds': round(sum(item['seconds'] for item in outcome.media), 2),
            'import_seconds': round(sum(item['seconds'] for item in outcome.batches), 2),
            'media_per_hour': round(imported / seconds * 3600, 1) if seconds > 0 else 0,
        }

    def _warn(self, message):
        if message not in self._outcome.warnings:
            self._outcome.warnings.append(message)
        self._emit('warning', {'message': message})

    def _generate(self, step):
        spec = step.spec
        # 录制本身已经占用了时长；这里只等导入列表同步，避免长视频失败时再干等十几分钟。
        timeout = 300 if spec.kind == VIDEO else 180
        before = self.device.pending()
        started = time.monotonic()
        try:
            self.device.generate(spec)
            generated = time.monotonic() - started
            waiting = time.monotonic()
            pending = self.device.wait_pending(before + 1, timeout)
            synced = time.monotonic() - waiting
        except Exception as error:
            # 这条媒资没有出现在待导入列表：记录 Failed，继续后面的规格。
            elapsed = round(time.monotonic() - started, 2)
            record = {'round': step.round, 'kind': spec.kind, 'label': spec.label,
                      'status': 'Failed', 'error': str(error),
                      'seconds': elapsed, 'generate_seconds': elapsed,
                      'sync_seconds': 0.0, 'pending_before': before, 'pending': None}
            self._outcome.media.append(record)
            self._emit('media_failed', record)
            try:
                self.device.capture('media-missing')
            except Exception as capture_error:
                self._emit('warning', {'message': f'失败截图未保存：{capture_error}'})
            return
        if pending != before + 1:
            raise AssertionError(f'生成后待导入媒资数量 {pending}，与期望 {before + 1} 不符。')
        record = {'round': step.round, 'kind': spec.kind, 'label': spec.label,
                  'status': 'Passed', 'error': '',
                  'seconds': round(generated + synced, 2),
                  'generate_seconds': round(generated, 2), 'sync_seconds': round(synced, 2),
                  'pending_before': before, 'pending': pending}
        self._outcome.media.append(record)
        self._batch_specs.append(spec)
        self._emit('media', record)

    def _import(self, step):
        pending = self.device.pending()
        if not pending:
            self._emit('info', {'message': '本批没有成功生成的媒资，跳过导入。'})
            self._batch_specs = []
            return
        tracked = list(self._batch_specs)
        if pending != len(tracked):
            self._warn(f'本批实际待导入 {pending} 个，已记录成功 {len(tracked)} 个，'
                       '可能有媒资延迟出现；按实际数量导入。')
        timeout = import_timeout(step.batch)
        before_snapshot = self.device.media_snapshot()
        before_counts = self.device.counts() if self.verify_counts else None
        started = time.monotonic()
        card = self.device.import_pending(timeout)
        seconds = time.monotonic() - started
        after_snapshot = self.device.media_snapshot()
        new_files = []
        if before_snapshot is not None and after_snapshot is not None:
            for key, row in after_snapshot.items():
                if key not in before_snapshot:
                    detail = self.device.describe_media(row)
                    detail.update(batch=len(self._outcome.batches) + 1, round=step.round)
                    new_files.append(detail)
        if new_files:
            self._outcome.files.extend(new_files)
        verified = None
        expected = {'image': sum(1 for spec in tracked if spec.kind == IMAGE),
                    'video': sum(1 for spec in tracked if spec.kind == VIDEO)}
        if before_counts is not None:
            after_counts = self.device.counts()
            if after_counts is None:
                verified = False
                self._warn('导入后无法再读取 APP 媒资数据库，本批只核对待导入卡片。')
            elif pending == len(tracked):
                delta = {kind: after_counts[kind] - before_counts[kind]
                         for kind in ('image', 'video')}
                if delta != expected:
                    verified = False
                    self._warn(f'媒资库增量与计划不符：期望 {expected}，实际 {delta}；'
                               '本批已导入，继续后续步骤。')
                else:
                    verified = True
            else:
                total = ((after_counts['image'] + after_counts['video'])
                         - (before_counts['image'] + before_counts['video']))
                verified = False
                if total != pending:
                    self._warn(f'媒资库总数增量 {total} 与实际待导入 {pending} 不符。')
        elif self.verify_counts:
            verified = False
            self._warn('无法读取 APP 媒资数据库（需要可调试安装包），本批只核对待导入卡片。')
        if card != pending:
            self._warn(f'点击导入前卡片显示 {card}，实际待导入 {pending}。')
        record = {'round': step.round, 'size': pending, 'planned_size': len(tracked),
                  'seconds': round(seconds, 2), 'image': expected['image'],
                  'video': expected['video'], 'delta': None,
                  'card_count': card, 'verified': verified,
                  'files': len(new_files)}
        if before_counts is not None and after_counts is not None:
            record['delta'] = {kind: after_counts[kind] - before_counts[kind]
                               for kind in ('image', 'video')}
        self._outcome.batches.append(record)
        self._batch_specs = []
        self._emit('batch', record)
