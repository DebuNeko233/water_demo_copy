"""生成中央隆起→升高展开→并入固定外轮廓的 SCAN/BEAM 模拟原始数据。
这是按视频外观构造的形态模型，不是由视频反演出的真实电压或设备频率。
仅依赖 NumPy；默认生成 30 s、200 kSa/s 三列 CSV。
"""
import argparse
from pathlib import Path
import numpy as np

SAMPLE_RATE = 200000
SCAN_HZ = 100.0
GROWTH_PERIOD = .65
BASELINE = .2
HEIGHT = 1.6


def smoothstep(v):
    z = np.clip(v, 0., 1.)
    return z*z*(3.-2.*z)


def profile(x, age):
    """同一曲线族：高度、底宽、顶宽均单调增加，无噪声时不交叉。"""
    q = np.clip(age, 0., 1.)
    height = HEIGHT * smoothstep(q / .58)
    base_half = 1.95 * q**.85
    top_half = 1.25 * (np.maximum(0., q - .48) / .52)**1.05
    ramp = (base_half - np.abs(x)) / np.maximum(base_half - top_half, 1e-12)
    return BASELINE + height * smoothstep(ramp)


def sample_block(start, count, sample_rate, scan_rng, beam_rng):
    t = np.arange(start, start+count, dtype=np.float64) / sample_rate
    scan = 2.5 * (1. - 4. * np.abs((SCAN_HZ*t) % 1. - .5))
    sweep = np.floor(t * (2.*SCAN_HZ) + 1e-8).astype(np.int64)
    slot = sweep % 8
    group_time = (sweep // 8) * 8. / (2.*SCAN_HZ)
    offsets = np.array([0., 0., .2, .4, .6, .8, 0., 0.])
    age = (group_time / GROWTH_PERIOD + offsets[slot]) % 1.
    # 临近外框时逐渐减速，让曲线自然靠拢，而非到边界突然跳走。
    age = 1. - (1. - age)**2
    # 每 8 次单向扫描，3 次描外框、5 次描不同生长阶段的内层。
    # 所有切换发生在扫描极端，那里 BEAM 都回到同一基线。
    age[(slot == 0) | (slot >= 6)] = 1.
    beam = profile(scan, age)
    scan += scan_rng.normal(0., .0007, count)
    beam += beam_rng.normal(0., .0018, count)
    return np.column_stack((t, scan, beam))


def generate(duration=1., sample_rate=SAMPLE_RATE, seed=42):
    return sample_block(0, int(round(duration*sample_rate)), sample_rate,
                        np.random.default_rng(seed), np.random.default_rng(seed+1))


def write_record(path, duration=30., sample_rate=SAMPLE_RATE, seed=42):
    count = int(round(duration*sample_rate))
    if not 1. <= duration <= 120. or not 10000 <= sample_rate <= 1000000 or count > 6000000:
        raise ValueError('需 1–120 秒、10 k–1 MSa/s，且不超过 600 万点')
    path = Path(path)
    if path.exists():
        raise FileExistsError('目标 CSV 已存在，请指定新的文件名')
    scan_rng, beam_rng = np.random.default_rng(seed), np.random.default_rng(seed+1)
    with path.open('w', encoding='utf-8', newline='') as output:
        output.write('time_s,scan,beam\n')
        for start in range(0, count, sample_rate):
            data = sample_block(start, min(sample_rate, count-start), sample_rate, scan_rng, beam_rng)
            np.savetxt(output, data, delimiter=',', fmt='%.10g')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('normal_rising_merge_30s_200kSa.csv'))
    parser.add_argument('--duration', type=float, default=30.)
    parser.add_argument('--sample-rate', type=int, default=SAMPLE_RATE)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    print(write_record(args.out, args.duration, args.sample_rate, args.seed))
