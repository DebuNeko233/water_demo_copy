"""把三通道历史录制按实际触发边界重新封装，验证实时接收和通道门控。"""
import argparse
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

import numpy as np

from zhuru_wave_backend.services.acquisition import HEADER, MAX_BLOCK_SIZE, decode
from zhuru_wave_backend.services.collector_recording import HEADER as FILE_HEADER
from zhuru_wave_backend.services.live_wave_capture import LiveWaveCapture
from zhuru_wave_backend.services.recording_metadata import _json, inspect_recording, session_headers, capture_index
from zhuru_wave_backend.services.video_source import VideoSourceSettings


def verify(path):
    meta = _json(path)
    files, count = session_headers(path, meta)
    display = _json(path.with_name('crt_display_settings.json'))
    _, info = inspect_recording(str(path), '*')
    source = VideoSourceSettings(kind='hantek', **info['mapping'],
                                 device_ranges=meta['hardware_range_indices'],
                                 device_rate=meta['actual_rate_hz'])
    cap = LiveWaveCapture(source, start=False)
    rate, mask = meta['actual_rate_hz'], meta['channel_mask']
    assert cap.reader.mask == mask == 7 and display['ttlMode']=='active_low'
    indices = [display['xChannel'], display['yChannel'], display['ttlChannel']]
    assert [*cap.window.columns, cap.window.ttlb_column] == indices
    valid = windows = rows = 0
    with ExitStack() as stack:
        index = capture_index(path.with_name('capture_index.bin'), count)
        assert index is not None
        stack.callback(index._mmap.close)
        # 按顺序读取分段。触发窗跨文件边界时拼接同一个触发的两段。
        parts = iter(files)
        remaining = 0
        for i, (first,n,host) in enumerate(index):
            first,n,host = int(first),int(n),int(host)
            assert first==rows and 0<n<=MAX_BLOCK_SIZE
            body = bytearray()
            while len(body)<n*12:
                if not remaining:
                    file,h = next(parts)
                    stream=stack.enter_context(file.open('rb'))
                    stream.seek(FILE_HEADER.size)
                    remaining=h.frames*12
                size=min(remaining,n*12-len(body))
                part=stream.read(size)
                assert len(part)==size
                body.extend(part)
                remaining-=size
            block = decode(BytesIO(HEADER.pack(b'ZVB1',1,mask,n,i,first,host,rate)+body),mask)
            assert (block.sequence,block.start,block.host_ms,block.rate)==(i,first,host,rate)
            assert block.samples.tobytes()==body
            visible=block.samples[:,indices[2]]<.2
            valid+=int(visible.sum())
            rows+=n
            if i%max(1,len(index)//64)==0 or i==len(index)-1:
                # 抽样跳转不模拟连续交付，独立核对每次触发。
                cap.previous=None
                cap.accept(block,cap.reader.stats())
                assert cap.quality=='ACQUISITION_CONTINUITY_UNVERIFIED'
                assert cap.summary['geometry_samples']==n and cap.summary['valid']==int(visible.sum())
                assert cap.summary['host_last_ms']==host and cap.summary['triggers']==1
                windows+=1
        assert rows==count and remaining==0
        print(path.parent.name, len(files), len(index), count, valid, windows, flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('manifests', nargs='+', type=Path)
    print('session parts triggers samples visible projections')
    for manifest in parser.parse_args().manifests:
        verify(manifest.resolve())
