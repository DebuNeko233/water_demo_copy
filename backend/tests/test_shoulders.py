"""模拟平顶、单侧和双侧凸起。幅度取自量化前，主判定仍走原始点。"""
import numpy as np
import pytest

from zhuru_wave_backend.services.sample_check.settings import SampleSettings
from zhuru_wave_backend.services.sample_check.metrics import evaluate
from zhuru_wave_backend.services.sample_check.shoulders import shoulder_peaks


def sweeps(sides=(), n=24, *, outlier=False, amplitude=.32):
    x = np.linspace(-1.78, 1.78, 183)
    for i in range(n):
        height = 2.34 + .24 * np.sin(i)
        y = .65 + height / (1 + np.exp((abs(x) - 1) / .079))
        for sign in sides:
            y += amplitude * np.exp(-.5 * ((x - sign * .7) / .05)**2)
        if outlier:
            y[56] += .65
        yield x, np.round(y * 255 / 16) * 16 / 255, np.ones(len(x), bool)


@pytest.mark.parametrize('sides,votes', [((-1,), [24, 0]), ((1,), [0, 24]), ((1, -1), [24, 24])])
def test_peaks_in_real_evaluator(sides, votes):
    hit = evaluate(list(sweeps(sides)), (.03, 16 / 255), SampleSettings())
    assert hit['hit'] and hit['checks']['shoulder']['hit']
    assert hit['shoulder_votes'] == votes


@pytest.mark.parametrize('example', ['moving','impulse','isolated','weak','gate','few'])
def test_peak_guards(example):
    blocks = list(sweeps(outlier=example=='impulse'))
    if example=='isolated':
        blocks[:2] = list(sweeps((1,), n=2))
    if example=='weak':
        blocks = list(sweeps((1,), amplitude=.08))
    if example=='gate':
        blocks = list(sweeps((-1,)))
        for _, _, gate in blocks:
            gate[56] = False
    if example=='few':
        blocks = list(sweeps((-1,), n=2))
    row = {'base': .65, 'height':2.34, 'adc_step':16/255}
    assert not shoulder_peaks(blocks, SampleSettings(), row)
    assert not row.get('checks', {}).get('shoulder', {}).get('hit')


def test_sparse_and_modes():
    for mode in ('off','observe','decide'):
        row = {'base': .65, 'height':2.34, 'adc_step':16/255}
        cfg = SampleSettings(check_modes={'shoulder':mode})
        assert shoulder_peaks(list(sweeps((-1,), n=6)), cfg, row) == (mode=='decide')
        assert ('shoulder' in row.get('checks', {})) == (mode!='off')


@pytest.mark.parametrize('mode', ['off','observe'])
def test_reuse_and_fallback_match_for_sparse_peak(mode):
    cfg = SampleSettings(check_modes={'inner_cross': mode})
    row = evaluate(list(sweeps((1,), n=6)), (.03, 16 / 255), cfg)
    assert row['quality'] == 'ok' and row['hit'] is True
    assert row['shoulder_votes'] == [0, 6]
