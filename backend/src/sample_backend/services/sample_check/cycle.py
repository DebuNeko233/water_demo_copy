"""工况识别与二元结果。秒数均按完整观测窗口计算，禁止将缺帧记为基线。"""

from dataclasses import dataclass, field

from .clipped import confirm_sides
from .stability import Stability


class Cycle:
    def __init__(self, config):
        self.cfg = config
        self.ref = None
        self.wait = 0
        self.last = None

    def classify(self, row):
        # 仅允许使用质量检查已通过且 SCAN 仍在变化的窗口。
        if self.last is not None and self.last != row['start']:
            self.wait = 0
        self.last = row['stop']
        if row['quality'] not in ('ok', 'flat', 'few_contours', 'coverage') or 'scan_span' not in row:
            self.wait = 0
            return 'invalid', None
        low = max(0.05, 3 * row.get('adc_step', 0))
        if self.ref is not None:
            base, height, scan = self.ref
            low = max(low, 0.08 * height)
            if row['scan_span'] < scan * 0.5:
                self.wait = 0
                return 'invalid_scan', None
        if row['height'] <= low and row['spread98'] <= 2 * low:
            if self.ref is None:
                return 'standby', None
            if abs(row['median'] - base) > 1.5 * low:
                self.wait = 0
                return 'measuring', True
            self.wait += row['stop'] - row['start']
            if self.wait >= self.cfg.timeout_s:
                return 'timeout', True
            return 'changeover', None
        self.wait = 0
        if row['hit'] is None:
            return 'invalid', None
        # 只从可判定的波形更新基线锚点，换片时冻结；不给水平直线学习机会。
        if row['height'] > low:
            self.ref = row['base'], row['height'], row['scan_span']
        return 'measuring', row['hit']


@dataclass
class Confirmation:
    history: list[tuple[bool, float | None]] = field(default_factory=list)
    alarm: bool = False

    def push(self, hit, gap=None):
        if hit is None:
            self.history.clear()
            self.alarm = False
            return None
        # 仅靠弱双轨确认时，两个窗口必须复现相近的中心间距。
        previous = self.history[-2:]
        if hit and any(
            was_hit and (gap is None or prior is None or abs(gap - prior) <= 0.20 * max(gap, prior))
            for was_hit, prior in previous
        ):
            self.alarm = True
        self.history = previous + [(bool(hit), gap)]
        flags = [flag for flag, _ in self.history]
        if flags == [False] * 3:
            self.alarm = False
        if self.alarm:
            return True
        return False if flags[-2:] == [False, False] else None


class Decisions:
    """按完整观测窗推进，预览帧、回放速度和七区时间参数不参与。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.cycle = Cycle(cfg)
        self.tracker = Stability(cfg)
        self.confirm = Confirmation()
        self.since = None
        self.last_clipped = None

    def push(self, row):
        # 削顶期间不更新正常模板、换片计时或全波形确认历史。
        if row['quality'] == 'top_clipped':
            if self.last_clipped is None:
                self.cycle = Cycle(self.cfg)
                self.tracker.reset()
                self.confirm = Confirmation()
                self.since = None
            checked = confirm_sides(row, self.last_clipped)
            self.last_clipped = checked
            self.since = (self.since or row['stop']) if checked['status'] == 'NG' else None
            return dict(checked, baseline_s=0,
                        abnormal_run_s=0 if self.since is None else row['stop'] - self.since)
        if self.last_clipped is not None:
            self.last_clipped = self.since = None
        phase, hit = self.cycle.classify(row)
        hit = self.tracker.check(row, phase, hit)
        if row.get('stability_hit') and self.tracker.anchor:
            self.cycle.ref = self.tracker.anchor[:3]
        if phase == 'timeout':
            self.confirm = Confirmation()
            result = True
        else:
            gap = None if row.get('stability_hit') else row.get('fine_gap_v')
            result = self.confirm.push(hit, gap)
        if phase == 'measuring' and result is None:
            phase = 'confirming'
        if result is True and self.since is None:
            self.since = row['stop']
        elif result is not True:
            self.since = None
        status = {True: 'NG', False: 'OK', None: 'UNKNOWN' if phase.startswith('invalid') else 'WARMUP'}
        return dict(
            row,
            phase=phase,
            hit=hit,
            status=status[result],
            baseline_s=self.cycle.wait,
            abnormal_run_s=0 if self.since is None else row['stop'] - self.since,
        )
