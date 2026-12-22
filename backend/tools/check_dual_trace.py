"""原录制与交替触发横移对照，原文件只读，不需要提供异常标签。"""
import argparse
from collections import Counter
from math import ceil
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from zhuru_wave_backend.services.dual_trace import batches, classify, contours, diagnose
from zhuru_wave_backend.services.raw_wave_capture import RawWaveCapture
from zhuru_wave_backend.services.video_source import VideoSourceSettings, VideoSourceStore


def shifted(pipeline, tick, shift):
    # 仅在内存中给交替的触发窗加偏移。跨文件的同一触发始终使用同一偏移。
    first = pipeline._position(tick*.5)
    stop = pipeline._position((tick+1)*.5)
    pairs = []
    for start, triggers, x, y, valid in batches(pipeline, first, stop):
        i = pipeline.recording.index[:, 0].searchsorted(triggers[0, 0])
        cuts = np.clip(triggers[:, 0].astype(np.int64)-start, 0, len(x))
        offsets = np.repeat((i+np.arange(len(cuts)))%2, np.diff(np.r_[cuts, len(x)]))
        pairs.extend(contours(x+shift*offsets, y, valid, start, triggers))
    return classify(pairs)


def check(path, shifts):
    source = VideoSourceStore().save(VideoSourceSettings(kind='csv'), csv_path=str(path),
                                     recording_part='*')
    cap = RawWaveCapture(source)
    try:
        if cap.recording.index is None:
            raise ValueError('偏移对照需要采集索引')
        for shift in shifts:
            counts = Counter()
            groups, grades = Counter(), Counter()
            gaps = []
            times = []
            for tick in range(ceil(cap.duration_s*2)):
                result = shifted(cap.pipeline, tick, shift) if shift else diagnose(cap.pipeline, tick)
                counts[result['trace_state']] += 1
                if result['trace_state'] == 'candidate':
                    groups[result['trace_groups']] += 1
                    grades[result['trace_confidence']] += 1
                    gaps.append(result['trace_gap'])
                    times.append(tick*.5)
            print(path.parent.name, shift, dict(counts),
                  round(float(np.median(gaps)), 5) if gaps else '-', times,
                  dict(groups), dict(grades), flush=True)
    finally:
        cap.release()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path, nargs='+')
    parser.add_argument('--shifts', type=float, nargs='+', default=[0., .12])
    args = parser.parse_args()
    for manifest in args.manifest:
        with TemporaryDirectory() as root:
            os.environ['APP_DATA_DIR'] = root
            check(manifest.resolve(), args.shifts)
