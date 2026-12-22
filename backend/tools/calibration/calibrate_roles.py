"""按 1/2 扩展、3/4 两侧、5/6 顶端、7 基线重新标定；独立种子留出验证。"""
import argparse
from dataclasses import asdict, replace
import itertools
import json
from pathlib import Path

import cv2
import numpy as np

from cases import cases
from calibrate import features, evaluate, classify, SOURCE
from zhuru_wave_backend.services.waveform_detection import WaveLayout, BaselineROI, WaveSettings
from zhuru_wave_backend.services.waveform_roles import learn_role_reference, judge_roles

LAYOUT = WaveLayout(640, 480, 320, 72, 192, 408, 256, 196, 140,
                    BaselineROI(64, 389, 512, 32))


def role_cases(split):
    return [replace(c, name='roles_'+c.name, seed=c.seed+(3000 if split == 'calibration' else 17000))
            for c in cases(split)]


def summarize(records, cfg):
    report = evaluate(records, cfg)
    for record, detail in zip(records, report['records']):
        c = record['case']
        hits = set()
        for r in record['frames']:
            if c['fault'] != 'normal' and c['start'] <= r['time_s'] < c['end']:
                hits.update(judge_roles(r['role_features'], cfg)[1])
                if r['baseline_pixels'] >= cfg.baseline_min_pixels:
                    hits.add(7)
        detail['candidate_regions_during_event'] = sorted(hits)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(1)
    train = []
    for c in role_cases('calibration'):
        record = features(c, out, WaveSettings(role_detection=True), LAYOUT)
        (out/(c.name+'.json')).write_text(json.dumps(record, separators=(',', ':')))
        train.append(record)
        print('features', c.name, flush=True)
    normal = [r for record in train if record['case']['fault'] == 'normal' for r in record['frames']]
    reference = learn_role_reference([r['role_features'] for r in normal])
    best = None
    search = []
    for expansion, side, top, hold in itertools.product((8, 24, 48, 96), (.5, 1., 1.5, 2., 4., 6., 8.), (2., 4., 6.), (.12, .20, .32)):
        cfg = WaveSettings(role_detection=True, role_reference=reference,
                           expansion_min_pixels=expansion, side_error_px=side, top_error_px=top,
                           ng_hold_s=hold, recover_hold_s=.32)
        s = evaluate(train, cfg)['summary']
        score = (s['false_ng_frames']+s['clean_unknown_frames'], -s['sustained_detected_ng'],
                 s['clean_warmup_frames'], s['spike_detected_ng'], abs(hold-.2), -side-top, -expansion)
        entry = dict(expansion=expansion, side=side, top=top, hold=hold, **s, score=score)
        search.append(entry)
        if best is None or score < best[0]:
            best = score, cfg, entry
    cfg = best[1]
    frozen = dict(version=3, layout=asdict(LAYOUT), settings=asdict(cfg))
    (out/'selected-profile.json').write_text(json.dumps(frozen, indent=2))
    (out/'search.json').write_text(json.dumps(search, indent=2))
    print('FROZEN', json.dumps(best[2]), flush=True)
    validation = []
    for c in role_cases('validation'):
        record = features(c, out, cfg, LAYOUT)
        predicted, _ = classify(record, cfg)
        assert predicted.tolist() == [r['status'] for r in record['frames']]
        (out/(c.name+'.json')).write_text(json.dumps(record, separators=(',', ':')))
        validation.append(record)
        print('validated', c.name, flush=True)
    report = {'model': 'region-roles-v3', 'simulation_only': True, 'source': SOURCE.model_dump(),
              'profile': frozen, 'selected': best[2], 'search_candidates': len(search),
              'calibration': summarize(train, cfg), 'validation': summarize(validation, cfg)}
    (out/'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps({k: report[k]['summary'] for k in ('calibration', 'validation')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
