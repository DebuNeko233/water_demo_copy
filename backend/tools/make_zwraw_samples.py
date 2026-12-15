"""Convert the stability demo CSVs to 10 s, three-channel wave_collector fixtures."""
import argparse
import json
from pathlib import Path
import struct

import numpy as np

HEADER = struct.Struct('<8sIIIIdQQQ8s')
RATE = 10_000
CASES = {
    '01_normal': ('stability/normal', '正常扫描'),
    '02_overlap': ('ok_ng_ok', '3–6 秒交替偏移，双轨重叠'),
    '03_baseline': ('stability/baseline_down', '3–7 秒 BEAM 基线下移 180 mV'),
    '04_span': ('stability/scan_span', '3–7 秒 SCAN 扫幅收缩 17%'),
    '05_notch': ('shape/notch_left', '3–7 秒左上缺口'),
    '06_wafer': ('wafer_cycle', '3–6 秒换片，只有基线，之后恢复'),
}


def write_case(csv, folder, note):
    values = np.loadtxt(csv, skiprows=1, delimiter=',')
    if values.shape != (10*RATE, 3) or not np.allclose(values[:, 0], np.arange(10*RATE)/RATE):
        raise ValueError(f'需要连续十秒、10 kSa/s 的三列数据 {csv}')
    folder.mkdir(parents=True, exist_ok=True)
    n = len(values)
    # Blank the turnaround. Keep the original voltage samples for ungated inspection.
    samples = np.empty((n, 3), dtype='<f4')
    samples[:, :2] = values[:, 1:]
    samples[:, 2] = np.where(np.arange(n) % 100 != 0, 0., 3.3)
    name = 'part_0001.zwraw'
    with (folder/name).open('wb') as f:
        f.write(HEADER.pack(b'ZWRAW01\0', 1, 7, 3, 1, RATE, 0, n, 0, bytes(8)))
        f.write(samples.tobytes())
    with (folder/'capture_index.bin').open('wb') as f:
        f.write(b'ZWIDX01\0')
        for start in range(0, n, 1000):
            f.write(struct.pack('<QQQ', start, 1000, (start+1000)*1000//RATE))
    meta = dict(format='zwraw-v1', source='synthetic_scan_beam', simulation=True, description=note,
                actual_rate_hz=RATE, channel_mask=7, channel_names=['SCAN', 'BEAM', 'TTLB', 'Y2'],
                canonical_unit='V', display_unit='V', total_frames=n,
                segments=[dict(file=name, start_index=0, frames=n)])
    crt = dict(format='nv6200a-crt-display-v1', xChannel=0, yChannel=1, ttlChannel=2,
               ttlMode='active_low', ttlThresholdV=.2, ttlDelaySamples=0,
               rasterWidth=1200, rasterHeight=960, pixelsPerVX=200, pixelsPerVY=400,
               centerXV=0, centerYV=1)
    for file, data in [('metadata.json', meta), ('crt_display_settings.json', crt)]:
        (folder/file).write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    # Three-column, continuously sampled control for direct decisions, without TTL blanking.
    (folder/'continuous.csv').write_bytes(csv.read_bytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('samples', type=Path, help='wave_demo_stability/samples')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    for key, (source, description) in CASES.items():
        write_case(args.samples/(source+'.csv'), args.output/key, description)
