"""标定快照独立取景。只在用户保存后，检测会话才采用扩展后的电压坐标。"""
from copy import copy
from typing import Annotated

import numpy as np
from pydantic import AfterValidator, FiniteFloat

from .scope_data import snapshot_data
from .waveform_alignment import suggest_calibration
from .waveform_pipeline import AnalysisWindow, WaveformPipeline


AXES = ('scan_min', 'scan_max', 'beam_min', 'beam_max')


def validate_bounds(values):
    x0, x1, y0, y1 = values
    if not (-1e6 <= x0 < x1 <= 1e6 and -1e6 <= y0 < y1 <= 1e6):
        raise ValueError('标定坐标范围无效')
    return values


Bounds = Annotated[tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat], AfterValidator(validate_bounds)]


def bounds_of(source):
    return tuple(getattr(source, key) for key in AXES)


def projected_source(source, bounds):
    if bounds is None:
        return source
    return source.model_copy(update=dict(zip(AXES, bounds)))


def _extend(source, pipe, blocks, previous):
    # 先门控再统计完整极值，避免旧视野裁掉峰值。刷新时保留已拖动框的可见范围。
    limits = list(bounds_of(source))
    if previous:
        for i, v in enumerate(previous):
            limits[i] = (max if i % 2 else min)(limits[i], v)
    initial = limits.copy()
    for block in blocks:
        x, y, valid = pipe.gated(block)
        if not valid.any():
            continue
        for i, axis in ((0, x), (2, y)):
            values = axis[valid]
            limits[i] = min(limits[i], float(values.min()))
            limits[i+1] = max(limits[i+1], float(values.max()))
    # 只在越界的一侧留出余量。没有越界的快照沿用原标定坐标。
    for i in (0, 2):
        lo, hi = initial[i:i+2]
        pad = .1 * (limits[i+1] - limits[i])
        if limits[i] < lo:
            limits[i] = max(-1e6, limits[i] - pad)
        if limits[i+1] > hi:
            limits[i+1] = min(1e6, limits[i+1] + pad)
    return tuple(limits)


def calibration_snapshot(cap, profile, previous=None):
    pipe = cap.pipeline
    window = pipe.previous
    recording = pipe.recording
    hardware = cap.source.kind == 'hantek'
    if hardware:
        # 一次触发常只有半条边。快照按显示时长叠加，保留每次触发的断点。
        chunks = cap.calibration_chunks
        recording = copy(cap.window)
        recording.samples = np.concatenate([c.samples for c in chunks])
        recording.start_index = chunks[0].start
        recording.triggers = np.array([(c.start, len(c.samples), c.host_ms) for c in chunks], dtype='uint64')
        n = len(recording.samples)
        window = AnalysisWindow(0, n, 0, n)
        blocks = recording.blocks(0, n)
    else:
        blocks = pipe.blocks(*window.geometry)
    bounds = _extend(cap.source, pipe, blocks, previous)
    expanded = bounds != bounds_of(cap.source)
    if expanded or hardware:
        # 新建投影，不能改动在线检测的密度、定位缓存、显示队列或采集量程。
        source = projected_source(cap.source, bounds)
        view = WaveformPipeline(source, pipe.duration, recording=recording, data=pipe.data,
                                lo=pipe.lo, hi=window.stop if hardware else pipe.hi, base=pipe.base)
        view.project(window)
        cap = copy(cap)
        cap.source, cap.pipeline = source, view
    if profile.settings.raw_check.mode == 'decide':
        fit = cap.pipeline.points.fit(cap.source)
        # 原坐标中的手动偏移不适用于新视野，前端按实际电压重新投影原框。
        if expanded:
            profile = profile.model_copy(update={'layout': None})
        proposal = fit.suggestion(profile) if fit else None
    else:
        proposal = suggest_calibration(cap.pipeline.trace)
    return proposal, snapshot_data(cap)
