import numpy as np
import pytest

from zhuru_wave_backend.services.waveform_projection import accumulate, native_kernel


@pytest.mark.parametrize('cols', [2, 3, 4])
def test_dense_projection_add_subtract_and_boundaries(cols):
    if native_kernel() is None:
        pytest.skip('Optional native library not built')
    rng = np.random.default_rng(42)
    data = rng.uniform(-1.,1.,(55001,cols)).astype('f4')
    data[:1000] = 0
    data[1000:1002] = [[1.]*cols,[-1.]*cols]
    data[1002:1004] = [[.5]*cols,[-.5]*cols]
    valid = np.ones(len(data),bool)
    valid[2000::3] = False
    args = (data,(cols-1,0),valid,(-1.,1.,-1.,1.))
    got = np.zeros((480,640),np.int64)
    expected = np.zeros_like(got)
    for sign in [1,1,-1,-1]:
        accumulate(*args,sign,got)
        accumulate(*args,sign,expected,native=False)
        np.testing.assert_array_equal(got, expected)
    assert not got.any()


def test_projection_rejects_wrong_buffers_and_accepts_strided_fallback():
    a=np.zeros((10000,3),np.float32)[::2]
    m=np.ones(len(a),bool)
    out=np.zeros((480,640),np.int64)
    args=(a,(0,1),m,(-1.,1.,-1.,1.),1)
    accumulate(*args,out)
    assert out.sum()==len(a)
    for invalid in [out[:100],out.astype('i4'),out[:,::-1]]:
        with pytest.raises(ValueError):
            accumulate(*args,invalid)
    with pytest.raises(ValueError):
        accumulate(a,(0,4),m,(-1.,1.,-1.,1.),1,out)


def test_invalid_coordinates_cannot_wrap_rows():
    samples = np.full((4200,2), 100., dtype='f4')
    samples[0] = 0
    samples[1,1] = np.nan
    for native in (True,False):
        density = np.zeros((480,640),np.int64)
        accumulate(samples,(0,1),np.ones(len(samples),bool),(-1,1,-1,1),1,density,native=native)
        assert density[240,320] == density.sum() == 1
