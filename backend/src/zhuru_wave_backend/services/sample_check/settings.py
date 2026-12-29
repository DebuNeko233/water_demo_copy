"""原始检测项的注册表也是设置页的数据源。阈值沿用原配置的百分数单位。"""
from dataclasses import dataclass, field, fields
from math import isfinite
from typing import Literal

Mode = Literal['off', 'observe', 'decide']
HEIGHTS = tuple(range(20, 81, 5))


@dataclass(frozen=True)
class Rule:
    key: str
    title: str
    group: str
    default: Mode = 'decide'
    extra: tuple[tuple[str, str], ...] = ()


RULES = (
    Rule('center', '扫描中心偏移', '整体轮廓'),
    Rule('scan_span', '扫描宽度异常', '整体轮廓'),
    Rule('scan_speed', '扫描速度异常', '整体轮廓', 'observe'),
    Rule('symmetry', '左右不对称', '整体轮廓'),
    Rule('left_expansion', '左侧异常外扩', '外部轮廓'),
    Rule('right_expansion', '右侧异常外扩', '外部轮廓'),
    Rule('flank', '两侧斜率异常', '外部轮廓'),
    Rule('central_cross', '中央内弧交叉', '内部轮廓', 'decide', (('central_share', '换序配对占比'),)),
    Rule('inner_cross', '内部波形交叉', '内部轮廓', 'observe', (('cross_share', '交叉轨迹占比'),)),
    Rule('protrusion', '内部轮廓外伸', '内部轮廓', 'decide', (('nesting', '外伸轨迹占比'),)),
    Rule('inner_shift', '内部轮廓偏移', '内部轮廓'),
    Rule('dispersion', '轨迹异常离散', '内部轮廓', 'observe'),
    Rule('dual', '交叉', '多重波形', 'decide', (('fine_gap', '小间距复查'),)),
    Rule('multiple', '三重及以上交叉', '多重波形'),
    Rule('shoulder', '肩部尖峰', '顶部形态', 'decide', (('shoulder_share', '同侧复现占比'),)),
    Rule('depression', '顶部中央凹陷', '顶部形态'),
    Rule('notch', '顶部局部缺口', '顶部形态'),
    Rule('imbalance', '顶部左右倾斜', '顶部形态'),
    Rule('top_shift', '顶部整体升降', '顶部形态', 'off'),
    Rule('base_drop', '基线下移', '基线'),
    Rule('base_noise', '基线异常波动', '基线', 'observe'),
    Rule('loss', '波形消失', '信号状态'),
    Rule('timeout_s', '换片等待超时', '信号状态', 'observe'),
)
CATALOG = {r.key: r for r in RULES}


@dataclass(frozen=True)
class SampleSettings:
    mode: Mode = 'decide'
    timeout_s: int = 5
    shoulder: float = 5
    shoulder_share: float = 40
    depression: float = 25
    notch: float = 12
    imbalance: float = 12
    flank: float = 7.5
    base_drop: float = 8
    scan_span: float = 12
    scan_speed: float = 15
    protrusion: float = 2.5
    nesting: float = 30
    center: float = 10
    symmetry: float = 10
    left_expansion: float = 42.5
    right_expansion: float = 42.5
    central_cross: float = 15
    central_share: float = 20
    inner_cross: float = 1.5
    cross_share: float = 15
    inner_shift: float | None = None
    dispersion: float = 10
    dual: float = 2.5
    fine_gap: float = 1.25
    multiple: float = 2.5
    top_shift: float = 20
    base_noise: float = 5
    loss: float = 8
    sections: tuple[int, ...] = HEIGHTS
    check_modes: dict[str, Mode] = field(default_factory=dict)

    def __post_init__(self):
        if self.mode not in ('off', 'observe', 'decide'):
            raise ValueError('无效原始波形判定方式')
        if type(self.timeout_s) is not int or not 1 <= self.timeout_s <= 600:
            raise ValueError('换片等待应为 1 到 600 秒的整数')
        # 未保存过独立偏移阈值的旧工位沿用原公式，迁移后两项分别保存。
        if self.inner_shift is None:
            object.__setattr__(self, 'inner_shift', min(100, max(8, 3 * self.protrusion)))
        for f in fields(self):
            if f.name not in ('mode', 'timeout_s', 'sections', 'check_modes') and not 0.01 <= getattr(self, f.name) <= 100:
                raise ValueError('原始波形阈值应在 0.01% 到 100% 之间')
        if (len(set(self.sections)) != len(self.sections) or len(self.sections) < 3
                or any(type(h) is not int or h not in HEIGHTS for h in self.sections)):
            raise ValueError('请选择至少 3 个不同的有效截面')
        if any(k not in CATALOG or v not in ('off', 'observe', 'decide') for k, v in self.check_modes.items()):
            raise ValueError('未知检测项或模式')
        object.__setattr__(self, 'sections', tuple(sorted(self.sections)))
        object.__setattr__(self, 'check_modes', {r.key: self.check_modes.get(r.key, r.default) for r in RULES})

    @property
    def core(self):
        # 旧判据保持低、中、高三个比较位置。自定义时只在选中截面中选取。
        mid = min(range(1, len(self.sections)-1), key=lambda i: abs(self.sections[i]-50))
        return (min(self.sections[:mid], key=lambda h: abs(h-30)), self.sections[mid],
                min(self.sections[mid+1:], key=lambda h: abs(h-70)))

    def enabled(self, key):
        return self.check_modes[key] != 'off'

    def decides(self, key):
        return self.check_modes[key] == 'decide'

    def report(self, row, key, value, hit=None, *, limit=None):
        """记录独立读数。只有参与判定的命中可以进入确认器。"""
        if not self.enabled(key) or value is None or not isfinite(value):
            return False
        limit = getattr(self, key) if limit is None else limit
        hit = bool(value >= limit if hit is None else hit)
        row.setdefault('checks', {})[key] = dict(title=CATALOG[key].title, mode=self.check_modes[key],
                                                 level=float(value / limit), hit=hit)
        return self.decides(key) and hit
