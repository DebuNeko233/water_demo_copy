"""无索引的旧 HT6004BX 录制。仅在块边界与 ADC 码值均吻合时复核侧边。"""

import numpy as np

from .clipped import confirm_sides, side_features
from .metrics import evaluate

BLOCK = 4096
GROUP = 96 * BLOCK
STEP = 8 * 0.5 / 255  # 只兼容经码值核实的旧 500 mV/格录制，不能用显示缩放代替。
MISSING = {'status': 'UNKNOWN', 'phase': 'invalid', 'quality': 'missing_index'}


def supported(pipe):
    rec = pipe.recording
    meta = getattr(rec, 'metadata', {})
    n = meta.get('total_frames')
    return (
        meta.get('format') == 'zwraw-v1'
        and meta.get('source') == 'hantek_sdk_direct_normal'
        and meta.get('continuity') == 'UNVERIFIED_vendor_normal_trigger_windows_may_have_gaps'
        and 'hardware_volts_per_div' not in meta
        and getattr(rec, 'index', None) is None
        and not meta.get('break_offsets')
        and type(n) is int and n >= GROUP and n % BLOCK == 0
    )


def matches_grid(x, y):
    # 全局序号对齐，检查跳变确实集中在块边界。单凭总点数整除无法排除变长触发。
    across = np.abs(x[1:, 0] - x[:-1, -1])
    if np.mean(across > 0.2) < 0.25 or np.mean(np.abs(np.diff(x, axis=1)) > 0.2) > 0.02:
        return False
    # 2048 等短块同样会在 4096 的倍数处跳变，不能把两个短触发拼成一组。
    if np.mean(np.abs(x[:, BLOCK // 2] - x[:, BLOCK // 2 - 1]) > 0.2) >= 0.1:
        return False
    for values in (x, y):
        code = values / STEP
        rounded = np.rint(code)
        if not np.all((code >= -128.001) & (code <= 127.001) & (np.abs(code - rounded) < 0.001)):
            return False
        # 只有偶数码可能来自更大的量程，不能认作 500 mV/格。
        if not np.any(rounded.astype(np.int16) & 1):
            return False
    return True


def review(pipe, first, cfg):
    pieces = [pipe.gated(b) for b in pipe.blocks(first - pipe.base, first + GROUP - pipe.base)]
    x, y, gate = (np.concatenate(p).reshape(-1, BLOCK) for p in zip(*pieces))
    if not matches_grid(x, y):
        return MISSING.copy()
    blocks = list(zip(x, y, gate))
    row = evaluate(blocks, (STEP, STEP), cfg)
    if row['quality'] == 'ok' and row['hit'] is False:
        # 同一旧录制的峰高可上下移动。触轨不足 1% 且常规检查通过时，仍按侧边复核。
        lo, hi = np.percentile(x[gate], [1, 99])
        row = side_features([b for b in blocks if b[2].any()], (STEP, STEP), {k: row[k] for k in ('base', 'height', 'beam_rail', 'baseline_bounds')}, lo, hi, cfg,
                            quality='legacy_sides')
    elif row['quality'] != 'top_clipped':
        return MISSING.copy()
    return dict(row, inferred_blocks=True)


def completed(pipe, origin, first, end, cfg, previous):
    # 只复核新完成的整组，不跨跳转、不补时间戳。文件分段可以切在触发中间。
    aligned = origin + (-origin) % BLOCK
    start = aligned + max(0, (first - aligned) // GROUP) * GROUP
    for pos in range(start, end - GROUP + 1, GROUP):
        row = dict(review(pipe, pos, cfg), first_sample=pos, end_sample=pos + GROUP)
        previous = confirm_sides(row, previous)
        yield previous
