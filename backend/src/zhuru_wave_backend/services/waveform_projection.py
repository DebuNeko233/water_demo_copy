"""大块交错 float32 直接投影。只从程序包固定位置加载，其他输入走 NumPy。"""
import ctypes as ct
from functools import lru_cache
import math
import os
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def native_kernel():
    if os.environ.get('ZEBO_DISABLE_NATIVE') == '1':
        return None
    name = 'zv_project.dll' if os.name == 'nt' else 'zv_project.so'
    try:
        lib = ct.CDLL(str(Path(__file__).resolve().with_name(name)))
        project = lib.zv_project_v1
    except (OSError, AttributeError):
        return None
    project.argtypes = [ct.c_void_p, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
                        ct.c_void_p, ct.POINTER(ct.c_double), ct.c_int, ct.c_void_p]
    project.restype = ct.c_int
    return project


def accumulate(samples, columns, visible, limits, sign, density, *, native=True):
    if (density.shape != (480, 640) or density.dtype != np.int64 or
            not density.flags.c_contiguous or not density.flags.writeable or
            not density.flags.aligned or visible.shape != (len(samples),) or
            visible.dtype != np.bool_ or sign not in (-1, 1)):
        raise ValueError('Invalid projection buffers')
    xcol, ycol = columns
    xmin, xmax, ymin, ymax = limits
    if (samples.ndim != 2 or not 0 <= xcol < samples.shape[1] or
            not 0 <= ycol < samples.shape[1] or xcol == ycol or
            not xmin < xmax or not ymin < ymax or
            not all(map(math.isfinite, limits))):
        raise ValueError('Invalid projection mapping')
    if (native and 4096 <= len(samples) < 2**31 and samples.dtype == np.float32
            and samples.flags.c_contiguous and samples.flags.aligned
            and visible.flags.c_contiguous and 2 <= samples.shape[1] <= 4):
        project = native_kernel()
        if project is not None:
            bounds = (ct.c_double * 4)(*limits)
            if project(samples.ctypes.data, len(samples), samples.shape[1], xcol, ycol,
                       visible.ctypes.data, bounds, sign, density.ctypes.data) == 0:
                return
    x = np.rint(24 + (samples[:, xcol][visible].astype(float)-xmin)*592/(xmax-xmin))
    y = np.rint(456 - (samples[:, ycol][visible].astype(float)-ymin)*432/(ymax-ymin))
    # 重复命中必须累计，不能用高级索引 +=。
    inside = (x >= 0) & (x < 640) & (y >= 0) & (y < 480)
    if not inside.all():
        x, y = x[inside], y[inside]
    np.add.at(density.ravel(), y.astype(np.intp)*640+x.astype(np.intp), sign)
