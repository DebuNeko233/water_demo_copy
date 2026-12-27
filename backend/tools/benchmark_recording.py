"""在当前目录短测接收端分发和分段写盘。无需设备，不启动检测或预览。"""

import argparse
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from zhuru_wave_backend.services.acquisition import Acquisition, Chunk
from zhuru_wave_backend.services.playback import PlaybackLibrary
from zhuru_wave_backend.services.recording_hub import RecordingHub
from zhuru_wave_backend.services.video_source import VideoSourceSettings


def measure(rate, seconds, rows):
    # 重用只读样点，单独测量接收后的录制能力。原始块以序号区分。
    blocks = round(seconds * rate / rows)
    rng = np.random.default_rng(3407)
    pattern = rng.normal(size=(32, rows, 3)).astype('<f4')
    pattern.flags.writeable = False
    with TemporaryDirectory(dir=Path.cwd()) as tmp:
        path = Path(tmp)
        hub = RecordingHub(path)
        source = VideoSourceSettings(kind='hantek', ttlb_channel='X2', device_rate=rate, device_block_size=rows)
        reader = Acquisition(source)
        hub.attach(reader)
        key = hub.start(reader, False)['id']
        high = 0
        begin = time.monotonic()
        for i in range(blocks):
            due = begin + i * rows / rate
            if (delay := due - time.monotonic()) > 0:
                time.sleep(delay)
            reader.publish(
                Chunk(
                    i,
                    i * rows,
                    rate,
                    pattern[i % 32],
                    time.time_ns() // 1_000_000,
                    time.monotonic(),
                )
            )
            high = max(high, hub.status()['queued'])
        hub.shutdown()
        elapsed = time.monotonic() - begin
        result = hub.status()
        size = result['frames'] * 12
        print(
            f'native={result["native"]} rate={rate} rows={result["frames"]} '
            f'peak_queue={high} elapsed={elapsed:.3f}s MB/s={size / 1e6 / elapsed:.2f} '
            f'state={result["state"]} reason={result["reason"]}',
            flush=True,
        )
        if result['state'] != 'complete' or result['frames'] != rows * blocks:
            raise RuntimeError('写盘未跟上本次输入或未完成收尾')
        rec = PlaybackLibrary(path)
        info = rec.open(key, None)
        if info['frames'] != rows * blocks:
            raise RuntimeError('录制回读长度不匹配')
        origin = np.fromfile(
            path / key / 'source_index.bin', dtype='<u8', offset=8
        ).reshape(-1, 3)
        np.testing.assert_array_equal(origin[:, 0], np.arange(blocks))
        for i in range(0, blocks, 32):
            samples = rec.read(info['handle'], i * rows, 32 * rows)[0]
            np.testing.assert_array_equal(
                samples, pattern[: min(32, blocks - i)].reshape(-1, 3)
            )
        print('verified', blocks, 'blocks', info['segments'], 'segments', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--seconds', type=int, default=2, help='每档持续输入秒数，默认 2 秒'
    )
    parser.add_argument('--block-size', type=int, choices=(4096, 8192), default=8192)
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error('持续时间应为正数')
    for rate in (1_250_000, 12_500_000):
        measure(rate, args.seconds, args.block_size)
