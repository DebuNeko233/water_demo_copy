"""导出连续 30 s 混合异常 CSV、标签和原检测器的逐帧结果。"""
import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np

from rising_merge import generate
from calibrate import capture
from sample_backend.services.waveform_detection import WaveformDetector
from sample_backend.services.waveform_defaults import simulation_defaults
from sample_backend.services.waveform_profile import export_wave_profile

EVENTS = [
    ('asymmetry', 2., 4., .18), ('scan_gain', 5., 7., .12),
    ('beam_drop', 8., 10., .16), ('baseline_down', 11., 13., .06),
    ('noise', 14., 16., .035), ('delay', 17., 19., .0002),
    ('signal_loss', 20., 22., 1.), ('spike', 24., 24.004, .7),
    ('strong_asymmetry', 26., 28., .35),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out/'mixed_faults_30s_200kSa.csv'
    if target.exists():
        raise FileExistsError(target)
    cv2.setNumThreads(1)
    data = generate(30., 200000, 20261207)
    t, x, y = data.T
    original = y.copy()
    rng = np.random.default_rng(20261208)
    for fault, start, end, amount in EVENTS:
        active = (t >= start) & (t < end)
        if fault in ('asymmetry', 'strong_asymmetry'):
            active &= x > 0
            y[active] = .2+(y[active]-.2)*(1-amount)
        elif fault == 'scan_gain':
            x[active] *= 1+amount
        elif fault == 'beam_drop':
            y[active] = .2+(y[active]-.2)*(1-amount)
        elif fault == 'baseline_down':
            y[active] -= amount
        elif fault == 'noise':
            y[active] += rng.normal(0, amount, active.sum())
        elif fault == 'delay':
            y[active] = np.interp(t[active]-amount, t, original)
        elif fault == 'signal_loss':
            y[active] = .2+rng.normal(0, .0018, active.sum())
        elif fault == 'spike':
            y[active] += amount*np.sin(np.pi*(t[active]-start)/(end-start))
    np.savetxt(target, data, delimiter=',', header='time_s,scan,beam', comments='', fmt='%.10g')
    # 以写出后的十进制 CSV 回读，逐帧验证交付给用户的确切数值。
    from sample_backend.services.raw_signal_file import read_signal_file
    saved, metadata = read_signal_file(str(target.resolve()))
    assert saved.shape == (6000000, 3) and metadata is None
    np.testing.assert_allclose(saved, data, rtol=0, atol=6e-9)
    preset = simulation_defaults()['profile']
    export_wave_profile(preset, (args.out/'simulation_defaults.zip').resolve())
    cap = capture(saved)
    detector = WaveformDetector(preset.layout, preset.settings)
    rows = [detector.process(cap.read()[1], i/25) for i in range(cap.frame_count)]
    (args.out/'mixed_frame_results.json').write_text(json.dumps(rows, indent=2))
    results = []
    for fault, start, end, severity in EVENTS:
        event = [r for r in rows if start <= r['time_s'] < end]
        hits = [r for r in event if r['status'] == 'NG']
        results.append({'fault': fault, 'start_s': start, 'end_s': end, 'severity': severity,
                        'detected_ng': bool(hits), 'ng_delay_s': round(hits[0]['time_s']-start, 3) if hits else None,
                        'unknown': any(r['status'] == 'UNKNOWN' for r in event)})
    with (args.out/'events.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    print(json.dumps(results, indent=2), flush=True)


if __name__ == '__main__':
    main()
