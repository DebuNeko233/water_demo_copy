"""带真值时间段的外观模拟；训练与留出集使用不同种子、幅值和扫描参数。"""
from dataclasses import asdict, dataclass

import numpy as np

from rising_merge import profile


@dataclass(frozen=True)
class Case:
    name: str
    split: str
    seed: int
    duration: float = 8.
    fault: str = 'normal'
    severity: float = 0.
    start: float = 2.
    end: float = 5.
    sample_rate: int = 200000

    def metadata(self):
        return asdict(self)


# 不以参数调优结果筛选这些异常；较小异常和短尖峰也要报告漏检。
SEVERITIES = {
    'asymmetry': ((.12, .28), (.18, .35)),
    'scan_gain': ((.08, .20), (.12, .25)),
    'beam_drop': ((.10, .25), (.16, .32)),
    'baseline_down': ((.04, .12), (.06, .18)),
    'noise': ((.02, .06), (.035, .08)),
    'delay': ((.00010, .00040), (.00020, .00055)),
    'signal_loss': ((1., 1.), (1., 1.)),
    'spike': ((.5, 1.), (.7, 1.2)),
    'one_side_expand': ((.08, .20), (.12, .25)),
    'side_dent': ((.06, .12), (.08, .16)),
    'symmetric_side_ripple': ((.05, .10), (.07, .14)),
    'top_shift': ((.04, .10), (.06, .14)),
    'top_tilt': ((.06, .12), (.08, .16)),
}


def cases(split):
    base = 100 if split == 'calibration' else 1000
    records = [Case(f'{split}_normal_{j}', split, base+j,
                    duration=8. if split == 'calibration' else 30.) for j in range(4)]
    for k, (fault, levels) in enumerate(SEVERITIES.items()):
        for j, severity in enumerate(levels[split != 'calibration']):
            records.append(Case(f'{split}_{fault}_{j}', split, base+20+10*k+j,
                                fault=fault, severity=severity,
                                start=3. if fault == 'spike' else 2.,
                                end=3.004 if fault == 'spike' else 5.))
    return records


def generate(case):
    rng = np.random.default_rng(case.seed)
    t = np.arange(round(case.duration*case.sample_rate), dtype=float)/case.sample_rate
    # 正常容差：扫描 99–101 Hz、生长周期 .58–.72 s、小幅偏置/增益及测量噪声。
    frequency = rng.uniform(99., 101.)
    period = rng.uniform(.58, .72)
    offset = rng.uniform(0., .8)
    u = t + offset
    scan = 2.5*(1.-4.*np.abs((frequency*u) % 1.-.5))
    sweep = np.floor(u*2*frequency+1e-8).astype(np.int64)
    slot = sweep % 8
    ages = ((sweep//8)*8/(2*frequency)/period +
            np.array([0., 0., .2, .4, .6, .8, 0., 0.])[slot]) % 1.
    ages = 1.-(1.-ages)**2
    ages[(slot == 0) | (slot >= 6)] = 1.
    beam = profile(scan, ages)
    active = (t >= case.start) & (t < case.end)
    severity = case.severity
    if case.fault == 'asymmetry':
        right = active & (scan > 0)
        beam[right] = .2 + (beam[right]-.2)*(1-severity)
    elif case.fault == 'scan_gain':
        scan[active] *= 1+severity
    elif case.fault == 'beam_drop':
        beam[active] = .2 + (beam[active]-.2)*(1-severity)
    elif case.fault == 'baseline_down':
        beam[active] -= severity
    elif case.fault == 'noise':
        beam[active] += rng.normal(0, severity, active.sum())
    elif case.fault == 'delay':
        delayed = np.interp(t-severity, t, beam)
        beam[active] = delayed[active]
    elif case.fault == 'signal_loss':
        beam[active] = .2
    elif case.fault == 'spike':
        beam[active] += severity*np.sin(np.pi*(t[active]-case.start)/(case.end-case.start))
    elif case.fault == 'one_side_expand':
        scan[active & (scan > 0)] *= 1+severity
    elif case.fault == 'side_dent':
        # 仅变形侧边，不能把同一 x 处的公共基线一同拉低，否则会被 R7 代检。
        gate = np.clip((beam[active]-.2)/.4, 0, 1)
        beam[active] -= severity*gate*np.exp(-((scan[active]-1.55)/.13)**2)
    elif case.fault == 'symmetric_side_ripple':
        gate = np.clip((beam[active]-.2)/.4, 0, 1)
        beam[active] += severity*gate*np.sin(30*np.abs(scan[active]))*np.exp(-((np.abs(scan[active])-1.55)/.28)**4)
    elif case.fault == 'top_shift':
        top = active & (beam > 1.4)
        beam[top] += severity*np.clip((beam[top]-1.4)/.2, 0, 1)
    elif case.fault == 'top_tilt':
        top = active & (beam > 1.4)
        beam[top] += severity*scan[top]*np.clip((beam[top]-1.4)/.2, 0, 1)
    elif case.fault != 'normal':
        raise ValueError(case.fault)
    scan = scan*rng.uniform(.997, 1.003)+rng.uniform(-.003, .003)
    beam = .2+(beam-.2)*rng.uniform(.99, 1.01)+rng.uniform(-.003, .003)
    scan += rng.normal(0, .0007, len(t))
    beam += rng.normal(0, rng.uniform(.0018, .0035), len(t))
    return np.column_stack((t, scan, beam))
