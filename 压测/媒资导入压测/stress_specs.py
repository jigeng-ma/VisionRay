"""G7 压测媒资规格。

视频规格对应 APP 拍摄设置里的 Video Specs（分辨率 + 帧率）和 Video Duration；
G7 的图片没有可设置的规格，只有默认照片。压测只按这两种规格生成媒资。
"""
from dataclasses import dataclass

VIDEO = 'video'
IMAGE = 'image'
KIND_LABELS = {VIDEO: '视频', IMAGE: '图片'}

# G7 的拍摄设置没有图片分辨率或方向选项，只有默认拍照。
IMAGE_VARIANTS = (('Default', '默认照片'),)
IMAGE_LABELS = dict(IMAGE_VARIANTS)

MAX_VIDEO_SECONDS = 720


@dataclass(frozen=True)
class MediaSpec:
    """一条压测媒资规格。视频带分辨率、帧率和时长，图片带拍摄方向。"""
    kind: str
    label: str
    orientation: str = ''
    width: int = 0
    height: int = 0
    fps: int = 0
    duration: int = 0

    def __post_init__(self):
        if self.kind == VIDEO:
            if not (self.width > 0 and self.height > 0 and self.fps > 0):
                raise ValueError(f'视频规格缺少有效分辨率或帧率：{self.label}')
            if not 0 < self.duration <= MAX_VIDEO_SECONDS:
                raise ValueError(f'视频时长必须大于 0 且不超过 {MAX_VIDEO_SECONDS} 秒：{self.label}')
        elif self.kind == IMAGE:
            if self.orientation not in IMAGE_LABELS:
                raise ValueError(f'图片规格无效：{self.orientation!r}')
        else:
            raise ValueError('规格类型仅支持 video 或 image。')

    @property
    def describe(self):
        return f'{KIND_LABELS[self.kind]} {self.label}'

    def to_dict(self):
        return {'kind': self.kind, 'label': self.label, 'orientation': self.orientation,
                'width': self.width, 'height': self.height, 'fps': self.fps,
                'duration': self.duration}


def video_spec(width, height, fps, duration):
    label = f'{width}×{height} · {fps}fps · {duration}秒'
    return MediaSpec(VIDEO, label, width=width, height=height, fps=fps, duration=duration)


def image_spec(orientation='Default'):
    if orientation not in IMAGE_LABELS:
        raise ValueError(f'图片规格无效：{orientation!r}；G7 仅支持默认照片。')
    return MediaSpec(IMAGE, IMAGE_LABELS[orientation], orientation=orientation)


# 与 cases/g_series/test_g7.py 的 VIDEO_VARIANTS 一致，是当前 APP 已实现的录像规格。
VIDEO_VARIANTS = (
    (3840, 2160, 30, 15), (3840, 2160, 30, 30),
    (3264, 2448, 30, 15), (3264, 2448, 30, 30),
    (2560, 1920, 30, 30), (2560, 1920, 30, 60), (2560, 1920, 30, 180),
    (1920, 1080, 60, 30), (1920, 1080, 60, 60), (1920, 1080, 60, 180),
    (1920, 1080, 60, 300), (1920, 1080, 60, 540), (1920, 1080, 60, 720),
    (1920, 1080, 30, 30), (1920, 1080, 30, 60), (1920, 1080, 30, 180),
    (1920, 1080, 30, 300), (1920, 1080, 30, 540), (1920, 1080, 30, 720),
    (1920, 2560, 30, 30), (1920, 2560, 30, 60), (1920, 2560, 30, 180),
    (1440, 2560, 30, 30), (1440, 2560, 30, 60), (1440, 2560, 30, 180),
)

DEFAULT_VIDEO_SPECS = tuple(video_spec(*variant) for variant in VIDEO_VARIANTS)
DEFAULT_IMAGE_SPECS = tuple(image_spec(orientation) for orientation, _ in IMAGE_VARIANTS)

# 首次打开时勾选的常用规格，兼顾耗时和规格覆盖。
DEFAULT_CHECKED_VIDEO = frozenset({
    video_spec(1920, 1080, 60, 30).label,
    video_spec(2560, 1920, 30, 30).label,
    video_spec(1920, 1080, 30, 30).label,
})
DEFAULT_CHECKED_IMAGE = frozenset({image_spec('Default').label})

