from unittest.mock import Mock

import pytest

from studio.errors import TestBlocked
from stress_device import G7MediaDevice
from stress_specs import image_spec, video_spec


def test_counts_reads_database_values():
    device = object.__new__(G7MediaDevice)
    device.gallery = Mock()
    device.a = Mock()
    device.gallery._media_counts_from_database.return_value = {
        'image': 2, 'video': 1, 'audio': 4}
    assert device.counts() == {'image': 2, 'video': 1}


def test_counts_returns_none_when_database_unreadable():
    device = object.__new__(G7MediaDevice)
    device.gallery = Mock()
    device.a = Mock()
    device.gallery._media_counts_from_database.side_effect = TestBlocked('无法读取 APP 媒资数据库：run-as')
    assert device.counts() is None
    device.a.log.assert_called_once()


def test_prepare_blocks_while_import_is_running():
    device = object.__new__(G7MediaDevice)
    device.gallery = Mock()
    device.gallery.all.return_value = [Mock(text='Importing 3 items')]
    with pytest.raises(TestBlocked, match='上一轮媒资导入仍在进行'):
        device.prepare()


def test_generate_video_sets_spec_and_records():
    device = object.__new__(G7MediaDevice)
    device.g7 = Mock()
    device.media = Mock()
    device.generate(video_spec(1920, 1080, 60, 30))
    device.g7.set_video.assert_called_once_with(1920, 1080, 60, 30)
    device.media.record_video.assert_called_once_with(duration=30)


def test_generate_image_takes_default_photo():
    device = object.__new__(G7MediaDevice)
    device.media = Mock()
    device.generate(image_spec('Default'))
    device.media.take_photo.assert_called_once_with()
