"""离线模拟验证所得预设；和布局、量程、窗长成套使用，不替代现场标定。"""
from pathlib import Path

from .waveform_profile import WaveProfile
from .sample_check.settings import RULES

RAW_DISPLAY = {'raw_window_s': .04, 'scan_min': -3., 'scan_max': 3.,
               'beam_min': -.2, 'beam_max': 2.2}


def simulation_defaults():
    path = Path(__file__).resolve().parents[1] / 'resources' / 'rising_merge_defaults.json'
    return {
        'sample_rules': RULES,
        'id': 'screenshot-roles-v4-20261207',
        'profile': WaveProfile.model_validate_json(path.read_text(encoding='utf-8')),
        'display': dict(RAW_DISPLAY),
        'notice': '适用于中央隆起并入外框的模拟 CSV：200 kSa/s、640×480、0.04 s 窗口。'
                  '按截图标定：1/2 外侧扩展、3/4 两侧、5/6 窄顶条、7 基线下方。'
                  '将同时采用测试用七区域位置和量程；仅在使用七区轮廓判定时需要为实测数据建立正常参考。',
    }
