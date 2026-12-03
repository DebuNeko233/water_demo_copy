"""一次保留一份有界原始数据，绘图抽稀与全量检测分离。"""
from dataclasses import asdict
from functools import lru_cache
from threading import RLock
from uuid import uuid4

import numpy as np

from .raw_signal_detection import FEATURES, analyze, calibrate, validate, write_csv
from .raw_signal_simulation import SCENARIOS, generate


@lru_cache(maxsize=1)
def demo_reference():
    # 参考与待测用不同种子，参考始终来自正常仿真，不能自动用于实测 CSV。
    return calibrate(generate(seed=20261203, duration=8), source='synthetic')


class RawSessionExpired(ValueError):
    pass


class RawSignalSession:
    def __init__(self):
        self._lock = RLock()
        self._id = None
        self._data = None

    def load(self, data, model, source, label):
        fs, duration = validate(data)
        windows = analyze(data, model)
        with self._lock:
            self._id, self._data = uuid4().hex, data
            self._duration = duration
            # 坐标范围在整份数据内固定；含参考量程，避免切窗自动缩放掩盖偏移。
            scan_bounds = [float(data[:, 1].min()), float(data[:, 1].max())]
            beam_bounds = [float(data[:, 2].min()), float(data[:, 2].max())]
            if model:
                scale = model['scale']
                scan_bounds += [scale['scan_zero'] - 1.2 * scale['scan_half'], scale['scan_zero'] + 1.2 * scale['scan_half']]
                beam_bounds += [scale['beam_zero'] - .2 * scale['beam_span'], scale['beam_zero'] + 1.2 * scale['beam_span']]
            self._bounds = {'scan': [min(scan_bounds), max(scan_bounds)],
                            'beam': [min(beam_bounds), max(beam_bounds)]}
            counts = {state: sum(w['state'] == state for w in windows)
                      for state in ('REFERENCE_LIKE', 'SUSPECT', 'ALARM', 'UNASSESSABLE')}
            return {'session_id': self._id, 'source': source, 'label': label, 'sample_rate': fs,
                    'sample_count': len(data), 'duration_s': duration, 'time_origin_s': float(data[0, 0]),
                    'units': {'scan': 'a.u.' if source == 'synthetic' else 'CSV unit',
                              'beam': 'a.u.' if source == 'synthetic' else 'CSV unit'},
                    'reference': model, 'windows': windows, 'counts': counts,
                    'feature_labels': {k: v[0] for k, v in FEATURES.items()},
                    'view': self.view(self._id, 0, .5)}

    def _require(self, session_id):
        if self._id != session_id or self._data is None:
            raise RawSessionExpired('数据会话已失效，请重新生成或导入')

    def view(self, session_id, start_s, window_s):
        with self._lock:
            self._require(session_id)
            data = self._data
            start = min(max(0., start_s), max(0., self._duration - window_s))
            times = data[:, 0] - data[0, 0]
            left, right = np.searchsorted(times, [start, start + window_s])
            selected = data[left:right]
            if not len(selected):
                raise ValueError('该时间范围没有数据')
            # 每桶保留两个通道各自极值及两端，再按时间排列；绘图不漏掉单点尖峰。
            ids = {0, len(selected) - 1}
            for chunk in np.array_split(np.arange(len(selected)), min(400, len(selected))):
                for channel in (1, 2):
                    ids.add(int(chunk[np.argmin(selected[chunk, channel])]))
                    ids.add(int(chunk[np.argmax(selected[chunk, channel])]))
            time_points = selected[sorted(ids)].copy()
            time_points[:, 0] -= data[0, 0]
            # XY 只画同步点，不连抽稀后的点，避免制造跨扫描段的假连线。
            xy_ids = np.linspace(0, len(selected) - 1, min(len(selected), 12000), dtype=int)
            return {'start_s': start, 'end_s': min(start + window_s, self._duration),
                    'raw_point_count': len(selected), 'time_points': time_points.tolist(),
                    'xy_points': selected[xy_ids, 1:].tolist(), 'bounds': self._bounds}

    def export(self, session_id):
        with self._lock:
            self._require(session_id)
            return write_csv(self._data)


def catalog():
    return [asdict(s) for s in SCENARIOS]
