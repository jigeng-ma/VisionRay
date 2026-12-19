"""压测计划：把勾选的规格、遍历次数和导入时机展开成逐步执行清单。

每个 generate 步骤只生成一个媒资；import 步骤导入当时全部待导入媒资。
expected_pending 记录该步骤完成后 APP 首页应显示的待导入数量，执行器据此逐步校验。
"""
from dataclasses import dataclass

from stress_specs import IMAGE, VIDEO, KIND_LABELS

POLICIES = ('per_round', 'per_media', 'after_all')
POLICY_LABELS = {
    'per_round': '每遍历一遍导入一次',
    'per_media': '每生成一个新媒资导入一次',
    'after_all': '全部完成后导入一次',
}
POLICY_HINTS = {
    'per_round': '每轮把当前选中的规格各生成一个，然后导入这一批。',
    'per_media': '每生成一个媒资立即导入，每次导入 1 个，批次最多但最能暴露单条导入问题。',
    'after_all': '所有轮次全部生成完再导入，单批媒资最多，最接近大批量导入场景。',
}

MAX_ROUNDS = 999


@dataclass(frozen=True)
class PlanStep:
    action: str                    # generate | import
    round: int
    spec: MediaSpec = None         # generate 步骤的规格
    batch: tuple = ()              # import 步骤要导入的媒资规格
    expected_pending: int = 0      # 本步骤完成后首页应显示的待导入数量

    @property
    def label(self):
        return describe_step(self)


def _import_step(round_index, buffer):
    return PlanStep('import', round_index, None, tuple(buffer), len(buffer))


def build_plan(specs, rounds, policy):
    """按导入时机展开计划。规格顺序就是遍历顺序。"""
    specs = list(specs)
    if not specs:
        raise ValueError('请至少勾选一个视频或图片规格。')
    if isinstance(rounds, bool) or not isinstance(rounds, int) or not 1 <= rounds <= MAX_ROUNDS:
        raise ValueError(f'遍历次数必须是 1 到 {MAX_ROUNDS} 之间的整数。')
    if policy not in POLICIES:
        raise ValueError(f'导入时机无效：{policy!r}。')

    steps = []
    buffer = []
    pending = 0
    for round_index in range(1, rounds + 1):
        for spec in specs:
            pending += 1
            steps.append(PlanStep('generate', round_index, spec, (), pending))
            buffer.append(spec)
            if policy == 'per_media':
                steps.append(_import_step(round_index, buffer))
                buffer, pending = [], 0
        if policy == 'per_round' and buffer:
            steps.append(_import_step(round_index, buffer))
            buffer, pending = [], 0
    if policy == 'after_all' and buffer:
        steps.append(_import_step(rounds, buffer))
    return steps


def plan_totals(steps):
    """计划覆盖的媒资数量、导入批次和视频时长。"""
    media = [step for step in steps if step.action == 'generate']
    imports = [step for step in steps if step.action == 'import']
    return {
        'media': len(media),
        'image': sum(1 for step in media if step.spec.kind == IMAGE),
        'video': sum(1 for step in media if step.spec.kind == VIDEO),
        'video_seconds': sum(step.spec.duration for step in media if step.spec.kind == VIDEO),
        'imports': len(imports),
        'largest_batch': max((len(step.batch) for step in imports), default=0),
    }


def describe_step(step):
    if step.action == 'generate':
        return f'第 {step.round} 轮 生成 {step.spec.describe}'
    counts = {'image': sum(1 for spec in step.batch if spec.kind == IMAGE),
              'video': sum(1 for spec in step.batch if spec.kind == VIDEO)}
    parts = [f'{KIND_LABELS[kind]} {counts[kind]}' for kind in ('video', 'image') if counts[kind]]
    return f'第 {step.round} 轮 导入 {len(step.batch)} 个媒资（{"、".join(parts)}）'


def describe_plan(steps):
    totals = plan_totals(steps)
    return (f'共 {totals["media"]} 个媒资（视频 {totals["video"]}、图片 {totals["image"]}），'
            f'{totals["imports"]} 次导入，最大批次 {totals["largest_batch"]} 个')
