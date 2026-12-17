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
// Harmonic mean of consecutive sample differences. At an extremum the tangent
// is zero. Each coordinate stays within the two measured endpoint values.
function tangent(a,b) {
  return a*b>0 ? 2*a*b/(a+b) : 0
}

// Use display ranges rather than canvas pixels so resizing cannot change a cut.
// BEAM can move much faster than SCAN on the steep sides of a normal sweep.
const maxScanStep=.12, maxBeamStep=.40
function cutLongSteps({xy,link},previous,[left,right,low,high]) {
  const sx=1/((right-left)*maxScanStep), sy=1/((high-low)*maxBeamStep)
  let x=previous?.xy.at(-2), y=previous?.xy.at(-1)
  if (!previous) link[0]=0
  for (let j=0;j<link.length;j++) {
    const nextX=xy[2*j], nextY=xy[2*j+1]
    if (link[j]) {
      const dx=(nextX-x)*sx, dy=(nextY-y)*sy
      if (dx*dx+dy*dy>1) link[j]=0
    }
    x=nextX
    y=nextY
  }
}

export class Scope {
 constructor(canvas,fitLevel=2){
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
   this.sum[idx]+=direction*weights[i+1];
   const u=Math.min(4095,this.sum[idx])*4,v=idx*4,rgba=this.frame.data;
   rgba[v]=colorRamp[u];rgba[v+1]=colorRamp[u+1];rgba[v+2]=colorRamp[u+2];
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
   if (!end.link[j] || (!i && !j)) return
   const startIndex=j ? i : i-1
   const start=this.history[startIndex]
   const k=j ? j-1 : start.link.length-1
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
   if (before && start.link[k]) {
     ax=tangent(x-before.points[2*a],dx)
     ay=tangent(y-before.points[2*a+1],dy)
   }
   if (after?.link[b]) {
     bx=tangent(dx,after.points[2*b]-X)
     by=tangent(dy,after.points[2*b+1]-Y)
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
   const {points,link}=this.history[i]
   for(let j=0;j<link.length;j++) {
     this.edge(i,j,dir)
     this.stamp(points[2*j],points[2*j+1],dir)
   }
 }
 setFit(level) {
   if (this.fitLevel===level) return
   this.fitLevel=level
   if (!this.data || this.data.format==='time-f32le-v1') return
   // Redraw the retained raw samples, including on a paused or frozen frame.
   for (let i=0;i<this.history.length;i++) this.prepare(this.history[i],this.history[i-1])
   this.repaint()
 }
 prepare(path,previous) {
   path.link=path.raw.link.slice()
   path.xy=path.raw.xy
   // Decide discontinuities on the original voltages, before smoothing.
   cutLongSteps(path,previous?.raw,this.data.bounds)
   path.xy=smoothPath(path.xy,path.link,path.steps,this.data.sample_rate,this.fitLevel)
   if (path.xy!==path.raw.xy) cutLongSteps(path,previous,this.data.bounds)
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
   this.sum.fill(0)
   const rgba=this.frame.data
   for(let i=0;i<rgba.length;i+=4) {
     rgba[i]=7; rgba[i+1]=24; rgba[i+2]=36; rgba[i+3]=255
   }
 }
 repaint() {
   if (!this.data || !this.w) return
   if (this.data.format==='time-f32le-v1') return drawTime(this.ctx,this.data,this.w,this.h)
   this.clear()
   for (const path of this.history) this.project(path)
   for (let i=0;i<this.history.length;i++) this.apply(i,1)
   this.paint()
 }
 paint() {
   this.ctx.putImageData(this.frame,0,0)
   if (this.data.mode) {
     const [x0,x1,y0,y1]=this.data.bounds
     this.ctx.fillStyle='#adc7da'
     this.ctx.font=Math.max(16,this.h*.03)+'px sans-serif'
     this.ctx.fillText('X '+x0.toPrecision(3)+' … '+x1.toPrecision(3)+'   Y '+y0.toPrecision(3)+' … '+y1.toPrecision(3)+' '+this.data.unit,10,this.h-8)
   }
 }
 update(data) {
   const reset=data.reset || !this.data || this.data.format!==data.format ||
     this.data.sample_rate!==data.sample_rate ||
     String(this.data.bounds)!==String(data.bounds) || data.begin<this.data.begin
   this.data=data
   if (reset || data.format==='time-f32le-v1') this.history=[]
   if (data.format==='time-f32le-v1') return this.repaint()
   if (reset && this.w) this.clear()
   while(this.history.length && this.history[0].stop<=data.begin) {
     this.expire()
   }
   for (const b of data.batches) {
     for (const [i,encoded] of b.paths.entries()) {
       if (!encoded) continue
       const raw=decode(encoded)
       const ticks=b.steps?.[i] ? bytes(b.steps[i]) : null
       const steps=ticks?.length===2*raw.link.length ? new Uint16Array(ticks.buffer,ticks.byteOffset,raw.link.length) : null
       this.append({stop:b.stop,raw,steps})
     }
   }
   if (this.w) this.paint()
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
