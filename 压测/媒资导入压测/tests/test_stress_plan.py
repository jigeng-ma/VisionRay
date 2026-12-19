import pytest

from stress_plan import build_plan, describe_plan, plan_totals
from stress_specs import (DEFAULT_IMAGE_SPECS, DEFAULT_VIDEO_SPECS, IMAGE, VIDEO,
                          image_spec, video_spec)

SPECS = [video_spec(1920, 1080, 30, 30), video_spec(2560, 1920, 30, 60),
         image_spec('Default')]


def test_default_catalog_matches_g7_variants():
    from cases.g_series.test_g7 import VIDEO_VARIANTS
    assert [(spec.width, spec.height, spec.fps, spec.duration)
            for spec in DEFAULT_VIDEO_SPECS] == list(VIDEO_VARIANTS)
    assert [spec.label for spec in DEFAULT_IMAGE_SPECS] == ['默认照片']
    assert all(spec.kind == VIDEO for spec in DEFAULT_VIDEO_SPECS)
    assert all(spec.kind == IMAGE for spec in DEFAULT_IMAGE_SPECS)


def test_per_round_imports_after_each_traversal():
    steps = build_plan(SPECS, 2, 'per_round')
    assert [step.action for step in steps] == [
        'generate', 'generate', 'generate', 'import',
        'generate', 'generate', 'generate', 'import']
    assert [step.expected_pending for step in steps] == [1, 2, 3, 3, 1, 2, 3, 3]
    assert [len(step.batch) for step in steps if step.action == 'import'] == [3, 3]
    assert [step.round for step in steps if step.action == 'import'] == [1, 2]


def test_per_media_imports_after_each_new_media():
    steps = build_plan(SPECS, 2, 'per_media')
    assert len(steps) == 12
    actions = [step.action for step in steps]
    assert actions == ['generate', 'import'] * 6
    imports = [step for step in steps if step.action == 'import']
    assert [len(step.batch) for step in imports] == [1] * 6
    assert [step.expected_pending for step in imports] == [1] * 6


def test_after_all_imports_once_at_the_end():
    steps = build_plan(SPECS, 2, 'after_all')
    imports = [step for step in steps if step.action == 'import']
    assert len(imports) == 1
    assert len(imports[0].batch) == 6
    assert imports[0].round == 2
    assert imports[0].expected_pending == 6
    assert steps[-1].action == 'import'


def test_totals_count_specs_and_video_seconds():
    totals = plan_totals(build_plan(SPECS, 2, 'per_round'))
    assert totals == {'media': 6, 'image': 2, 'video': 4, 'video_seconds': 180,
                      'imports': 2, 'largest_batch': 3}


def test_describe_plan_mentions_media_and_imports():
    text = describe_plan(build_plan(SPECS, 1, 'after_all'))
    assert '共 3 个媒资' in text
    assert '1 次导入' in text


@pytest.mark.parametrize('specs,rounds,policy', [
    ([], 1, 'per_round'),
    (SPECS, 0, 'per_round'),
    (SPECS, 1000, 'per_round'),
    (SPECS, True, 'per_round'),
    (SPECS, 1, 'unknown'),
])
def test_invalid_plan_is_rejected(specs, rounds, policy):
    with pytest.raises(ValueError):
        build_plan(specs, rounds, policy)


def test_invalid_video_spec_is_rejected():
    with pytest.raises(ValueError, match='时长'):
        video_spec(1920, 1080, 30, 721)
    with pytest.raises(ValueError, match='分辨率'):
        video_spec(0, 1080, 30, 30)
    with pytest.raises(ValueError, match='图片规格'):
        image_spec('Forward')
