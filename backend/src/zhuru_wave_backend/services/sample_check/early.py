"""独立触发的快速确认。重叠滑窗只寻找证据，不累积票数。"""
from collections import deque
from copy import copy
from dataclasses import replace

from .metrics import evaluate
from .sections import TriggerSections

# 基线、漂移、速度和换片仍按原整窗判定，不把短时变化当作持续异常。
FAST_RULES = {
    'center', 'symmetry', 'left_expansion', 'right_expansion', 'flank',
    'central_cross', 'inner_cross', 'protrusion', 'inner_shift', 'dispersion',
    'dual', 'multiple', 'shoulder', 'depression', 'notch', 'imbalance',
}
STEP_MS = 100
WINDOW_MS = 500
MIN_TRIGGERS = 8
MAX_TRIGGER_GAP_MS = 250
MAX_POINTS = 5_000_000
MAX_TRIGGERS = 4096


def _hits(row):
    return {k for k, c in row.get('checks', {}).items() if c['hit'] and c['mode'] == 'decide'}


def _agree(left, right, cfg):
    common = _hits(left) & _hits(right)
    if 'shoulder' in common:
        # 两半窗必须在同一侧复现，避免把一左一右的单次尖峰拼成异常。
        def sides(row):
            n = row['shoulder_count']
            return {i for i, v in enumerate(row['shoulder_votes']) if v >= 3 and 100*v/n >= cfg.shoulder_share}
        if not sides(left) & sides(right):
            common.remove('shoulder')
    if 'center' in common and left['center_offset_pct'] * right['center_offset_pct'] < 0:
        common.remove('center')
    if 'dual' in common:
        a, b = left.get('fine_gap_v'), right.get('fine_gap_v')
        if a and b and abs(a-b) > .2*max(a,b):
            common.remove('dual')
    return common


class EarlyWindow:
    def __init__(self, cfg):
        # 观察项仍按整秒计算，不在每次滑动时重复执行。
        modes = {k: v if k in FAST_RULES and v == 'decide' else 'off' for k, v in cfg.check_modes.items()}
        self.enabled = 'decide' in modes.values()
        self.source_cfg = cfg
        self.cfg = replace(cfg, check_modes=modes)
        self.blocks = deque()
        self.origin = self.tick = None

    def reset(self):
        self.blocks.clear()
        self.origin = self.tick = None

    def _check(self, blocks, steps, decision):
        points = TriggerSections(self.source_cfg)
        for _, _, _, sections in blocks:
            points.merge(sections)
        if points.points is None:
            return None
        row = evaluate([b[2] for b in blocks], steps, self.cfg, points.points)
        if row['quality'] != 'ok' or row.get('sparse') or not row['hit']:
            return None
        # 只能读取整秒路径已学到的基准。短窗不得参与学习、换片计时或恢复。
        probe = dict(row, checks={}, start=blocks[0][0]/1000, stop=blocks[-1][0]/1000)
        phase, _ = copy(decision.cycle).classify(probe)
        if phase != 'measuring' or (self.source_cfg.decides('loss') and probe['checks'].get('loss', {}).get('hit')):
            return None
        return row

    def advance(self, elapsed, first, axes, sections, steps, decision, queue_ms):
        if (sections.points is None or decision.since is not None or decision.last_clipped
                or decision.cycle.wait or not self.enabled):
            self.reset()
            return None
        if self.blocks and elapsed - self.blocks[-1][0] > MAX_TRIGGER_GAP_MS:
            self.reset()
        stop = elapsed // STEP_MS * STEP_MS
        start = stop - WINDOW_MS
        while self.blocks and self.blocks[0][0] < start:
            self.blocks.popleft()
        if not self.blocks:
            self.origin = elapsed
        if len(self.blocks) >= MAX_TRIGGERS or (self.blocks and first - self.blocks[0][1] > MAX_POINTS):
            self.reset()
            return None
        previous = self.tick
        self.tick = stop
        self.blocks.append((elapsed, first, axes, sections))
        # 仅合并已过时的额外复算。缓存与整秒判定按原顺序消费每个触发。
        if stop == previous or start < self.origin or queue_ms >= STEP_MS:
            return None
        # 触发完成时间恰落在分界线时归入右窗，当前触发只决定上一窗已结束。
        left, right = [], []
        for block in self.blocks:
            if block[0] < stop:
                (left if block[0] < start + WINDOW_MS//2 else right).append(block)
        # 空门控与过短的触发没有可用截面，不能用来凑足证据。
        if any(sum(b[3].length > 0 for b in part) < MIN_TRIGGERS for part in (left, right)):
            return None
        recent = self._check(right, steps, decision)
        if not recent:
            return None
        earlier = self._check(left, steps, decision)
        if not earlier:
            return None
        common = _agree(earlier, recent, self.cfg)
        if not common:
            return None
        full = self._check(left + right, steps, decision)
        if not full:
            return None
        common &= _agree(earlier, full, self.cfg) & _agree(recent, full, self.cfg)
        if not common:
            return None
        full['checks'] = {k: v for k, v in full['checks'].items() if not v['hit'] or k in common}
        full['multi_hit'] = bool(common & {'dual', 'multiple'})
        return dict(full, early=True, start=start/1000, stop=stop/1000,
                    first_sample=left[0][1], end_sample=first, hit=True, phase='measuring',
                    status='NG', baseline_s=0, abnormal_run_s=0.)
