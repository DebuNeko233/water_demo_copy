"""将旧版实测录制的 XY 增量显示包逐行送给 scripts/smoke/xy-arcs.mjs。"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from zhuru_wave_backend.services.recording_session import RecordingSession
from zhuru_wave_backend.services.scope_data import DisplayWindow
from zhuru_wave_backend.services.video_source import VideoSourceSettings
from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--ttl', default='', help='三通道录制传 X2，两通道省略')
    parser.add_argument('--window-ms', type=int, default=40, help='回放窗口长度（毫秒）')
    args = parser.parse_args()
    if args.window_ms <= 0:
        parser.error('--window-ms 必须大于 0')
    path = args.manifest.resolve()
    source = VideoSourceSettings(kind='csv', raw_window_s=args.window_ms / 1000, ttlb_channel=args.ttl)
    with closing(RecordingSession(path, source, manifest=path, external=True)) as recording:
        pipe = WaveformPipeline(source, recording.frames / recording.rate, recording=recording,
                                hi=recording.frames, unverified=True)
        cap = SimpleNamespace(source=source, pipeline=pipe)
        view = DisplayWindow()
        for frame in range(pipe.count):
            pipe.previous = pipe.window(frame)
            print(json.dumps(view.offline(cap), allow_nan=False))


if __name__ == '__main__':
    main()
