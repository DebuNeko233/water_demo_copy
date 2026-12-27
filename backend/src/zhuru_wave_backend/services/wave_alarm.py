"""当前检测会话的报警首帧。只读已确认判定，与磁盘归档、历史记录权限无关。"""
from collections import deque
from dataclasses import asdict
from datetime import datetime

from loguru import logger


MERGE_SECONDS = 10.0

REGIONS = {
    'left_expansion': (1,), 'right_expansion': (2,),
    'flank': (3, 4), 'dispersion': (3, 4), 'inner_cross': (3, 4),
    'inner_shift': (3, 4), 'protrusion': (3, 4),
    'depression': (5, 6), 'notch': (5, 6), 'imbalance': (5, 6), 'top_shift': (5, 6),
    'base_drop': (7,), 'base_noise': (7,),
}


def describe(result):
    raw = result.get('raw_check') or {}
    titles, regions = [], set()
    if raw.get('mode') == 'decide':
        for key, check in raw.get('checks', {}).items():
            if check['mode'] == 'decide' and check['hit']:
                titles.append(check['title'])
                regions.update(REGIONS.get(key, ()))
        if not titles:
            if raw.get('phase') == 'timeout':
                titles.append('换片等待超时')
            elif raw.get('multi_hit'):
                titles.append('交叉')
            elif raw.get('center_hit'):
                titles.append('扫描中心偏移')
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
            titles.append('分区熵值异常')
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
        self.recovered_at = None
        self.events.clear()

    @property
    def latest(self):
        return self.serial if self.events else 0

    def observe(self, result, layout, live, freeze):
        status = result['status']
        # 用首个 OK 的检测时间计时。后续 OK 不续期，暂停文件回放也不消耗时间。
        if status == 'OK' and self.active:
            self.active = False
            self.recovered_at = result['time_s']
        if status != 'NG' or self.active:
            return
        self.active = True
        recovered, self.recovered_at = self.recovered_at, None
        if recovered is not None and 0 <= result['time_s'] - recovered <= MERGE_SECONDS + 1e-9:
            return
        self.serial += 1
        titles, regions = describe(result)
        event = dict(id=self.serial, titles=titles, regions=regions, time_s=result['time_s'],
                     clock=datetime.now().strftime('%H:%M:%S') if live else None,
                     layout=result.get('active_layout') or (asdict(layout) if layout else None))
        try:
            event['display'] = freeze()
        except Exception:
            # 画面生成失败也必须交付原因，不能中断检测线程。
            logger.warning('Wave alarm snapshot unavailable')
        self.events.append(event)

    def after(self, serial):
        return next((event for event in self.events if event['id'] > serial), None)
