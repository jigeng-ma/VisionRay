"""G7 真机设备适配：复用工作台已有的拍摄、设置和相册页面动作。"""
from studio.ble_commands import BleMediaCommands
from studio.errors import TestBlocked
from studio.gallery import GalleryPage
from studio.g7 import G7Page

from stress_specs import IMAGE, VIDEO


class G7MediaDevice:
    def __init__(self, android):
        self.a = android
        self.package = android.context['config']['package']
        self.gallery = GalleryPage(android)
        self.g7 = G7Page(android)
        self.media = BleMediaCommands(android)

    def prepare(self):
        """确认没有正在进行的导入，并返回当前待导入数量。"""
        self.gallery.open_home()
        titles = [element.text.strip() for element in self.gallery.all('status_title_tv')]
        if any('importing' in title.lower() for title in titles):
            raise TestBlocked('上一轮媒资导入仍在进行：' + ' | '.join(titles))
        return self.gallery.pending_count_or_zero('home')

    def generate(self, spec):
        if spec.kind == VIDEO:
            # 先切到目标分辨率/帧率/时长，再录像；录像前命令页还会读回时长。
            self.g7.set_video(spec.width, spec.height, spec.fps, spec.duration)
            self.media.record_video(duration=spec.duration)
            return
        if spec.kind == IMAGE:
            # G7 拍摄设置只有 Photo Watermark，没有图片分辨率或方向选项。
            self.media.take_photo()
            return
        raise ValueError(f'未知媒资类型：{spec.kind}')

    def pending(self):
        return self.gallery.pending_count_or_zero('home')

    def media_snapshot(self):
        """读取 APP 已导入媒资的数据库行，用于导入前后差集和 Excel 明细。"""
        try:
            rows = self.gallery._media_query(
                'select id, file_type, file_name, file_size, video_duration, '
                'width, height, path from file_metadata')
        except TestBlocked as error:
            self.a.log('stress-media-snapshot-unavailable', str(error))
            return None
        return {row[0]: {'id': row[0], 'kind': row[1], 'name': row[2], 'bytes': row[3],
                         'duration_ms': row[4], 'width': row[5], 'height': row[6],
                         'path': row[7]} for row in rows}

    def describe_media(self, row):
        detail = dict(row)
        if row.get('kind') == 'video' and (not row.get('width') or not row.get('height')):
            try:
                metadata = self.g7.metadata(row['path'])
            except Exception as error:
                self.a.log('stress-video-metadata-failed',
                           {'file': row.get('name'), 'error': str(error)})
                return detail
            detail.update(width=metadata['width'], height=metadata['height'],
                          seconds=metadata['seconds'], bytes=metadata['bytes'],
                          fps=metadata['fps'])
        return detail

    def wait_pending(self, expected, timeout):
        return self.a.assert_wait(lambda: self.gallery.pending_count_or_zero('home'),
                                  expected, f'待导入媒资数量 {expected}', timeout)

    def import_pending(self, timeout):
        return self.gallery.import_from('home', timeout=timeout)

    def counts(self):
        # 直接读数据库，不额外切换页面；只把数据库不可读当作校验降级，
        # 其他页面或设备错误继续向上抛出。
        try:
            counts = self.gallery._media_counts_from_database()
        except TestBlocked as error:
            self.a.log('stress-db-unavailable', str(error))
            return None
        return {'image': counts['image'], 'video': counts['video']}

    def capture(self, label):
        self.a.capture(label)
