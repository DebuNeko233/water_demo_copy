"""离线核对一份现场录制。只读源文件，缓存和配置写入临时目录。"""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import cv2
import numpy as np

from sample_backend.services.collector_recording import HEADER
from sample_backend.services.video_source import VideoSourceSettings, VideoSourceStore
from sample_backend.services.raw_wave_capture import RawWaveCapture
from sample_backend.services.waveform_alignment import suggest_calibration
from sample_backend.services.waveform_detection import extract_trace, WaveSettings, WaveformDetector
from sample_backend.services.waveform_profile import WaveProfile


def verify(path, single=False):
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    entries = manifest['segments'][:1] if single else manifest['segments']
    t0 = perf_counter()
    store = VideoSourceStore()
    store.save(VideoSourceSettings(kind='csv'), csv_path=str(path),
               recording_part=entries[0]['file'] if single else '*')
    cap = RawWaveCapture(VideoSourceStore().current())
    elapsed = perf_counter() - t0
    count = valid = 0
    try:
        rec = cap.recording
        assert rec.frames == sum(item['frames'] for item in entries)
        display = json.loads(path.with_name('crt_display_settings.json').read_text(encoding='utf-8-sig'))
        enabled = [i for i in range(4) if manifest['channel_mask'] & (1 << i)]
        for part in entries:
            raw = np.memmap(path.with_name(part['file']), offset=HEADER.size, mode='r',
                            dtype='<f4', shape=(part['frames'], len(rec.channels)))
            try:
                for block in rec.blocks(count, count+len(raw)):
                    assert block.start == count
                    offset = count - part['start_index']
                    expected = raw[offset:offset+len(block.samples)]
                    assert np.array_equal(block.samples, expected)
                    x, y, mask = cap.pipeline.gated(block)
                    assert np.array_equal(x, expected[:, enabled.index(display['xChannel'])])
                    assert np.array_equal(y, expected[:, enabled.index(display['yChannel'])])
                    if len(enabled) >= 3 and display['ttlMode'] == 'active_low':
                        assert np.array_equal(mask, expected[:, enabled.index(display['ttlChannel'])] < .2)
                    else:
                        assert mask.all()
                    count += len(expected)
                    valid += int(mask.sum())
            finally:
                raw._mmap.close()
        assert count == rec.frames
        ok, frame = cap.read()
        assert ok and cap.continuity_unverified
        assert np.array_equal(cap.pipeline.trace, extract_trace(frame, WaveSettings()))
        proposal = suggest_calibration(cap.pipeline.trace)
        assert proposal is not None
        profile = WaveProfile(layout=proposal['layout'], settings={'height_anchor': proposal['height_anchor']})
        legacy = WaveformDetector(profile.layout, profile.settings)
        direct = WaveformDetector(profile.layout, profile.settings)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        seen = passed = compared = differences = 0
        t0 = perf_counter()
        while cap.advance():
            summary = cap.summary
            assert summary['start_index'] == seen
            seen += summary['samples']
            passed += summary['valid']
            if not summary['geometry_updated']:
                continue
            t = (cap.index-1)/cap.fps
            a = legacy.process(cap.preview(), t)
            b = direct.process(None, t, trace_mask=cap.pipeline.trace)
            compared += 1
            differences += int(any(a[k] != b[k] for k in (
                'pixel_counts', 'baseline_pixels', 'bad_regions', 'tracked_bounds')))
        assert (seen, passed) == (count, valid)
        replay = perf_counter()-t0
        # 跨每个文件边界直接解码，并与同一位置再次跳转结果核对。
        for start in rec.starts[1:]:
            i = max(0, int(start/rec.rate*cap.fps)-1)
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            first = cap.read()[1]
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            assert np.array_equal(first, cap.read()[1])
        print(path.parent.name, len(entries), count, valid, rec.index is not None, compared, differences, round(replay, 2),
              round(elapsed, 2), flush=True)
    finally:
        cap.release()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path, nargs='+')
    parser.add_argument('--first-only', action='store_true')
    args = parser.parse_args()
    print('session parts samples valid indexed windows differences replay_s import_s')
    for path in args.manifest:
        with TemporaryDirectory() as root:
            os.environ['APP_DATA_DIR'] = root
            verify(path.resolve(), args.first_only)
