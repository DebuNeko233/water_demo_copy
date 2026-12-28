"""同步波形输入配置。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from uuid import uuid4
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from zhuru_wave_backend.core.config import data_directory
from .wave_errors import InvalidFrame
from .recording_bundle import recording_path as unpack_path
from .recording_session import RecordingSession, save_recording, discard_recording


LIVE_WAVES = ('live_demo', 'hantek')
LIVE_SOURCES = LIVE_WAVES


class VideoSourceSettings(BaseModel):
    kind: Literal['demo', 'csv', 'live_demo', 'hantek'] = 'csv'
    device_rate: Literal[50000, 125000, 250000, 500000, 1250000, 2500000, 5000000, 12500000] = 1250000
    device_block_size: Literal[4096, 8192] = 8192
    # 实机与导入分别记住主画面叠加时长，均不改变检测用的 raw_window_s。
    capture_window_ms: int = Field(default=250, ge=20, le=2000, strict=True)
    import_window_ms: int = Field(default=250, ge=20, le=2000, strict=True)
    device_ranges: tuple[int, int, int, int] = (8, 8, 8, 8)
    demo_case: str = 'normal'
    demo_seed: int = Field(default=42, ge=0, le=2147483647)
    demo_duration: float = Field(default=6, ge=1, le=12, allow_inf_nan=False)
    demo_sample_rate: int = Field(default=20000, ge=10000, le=40000)
    raw_window_s: float = Field(default=.5, ge=.02, le=2, allow_inf_nan=False)
    recording_start_s: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    recording_duration_s: float = Field(default=0, ge=0, le=86400, allow_inf_nan=False)
    auto_expand: bool = False  # 保留旧配置字段，按比例取景仅由监控按钮触发。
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

    @field_validator('device_block_size', mode='before')
    @classmethod
    def block_size_is_integer(cls, value):
        if type(value) is not int:
            raise ValueError('单次采样点数必须是整数')
        return value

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
        return self


def _group(source: VideoSourceSettings) -> str:
    return 'demo' if source.kind == 'live_demo' else source.kind


def _profiles(source: VideoSourceSettings, saved: dict) -> dict[str, VideoSourceSettings]:
    # 旧版只有一份坐标与通道，不能把录制的映射猜成硬件接线。保留可确定归属的专用字段。
    dedicated = {
        'hantek': {'device_rate', 'device_block_size', 'device_ranges', 'capture_window_ms'},
        'demo': {'demo_case', 'demo_seed', 'demo_duration', 'demo_sample_rate'},
        'csv': {'import_window_ms', 'recording_start_s', 'recording_duration_s', 'raw_id', 'raw_collector'},
    }
    profiles = {_group(source): source}
    for key, fields in dedicated.items():
        if key in profiles:
            continue
        if key in saved:
            candidate = VideoSourceSettings.model_validate(saved[key])
            if _group(candidate) == key:
                profiles[key] = candidate
                continue
        profiles[key] = VideoSourceSettings(kind=key, **source.model_dump(include=fields))
    return profiles


class VideoSourceStore:
    def __init__(self, path: Path | None = None):
        self.path = path or data_directory() / 'video' / 'source.json'
        self._lock = threading.RLock()
        saved = {}
        self._source = VideoSourceSettings()
        if self.path.is_file():
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            # 旧摄像头配置不能静默切到合成信号。停在未选择的文件来源。
            if saved.get('kind') in ('file', 'usb', 'rtsp'):
                saved = {'kind': 'csv'}
            self._source = VideoSourceSettings.model_validate(saved)
        self._profiles = _profiles(self._source, saved.get('profiles', {}))

    def editor(self) -> dict:
        with self._lock:
            return {'active': _group(self._source),
                    'profiles': {key: item.model_dump() for key, item in self._profiles.items()}}

    def current(self) -> VideoSourceSettings:
        with self._lock:
            return self._source.model_copy()

    def public(self) -> dict:
        with self._lock:
            source = self._source
            result = {'kind': source.kind}
            if source.kind in ('demo', 'csv'):
                result['notice'] = ('模拟数据 · 非实测' if source.kind == 'demo' else
                                    '采集连续性未验证 · 仅判定已采窗口' if source.raw_collector else '导入 SCAN/BEAM 数据')
            if source.kind == 'live_demo':
                result['notice'] = '实时模拟 · 非实测'
            if source.kind == 'hantek':
                result['notice'] = 'HT6004BX 独立触发 · 连续性未验证'
            return result

    def save(self, settings: VideoSourceSettings, csv_text: str | None = None, csv_path: str | None = None,
             *, recording_part: str | None = None, manual_channels: bool = False,
             keep_import: bool = False) -> VideoSourceSettings:
        if csv_text is not None and csv_path is not None:
            raise ValueError('CSV 内容和文件路径不能同时提供')
        if csv_path is not None and settings.kind != 'csv':
            raise ValueError('请先选择导入数据来源')
        with unpack_path(csv_path) as csv_path, self._lock:
            imported = self._profiles['csv']
            previous_raw_id = imported.raw_id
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
                                           whole=info['part'] == '*', manual=manual_channels,
                                           manifest_selected=bool(info['parts']))
                            acquisition = {'format': 'zwraw-v1'}
                            # 仅本程序的连续模拟/普通 CSV 异常片段可沿用连续处理。硬件仍须按触发索引判定。
                            continuous = False
                            manifest = recording_copy.with_suffix('.session') / 'metadata.json'
                            if manifest.is_file():
                                meta = json.loads(manifest.read_text(encoding='utf-8-sig'))
                                continuous = (meta.get('incident_version') == 1
                                              and meta.get('source') in ('live_demo', 'incident')
                                              and meta.get('continuity') == 'CONTINUOUS'
                                              and not meta.get('break_offsets')
                                              and not manifest.with_name('capture_index.bin').exists())
                            np.savez_compressed(created, collector=not continuous, zwraw=True)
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
                    if not settings.raw_id or settings.raw_id != previous_raw_id:
                        raise ValueError('请先导入 CSV 或 ZWRAW 文件')
                    if (settings.scan_channel, settings.beam_channel) != (imported.scan_channel, imported.beam_channel):
                        raise ValueError('更改通道后请重新选择数据文件')
                    settings = settings.model_copy(update={'raw_collector': imported.raw_collector})
                    recording_path = data_directory() / 'video' / 'raw' / (settings.raw_id + '.zwraw')
                    if recording_path.is_file() or recording_path.with_suffix('.session').is_dir():
                        rec = RecordingSession(recording_path, settings)
                        try:
                            rec.frame_range(settings.recording_start_s, settings.recording_duration_s)
                        finally:
                            rec.close()
            else:
                # 旧客户端用原 raw_id 保留导入副本，空值表示释放。新版切换时显式保留，副本只挂在导入配置下。
                keep_import = keep_import or bool(settings.raw_id and settings.raw_id == previous_raw_id)
                settings = settings.model_copy(update={'raw_id': '', 'raw_collector': False})
            active = _group(settings)
            profiles = {**self._profiles, active: settings}
            if active != 'csv' and not keep_import:
                profiles['csv'] = imported.model_copy(update={'raw_id': '', 'raw_collector': False})
            # 当前来源仍放在顶层。其余两组在同一文件原子替换，失败时内存与磁盘都保留上一份。
            saved = settings.model_dump()
            saved['profiles'] = {key: item.model_dump() for key, item in profiles.items() if key != active}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(uuid4().hex + '.tmp')
            try:
                descriptor = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                    json.dump(saved, output, indent=2)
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
            self._profiles = profiles
            if previous_raw_id != profiles['csv'].raw_id:
                self.cleanup_previous(previous_raw_id)
            return self.current()

    def cleanup_previous(self, raw_id):
        # Windows 正在回放的映射文件可能暂时不能删除；API 关闭旧会话后再清理一次。
        with self._lock:
            if not raw_id or raw_id == self._profiles['csv'].raw_id:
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


def open_capture(source: VideoSourceSettings):
    if source.kind in LIVE_WAVES:
        raise InvalidFrame('请通过实时采集会话访问')
    if source.kind == 'csv' and not source.raw_id:
        raise InvalidFrame('请先导入 CSV、ZWRAW 或 metadata.json')
    from .raw_wave_capture import RawWaveCapture
    return RawWaveCapture(source)
