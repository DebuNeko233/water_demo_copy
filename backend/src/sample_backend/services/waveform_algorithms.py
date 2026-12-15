"""可信源码注册判据。每个会话解析一次配置，帧处理不导入脚本、不查数据库。"""
from dataclasses import dataclass
from typing import Callable
import re
import math

from loguru import logger

from .waveform_roles import judge_contours


@dataclass(frozen=True)
class Evidence:
    hits: tuple[int, ...] = ()
    invalid: tuple[int, ...] = ()
    reason: str = ''
    scores: tuple[float | None, ...] = ()
    abnormal: bool = False


@dataclass(frozen=True)
class Algorithm:
    key: str
    title: str
    requires: tuple[str, ...]
    evaluate: Callable
    default: str = 'observe'
    decision_allowed: bool = True
    version: str = '1'  # 改变判据语义时递增，随事件保存。


def expansion(inputs, settings):
    values = inputs['features']['expansion_pixels']
    return Evidence(tuple(i+1 for i, v in enumerate(values) if v >= settings.expansion_min_pixels),
                    scores=tuple(values))


def contour(inputs, settings):
    scores, bad, invalid, reason = judge_contours(inputs['features'], settings)
    return Evidence(tuple(bad), tuple(invalid), reason, tuple(scores))


def baseline(inputs, settings):
    return Evidence((7,) if inputs['baseline_bad'] else ())


def trace_groups(inputs, settings):
    summary = inputs['signal']
    if summary.get('trace_state') == 'error':
        return Evidence(reason='ALGORITHM_ERROR')
    return Evidence(scores=(summary.get('trace_groups', 0),))


BUILTINS = (
    Algorithm('expansion', '外扩 · 区域 1 / 2', ('features',), expansion, 'decide'),
    Algorithm('contour', '侧边与顶部 · 区域 3–6', ('features',), contour, 'decide'),
    Algorithm('baseline', '基线入侵 · 区域 7', ('baseline_bad',), baseline, 'decide'),
    Algorithm('multi_trace', '多轨迹 · 原始采样', ('signal',), trace_groups, decision_allowed=False),
)


# 退役时移除 BUILTINS 条目并在此保留旧 ID，避免无声丢弃主判据。
RETIRED: frozenset[str] = frozenset()


def migrate_modes(modes):
    if not isinstance(modes, dict) or not RETIRED.intersection(modes):
        return modes
    if any(modes[key] not in ('off', 'observe') for key in RETIRED.intersection(modes)):
        raise ValueError('配置仍依赖退役的主判据，请先在原版本完成替换')
    return {key: mode for key, mode in modes.items() if key not in RETIRED}


class AlgorithmPlan:
    def __init__(self, modes, catalog=BUILTINS):
        keys = {a.key for a in catalog}
        if len(keys) != len(catalog) or set(modes) - keys or keys & RETIRED:
            raise ValueError('算法编号重复或配置包含未注册算法')
        self.enabled = []
        for algorithm in catalog:
            if (not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', algorithm.key)
                    or not callable(algorithm.evaluate)
                    or set(algorithm.requires) - {'features', 'masks', 'signal', 'baseline_bad'}):
                raise ValueError('无效算法声明')
            mode = modes.get(algorithm.key, algorithm.default)
            if mode == 'decide' and not algorithm.decision_allowed:
                raise ValueError('辅助算法不能参与总判定')
            if mode not in ('off', 'observe', 'decide'):
                raise ValueError('无效算法模式')
            if mode != 'off':
                self.enabled.append((algorithm, mode))
        self.keys = frozenset(a.key for a, _ in self.enabled)
        self.reported = set()

    def run(self, inputs, settings):
        reports, hits, invalid, reason = {}, set(), set(), ''
        active = False
        for algorithm, mode in self.enabled:
            key = algorithm.key
            if any(inputs.get(dep) is None for dep in algorithm.requires):
                result = Evidence(reason='INPUT_UNAVAILABLE')
            else:
                try:
                    result = algorithm.evaluate(inputs, settings)
                    if (not isinstance(result, Evidence) or not isinstance(result.reason, str)
                            or type(result.abnormal) is not bool
                            or not all(isinstance(v, tuple) for v in
                                       (result.scores, result.hits, result.invalid))
                            or any(v is not None and (type(v) not in (float, int) or not math.isfinite(v))
                                   for v in result.scores)
                            or any(type(i) is not int or not 1 <= i <= 7
                                   for i in (*result.hits, *result.invalid))):
                        raise ValueError('Invalid evidence')
                except Exception:
                    # 不记录输入、路径或原始异常；同会话同模块只记一次。
                    if key not in self.reported:
                        logger.warning('Waveform algorithm failed: {}', key)
                        self.reported.add(key)
                    result = Evidence(reason='ALGORITHM_ERROR')
            if result.invalid and not (result.reason or result.hits or result.abnormal):
                result = Evidence(invalid=result.invalid, reason='INVALID_TRACE', scores=result.scores)
            reports[key] = {'mode': mode, 'invalid': list(result.invalid), 'hits': list(result.hits), 'reason': result.reason,
                            'scores': list(result.scores), 'triggered': result.abnormal or bool(result.hits)}
            if mode == 'decide':
                active = True
                hits.update(result.hits)
                invalid.update(result.invalid)
                if not reason or result.reason == 'ALGORITHM_ERROR':
                    reason = result.reason
        return reports, sorted(hits), sorted(invalid), reason if active else 'NO_DECISION_RULE'
