"""Admin-approved layout and thresholds; versioned atomic persistence."""
import os
import threading
import zipfile
import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from zhuru_wave_backend.core.config import data_directory
from .waveform_detection import WaveLayout, WaveSettings
from .calibration_view import Bounds
from .waveform_algorithms import migrate_modes


class WaveProfile(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    version: Literal[5] = 5
    layout: WaveLayout | None = None
    calibration_bounds: Bounds | None = None
    settings: WaveSettings = Field(default_factory=WaveSettings)

    @model_validator(mode='after')
    def validate_anchor(self):
        anchor = self.settings.height_anchor
        if anchor is not None and (not self.layout or not self.layout.baseline
                                   or anchor[1] >= self.layout.height or anchor[1]-anchor[0] < 24):
            raise ValueError('自动标定需要有效的顶部、基线和区域7')
        center = self.settings.center_anchor
        if center is not None and (not self.layout or center >= self.layout.width):
            raise ValueError('自动标定的中心必须在画面内')
        return self

    @model_validator(mode='before')
    @classmethod
    def migrate_region_numbering(cls, raw):
        # V1: 3/4 top, 5/6 inner. V2: 3/4 inner, 5/6 top.
        # Geometry is unchanged; thresholds must follow the physical regions.
        if not isinstance(raw, dict):
            return raw
        migrated = dict(raw)
        legacy = raw.get('version') in (1, 2, 3, 4)
        if legacy:
            migrated['version'] = 5
        layout = raw.get('layout')
        if isinstance(layout, dict) and isinstance(layout.get('baseline'), dict) and 'reference_y' in layout['baseline']:
            # The old R7 intentionally covered the baseline; it is unsafe as a forbidden ROI.
            migrated['layout'] = {**layout, 'baseline': None}
        settings = raw.get('settings')
        if isinstance(settings, WaveSettings):
            settings = asdict(settings)
        if isinstance(settings, dict):
            settings = dict(settings)
            # V4 曾将升级用户的原始判定保存为仅观察。旧工位和导入包只升级一次，
            # 保留原始阈值和七区设置，V5 后手动切换的模式按原样保存。
            check = settings.get('raw_check')
            if legacy and isinstance(check, dict) and check.get('mode') in ('observe', 'off'):
                settings['raw_check'] = {**check, 'mode': 'decide'}
            if 'algorithm_modes' in settings:
                settings['algorithm_modes'] = migrate_modes(settings['algorithm_modes'])
            settings.pop('baseline_down_px', None)
            if settings.get('role_detection') is False:
                # 旧熵判定不能继续将空的扩展框视为无效。保留用户框、提取参数和
                # 持续时间，只迁移区域分工所需阈值；休眠参考不视为已确认正常参考。
                defaults = WaveSettings()
                for key in ('expansion_min_pixels', 'side_error_px', 'top_error_px'):
                    settings[key] = getattr(defaults, key)
                settings['role_reference'] = []
            settings['role_detection'] = True
            migrated['settings'] = settings
        if raw.get('version') != 1:
            return migrated
        settings = migrated.get('settings')
        if isinstance(settings, dict):
            settings = dict(settings)
            ranges = settings.get('entropy_ranges')
            if isinstance(ranges, (list, tuple)) and len(ranges) == 6:
                settings['entropy_ranges'] = [ranges[i] for i in (0, 1, 4, 5, 2, 3)]
            symmetry = settings.get('symmetry_min')
            if isinstance(symmetry, (list, tuple)) and len(symmetry) == 3:
                settings['symmetry_min'] = [symmetry[i] for i in (0, 2, 1)]
            migrated['settings'] = settings
        return migrated


class WaveProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = path or data_directory() / 'waveform' / 'profile.json'
        self._lock = threading.RLock()
        if self.path.is_file():
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            self._profile = WaveProfile.model_validate(raw)
            if self._profile.model_dump(mode='json') != raw:
                # 一次性原子保存迁移结果，后续启动沿用，不依赖用户点模拟预设。
                self.save(self._profile)
        else:
            self._profile = WaveProfile()

    def current(self):
        with self._lock:
            return self._profile.model_copy(deep=True)

    def save(self, profile: WaveProfile):
        # Fully validated before replacing the previous on-disk record.
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(uuid4().hex + '.tmp')
            try:
                temp.write_text(profile.model_dump_json(indent=2), encoding='utf-8')
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
            self._profile = profile.model_copy(deep=True)
            return self.current()


ARCHIVE_NAME = 'waveform-profile-v5.json'
V4_ARCHIVE_NAME = 'waveform-profile-v4.json'
V3_ARCHIVE_NAME = 'waveform-profile-v3.json'
V2_ARCHIVE_NAME = 'waveform-profile-v2.json'
LEGACY_ARCHIVE_NAME = 'waveform-profile-v1.json'
MAX_PROFILE_BYTES = 64 * 1024


def export_wave_profile(profile, target):
    target = Path(target)
    if target.suffix.lower() != '.zip' or not target.is_absolute() or not target.parent.is_dir():
        raise ValueError('请选择有效的 ZIP 文件路径')
    tmp = target.with_name(uuid4().hex + '.tmp')
    try:
        with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(ARCHIVE_NAME, profile.model_dump_json())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def read_wave_profile(source):
    source = Path(source)
    if source.suffix.lower() != '.zip' or not source.is_absolute() or not source.is_file():
        raise ValueError('请选择有效的 ZIP 文件')
    if source.stat().st_size > MAX_PROFILE_BYTES:
        raise ValueError('配置文件过大')
    with zipfile.ZipFile(source) as z:
        infos = z.infolist()
        if (len(infos) != 1 or infos[0].filename not in (ARCHIVE_NAME, V4_ARCHIVE_NAME, V3_ARCHIVE_NAME, V2_ARCHIVE_NAME, LEGACY_ARCHIVE_NAME)
                or infos[0].file_size > MAX_PROFILE_BYTES):
            raise ValueError('不是受支持的波形配置 ZIP')
        return WaveProfile.model_validate_json(z.read(infos[0]))
