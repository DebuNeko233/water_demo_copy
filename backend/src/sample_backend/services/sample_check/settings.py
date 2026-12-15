from dataclasses import dataclass, fields
from typing import Literal


@dataclass(frozen=True)
class SampleSettings:
    # 旧方案保留主判据。新建方案由 WaveProfile 明确指定默认模式。
    mode: Literal['off', 'observe', 'decide'] = 'observe'
    timeout_s: int = 5
    depression: float = 25
    notch: float = 12
    imbalance: float = 12
    flank: float = 7.5
    base_drop: float = 8
    scan_span: float = 12
    scan_speed: float = 15
    protrusion: float = 2.5
    nesting: float = 30

    def __post_init__(self):
        if self.mode not in ('off', 'observe', 'decide'):
            raise ValueError('无效原始波形判定方式')
        if type(self.timeout_s) is not int or not 1 <= self.timeout_s <= 600:
            raise ValueError('换片等待应为 1 到 600 秒的整数')
        for field in fields(self):
            if field.name not in ('mode', 'timeout_s') and not 0.01 <= getattr(self, field.name) <= 100:
                raise ValueError('原始波形阈值应为 0.01% 到 100%')
