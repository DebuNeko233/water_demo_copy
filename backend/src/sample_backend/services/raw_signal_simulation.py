"""同步 SCAN/BEAM 演示信号；参数是任意单位，不代表设备电路或量程。"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    description: str


SCENARIOS = (
    Scenario('normal', '正常动态', '扫描下的轮廓宽度周期变化，带少量噪声'),
    Scenario('noise', '噪声扰动', '增加测量噪声，用于检查容错'),
    Scenario('small_shift', '小幅横移', '小幅位置变化，用于边界测试'),
    Scenario('center_shift', '整体横移', '束流轮廓向 SCAN 正方向偏移'),
    Scenario('dual_trace', '双轨迹轻微重叠', '逐扫描周期交替横移，两组中心相隔 0.15 个模拟单位'),
    Scenario('triple_trace', '三轨迹重叠', '三个中心循环横移，相邻间隔 0.13 个模拟单位'),
    Scenario('quad_trace', '四轨迹重叠', '四个中心循环横移，相邻间隔 0.13 个模拟单位'),
    Scenario('inner_shift', '内部轮廓横移', '仅窄轮廓发生横向偏移'),
    Scenario('baseline_down', 'BEAM 基线下降', 'BEAM 直流基线下降'),
    Scenario('beam_drop', 'BEAM 幅值下降', 'BEAM 有效幅值降低 28%'),
    Scenario('ripple', '平台纹波', 'BEAM 平台出现周期性起伏'),
    Scenario('scan_gain', 'SCAN 幅值变化', 'SCAN 幅值增加 15%'),
    Scenario('frequency', 'SCAN 频率变化', 'SCAN 频率增加 15%'),
    Scenario('delay', '通道延迟变化', 'BEAM 相对 SCAN 增加 0.4 ms 延迟'),
    Scenario('signal_loss', 'BEAM 信号丢失', 'BEAM 仅剩基线和微小噪声'),
    Scenario('intermittent', '异常后恢复', '2–4 s 基线下降，其余时间正常'),
)


def generate(case='normal', seed=42, duration=6.0, sample_rate=20000):
    if case not in {s.key for s in SCENARIOS}:
        raise ValueError('未知模拟场景')
    if not 1 <= duration <= 12 or not 10000 <= sample_rate <= 40000:
        raise ValueError('时长须为 1–12 s，采样率须为 10–40 kSa/s')
    if int(duration * sample_rate) > 240000:
        raise ValueError('单次最多生成 240000 点')
    rng = np.random.default_rng(seed)
    t = np.arange(int(duration * sample_rate), dtype=float) / sample_rate
    frequency = 100 * (1 + rng.uniform(-.003, .003))
    amplitude = 1 + rng.uniform(-.006, .006)
    if case == 'frequency':
        frequency *= 1.15
    if case == 'scan_gain':
        amplitude *= 1.15
    phase = (t * frequency) % 1
    scan = amplitude * (1 - 4 * np.abs(phase - .5))
    sweep = np.floor(t * frequency * 2)
    # 弦长变化 + 有限束斑边缘的几何示意；不把模拟形态解释为设备物理模型。
    chord = 1.06 * np.sin((sweep + seed * .7) * 2 * np.pi / 73)
    half_width = .70 * np.sqrt(np.maximum(0, 1 - chord**2))
    center = np.zeros_like(t)
    if case == 'center_shift':
        center += .16
    elif case == 'small_shift':
        center += .02
    elif case == 'dual_trace':
        center += .03 * (2*(np.floor(t*frequency) % 2)-1)
    elif case in ('triple_trace', 'quad_trace'):
        groups = 3 if case == 'triple_trace' else 4
        center += .052 * (np.floor(t*frequency) % groups - (groups-1)/2)
    elif case == 'inner_shift':
        center += .18 * (half_width < .58)
    beam = .5 * (np.tanh((scan - center + half_width) / .045)
                  - np.tanh((scan - center - half_width) / .045))
    if case == 'baseline_down':
        beam -= .12
    elif case == 'beam_drop':
        beam *= .72
    elif case == 'ripple':
        beam *= 1 + .16 * np.sin(13 * np.pi * (scan + 1))
    elif case == 'delay':
        beam = np.interp(t - .0004, t, beam, left=beam[0])
    elif case == 'signal_loss':
        beam *= 0
    elif case == 'intermittent':
        beam -= .12 * ((t >= 2) & (t < 4))
    scan += rng.normal(0, .001, len(t))
    beam += rng.normal(0, .025 if case == 'noise' else .006, len(t))
    return np.column_stack((t, 2.5 * scan, .2 + 1.6 * beam))
