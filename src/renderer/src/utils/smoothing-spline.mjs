// Natural cubic smoothing spline, evaluated at the original (nonuniform) sample times.
// Reinsch form: (R + lambda Q'Q) z = Q'y, fitted values = y - lambda Qz.
// Only two off-diagonals are non-zero. Reuse the same bounded workspace for both axes.
const scales = [0, .72, 1.42, 2.70]
const blockSize = 16384

function solve(xy, out, axis, start, n, steps, mean, lambda, scratch) {
  const [diag, lower, second, z] = scratch
  let prevB = 0, prevC = 0, olderC = 0
  for (let i=0; i<n-2; i++) {
    const j = 2*(start+i)+axis
    const h = steps[start+i+1]/mean, k = steps[start+i+2]/mean
    const a = 1/h, c = 1/k, b = -a-c
    const d = (h+k)/3 + lambda*(a*a+b*b+c*c)
    const v = a*(xy[j]-xy[j+2]) + c*(xy[j+4]-xy[j+2])
    // LDLᵀ factorization followed by forward substitution.
    const r = i>1 ? lambda*a*olderC : 0
    second[i] = i>1 ? r/diag[i-2] : 0
    const l = i ? h/6 + lambda*(a*prevB+b*prevC) - r*lower[i-1] : 0
    lower[i] = i ? l/diag[i-1] : 0
    diag[i] = d - l*lower[i] - r*second[i]
    z[i] = v - (i ? lower[i]*z[i-1] : 0) - (i>1 ? second[i]*z[i-2] : 0)
    olderC = prevC
    prevB = b
    prevC = c
  }
  for (let i=n-3; i>=0; i--) {
    z[i] = z[i]/diag[i] - (i+1<n-2 ? lower[i+1]*z[i+1] : 0)
                        - (i+2<n-2 ? second[i+2]*z[i+2] : 0)
  }
  let left = 0
  for (let i=0; i<n; i++) {
    const right = i===n-1 ? 0 : ((i<n-2 ? z[i] : 0) - (i ? z[i-1] : 0))*mean/steps[start+i+1]
    const j = 2*(start+i)+axis
    out[j] = xy[j] - lambda*(right-left)
    left = right
  }
}

// Reject a missing clock rather than interpreting the display refresh rate as a sample rate.
export function smoothPath(xy, link, steps, rate, level) {
  if (!scales[level] || !(rate>0 && Number.isFinite(rate)) || steps?.length!==link.length) return xy
  const out = xy.slice()
  const scratch = Array.from({length:4},()=>new Float64Array(Math.min(link.length,blockSize)))
  for (let i=0;i<link.length;i++) if (!steps[i]) link[i]=0
  for (let start=0; start<link.length;) {
    let end=start+1, ticks=0
    while (end<link.length && link[end] && end-start<blockSize) ticks+=steps[end++]
    const n=end-start, duration=ticks*1e6/rate
    if (n>=8 && duration>=4) {
      const mean=ticks/(n-1), dt=duration/(n-1)
      // Normalize time by the mean sample period. For low-rate recordings
      // retain a small sample-scale floor, never exceeding 1/6 of the segment.
      const floor = rate < 500000 ? [0,.55,1,1.55][level] : 0
      const band = Math.max(scales[level]/dt, floor)
      for (let axis=0;axis<2;axis++) {
        const width=Math.min(band*(axis===0?2.3:1),(n-1)/6)
        solve(xy,out,axis,start,n,steps,mean,width**4,scratch)
      }
    }
    start=end
  }
  return out
}
