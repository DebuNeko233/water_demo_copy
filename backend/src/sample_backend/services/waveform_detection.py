"""七区观察使用原始点跟踪结果。旧七区主判定保留独立警戒框。"""
from dataclasses import dataclass, field
import math

import cv2
import numpy as np
from .waveform_alignment import active_geometry, align_trace
from .waveform_roles import role_features, PROFILE_BINS
from .waveform_algorithms import AlgorithmPlan
from .sample_check.settings import SampleSettings

PAIRS = ((1, 2), (3, 4), (5, 6))


@dataclass(frozen=True)
class BaselineROI:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self):
        if any(type(v) is not int for v in vars(self).values()):
            raise ValueError("Baseline coordinates must be integer source pixels")
        if not (self.x >= 0 and self.y >= 0 and self.width >= 16 and self.height >= 8):
            raise ValueError("Invalid baseline ROI")


@dataclass(frozen=True)
class WaveLayout:
    width: int
    height: int
    center_x: int
    top_y: int
    split_y: int
    bottom_y: int
    outer_half_width: int
    inner_half_width: int
    top_half_width: int
    baseline: BaselineROI | None = None

    def __post_init__(self):
        if any(type(v) is not int for k, v in vars(self).items() if k != 'baseline'):
            raise ValueError("Layout coordinates must be integer source pixels")
        if not (1 <= self.width <= 4096 and 1 <= self.height <= 4096
                and self.width * self.height <= 4_194_304):
            raise ValueError("Unsupported image dimensions")
        if not (0 <= self.top_y <= self.split_y - 8
                and self.split_y <= self.bottom_y - 8
                and self.bottom_y <= self.height):
            raise ValueError("Invalid vertical bounds")
        if not (8 <= self.inner_half_width <= self.outer_half_width - 8
                and 8 <= self.top_half_width <= self.outer_half_width
                and self.outer_half_width <= min(self.center_x, self.width - self.center_x)):
            raise ValueError("Invalid horizontal bounds")
        r = self.baseline
        if r is not None and (not isinstance(r, BaselineROI) or r.x+r.width > self.width or r.y+r.height > self.height):
            raise ValueError("Baseline ROI outside source image")

    def follow_top(self, shift):
        # 只平移顶框。保留手调厚度并限制在画面及侧框下沿内。
        shift = max(-self.top_y, min(shift, self.bottom_y - 8 - self.split_y))
        return ActiveLayout(**{**vars(self), 'top_y': self.top_y + shift,
                              'split_y': self.split_y + shift, 'side_top_y': self.split_y})

    def rectangles(self):
        return self._rectangles(self.split_y)

    def _rectangles(self, side):
        c, t, s, b = self.center_x, self.top_y, self.split_y, self.bottom_y
        o, i, u = self.outer_half_width, self.inner_half_width, self.top_half_width
        # 检测时顶框可以与固定侧框重叠或分离。
        return {
            1: (c-o, side, c-i, b), 2: (c+i, side, c+o, b),
            3: (c-i, side, c, b), 4: (c, side, c+i, b),
            5: (c-u, t, c, s), 6: (c, t, c+u, s),
        }


@dataclass(frozen=True, kw_only=True)
class ActiveLayout(WaveLayout):
    """仅用于当前帧。侧框上沿与顶框下沿分离，不写入工位标定。"""
    side_top_y: int

    def __post_init__(self):
        super().__post_init__()
        if type(self.side_top_y) is not int or not 0 <= self.side_top_y <= self.bottom_y - 8:
            raise ValueError('Invalid fixed side row')

    def rectangles(self):
        return self._rectangles(self.side_top_y)


@dataclass(frozen=True)
class WaveSettings:
    # 新建配置直接采用区域分工；旧应用配置由 profile 入口统一迁移。
    role_detection: bool = True
    algorithm_modes: dict[str, str] = field(default_factory=dict)
    role_reference: tuple[tuple[tuple[float, float] | None, ...], ...] = ()
    expansion_min_pixels: int = 96
    side_error_px: float = 1.5
    top_error_px: float = 4.
    # Empty ranges mean no approved reference; do not report OK.
    entropy_ranges: tuple[tuple[float, float], ...] = ()
    symmetry_min: tuple[float, float, float] = (.75, .75, .75)
    tolerance_ratio: float = .05
    min_pixels: int = 12
    max_fill: float = .90
    grid_size: int = 8
    hue_min: int = 35
    hue_max: int = 95
    saturation_min: int = 65
    value_min: int = 90
    green_margin: int = 28
    ng_hold_s: float = .2
    recover_hold_s: float = .32
    baseline_min_pixels: int = 12
    # 原始主判定默认仅顶框跟随，手动重置可保留固定框。
    track_points: bool = True
    width_anchor: tuple[int, int, int] | None = None
    height_anchor: tuple[int, int] | None = None
    raw_check: SampleSettings = field(default_factory=SampleSettings)
    center_anchor: int | None = None

    def __post_init__(self):
        if self.height_anchor is not None and (
                len(self.height_anchor) != 2 or any(type(v) is not int for v in self.height_anchor)
                or not 0 <= self.height_anchor[0] < self.height_anchor[1] < 4096):
            raise ValueError('Invalid height anchor')
        if self.center_anchor is not None and (
                self.height_anchor is None or type(self.center_anchor) is not int
                or not 0 <= self.center_anchor < 4096):
            raise ValueError('Invalid center anchor')
        if type(self.track_points) is not bool or (self.width_anchor is not None and (
                self.height_anchor is None or len(self.width_anchor) != 3 or
                any(type(v) is not int or not 8 <= v <= 2048 for v in self.width_anchor))):
            raise ValueError('Invalid point tracking configuration')
        AlgorithmPlan(self.algorithm_modes)
        if (type(self.role_detection) is not bool or len(self.role_reference) not in (0, 4)
                or any(len(p) != PROFILE_BINS or sum(r is not None for r in p) < .6*PROFILE_BINS
                       or any(r is not None and not (0 <= r[0] <= r[1] <= 4096) for r in p)
                       for p in self.role_reference)
                or type(self.expansion_min_pixels) is not int or not 1 <= self.expansion_min_pixels <= 4_194_304
                or not 0 <= self.side_error_px <= 4096 or not 0 <= self.top_error_px <= 4096):
            raise ValueError('Invalid role thresholds or envelope reference')
        if len(self.entropy_ranges) not in (0, 6) or any(
            not (0 <= low <= high <= 1) for low, high in self.entropy_ranges
        ):
            raise ValueError("Expected six normalized entropy ranges or none")
        if len(self.symmetry_min) != 3 or any(not 0 <= x <= 1 for x in self.symmetry_min):
            raise ValueError("Expected three symmetry thresholds")
        if not (0 <= self.tolerance_ratio <= .15 and 2 <= self.grid_size <= 8
                and self.min_pixels >= 1 and 0 < self.max_fill < 1
                and 0 <= self.hue_min <= self.hue_max <= 179
                and 0 <= self.saturation_min <= 255 and 0 <= self.value_min <= 255
                and 0 <= self.green_margin <= 255
                and 0 <= self.ng_hold_s <= 30 and 0 <= self.recover_hold_s <= 30
                and type(self.baseline_min_pixels) is int and 1 <= self.baseline_min_pixels <= 4_194_304):
            raise ValueError("Invalid waveform settings")


def extract_trace(bgr, settings):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (settings.hue_min, settings.saturation_min, settings.value_min),
                       (settings.hue_max, 255, 255))
    blue, green, red = cv2.split(bgr)
    # Signed arithmetic avoids overflow; reject red reference line and white glare.
    margin = green.astype(np.int16) - np.maximum(blue, red).astype(np.int16)
    mask[margin < settings.green_margin] = 0
    # Remove isolated pixels without eroding thin, valid traces.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = stats[:, cv2.CC_STAT_AREA] >= 3
    keep[0] = False
    return keep[labels]


def spatial_entropy(mask, grid=8):
    """Normalized Shannon entropy of foreground counts over a fixed grid."""
    y, x = np.nonzero(mask)
    if x.size == 0:
        return None
    h, w = mask.shape
    gy, gx = min(grid, h), min(grid, w)
    cells = (y * gy // h) * gx + (x * gx // w)
    counts = np.bincount(cells, minlength=gy*gx)
    p = counts[counts > 0] / x.size
    return float(np.clip(-np.sum(p * np.log2(p)) / math.log2(gy*gx), 0, 1)) if gy*gx > 1 else 0.0


def symmetry_score(left, right, tolerance_ratio=.03):
    """Bidirectional nearest foreground coverage after horizontal reflection."""
    if left.shape != right.shape:
        raise ValueError("Paired ROIs must have equal dimensions")
    right = np.ascontiguousarray(np.fliplr(right))
    if not left.any() or not right.any():
        return None
    radius = max(1, round(min(left.shape) * tolerance_ratio)) if tolerance_ratio else 0
    da = cv2.distanceTransform((~left).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    db = cv2.distanceTransform((~right).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return float(((db[left] <= radius).mean() + (da[right] <= radius).mean()) / 2)


def count_baseline_intrusion(frame, roi, settings):
    """Count green trace pixels inside the fixed forbidden region below the baseline."""
    mask = extract_trace(frame[roi.y:roi.y+roi.height, roi.x:roi.x+roi.width], settings)
    return int(mask.sum())


class WaveformDetector:
    def __init__(self, layout: WaveLayout, settings: WaveSettings | None = None):
        self.layout = layout
        self.settings = settings or WaveSettings()
        modes = self.settings.algorithm_modes
        # 旧版仅标定六区的方案不要求基线输入。显式启用则必须提供 ROI。
        if layout.baseline is None and 'baseline' not in modes:
            modes = {**modes, 'baseline': 'off'}
        self.plan = AlgorithmPlan(modes)
        self.reset()

    def reset(self):
        self.status = "WARMUP"
        self.last_time = None
        self.bad_since = None
        self.good_since = None

    def process(self, frame, time_s, *, trace_mask=None, signal=None, point_geometry=None):
        size = self.layout.height, self.layout.width
        if trace_mask is not None:
            if trace_mask.shape != size or trace_mask.dtype != bool:
                raise ValueError('Invalid geometry mask')
        elif frame.shape != (*size, 3) or frame.dtype != np.uint8:
            raise ValueError("Frame must be source-sized uint8 BGR")
        if not math.isfinite(time_s) or time_s < 0 or (
                self.last_time is not None and time_s <= self.last_time):
            raise ValueError("Frame timestamp must increase; reset after seek")
        # A large capture gap cannot establish continuous abnormal/normal time.
        if self.last_time is not None and time_s - self.last_time > .5:
            self.reset()
        self.last_time = time_s
        cfg = self.settings
        layout = self.layout
        tracking_lost = False
        bounds = tracked = None
        full_trace = trace_mask
        if point_geometry is not None:
            bounds, tracked = point_geometry
            layout = tracked or layout
        elif cfg.height_anchor is not None:
            if full_trace is None:
                full_trace = extract_trace(frame, cfg)
            bounds, tracked = align_trace(layout, cfg.height_anchor, full_trace)
            tracking_lost = tracked is None
            layout = tracked or layout
        rects = layout.rectangles()
        c, o, t, b = layout.center_x, layout.outer_half_width, layout.top_y, layout.bottom_y
        t = min(t, rects[1][1])
        trace = (full_trace[t:b, c-o:c+o] if full_trace is not None
                 else extract_trace(frame[t:b, c-o:c+o], cfg))
        masks, entropy, pixels, valid = {}, [], [], []
        for n, (x0, y0, x1, y1) in rects.items():
            mask = trace[y0-t:y1-t, x0-c+o:x1-c+o]
            masks[n] = mask
            count = int(mask.sum())
            ok = cfg.min_pixels <= count <= cfg.max_fill * mask.size
            pixels.append(count)
            valid.append(ok)
            entropy.append(spatial_entropy(mask, cfg.grid_size) if ok else None)
        symmetry = [symmetry_score(masks[a], masks[b], cfg.tolerance_ratio)
                    if valid[a-1] and valid[b-1] else None for a, b in PAIRS]
        bad_regions = [n for n, value in enumerate(entropy, 1)
                       if value is not None and cfg.entropy_ranges and
                       not cfg.entropy_ranges[n-1][0] <= value <= cfg.entropy_ranges[n-1][1]]
        bad_pairs = [f"{a}-{b}" for (a, b), value, threshold in zip(PAIRS, symmetry, cfg.symmetry_min)
                     if value is not None and value < threshold]
        invalid_regions = [n for n, ok in enumerate(valid, 1) if not ok]
        # 侧框距 R7 上沿至少 8 px 时，框底本身已避开基线，不再暗中截掉 15%。
        exclude_bottom = layout.baseline is None or layout.bottom_y > layout.baseline.y-8
        # 旧轮廓按相对高度比较。只调整统计分段，不移动侧框或采入框外的点。
        side_span = None
        if cfg.height_anchor and tracked and bounds:
            ref_top, ref_base = cfg.height_anchor
            scale = (bounds[1] - bounds[0]) / (ref_base - ref_top)
            end = bounds[1] - round((ref_base - layout.bottom_y) * scale)
            side_span = layout.split_y - self.layout.split_y, end - self.layout.split_y
        features = role_features(masks, cfg.max_fill, exclude_bottom, aligned=cfg.height_anchor is not None,
                                 side_span=side_span)
        roi = layout.baseline if not cfg.role_detection or "baseline" in self.plan.keys else None
        if roi is not None and trace_mask is not None:
            baseline_pixels = int(trace_mask[roi.y:roi.y+roi.height, roi.x:roi.x+roi.width].sum())
        else:
            baseline_pixels = count_baseline_intrusion(frame, roi, cfg) if roi is not None else None
        baseline_bad = baseline_pixels is not None and baseline_pixels >= cfg.baseline_min_pixels
        # 当基线整个跳过窄警戒区时，仍然能确认下移。
        if bounds is not None and roi and bounds[1] >= roi.y + roi.height:
            baseline_bad = True
        reports = {}
        scores = [None]*6
        reason = ''
        if cfg.role_detection:
            reports, bad_regions, invalid_regions, unknown = self.plan.run(
                {'features': features, 'signal': signal, 'masks': masks,
                 'baseline_bad': bool(baseline_bad) if roi is not None else None}, cfg)
            bad_pairs = []
            for key, offset in (('expansion', 0), ('contour', 2)):
                values = reports.get(key, {}).get('scores', [])
                scores[offset:offset+len(values)] = values
            # 基线只有作为主判据时才能绕过正常参考缺失。
            baseline_bad = (reports.get('baseline', {}).get('mode') == 'decide'
                            and 7 in reports['baseline']['hits'])
            if not any(m.any() for m in masks.values()) and not unknown:
                unknown = 'INVALID_TRACE'
        else:
            if baseline_bad:
                bad_regions.append(7)
            unknown = ('INVALID_TRACE' if invalid_regions else
                       'REFERENCE_REQUIRED' if not cfg.entropy_ranges else '')
        triggered = [key for key, report in reports.items()
                     if report['mode'] == 'decide' and report['triggered']]
        if tracking_lost and unknown not in ('ALGORITHM_ERROR', 'NO_DECISION_RULE'):
            unknown = 'HEIGHT_UNAVAILABLE'
            features = None
            scores = [None]*6
        if unknown and (not baseline_bad or unknown == 'ALGORITHM_ERROR'):
            self.status = "UNKNOWN"
            self.bad_since = self.good_since = None
            reason = unknown
        elif triggered or bad_regions or bad_pairs:
            self.good_since = None
            if self.bad_since is None:
                self.bad_since = time_s
            if time_s - self.bad_since >= cfg.ng_hold_s - 1e-9:
                self.status = "NG"
            elif self.status != "NG":
                self.status = "WARMUP"  # Current candidate is not yet confirmed.
        else:
            self.bad_since = None
            if self.good_since is None:
                self.good_since = time_s
            if time_s - self.good_since >= cfg.recover_hold_s - 1e-9:
                self.status = "OK"
            elif self.status != "NG":
                self.status = "WARMUP"
        return {"status": self.status, "reason": reason, "algorithms": reports, "triggered_algorithms": triggered, "time_s": time_s,
                "tracked_bounds": list(bounds[:2]) if bounds is not None else None,
                **active_geometry(tracked),
                "role_detection": cfg.role_detection, "role_features": features, "role_scores": scores,
                "entropy": entropy, "symmetry": symmetry, "pixel_counts": pixels,
                "invalid_regions": invalid_regions, "bad_regions": bad_regions,
                "bad_pairs": bad_pairs,
                "baseline_configured": roi is not None, "baseline_pixels": baseline_pixels,
                "baseline_bad": baseline_bad,
                "abnormal_run_s": 0.0 if self.bad_since is None else time_s - self.bad_since}


# OpenCV BGR equivalents of the fixed frontend region colors.
# Fill is only a visual identifier; existing borders still indicate status.
REGION_COLORS_BGR = (
    (255, 202, 72), (181, 214, 101), (111, 196, 247),
    (166, 146, 236), (243, 149, 173), (103, 154, 241),
)
REGION_FILL_OPACITY = 0.16


def render_waveform_frame(frame, layout, result):
    from dataclasses import replace
    if result.get('active_layout'):
        current = result['active_layout']
        roi = current.get('baseline')
        cls = ActiveLayout if 'side_top_y' in current else WaveLayout
        layout = cls(**{**current, 'baseline': BaselineROI(**roi) if roi else None})
    elif result.get('active_rows'):
        top, split, bottom = result['active_rows']
        layout = replace(layout, top_y=top, split_y=split, bottom_y=bottom,
                         center_x=result.get("active_center_x", layout.center_x))
    image = frame.copy()
    bad = set(result["bad_regions"])
    for pair in result["bad_pairs"]:
        bad.update(map(int, pair.split("-")))
    invalid = set(result["invalid_regions"])
    for n, (x0, y0, x1, y1) in layout.rectangles().items():
        # Blend only the copied display pixels, never the detector's input.
        roi = image[y0:y1, x0:x1]
        tint = np.empty_like(roi)
        tint[:] = REGION_COLORS_BGR[n-1]
        cv2.addWeighted(roi, 1-REGION_FILL_OPACITY, tint, REGION_FILL_OPACITY, 0, dst=roi)
        color = ((40, 50, 230) if n in bad else (0, 190, 255) if n in invalid
                 else (70, 200, 80) if result['status'] == 'OK' else (170, 170, 170))
        cv2.rectangle(image, (x0, y0), (x1-1, y1-1), color, 1)
        cv2.putText(image, str(n), (x0+3, y0+15), cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1, cv2.LINE_AA)
    if layout.baseline is not None:
        r = layout.baseline
        region = image[r.y:r.y+r.height, r.x:r.x+r.width]
        tint = np.full_like(region, (145, 210, 235))
        cv2.addWeighted(region, 1-REGION_FILL_OPACITY, tint, REGION_FILL_OPACITY, 0, dst=region)
        color = (40, 50, 230) if 7 in bad else (0, 190, 255) if 7 in invalid else (70, 200, 80)
        cv2.rectangle(image, (r.x,r.y), (r.x+r.width-1,r.y+r.height-1), color, 1)
        cv2.putText(image, '7', (r.x+3,r.y+15), cv2.FONT_HERSHEY_SIMPLEX, .45, color, 1, cv2.LINE_AA)
    return image
