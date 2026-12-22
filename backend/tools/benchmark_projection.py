"""比较相同门控结果下 XY 投影耗时。仅测内核，不代表设备或整机吞吐。"""
from statistics import median
from time import perf_counter

import numpy as np

from zhuru_wave_backend.services.waveform_projection import accumulate, native_kernel


def run():
    if native_kernel() is None:
        raise RuntimeError('请先运行 backend/native/build.py')
    rng = np.random.default_rng(3407)
    for n in (4096, 50000, 500000):
        samples = rng.uniform(-1., 1., (n, 3)).astype('f4')
        visible = samples[:, 1] < .2
        results, times = [], []
        for enabled in (False, True):
            density = np.zeros((480, 640), np.int64)
            elapsed = []
            for _ in range(24):
                t = perf_counter()
                accumulate(samples, (2, 0), visible, (-1., 1., -1., 1.), 1, density, native=enabled)
                elapsed.append((perf_counter()-t)*1000)
            results.append(density)
            times.append(median(elapsed[3:]))
        np.testing.assert_array_equal(*results)
        print(f'{n}: NumPy {times[0]:.3f} ms, native {times[1]:.3f} ms, {times[0]/times[1]:.2f}x')


if __name__ == '__main__':
    run()
