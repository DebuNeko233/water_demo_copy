// 只生成可撤销的 XY 显示弧线。原始链接、时间步长和拟合样点始终保留。
import { profileArcs } from './scope-arc-profile.mjs'
import { extent } from './scope-trail.mjs'

export function arcY(arc,x) {
  const t=(x-arc.x)/arc.width
  return arc.y+t*(arc.a+t*(arc.b+t*arc.c))
}

// 优先沿用短切线。只有左右采样间隔和速度相符才接受较宽的几何容差。
// 先用六点抵抗端点抖动，再用四点复核曲率较大的侧边。
const primary={count:3,minLevel:.35,maxScore:.145,maxSkew:.52,clearance:.08,confirm:false}
const longer={count:5,minLevel:.30,maxScore:.21,maxSkew:.78,clearance:.025,confirm:true}
const shorter={...longer,count:3}

// 反向扫描、近垂直回扫和不稳定的切线不外推。
function tip(path,i,side,range,seam,{count,minLevel}) {
  if(!path?.steps || i+count*side<0 || i+count*side>=path.link.length) return
  const {xy,steps,link}=path
  const x=xy[2*i], y=xy[2*i+1]
  const offset=side*(x-range.cx)/range.w
  const level=(y-range.lo)/range.h
  if(offset<.012 || offset>.115 || level<minLevel || level>.93) return
  let ticks=0,xx=0,xySum=0,xxSum=0
  for(let k=1;k<=count;k++){
    const j=i+side*k, edge=side>0?j:j+1
    if(!link[edge] || !steps[edge]) return
    const dx=side*(xy[2*j]-x), dy=y-xy[2*j+1]
    if(dx<=xx || dy<-.006*range.h) return
    ticks+=steps[edge]
    xySum+=dx*dy
    xxSum+=dx*dx
    xx=dx
  }
  const slope=xySum/xxSum
  if(xx<.004*range.w || xx>.10*range.w || slope*range.w/range.h<.65) return
  let error=0
  for(let k=1;k<=count;k++){
    const j=i+side*k
    error=Math.max(error,Math.abs(y-xy[2*j+1]-slope*side*(xy[2*j]-x)))
  }
  if(error>.045*range.h) return
  return {path,i,seam,x,y,slope,speed:xx/ticks,error,drop:xx*slope,best:Infinity,next:Infinity}
}

// 在缺口下方多处比较左右实测侧边。不同高度的中点大幅漂移时拒绝配对。
function sideX(tip,side,y) {
  const {xy,link}=tip.path
  for(let i=tip.i;i+side>=0 && i+side<link.length;i+=side){
    const j=i+side
    if(!link[Math.max(i,j)] || Math.abs(i-tip.i)>2048) break
    const v=xy[2*j+1]
    if(v<=y) return xy[2*i]+(xy[2*j]-xy[2*i])*(y-xy[2*i+1])/(v-xy[2*i+1])
  }
}

function alignedSides({l,r},range) {
  const height=Math.min(l.y,r.y)-range.lo
  let low=Infinity, high=-Infinity
  for(const fraction of [.9,.75,.6,.45,.3]){
    const y=range.lo+height*fraction
    const x=sideX(l,-1,y), X=sideX(r,1,y)
    if(!(x<l.x && X>r.x)) return false
    const mid=(x+X)/2
    low=Math.min(low,mid)
    high=Math.max(high,mid)
  }
  return high-low<.014*range.w && Math.abs((low+high)/2-range.cx)<.025*range.w
}

// 比较局部步长分布。已抽稀的间隔只能提供旁证，不代表两个触发间的耗时。
function cadence(tip,side) {
  const {link,steps}=tip.path
  let n=0,total=0,squares=0,near=0
  for(let i=tip.i+Number(side>0);n<32 && link[i] && steps[i];i+=side) {
    total+=steps[i]
    squares+=steps[i]**2
    n++
    if(n===5) near=total
  }
  return {n,near,mean:total/n,cv:Math.sqrt(Math.max(0,n*squares/total**2-1))}
}

function consistent({l,r},confirm) {
  const a=cadence(l,-1), b=cadence(r,1)
  const n=Math.min(a.n,b.n)
  const ratio=Math.max(a.mean,b.mean)/Math.min(a.mean,b.mean)
  const diff=Math.abs(a.cv-b.cv)
  // 常规路径只排除显著冲突。点数太少或间隔恒定，均不足以支持放宽几何容差。
  if(!confirm) return n<8 || (ratio<=1.6 && diff<=.16)
  // 平缓的侧边即使绝对残差很小，若偏差相对局部落差过大也不能向外推算。
  if(l.error>.25*l.drop || r.error>.25*r.drop) return false
  // 整段均值相似仍可能来自不同扫描，单独复核紧贴断口的五个间隔。
  return n>=16 && ratio<=1.03 && diff<=.07 &&
    Math.max(a.near,b.near)<=1.2*Math.min(a.near,b.near) &&
    Math.min(a.cv,b.cv)>=.04 && Math.max(a.cv,b.cv)<=.6 &&
    Math.max(l.speed,r.speed)<=1.25*Math.min(l.speed,r.speed)
}

function candidate(l,r,range,{maxScore,maxSkew}) {
  const width=r.x-l.x, dy=r.y-l.y
  const speed=Math.abs(Math.log(l.speed/r.speed))
  if(width>.18*range.w || Math.abs(dy)>.105*range.h || speed>.6) return
  const a=width*l.slope, end=width*r.slope
  const b=3*dy-2*a+end, c=a-end-2*dy
  // 二阶导数是一次函数。两端都向下可保证整段只有一个峰。
  if(b>=0 || b+3*c>=0) return
  const t=a/(Math.sqrt(b*b-3*a*c)-b)
  const peak=l.y+t*(a+t*(b+t*c))
  const shift=Math.abs(l.x+width*t-range.cx)/width
  if(shift>.23 || peak>range.top || peak-Math.max(l.y,r.y)>.28*range.h) return
  const score=(Math.abs(dy)+l.error+r.error)/range.h+.18*shift+.06*speed+.03*Math.abs(Math.log(a/end))
  if(score>maxScore || Math.abs(Math.log(a/end))>maxSkew) return
  return {x:l.x,y:l.y,width,a,b,c,l,r,score}
}

function consider(tip,arc) {
  if(arc.score<tip.best) {
    tip.next=tip.best
    tip.best=arc.score
    tip.choice=arc
  } else tip.next=Math.min(tip.next,arc.score)
}

// 用弧线与直线段之差的极值检查穿越，包括两个端点都在弧线下方/上方的情形。
function intersects(arc,x,y,X,Y) {
  if(x>X) return intersects(arc,X,Y,x,y)
  const lo=Math.max(x,arc.x), hi=Math.min(X,arc.x+arc.width)
  if(hi<lo) return false
  if(X===x) return (arcY(arc,x)-y)*(arcY(arc,x)-Y)<=0
  const m=(Y-y)/(X-x)
  const diff=u=>arcY(arc,u)-(y+(u-x)*m)
  const start=diff(lo)
  if(start*diff(hi)<=0) return true
  // 拱弧是凹函数，内部只可能出现一个最大值。
  if(start>0) return false
  const {a,b,c,width}=arc
  const z=a-m*width
  if(z<=0 || z+2*b+3*c>=0) return false
  const u=arc.x+width*z/(Math.sqrt(b*b-3*c*z)-b)
  return u>lo && u<hi && diff(u)>=0
}

function crosses(arc,paths) {
  const hi=arc.x+arc.width
  let x,y
  for(const path of paths) {
    const {xy,link}=path
    for(let j=0;j<link.length;j++){
      const X=xy[j*2],Y=xy[j*2+1]
      if(link[j] && x!==undefined && !(X<arc.x && x<arc.x || X>hi && x>hi) &&
         !(path===arc.l.path && j===arc.l.i || path===arc.r.path && j===arc.r.i+1) &&
         intersects(arc,x,y,X,Y)) return true
      x=X; y=Y
    }
  }
  return false
}

// 两个候选共用的 SCAN 区间内，三次多项式之差在端点和驻点必须保持同号。
function overlap(p,q) {
  const x=Math.max(p.x,q.x), end=Math.min(p.r.x,q.r.x)
  if(x>=end) return false
  const diff=u=>arcY(p,u)-arcY(q,u)
  const start=diff(x)
  if(start*diff(end)<=0) return true
  const deriv=(a,u)=>{
    const t=(u-a.x)/a.width
    return (a.a+2*a.b*t+3*a.c*t*t)/a.width
  }
  const slope=t=>deriv(p,x+t*(end-x))-deriv(q,x+t*(end-x))
  const c=slope(0),a=2*(slope(1)+c-2*slope(.5)),b=slope(1)-c-a
  const root=Math.sqrt(b*b-4*a*c)
  const turns=Math.abs(a)<1e-10?[-c/b]:[(-b-root)/(2*a),(-b+root)/(2*a)]
  return turns.some(t=>t>0 && t<1 && start*diff(x+t*(end-x))<=0)
}

export function matchArcs(paths) {
  if(!paths.some(p=>p.seams?.length)) return []
  const bounds=extent(paths)
  if(!bounds) return []
  const [left,right,lo,top]=bounds
  const range={cx:(left+right)/2,w:right-left,h:top-lo,lo,top}
  if(!(range.w>0 && range.h>0)) return []
  const seams=[]
  for(let k=0;k<paths.length;k++){
    const p=paths[k]
    for(const i of p.seams??[]){
      if(!Number.isInteger(i) || i<0 || i>=p.link.length || p.link[i] || p.steps?.[i]!==0) continue
      const prev=i?p:paths[k-1]
      if(!prev || p.outside?.[i] || prev.outside?.[i?i-1:prev.link.length-1]) continue
      seams.push({prev,j:i?i-1:prev.link.length-1,p,i})
    }
  }
  for(const pass of [primary,longer,shorter]){
    const arcs=select(paths,range,seams,pass)
    if(arcs.length) return arcs
  }
  // 常规切线无法配对时才启用整侧拟合，仍需通过同一套几何和像素检查。
  const arcs=profileArcs(paths,seams,range)
    .filter(arc=>!crowded(arc,seams,range,.015) && !crosses(arc,paths))
  return disjoint(arcs)
}

// 邻近残段即使不够长、估不出切线，也能否决过近的配对。
function crowded({l,r},seams,range,clearance) {
  function near({xy},i) {
    const x=xy[2*i], y=xy[2*i+1]
    const end=x<range.cx?l:r
    return Math.abs(end.x-x)<.052*range.w && Math.abs(end.y-y)<clearance*range.h
  }
  return seams.some(s=>s!==l.seam && (near(s.prev,s.j) || near(s.p,s.i)))
}

function select(paths,range,seams,pass) {
  const ends=[],starts=[]
  for(const seam of seams) {
    const l=tip(seam.prev,seam.j,-1,range,seam,pass)
    const r=tip(seam.p,seam.i,1,range,seam,pass)
    if(l) ends.push(l)
    if(r) starts.push(r)
  }
  // 密集窗口限时。同窗相似端点只用于否决，不隔着其他扫描拼接。
  if(!ends.length || !starts.length || ends.length*starts.length>4096) return []
  for(const l of ends) for(const r of starts){
    const arc=candidate(l,r,range,pass)
    if(arc){ consider(l,arc); consider(r,arc) }
  }
  const result=[]
  for(const l of ends){
    const arc=l.choice
    if(!arc || arc.r.choice!==arc || arc.r.seam!==l.seam) continue
    if(Math.min(l.next,arc.r.next)-arc.score<.025 || crowded(arc,seams,range,pass.clearance)) continue
    if(!consistent(arc,pass.confirm) || !alignedSides(arc,range) || crosses(arc,paths)) continue
    result.push(arc)
  }
  return disjoint(result)
}

function disjoint(result) {
  return result.filter(arc=>!result.some(other=>other!==arc && overlap(arc,other)))
}

// 根据当前缩放检查最终像素，防止已有平滑线在两个采样点之间凸入候选弧线。
// 余辉不参与匹配。只在 putImageData 之后绘制，不向亮度累加器写入推算值。
export function drawArcs(scope,arcs) {
  if(!scope.fitLevel || !(scope.data.sample_rate>0)) return []
  arcs??=matchArcs(scope.history)
  if(!arcs.length) return []
  const {ctx,w,h,radius,sum}=scope
  const [left,right,low,high]=scope.data.bounds
  const sx=w*.925/(right-left), sy=h*.9/(high-low)
  const visible=[]
  for(const arc of arcs) {
    const x=w*.0375+(arc.x-left)*sx, y=h*.95-(arc.y-low)*sy
    const dx=arc.width*sx, Y=h*.95-(arc.r.y-low)*sy
    const n=Math.ceil(2*(dx+sy*(arc.a+arc.r.slope*arc.width)))
    if(dx<6*radius || !Number.isFinite(n) || n>12*(w+h)) continue
    let clear=true
    for(let i=1;i<n;i++){
      const t=i/n
      const u=x+t*dx,v=y-sy*t*(arc.a+t*(arc.b+t*arc.c))
      if(Math.hypot(u-x,v-y)<2*radius || Math.hypot(u-x-dx,v-Y)<2*radius) continue
      if(sum[Math.round(v)*w+Math.round(u)]>0){ clear=false; break }
    }
    if(!clear) continue
    // 三次 Hermite 与三次 Bézier 等价，两端切线均由实测段估计。
    ctx.beginPath()
    ctx.moveTo(x,y)
    ctx.bezierCurveTo(x+dx/3,y-sy*arc.a/3,x+2*dx/3,Y-sy*arc.r.slope*arc.width/3,x+dx,Y)
    ctx.strokeStyle='#51caff'
    ctx.lineWidth=radius
    ctx.stroke()
    visible.push(arc)
  }
  return visible
}
