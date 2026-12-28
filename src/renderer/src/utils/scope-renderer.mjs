import { ScopeViewport } from './scope-viewport.mjs'
import { floatingFragments } from './scope-fragments.mjs'
import { drawArcs, matchArcs } from './scope-arcs.mjs'
import { Trail, extent, moved } from './scope-trail.mjs'
import { traceLinks, checkFitted } from './scope-links.mjs'
import { smoothPath } from './smoothing-spline.mjs'

// Each path carries interleaved little-endian voltage pairs followed by one link byte per point.
function bytes(encoded) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(encoded)
  const s = atob(encoded), out = new Uint8Array(s.length)
  for (let i=0; i<s.length; i++) out[i]=s.charCodeAt(i)
  return out
}

export function decode(encoded) {
  const buf=bytes(encoded), n=buf.length/9
  if (!Number.isInteger(n)) throw new Error('波形数据长度错误')
  const xy=new Float32Array(buf.buffer,buf.byteOffset,n*2)
  return {xy,link:buf.subarray(n*8)}
}
const colorRamp=new Uint8Array(4096*4);
for(let k=0;k<4096;k++){
 const s=k/90;
 colorRamp[4*k]=7+Math.round(53*(1-Math.exp(-s*.6))+118*(1-Math.exp(-s*.032)));
 colorRamp[4*k+1]=24+Math.round(230*(1-Math.exp(-s*1.08)));
 colorRamp[4*k+2]=36+Math.round(126*(1-Math.exp(-s*.72))+61*(1-Math.exp(-s*.045)));
 colorRamp[k*4+3]=255;
}
// 同一字节序下整像素复制，避免陡边反复逐通道写入。
const palette=new Uint32Array(colorRamp.buffer)
// Harmonic mean of consecutive sample differences. At an extremum the tangent
// is zero. Each coordinate stays within the two measured endpoint values.
function tangent(a,b) {
  return a*b>0 ? 2*a*b/(a+b) : 0
}

export class Scope {
 constructor(canvas,fitLevel=1){
  this.fitLevel=fitLevel;
  this.canvas=canvas;
  this.ctx=canvas.getContext('2d',{alpha:false,willReadFrequently:true});
  this.history=[];
 }
 resize(){
  const rect=this.canvas.getBoundingClientRect();
  if(!rect.width||!rect.height)return;
  const ratio=Math.max(2,window.devicePixelRatio||1);
  const w=Math.ceil(rect.width*ratio),h=Math.ceil(rect.height*ratio);
  if(w===this.w && h===this.h)return;
  this.w=this.canvas.width=w;this.h=this.canvas.height=h;
  this.frame=this.ctx.createImageData(w,h);
  this.sum=new Int32Array(w*h);
  // Narrow the XY glow while keeping the stroke core visible at fractional positions.
  this.radius=ratio*.70;
  this.weights=[];
  for(let fy=0;fy<8;fy++)for(let fx=0;fx<8;fx++){
   const pixels=[];
   for(let y=-Math.ceil(this.radius);y<=Math.ceil(this.radius);y++){
    for(let x=-Math.ceil(this.radius);x<=Math.ceil(this.radius);x++){
     const d=Math.hypot(x-fx/8,y-fy/8);
     const a=Math.round(132*Math.max(0,1-d/this.radius)**1.45);
     if(a)pixels.push(y*w+x,a);
    }
   }
   this.weights.push(pixels);
  }
  this.repaint();
 }
 stamp(x,y,direction){
  const ix=Math.floor(x),iy=Math.floor(y);
  if(ix<this.radius+1 || ix>=this.w-this.radius-1 || iy<this.radius+1 || iy>=this.h-this.radius-1)return;
  const p=iy*this.w+ix;
  const weights=this.weights[(Math.floor(y*8)&7)*8+(Math.floor(x*8)&7)];
  for(let i=0;i<weights.length;i+=2){
   const idx=p+weights[i];
   const total=this.sum[idx]+=direction*weights[i+1]
   if(!total && this.retiring) this.trail.keep(idx,weights[i+1])
   this.pixels[idx]=palette[Math.min(4095,total)]
  }
 }
 project(path) {
   const [left,right,low,high]=this.data.bounds
   const dx=this.w*.925/(right-left), dy=this.h*.9/(high-low)
   const {xy}=path
   const points=path.points=new Float64Array(xy.length)
   for (let i=0;i<xy.length;i+=2) {
     points[i]=this.w*.0375+(xy[i]-left)*dx
     points[i+1]=this.h*.95-(xy[i+1]-low)*dy
   }
 }
 // Draw only the interior of the edge ending at sample j of path i. Read
 // at most one connected neighbour on each side, even across packet seams.
 edge(i,j,dir) {
   const end=this.history[i]
   if (!end.link[j] || (!i && !j) || end.hidden?.has(j)) return
   const startIndex=j ? i : i-1
   const start=this.history[startIndex]
   const k=j ? j-1 : start.link.length-1
   if(start.hidden?.has(k))return
   const x=start.points[2*k], y=start.points[2*k+1]
   const X=end.points[2*j], Y=end.points[2*j+1]
   const dx=X-x, dy=Y-y
   const span=Math.max(Math.abs(dx),Math.abs(dy))
   if (span<=.78) return
   const before=k ? start : this.history[startIndex-1]
   const after=j+1<end.link.length ? end : this.history[i+1]
   const a=k ? k-1 : (before?.link.length??0)-1
   const b=after===end ? j+1 : 0
   let ax=dx, ay=dy, bx=dx, by=dy
   // Scale neighbouring slopes to the duration of a recovered gap before
   // applying the monotone Hermite limiter.
   const ticks=end.bridges?.has(j) ? end.steps[j] : 0
   if (before && start.link[k]) {
     const r=ticks && start.steps?.[k] ? ticks/start.steps[k] : 1
     ax=tangent((x-before.points[2*a])*r,dx)
     ay=tangent((y-before.points[2*a+1])*r,dy)
   }
   if (after?.link[b]) {
     const r=ticks && after.steps?.[b] ? ticks/after.steps[b] : 1
     bx=tangent(dx,(after.points[2*b]-X)*r)
     by=tangent(dy,(after.points[2*b+1]-Y)*r)
   }
   // Cubic Hermite interpolation in sample order (X can reverse direction).
   // Use the same spacing and brightness for straight and curved segments.
   const n=Math.ceil(span/.78)
   for(let step=1;step<n;step++) {
     const t=step/n, u=1-t, p=t*u*u, q=t*t*u
     this.stamp(x+dx*t+(ax-dx)*p+(dx-bx)*q,
                y+dy*t+(ay-dy)*p+(dy-by)*q,dir)
   }
 }
 apply(i,dir) {
   const {points,link,hidden,outside}=this.history[i]
   for(let j=0;j<link.length;j++) {
     if(outside?.[j] || hidden?.has(j))continue
     this.edge(i,j,dir)
     this.stamp(points[2*j],points[2*j+1],dir)
   }
 }
 // 增量隐藏或恢复时，段首的入边和段尾的出边都要更新。两端一起变化的边只处理一次。
 changeInk(masks,dir) {
   for(let i=0;i<this.history.length;i++){
     const p=this.history[i],indices=masks.get(p)
     if(!indices)continue
     for(const j of indices){
       if(p.outside?.[j] || p.hidden?.has(j))continue
       this.stamp(p.points[2*j],p.points[2*j+1],dir)
       this.edge(i,j,dir)
       const k=j+1<p.link.length?i:i+1
       const t=k===i?j+1:0
       if(k<this.history.length && !masks.get(this.history[k])?.has(t))this.edge(k,t,dir)
     }
   }
 }
 filterFragments() {
   if(!this.w || !this.data.sample_rate)return []
   // 先匹配，候选帧保留原来的全部侧边和像素遮挡检查。
   const arcs=this.fitLevel?matchArcs(this.history):[]
   const masks=this.data.protect_crossings ? new Map() : floatingFragments(this.history,this.data.bounds,!arcs.length)
   const previous=new Map()
   this.changeInk(masks,-1)
   for(const p of this.history){
     if(p.hidden)previous.set(p,p.hidden)
     p.hidden=masks.get(p)
   }
   this.changeInk(previous,1)
   return arcs
 }
 setFit(level) {
   if (this.fitLevel===level) return
   this.fitLevel=level
   if (!this.data || this.data.format==='time-f32le-v1') return
   this.reframe(this.data.bounds)
 }
 get viewBounds(){return this.viewport?.bounds}
 get viewState(){
   const v=this.viewport
   return {level:this.fitLevel,fitted_ratio:v?.fittedRatio,bounds:v?.bounds.slice(),previous:v?.previous?.slice(),
           checked:v?.checked,end:v?.end,min_height:v?.minHeight}
 }
 fitView(ratio){
   if(!this.viewport?.fit(ratio))return false
   this.manualView=true
   this.reframe(this.viewport.bounds)
   return true
 }
 adjustView({dx=0,dy=0,zoom=1,center=false}){
   const {width,height}=this.canvas.getBoundingClientRect()
   if(!width || !height || !this.viewport)return
   // 按屏幕像素换算为电压视野的位移。画面与视野方向相反，电压 Y 轴向上。
   if(!this.viewport.adjust(-dx/(width*.925),dy/(height*.9),zoom,center))return
   this.manualView=true
   this.reframe(this.viewport.bounds)
 }
 reframe(bounds){
   this.data={...this.data,bounds}
   // Redraw the retained raw samples, including on a paused or frozen frame.
   for (let i=0;i<this.history.length;i++) this.prepare(this.history[i],this.history[i-1])
   this.repaint()
 }
 prepare(path,previous) {
   path.link=path.raw.link.slice()
   path.xy=path.raw.xy
   // Decide discontinuities on the original voltages, before smoothing.
   path.bridges=undefined
   traceLinks(path,previous,this.data)
   if(this.data.viewport){
     // 保留视野外原值供手动重投影，但不得从遮挡区跨边连线。
     const [left,right,low,high]=this.data.bounds.map(Math.fround)
     path.outside=undefined
     let last=previous?.outside?.at(-1)
     for(let i=0;i<path.link.length;i++){
       const x=path.xy[2*i],y=path.xy[2*i+1]
       const out=x<left||x>right||y<low||y>high
       if(out)(path.outside??=new Uint8Array(path.link.length))[i]=1
       if(out||last)path.link[i]=0
       last=out
     }
   }
   path.xy=smoothPath(path.xy,path.link,path.steps,this.data.sample_rate,this.fitLevel)
   if (path.xy!==path.raw.xy) checkFitted(path,previous,this.data.bounds)
 }
 append(path) {
   const last=this.history.length-1
   this.prepare(path,this.history[last])
   const connected=this.w && last>=0 && path.link[0]
   // On arrival only the previous tail gains an extra tangent neighbour.
   if (connected) this.edge(last,this.history[last].link.length-1,-1)
   this.history.push(path)
   if (!this.w) return
   this.project(path)
   if (connected) this.edge(last,this.history[last].link.length-1,1)
   this.apply(last+1,1)
 }
 expire() {
   const next=this.history[1]
   const connected=this.w && next?.link[0]
   if (this.w) this.apply(0,-1)
   // Remove the bridge and re-evaluate the new first edge without stale data.
   const i=next?.link.length===1 ? 2 : 1
   if (connected) {
     this.edge(1,0,-1)
     if (this.history[i]) this.edge(i,i===2?0:1,-1)
   }
   this.history.shift()
   if (connected && this.history[i-1]) this.edge(i-1,i===2?0:1,1)
 }
 clear() {
   this.trail=null
   this.lastExtent=null
   this.noGlowThrough=-Infinity
   this.sum.fill(0)
   const {buffer,byteOffset}=this.frame.data
   this.pixels=new Uint32Array(buffer,byteOffset,this.sum.length)
   this.pixels.fill(palette[0])
 }
 repaint() {
   if (!this.data || !this.w) return
   if (this.data.format==='time-f32le-v1') return drawTime(this.ctx,this.data,this.w,this.h)
   this.clear()
   for (const path of this.history) {path.hidden=undefined;this.project(path)}
   for (let i=0;i<this.history.length;i++) this.apply(i,1)
   this.paint(this.filterFragments())
 }
 paint(arcs) {
   this.ctx.putImageData(this.frame,0,0)
   this.arcs=drawArcs(this,arcs)
   if (this.data.mode) {
     const [x0,x1,y0,y1]=this.data.bounds
     this.ctx.fillStyle='#adc7da'
     this.ctx.font=Math.max(16,this.h*.03)+'px sans-serif'
     this.ctx.fillText('X '+x0.toPrecision(3)+' … '+x1.toPrecision(3)+'   Y '+y0.toPrecision(3)+' … '+y1.toPrecision(3)+' '+this.data.unit,10,this.h-8)
   }
 }
 update(data) {
   // 回放起点的余辉只在首次绘制时恢复，浏览器在本次更新结束后统一显示。
   if(data.warmup)for(const prior of data.warmup)this.update(prior)
   if(data.viewport){
     // 异常首帧自带全部在窗显示块。主画面和历史从同一视野继续取景。
     // 主画面已手动取景时，在途报警包可能携带点击前的视野。独立回放仍还原存档。
     const newSource=!this.viewport || String(this.viewport.original)!==String(data.bounds)
     if(newSource)this.manualView=false
     if(newSource || (data.capture && !this.manualView)){
       this.viewport=new ScopeViewport(data.bounds,data.capture?.view)
     }
     if(data.capture?.view)this.fitLevel=data.capture.view.level
     // 关键帧已含完整窗口。复用手动视野时也要清空旧批次，避免同一批极值被重复计算。
     const bounds=this.viewport.update(data.capture && !this.manualView ? {...data,reset:data.capture.restart} : data)
     if(!data.reset && this.data?.viewport && this.data.bounds!==bounds)this.reframe(bounds)
     data={...data,bounds}
   }else this.viewport=undefined
   const reset=data.reset || !this.data || this.data.format!==data.format ||
     this.data.sample_rate!==data.sample_rate || this.data.trail_span!==data.trail_span ||
     String(this.data.bounds)!==String(data.bounds) || data.begin<this.data.begin
   this.data=data
   this.arcs=[]
   if (reset || data.format==='time-f32le-v1') this.history=[]
   if (data.format==='time-f32le-v1') return this.repaint()
   if (reset && this.w) this.clear()
   const glow=this.w && data.trail_span>0
   while(this.history.length && this.history[0].stop<=data.begin) {
     const stop=this.history[0].stop
     this.retiring=glow && stop>this.noGlowThrough && stop+data.trail_span>data.begin
     if(this.retiring){
       this.trail??=new Trail(this.sum.length,data.begin,data.trail_span)
       this.trail.deadline=this.trail.time(stop)+1
     }
     this.expire()
     this.retiring=false
   }
   const first=this.history.length
   for (const b of data.batches) {
     for (const [i,encoded] of b.paths.entries()) {
       if (!encoded) continue
       const raw=decode(encoded)
       const ticks=b.steps?.[i] ? bytes(b.steps[i]) : null
       const steps=ticks?.length===2*raw.link.length ? new Uint16Array(ticks.buffer,ticks.byteOffset,raw.link.length) : null
       this.append({stop:b.stop,raw,steps,seams:b.seams?.[i],thinned:b.thinned?.[i]})
     }
   }
   const arcs=this.filterFragments()
   if(glow){
     const current=extent(this.history.slice(first))
     const jump=moved(current,this.lastExtent,data.bounds)
     if(jump && first) this.noGlowThrough=this.history[first-1].stop
     if(this.trail){
       // 峰值回落时，移除当前实测电压范围之外的过期余辉。活动样点和判定均不裁剪。
       const range=data.tracking && this.viewport?.activeRange
       let start=0, end=this.sum.length
       if(range){
         const [,,low,high]=data.bounds
         const row=v=>this.h*(.95-.9*(v-low)/(high-low))
         start=this.w*Math.floor(row(range[3])-this.radius)
         end=this.w*Math.ceil(row(range[2])+this.radius+1)
       }
       this.trail.fade(jump?Infinity:this.trail.time(data.begin),this.sum,this.frame.data,colorRamp,start,end)
     }
     if(current) this.lastExtent=current
   }
   if (this.w) this.paint(arcs)
 }
}

function drawTime(ctx,data,w,h) {
  const buf=bytes(data.values), values=new Float32Array(buf.buffer,buf.byteOffset,buf.length/4)
  const m=data.labels.length, n=data.count, row=(h-40)/(data.mode==='split'?m:1)
  const dx=(w-1)/Math.max(1,n-1)
  ctx.fillStyle='#071824'
  ctx.fillRect(0,0,w,h)
  ctx.font='22px sans-serif'
  if(data.geometry) {
    const [lo,hi]=data.geometry
    ctx.fillStyle='#184455'
    ctx.fillRect(lo*dx,0,(hi-lo)*dx,h-40)
  }
  data.labels.forEach((label,i)=>{
    const top=data.mode==='split'?i*row:0
    const [lo,hi]=data.ranges[i]
    const color=['#47e7b0','#64bcff','#ffc461','#e896ef'][i]
    ctx.strokeStyle=color; ctx.fillStyle=color; ctx.lineWidth=2
    ctx.fillText(label+'  '+lo.toPrecision(3)+' … '+hi.toPrecision(3)+' '+data.unit,
      8,top+24+(data.mode==='split'?0:i*25))
    const y=j=>top+row*(hi-values[j*m+i])/(hi-lo)
    let from=0
    ctx.beginPath()
    for (const end of [...data.cuts,n]) {
      if (end<=from) continue
      ctx.moveTo(from*dx,y(from))
      if (end===from+1) ctx.fillRect(from*dx,y(from),2,2)
      for(let j=from+1;j<end;) {
        // Sparse samples use their exact times. In dense columns emit the extrema
        // in sample order, including the entering and leaving values.
        const first=j, column=Math.floor(j*dx)
        let min=j,max=j
        while(++j<end && Math.floor(j*dx)===column) {
          if(values[j*m+i]<values[min*m+i]) min=j
          if(values[j*m+i]>values[max*m+i]) max=j
        }
        ctx.lineTo(first*dx,y(first))
        const a=Math.min(min,max), b=Math.max(min,max)
        if(a>first) ctx.lineTo(a*dx,y(a))
        if(b>a) ctx.lineTo(b*dx,y(b))
        if(j-1>b) ctx.lineTo((j-1)*dx,y(j-1))
      }
      from=end
    }
    ctx.stroke()
  })
  if(data.cursor!=null) {
    ctx.fillStyle='#ff9f45'
    ctx.fillRect(data.cursor*dx,0,3,h-40)
  }
  ctx.fillStyle='#adc7da'
  ctx.fillText(data.times.map(t=>t.toFixed(6)+' s').join(' … '),8,h-10)
}
