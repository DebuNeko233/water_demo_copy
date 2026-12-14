"""Administrator-owned source selector. RTSP credentials stay on this machine.

The running source is chosen in Python, never from an operator-supplied URL.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from typing import Literal

import cv2
from pydantic import BaseModel, Field, model_validator

from sample_backend.core.config import data_directory
from .water_session import InvalidFrame
from .recording_session import RecordingSession, save_recording, discard_recording


LIVE_WAVES = ('live_demo', 'hantek')
LIVE_SOURCES = ('rtsp', 'usb', *LIVE_WAVES)


class VideoSourceSettings(BaseModel):
    kind: Literal['file', 'rtsp', 'usb', 'demo', 'csv', 'live_demo', 'hantek'] = 'file'
    device_rate: Literal[50000, 125000, 250000, 500000, 1250000, 2500000, 5000000, 12500000] = 1250000
    device_ranges: tuple[int, int, int, int] = (8, 8, 8, 8)
    demo_case: str = 'normal'
    demo_seed: int = Field(default=42, ge=0, le=2147483647)
    demo_duration: float = Field(default=6, ge=1, le=12, allow_inf_nan=False)
    demo_sample_rate: int = Field(default=20000, ge=10000, le=40000)
    raw_window_s: float = Field(default=.5, ge=.02, le=2, allow_inf_nan=False)
    recording_start_s: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    recording_duration_s: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    scan_min: float = Field(default=-3, ge=-1e6, le=1e6, allow_inf_nan=False)
    scan_max: float = Field(default=3, ge=-1e6, le=1e6, allow_inf_nan=False)
    beam_min: float = Field(default=-.2, ge=-1e6, le=1e6, allow_inf_nan=False)
    beam_max: float = Field(default=2.2, ge=-1e6, le=1e6, allow_inf_nan=False)
    scan_channel: Literal['X1', 'Y1', 'X2', 'Y2'] = 'X1'
    beam_channel: Literal['X1', 'Y1', 'X2', 'Y2'] = 'Y1'
    # 硬件和原生录制可保留同步第三路。两通道和旧配置默认不做消隐。
    ttlb_channel: Literal['', 'X1', 'Y1', 'X2', 'Y2'] = ''
    raw_id: str = Field(default='', pattern=r'^(?:[a-f0-9]{32})?$')
    raw_collector: bool = False
    rtsp_url: str = Field(default='', max_length=2048)
    usb_index: int = Field(default=0, ge=0, le=15)
    file_path: str = Field(default='', max_length=4096)

    @model_validator(mode='after')
    def check_source(self):
        from .raw_signal_simulation import SCENARIOS
        if self.demo_case not in {s.key for s in SCENARIOS}:
            raise ValueError('未知模拟场景')
        if self.demo_duration * self.demo_sample_rate > 240000:
            raise ValueError('模拟数据不能超过 240000 点')
        if self.scan_min >= self.scan_max or self.beam_min >= self.beam_max:
            raise ValueError('坐标下限必须小于上限')
        if self.scan_channel == self.beam_channel:
            raise ValueError('SCAN 和 BEAM 必须使用不同通道')
        if any(not 0 <= n <= 11 for n in self.device_ranges):
            raise ValueError('无效的硬件量程')
        if self.kind == 'hantek' and self.ttlb_channel in (self.scan_channel, self.beam_channel):
            raise ValueError('消隐通道须与两个信号通道分开')
        if self.kind == 'live_demo' and self.raw_window_s > self.demo_duration:
            raise ValueError('模拟周期不能短于形态统计窗口')
        if self.kind == 'file' and self.file_path:
            from .video_stream import VIDEO_SUFFIXES
            target = Path(self.file_path)
            if not target.is_absolute() or target.suffix.lower() not in VIDEO_SUFFIXES:
                raise ValueError('本地视频路径或格式无效')
        if self.kind == 'rtsp':
            try:
                parsed = urlsplit(self.rtsp_url)
                if (parsed.scheme.lower() != 'rtsp' or not parsed.hostname
                        or parsed.port is not None and not (1 <= parsed.port <= 65535)
                        or any(ord(ch) < 32 for ch in self.rtsp_url)
                        or '\\' in self.rtsp_url):
                    raise ValueError('RTSP 地址须以 rtsp:// 开头，并包含合法的主机')
            except ValueError as exc:
                raise ValueError('请输入有效的 RTSP 地址') from exc
        return self


class VideoSourceStore:
    def __init__(self, path: Path | None = None):
        self.path = path or data_directory() / 'video' / 'source.json'
        self._lock = threading.RLock()
        self._source = VideoSourceSettings()
        if self.path.is_file():
            self._source = VideoSourceSettings.model_validate_json(
                self.path.read_text(encoding='utf-8'))

    def current(self) -> VideoSourceSettings:
        with self._lock:
            return self._source.model_copy()

    def public(self) -> dict:
        with self._lock:
            source = self._source
            # Never leak URL username/password or camera host to an operator.
            result = {'kind': source.kind, 'usb_index': source.usb_index}
            if source.kind in ('demo', 'csv'):
                result['notice'] = ('模拟数据 · 非实测' if source.kind == 'demo' else
                                    '采集窗口连续性未验证，仅显示分区指标' if source.raw_collector else '导入 SCAN/BEAM 数据')
            if source.kind == 'live_demo':
                result['notice'] = '实时模拟 · 非实测'
            if source.kind == 'hantek':
                result['notice'] = 'HT6004BX 独立触发 · 连续性未验证，仅供复核'
            return result

    def save(self, settings: VideoSourceSettings, csv_text: str | None = None, csv_path: str | None = None,
             *, recording_part: str | None = None, manual_channels: bool = False) -> VideoSourceSettings:
        with self._lock:
            if csv_text is not None and csv_path is not None:
                raise ValueError('CSV 内容和文件路径不能同时提供')
            if csv_path is not None and settings.kind != 'csv':
                raise ValueError('请先选择导入数据来源')
            previous_raw_id = self._source.raw_id
            created = None
            recording_copy = None
            if settings.kind == 'csv':
                if csv_text is not None or csv_path is not None:
                    import numpy as np
                    raw_id = uuid4().hex
                    directory = data_directory() / 'video' / 'raw'
                    directory.mkdir(parents=True, exist_ok=True)
                    created = directory / (raw_id + '.npz')
                    try:
                        if csv_path is not None and (Path(csv_path).suffix.lower() == '.zwraw'
                                                     or Path(csv_path).name.lower() == 'metadata.json'):
                            from .recording_metadata import inspect_recording
                            # 保存时重新核对头部，避免使用另一个文件的通道预览。
                            recording, info = inspect_recording(csv_path, recording_part, manual=manual_channels)
                            if info['mapping']:
                                # 前端可编辑量程。未提供某一轴的范围时沿用采集端视野。
                                updates = dict(info['mapping'])
                                for axis in ('scan', 'beam'):
                                    keys = {axis+'_min', axis+'_max'}
                                    if keys <= info['ranges'].keys() and keys.isdisjoint(settings.model_fields_set):
                                        updates.update({key: info['ranges'][key] for key in keys})
                                settings = settings.model_copy(update=updates)
                            recording_copy = directory / (raw_id + '.zwraw')
                            save_recording(recording, recording_copy, settings,
                                           whole=recording_part == '*', manual=manual_channels,
                                           manifest_selected=bool(info['parts']))
                            acquisition = {'format': 'zwraw-v1'}
                            np.savez_compressed(created, collector=True, zwraw=True)
                        else:
                            if csv_path is not None:
                                from .raw_signal_file import read_signal_file
                                data, acquisition = read_signal_file(csv_path, settings.scan_channel, settings.beam_channel)
                            else:
                                from .collector_csv import read_signal_csv
                                data, acquisition = read_signal_csv(csv_text, settings.scan_channel, settings.beam_channel)
                            np.savez_compressed(created, data=data, collector=acquisition is not None,
                                                base=(acquisition or {}).get('original_start_index', 0))
                    except (OSError, ValueError):
                        created.unlink(missing_ok=True)
                        if recording_copy is not None:
                            discard_recording(recording_copy)
                        raise
                    settings = settings.model_copy(update={'raw_id': raw_id, 'raw_collector': acquisition is not None})
                else:
                    if not settings.raw_id or settings.raw_id != self._source.raw_id:
                        raise ValueError('请先导入 CSV 或 ZWRAW 文件')
                    if (settings.scan_channel, settings.beam_channel) != (self._source.scan_channel, self._source.beam_channel):
                        raise ValueError('更改通道后请重新选择数据文件')
                    settings = settings.model_copy(update={'raw_collector': self._source.raw_collector})
                    recording_path = data_directory() / 'video' / 'raw' / (settings.raw_id + '.zwraw')
                    if recording_path.is_file() or recording_path.with_suffix('.session').is_dir():
                        rec = RecordingSession(recording_path, settings)
                        try:
                            rec.frame_range(settings.recording_start_s, settings.recording_duration_s)
                        finally:
                            rec.close()
            if settings.kind == 'file' and settings.file_path:
                if not Path(settings.file_path).is_file():
                    raise InvalidFrame('所选本地视频不存在')
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(uuid4().hex + '.tmp')
            try:
                descriptor = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                    output.write(settings.model_dump_json(indent=2))
                os.replace(tmp, self.path)
            except OSError:
                if created is not None:
                    created.unlink(missing_ok=True)
                if recording_copy is not None:
                    discard_recording(recording_copy)
                raise
            finally:
                tmp.unlink(missing_ok=True)
            self._source = settings.model_copy()
            if previous_raw_id != settings.raw_id:
                self.cleanup_previous(previous_raw_id)
            return self.current()

    def cleanup_previous(self, raw_id):
        # Windows 正在回放的映射文件可能暂时不能删除；API 关闭旧会话后再清理一次。
        with self._lock:
            if not raw_id or raw_id == self._source.raw_id:
                return
            directory = data_directory() / 'video' / 'raw'
            try:
                discard_recording(directory / (raw_id + '.zwraw'))
            except OSError:
                pass
            try:
                (directory / (raw_id + '.npz')).unlink(missing_ok=True)
            except OSError:
                pass  # 不把旧缓存清理失败报告为导入失败。


def open_capture(source: VideoSourceSettings, file_path: str = '') -> cv2.VideoCapture:
    """Use only the configured capture class; no arbitrary filesystem/device URL."""
    if source.kind in LIVE_WAVES:
        raise InvalidFrame('实时采集只允许通过波形监控会话访问')
    if source.kind in ('demo', 'csv'):
        from .raw_wave_capture import RawWaveCapture
        return RawWaveCapture(source)
    if source.kind == 'file':
        from .video_stream import VIDEO_SUFFIXES
        target = Path(source.file_path or file_path)
        if not target.is_file() or target.suffix.lower() not in VIDEO_SUFFIXES:
            raise InvalidFrame('请选择本地视频文件')
        cap = cv2.VideoCapture(str(target))
    elif source.kind == 'rtsp':
        # CAP_FFMPEG is preferred for RTSP, and OpenCV can fall back if it
        # wasn't compiled with that backend.
        cap = cv2.VideoCapture(source.rtsp_url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(source.rtsp_url)
    else:
        cap = cv2.VideoCapture(source.usb_index, cv2.CAP_DSHOW) if os.name == 'nt' else cv2.VideoCapture(source.usb_index)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(source.usb_index)
    if not cap.isOpened():
        cap.release()
        raise InvalidFrame('视频源连接失败，请检查摄像头、RTSP 地址或驱动')
    if source.kind != 'file':
        # Some drivers ignore buffer size; do not claim a hard latency bound.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap
