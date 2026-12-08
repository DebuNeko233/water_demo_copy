"""原 RawWaveCapture + WaveformDetector 的可复现离线阈值实验。

PYTHONPATH=backend/src python backend/tools/calibration/calibrate.py --out samples/raw-scan-beam/calibration
先锁定训练集参数，再运行不同种子的留出集；输出每帧指标和完整参数搜索记录。
"""
import argparse
from dataclasses import asdict, replace
import itertools
import json
from pathlib import Path
import time

import cv2
import numpy as np

from cases import cases, generate
from sample_backend.services.raw_wave_capture import RawWaveCapture
from sample_backend.services.video_source import VideoSourceSettings
from sample_backend.services.waveform_detection import BaselineROI, WaveLayout, WaveSettings, WaveformDetector

LAYOUT = WaveLayout(640, 480, 320, 72, 192, 408, 256, 140, 140,
                    BaselineROI(64, 389, 512, 32))
SOURCE = VideoSourceSettings(kind='csv', raw_window_s=.04)
FEATURE_SETTINGS = WaveSettings(role_detection=False, ng_hold_s=.5, recover_hold_s=.5, entropy_ranges=((0., 1.),)*6, tolerance_ratio=.03)
_ROLE_CACHE = {}  # 只复用同一批帧、同一包络参考下的误差；不缓存阈值判定。


def capture(data):
    # 只绕开磁盘加载，read() 完整复用产品的固定坐标、窗口、散点膨胀算法。
    cap = RawWaveCapture.__new__(RawWaveCapture)
    cap.recording = None
    cap.source = SOURCE
    cap.data = data
    cap.duration_s = float(len(data)*(data[1, 0]-data[0, 0]))
    cap.frame_count = round(cap.duration_s*cap.fps)
    cap.index = 0
    cap.opened = True
    return cap


def features(case, out, verify_settings=None, layout=LAYOUT):
    path = out/(case.name+'.json')
    # 每次重新计算，避免修改生成器或算法后误用旧指标缓存。
    cap = capture(generate(case))
    detector = WaveformDetector(layout, verify_settings or FEATURE_SETTINGS)
    rows = []
    for i in range(cap.frame_count):
        ok, frame = cap.read()
        assert ok
        rows.append(detector.process(frame, i/cap.fps))
    result = {'case': case.metadata(), 'frames': rows}
    if verify_settings is None:
        path.write_text(json.dumps(result, separators=(',', ':')))
    return result


def classify(record, settings):
    """仅重算阈值及持续时间；选中配置还需逐帧调用原 detector 交叉核对。"""
    states, status, bad_since, good_since = [], 'WARMUP', None, None
    if settings.role_detection:
        from sample_backend.services.waveform_roles import judge_roles
        cached = _ROLE_CACHE.get(id(record))
        if cached is None or cached[1] != settings.role_reference:
            verdicts = [judge_roles(r['role_features'], settings) for r in record['frames']]
            scores = np.array([[np.nan if x is None else x for x in v[0]] for v in verdicts])
            invalid = np.array([bool(v[3]) for v in verdicts])
            missing = np.array([bool(v[2]) for v in verdicts])
            pixels = np.array([r['baseline_pixels'] for r in record['frames']])
            cached = (record, settings.role_reference, scores, invalid, missing, pixels)
            _ROLE_CACHE[id(record)] = cached
        _, _, scores, invalid, missing, pixels = cached
        baseline = pixels >= settings.baseline_min_pixels
        bad = ((scores[:, :2] >= settings.expansion_min_pixels).any(axis=1)
               | (scores[:, 2:4] > settings.side_error_px).any(axis=1)
               | (scores[:, 4:6] > settings.top_error_px).any(axis=1) | missing | baseline)
        return confirm(record, settings, baseline, invalid, bad)
    lows, highs = np.array(settings.entropy_ranges).T
    es = np.array([[np.nan if v is None else v for v in r['entropy']] for r in record['frames']])
    ss = np.array([[np.nan if v is None else v for v in r['symmetry']] for r in record['frames']])
    baseline = np.array([r['baseline_pixels'] for r in record['frames']]) >= settings.baseline_min_pixels
    invalid = np.array([bool(r['invalid_regions']) for r in record['frames']])
    bad = ((es < lows) | (es > highs)).any(axis=1) | (ss < settings.symmetry_min).any(axis=1) | baseline
    return confirm(record, settings, baseline, invalid, bad)


def confirm(record, settings, baseline, invalid, bad):
    states, status, bad_since, good_since = [], 'WARMUP', None, None
    for r, base, inv, abnormal in zip(record['frames'], baseline, invalid, bad):
        t = r['time_s']
        if not base and inv:
            status, bad_since, good_since = 'UNKNOWN', None, None
        elif abnormal:
            good_since = None
            if bad_since is None:
                bad_since = t
            if t-bad_since >= settings.ng_hold_s-1e-9:
                status = 'NG'
            elif status != 'NG':
                status = 'WARMUP'
        else:
            bad_since = None
            if good_since is None:
                good_since = t
            if t-good_since >= settings.recover_hold_s-1e-9:
                status = 'OK'
            elif status != 'NG':
                status = 'WARMUP'
        states.append(status)
    return np.array(states), bad


def evaluate(records, settings):
    details = []
    for record in records:
        c = record['case']
        states, bad = classify(record, settings)
        times = np.array([r['time_s'] for r in record['frames']])
        event = (times >= c['start']) & (times < c['end']) if c['fault'] != 'normal' else np.zeros(len(times), bool)
        # 开始的确认窗和异常结束后的恢复窗单独排除；正常长记录不排除其它帧。
        clean = times >= .6
        if c['fault'] != 'normal':
            clean &= (times < c['start']-.04) | (times >= c['end']+.6)
        hits = np.flatnonzero(event & (states == 'NG'))
        unknown = np.flatnonzero(event & (states == 'UNKNOWN'))
        after = np.flatnonzero((times >= c['end']) & (states == 'OK')) if c['fault'] != 'normal' else []
        details.append({**c, 'event_detected_ng': bool(len(hits)),
                        'ng_delay_s': round(float(times[hits[0]]-c['start']), 3) if len(hits) else None,
                        'event_unknown': bool(len(unknown)),
                        'recovery_s': round(float(times[after[0]]-c['end']), 3) if len(after) else None,
                        'clean_frames': int(clean.sum()),
                        'false_ng_frames': int(np.sum(clean & (states == 'NG'))),
                        'clean_unknown_frames': int(np.sum(clean & (states == 'UNKNOWN'))),
                        'clean_warmup_frames': int(np.sum(clean & (states == 'WARMUP'))),
                        'event_ng_frames': int(np.sum(event & (states == 'NG'))),
                        'event_candidate_frames': int(np.sum(event & bad)),
                        'event_frames': int(event.sum())})
    sustained = [d for d in details if d['fault'] not in ('normal', 'signal_loss', 'spike')]
    summary = {'records': len(details), 'frames': sum(len(r['frames']) for r in records),
               'clean_frames': sum(d['clean_frames'] for d in details),
               'false_ng_frames': sum(d['false_ng_frames'] for d in details),
               'clean_unknown_frames': sum(d['clean_unknown_frames'] for d in details),
               'clean_warmup_frames': sum(d['clean_warmup_frames'] for d in details),
               'sustained_events': len(sustained), 'sustained_detected_ng': sum(d['event_detected_ng'] for d in sustained),
               'signal_loss_unknown': sum(d['event_unknown'] for d in details if d['fault'] == 'signal_loss'),
               'spike_detected_ng': sum(d['event_detected_ng'] for d in details if d['fault'] == 'spike')}
    return {'summary': summary, 'records': details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(1)
    started = time.perf_counter()
    train = []
    for case in cases('calibration'):
        train.append(features(case, out))
        print('features', case.name, flush=True)
    normal = [r for r in train if r['case']['fault'] == 'normal']
    entropies = np.array([r['entropy'] for record in normal for r in record['frames']], float)
    assert np.isfinite(entropies).all(), '正常数据存在无效区域，不能用于生成默认参考'
    lo, hi = entropies.min(axis=0), entropies.max(axis=0)
    # 同一镜像区域共用正常范围，避免把模拟噪声的左右微差写成不对称阈值。
    for a, b in ((0, 1), (2, 3), (4, 5)):
        lo[a] = lo[b] = min(lo[a], lo[b])
        hi[a] = hi[b] = max(hi[a], hi[b])
    search, best = [], None
    for margin, symmetry, hold, baseline in itertools.product(
            (.01, .02, .03, .04), (.70, .75, .80, .85, .90), (.12, .20, .32, .50), (12, 24, 48)):
        cfg = replace(FEATURE_SETTINGS,
                      entropy_ranges=tuple(zip(np.maximum(0, lo-margin), np.minimum(1, hi+margin))),
                      symmetry_min=(symmetry,)*3, ng_hold_s=hold, recover_hold_s=.32,
                      baseline_min_pixels=baseline)
        report = evaluate(train, cfg)
        s = report['summary']
        # 误报优先、其次持续异常命中；不要求 4 ms 尖峰触发持续报警。
        score = (s['false_ng_frames']+s['clean_unknown_frames'], -s['sustained_detected_ng'],
                 s['clean_warmup_frames'], s['spike_detected_ng'],
                 abs(hold-.20), -margin, symmetry, baseline)
        entry = {'margin': margin, 'symmetry': symmetry, 'hold': hold, 'baseline': baseline,
                 **s, 'score': score}
        search.append(entry)
        if best is None or score < best[0]:
            best = (score, cfg, entry)
    cfg = best[1]
    # 留出集指标计算前把选择结果锁定落盘；不使用留出集重新搜索。
    frozen = {'version': 2, 'layout': asdict(LAYOUT), 'settings': asdict(cfg)}
    (out/'selected-profile.json').write_text(json.dumps(frozen, indent=2))
    (out/'search.json').write_text(json.dumps(search, indent=2))
    print('FROZEN', json.dumps(best[2]), flush=True)
    validation = []
    for case in cases('validation'):
        actual = features(case, out, cfg)
        predicted, _ = classify(actual, cfg)
        assert predicted.tolist() == [r['status'] for r in actual['frames']]
        (out/(case.name+'.json')).write_text(json.dumps(actual, separators=(',', ':')))
        validation.append(actual)
        print('validated', case.name, flush=True)
    report = {'model': 'rising-merge-v2', 'simulation_only': True,
              'source': SOURCE.model_dump(), 'profile': frozen, 'selected': best[2],
              'calibration': evaluate(train, cfg), 'validation': evaluate(validation, cfg),
              'search_candidates': len(search), 'elapsed_s': round(time.perf_counter()-started, 2)}
    (out/'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps({k: report[k]['summary'] for k in ('calibration', 'validation')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
