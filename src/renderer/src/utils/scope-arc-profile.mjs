/**
 * @typedef {{xy: Float32Array, link: Uint8Array, steps?: Uint16Array|null}} Trace
 * @typedef {{prev: Trace, j: number, p: Trace, i: number}} Seam
 * @typedef {{cx: number, w: number, lo: number, h: number, top: number}} RangeXY
 * @typedef {NonNullable<ReturnType<typeof flank>> & {seam: Seam}} Flank
 */
// 仅使用断口两侧同向连续的实测段。近端用于估计切线，整段用于核对运动和采样节奏。
/** @param {Trace} path @param {number} i @param {number} side @param {RangeXY} range */
function flank(path,i,side,range) {
  if(!path.steps || i<0 || i>=path.link.length) return
  const {xy,link,steps}=path
  const x=xy[2*i], y=xy[2*i+1]
  const offset=side*(x-range.cx)/range.w, level=(y-range.lo)/range.h
  if(offset<.01 || offset>.12 || level<.17 || level>.97) return
  const points=[], intervals=[]
  let ticks=0,xx=0,xySum=0,prev=0,drop=0
  for(let k=1;k<=80;k++){
    const j=i+k*side,edge=side>0?j:j+1
    if(j<0 || j>=link.length || !link[edge] || !steps[edge]) break
    const dx=side*(xy[j*2]-x),dy=y-xy[j*2+1]
    if(!(dx>0) || dx<prev-.003*range.w || dy<drop-.045*range.h) break
    drop=Math.max(dy,drop)
    prev=dx
    intervals.push(steps[edge])
    ticks+=steps[edge]
    points.push({dx,dy,ticks})
    if(k<=4){xx+=dx*dx;xySum+=dx*dy}
  }
  if(points.length<20 || drop<.65*(y-range.lo) || prev<.10*range.w) return
  const slope=xySum/xx
  if(!(slope>.15*range.h/range.w)) return
  return {path,i,x,y,slope,points,intervals}
}

/** @param {Flank} l @param {Flank} r @param {RangeXY} range */
function aligned(l,r,range) {
  const h=Math.min(l.y,r.y)-range.lo
  const centers=[]
  for(let k=0;k<12;k++){
    const y=range.lo+h*(.93-k*.06)
    const x=atHeight(l,-1,y),X=atHeight(r,1,y)
    if(x===undefined || X===undefined || !(x<l.x && X>r.x)) return false
    centers.push(((x+X)/2-range.cx)/range.w)
  }
  const mean=centers.reduce((a,b)=>a+b,0)/centers.length
  return Math.abs(mean)<.04 && Math.max(...centers)-Math.min(...centers)<=.025
}

/** @param {Flank} end @param {number} side @param {number} y */
function atHeight(end,side,y) {
  let dx=0,dy=0
  const target=end.y-y
  for(const p of end.points){
    if(p.dy>=target) return end.x+side*(dx+(p.dx-dx)*(target-dy)/(p.dy-dy))
    dx=p.dx;dy=p.dy
  }
}

// 两个端点固定，单跨三次 B 样条用两个自由参数表示。左右侧观测量按距离加权。
/** @param {Flank} l @param {Flank} r @param {number} width @param {number} dy */
function spline(l,r,width,dy) {
  let aa=0,ab=0,bb=0,ay=0,by=0
  for(const end of [l,r]){
    for(const p of end.points){
      const d=p.dx/width
      if(d>.85)break
      const t=end===l?-d:1+d
      const a=t*(1-t),b=a*(2*t-1),w=1/(1+(d/.26)**4)
      const y=end.y-p.dy-l.y-dy*t
      aa+=w*a*a;ab+=w*a*b;bb+=w*b*b
      ay+=w*a*y;by+=w*b*y
    }
  }
  const det=aa*bb-ab*ab
  if(det>1e-10) return [(ay*bb-ab*by)/det,(by*aa-ab*ay)/det]
}

// 完整轨迹在跨越缺口的九个截面都应在同一侧。只比较去掉端点连线后的拱高和偏斜。
/** @param {Trace[]} paths @param {Flank} l @param {Flank} r @param {number} width @param {RangeXY} range */
function neighbor(paths,l,r,width,range) {
  let nearest=Infinity,model
  for(const {xy,link} of paths){
    let n=0,start=0
    const v=[]
    for(let i=1;i<link.length;i++){
      const x=xy[2*i-2],X=xy[2*i]
      if(!link[i] || X<=x){n=0;continue}
      if(n===0){
        if(x>l.x || X<l.x)continue
        start=i-1
      }
      while(n<=8 && X>=l.x+width*n/8){
        const t=(l.x+width*n/8-x)/(X-x)
        v[n++]=xy[2*i-1]*(1-t)+xy[2*i+1]*t
      }
      if(n===9){
        n=0
        const a=v[0]-l.y,b=v[8]-r.y
        if(a*b<=0)return
        // 两个长线段也能填满九个截面，但不足以估计邻弧的弯曲程度。
        if(i-start<4)continue
        const dist=Math.max(Math.abs(a),Math.abs(b))/range.h
        if(dist>=nearest || dist>.3)continue
        const h=4*(v[4]-(v[0]+v[8])/2)
        const skew=(v[6]-v[2]-(v[8]-v[0])/2)*16/3
        if(h>0){nearest=dist;model=[h,skew]}
      }
    }
  }
  return model
}

// 对齐两侧等量的间隔，比较各分位数。相同均值可能掩盖长短步混杂。
// 显示抽稀也会产生规则步长，恒定或几乎恒定的间隔不能用于认定同源。
/** @param {Flank} l @param {Flank} r @param {number} n */
function intervalDistance(l,r,n) {
  const a=l.intervals.slice(0,n).sort((a,b)=>a-b)
  const b=r.intervals.slice(0,n).sort((a,b)=>a-b)
  let diff=0,sum=0
  for(let i=0;i<n;i++) {
    diff+=Math.abs(a[i]-b[i])
    sum+=a[i]+b[i]
  }
  return 2*diff/sum
}

/** @param {number[]} steps @param {number} n */
function variation(steps,n) {
  let sum=0,squares=0
  for(let i=0;i<n;i++){
    sum+=steps[i]
    squares+=steps[i]**2
  }
  return Math.sqrt(Math.max(0,n*squares/(sum*sum)-1))
}

/** @param {Flank} l @param {Flank} r @param {RangeXY} range */
function compatible(l,r,range) {
  const width=r.x-l.x
  if(width>.18*range.w || Math.abs(r.y-l.y)>.16*range.h)return false
  for(const [index,limit] of [[4,.22],[11,.15]]){
    const a=l.points[index],b=r.points[index]
    if(Math.abs(Math.log((a.dx/a.ticks)/(b.dx/b.ticks)))>limit)return false
  }
  const n=Math.min(l.points.length,r.points.length),m=Math.min(32,n)
  if(Math.min(variation(l.intervals,m),variation(r.intervals,m))<=.04)return false
  // 近端权重更大，远端提供独立于端点方向的整段核对。
  const cost=(2*intervalDistance(l,r,m)+intervalDistance(l,r,n))/3
  return cost<=.015 && aligned(l,r,range)
}

// 以端点弦为基准，比较 Hermite、样条和相邻实测弧线的拱高与左右偏斜。
// 限制偏斜系数小于拱高系数的 1/3，保证二阶导数在整段为负。
/** @param {Trace[]} paths @param {Flank} l @param {Flank} r @param {RangeXY} range */
function fit(paths,l,r,range) {
  const width=r.x-l.x,dy=r.y-l.y
  // 在端点弦上叠加 t(1-t)[h+k(2t-1)]，h 为四倍中点拱高。
  const H=width*(l.slope+r.slope)/2,K=dy-width*(l.slope-r.slope)/2
  const regression=spline(l,r,width,dy)
  if(!regression || regression[0]<=0)return
  const [B,C]=regression
  if(Math.abs(H-B)>.16*range.h || Math.abs(K-C)>.15*range.h)return
  const near=neighbor(paths,l,r,width,range)
  if(!near)return
  const [N,D]=near
  if(Math.abs(N-B)>.25*range.h || Math.abs(D-C)>.3*range.h)return
  // 同窗邻弧只作为形状参照，权重低于目标自身的两种估计。
  const h=.4*H+.4*B+.2*N
  const k=Math.max(-.32*h,Math.min(.32*h,.4*K+.4*C+.2*D))
  const a=dy+h-k,b=3*k-h,c=-2*k,end=h+k-dy
  if(!(a>0 && end>0))return
  const t=a/(Math.sqrt(b*b-3*a*c)-b)
  const peak=l.y+t*(a+t*(b+c*t))
  if(peak>range.top || Math.abs(l.x+t*width-range.cx)>.065*range.w)return
  return {x:l.x,y:l.y,width,a,b,c,l:{...l,slope:a/width},r:{...r,slope:end/width}}
}

// 只允许拼接同一采集交界的两端。另一交界也能解释任一端时，两者都不连。
/** @param {Trace[]} paths @param {Seam[]} seams @param {RangeXY} range */
export function profileArcs(paths,seams,range) {
  if(!seams.length || seams.length>512)return []
  const left=[],right=[]
  for(const seam of seams){
    const l=flank(seam.prev,seam.j,-1,range), r=flank(seam.p,seam.i,1,range)
    if(l)left.push({...l,seam})
    if(r)right.push({...r,seam})
  }
  if(!left.length || !right.length || left.length*right.length>4096)return []
  const candidates=[]
  for(const l of left){
    const r=right.find(end=>end.seam===l.seam)
    if(!r || !compatible(l,r,range))continue
    if(left.some(other=>other!==l && compatible(other,r,range)))continue
    if(right.some(other=>other!==r && compatible(l,other,range)))continue
    candidates.push([l,r])
  }
  // 对密集窗口限制全图扫描次数，超出时保留缺口。
  if(candidates.length>8)return []
  return candidates.map(([l,r])=>fit(paths,l,r,range)).filter(arc=>arc!==undefined)
}
