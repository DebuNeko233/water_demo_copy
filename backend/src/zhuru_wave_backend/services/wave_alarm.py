"""当前检测会话的报警提醒。只读已确认判定，与磁盘归档、历史记录权限无关。"""
from collections import deque
from dataclasses import asdict
from datetime import datetime

from loguru import logger


MERGE_SECONDS = 10.0
REGION_REMINDER_SECONDS = 1.0
# 通信与旧档案沿用原区域号，前端将 1–6 合并显示为主体框，7 显示为基线框。
BODY = (1, 2, 3, 4, 5, 6)

REGIONS = {
    'left_expansion': (1,), 'right_expansion': (2,),
    'flank': (3, 4), 'dispersion': (3, 4), 'inner_cross': (3, 4),
    'inner_shift': (3, 4), 'protrusion': (3, 4), 'central_cross': (3, 4), 'shoulder': (5, 6),
    'depression': (5, 6), 'notch': (5, 6), 'imbalance': (5, 6), 'top_shift': (5, 6),
    'base_drop': (7,), 'base_noise': (7,),
}


def describe(result):
    raw = result.get('raw_check') or {}
    titles, regions = [], set()
    if raw.get('mode') == 'decide':
        for key, check in (raw.get('checks') or {}).items():
            if check.get('mode') == 'decide' and check.get('hit'):
                titles.append(check.get('title') or '波形异常')
                regions.update(REGIONS.get(key, (7,) if key.startswith('base_') else BODY))
        if not titles:
            if raw.get('phase') == 'timeout':
                titles.append('换片等待超时')
                regions.update(BODY)
            elif raw.get('multi_hit'):
                titles.append('交叉')
                regions.update(BODY)
            elif raw.get('center_hit'):
                titles.append('扫描中心偏移')
                regions.update(BODY)
            else:
                titles.append('原始波形异常')
    else:
        regions.update(result.get('bad_regions', ()))
        if result.get('baseline_bad') or 7 in regions:
            regions.add(7)
            titles.append('基线越界')
        if result.get('role_detection'):
            for number, title in enumerate(('左侧异常外扩', '右侧异常外扩', '左侧轮廓异常',
                                            '右侧轮廓异常', '左侧顶端异常', '右侧顶端异常'), 1):
                if number in regions:
                    titles.append(title)
        elif regions - {7}:
            titles.append('主体轮廓异常')
        for pair in result.get('bad_pairs', ()):
            titles.append('镜像对称性异常')
            regions.update(map(int, pair.split('-')))
    return list(dict.fromkeys(titles)) or ['波形异常'], sorted(regions)


class WaveAlarms:
    def __init__(self):
        self.serial = 0
        # 前端只在有新编号时取图。保留最近几次供冻结画面或尚未点已读时补取。
        self.events = deque(maxlen=4)
        self.reset()

    def reset(self):
        self.active = False
        self.incident_id = None
        self.last_evidence = None
        self.early = None
        self.recovered_at = None
        self.events.clear()

    @property
    def latest(self):
        return self.serial if self.events else 0

    def _raw_hit(self, row):
        # 一次提前确认只抵扣接下来的重叠整窗，不屏蔽下一秒的持续异常。
        previous = self.early
        if not row.get('early'):
            self.early = None
        if row.get('status') != 'NG' or not row.get('hit'):
            return False
        keys = frozenset(k for k, c in (row.get('checks') or {}).items()
                         if c.get('mode') == 'decide' and c.get('hit'))
        evidence = (row.get('end_sample'), row.get('stop'), keys)
        if self.active and evidence == self.last_evidence:
            return False
        self.last_evidence = evidence
        if row.get('early'):
            self.early = (row['end_sample'], keys)
        elif previous:
            end, prior = previous
            if row.get('first_sample', end) < end <= row['end_sample'] and keys <= prior:
                return False
        return True

    def _region_hit(self, result):
        # 旧分区模式逐帧判定。持续异常按检测时间每秒最多提醒一次。
        if self.active and not (result.get('triggered_algorithms') or result.get('bad_regions')
                                or result.get('bad_pairs') or result.get('baseline_bad')):
            return False
        signal = result.get('signal') or {}
        evidence = signal.get('geometry_start', result['time_s'])
        if self.active and (evidence == self.last_evidence or
                            result['time_s'] - self.events[-1]['time_s'] < REGION_REMINDER_SECONDS - 1e-9):
            return False
        self.last_evidence = evidence
        return True

    def _observe_window(self, result, row=None):
        status = result['status'] if row is None else row.get('status')
        # 用首个 OK 的检测时间计时。后续 OK 不续期，暂停文件回放也不消耗时间。
        if status == 'OK' and self.active:
            self.active = False
            self.recovered_at = result['time_s']
            self.early = None
        new_hit = self._raw_hit(row) if row is not None else status == 'NG' and self._region_hit(result)
        if not new_hit:
            return False
        # 提醒编号每次递增。持续异常、短暂恢复后的复发均沿用首次提醒所属的档案。
        recovered, self.recovered_at = self.recovered_at, None
        if not self.active and not (recovered is not None and
                                    0 <= result['time_s'] - recovered <= MERGE_SECONDS + 1e-9):
            self.incident_id = self.serial + 1
        self.active = True
        return True

    def observe(self, result, layout, live, freeze):
        raw = result.get('raw_check') or {}
        if raw.get('mode') == 'decide':
            # 同帧可能先提前报警，随后整窗保持 NG 但未再命中。逐窗推进状态，
            # 按本帧最后一个真实新命中的原因提醒一次，不使用末窗或缓存的诊断。
            selected = None
            rows = raw.get('windows') or ()
            if not rows and result['status'] == 'OK':
                self._observe_window(result)
            for row in rows:
                if self._observe_window(result, row):
                    selected = row
            if selected is None:
                return
            result = dict(result, raw_check=dict(selected, mode='decide'))
        elif not self._observe_window(result):
            return
        self.serial += 1
        titles, regions = describe(result)
        event = dict(id=self.serial, incident_id=self.incident_id, titles=titles,
                     regions=regions, time_s=result['time_s'],
                     clock=datetime.now().strftime('%H:%M:%S') if live else None,
                     layout=result.get('active_layout') or (asdict(layout) if layout else None))
        try:
            event['display'] = freeze()
        except Exception:
            # 画面生成失败也必须交付原因，不能中断检测线程。
            logger.warning('Wave alarm snapshot unavailable')
        # 每个事件只保留最新一张提醒图，持续异常不会挤掉其他事件的未读图。
        if self.events and self.events[-1]['incident_id'] == self.incident_id:
            self.events.pop()
        self.events.append(event)

    def after(self, serial):
        return next((event for event in self.events if event['id'] > serial), None)
