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
export class Scope {
 constructor(canvas){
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
  this.radius=Math.max(1.6,ratio*.89);
  this.weights=[];
  for(let fy=0;fy<8;fy++)for(let fx=0;fx<8;fx++){
   const pixels=[];
   for(let y=-Math.ceil(this.radius);y<=Math.ceil(this.radius);y++){
    for(let x=-Math.ceil(this.radius);x<=Math.ceil(this.radius);x++){
     const d=Math.hypot(x-fx/8,y-fy/8);
     const a=Math.round(104*Math.max(0,1-d/this.radius)**1.45);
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
 // Draw only the straight segment interior. Each original point is stamped once.
 segment(x0,y0,x1,y1,dir) {
   const n=Math.ceil(Math.max(Math.abs(x1-x0),Math.abs(y1-y0))/.78)
   for(let k=1;k<n;k++) this.stamp(x0+(x1-x0)*k/n,y0+(y1-y0)*k/n,dir)
 }
 // Inter-block segments expire with the older endpoint, including after a resize.
 bridge(previous,next,dir) {
   if (!previous || !next?.link[0]) return
   const [left,right,low,high]=this.data.bounds
   const dx=this.w*.925/(right-left), dy=this.h*.9/(high-low)
   const a=previous.xy,b=next.xy
   this.segment(this.w*.0375+(a[a.length-2]-left)*dx,this.h*.95-(a[a.length-1]-low)*dy,
                this.w*.0375+(b[0]-left)*dx,this.h*.95-(b[1]-low)*dy,dir)
 }
 apply({xy,link},dir) {
   const [left,right,low,high]=this.data.bounds
   const dx=this.w*.925/(right-left), dy=this.h*.9/(high-low)
   let lastX=0,lastY=0
   for(let i=0;i<link.length;i++) {
     const x=this.w*.0375+(xy[2*i]-left)*dx, y=this.h*.95-(xy[2*i+1]-low)*dy
     if (i && link[i]) this.segment(lastX,lastY,x,y,dir)
     this.stamp(x,y,dir)
     lastX=x; lastY=y
   }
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
   for (let i=0;i<this.history.length;i++) {
     this.bridge(this.history[i-1],this.history[i],1)
     this.apply(this.history[i],1)
   }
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
     String(this.data.bounds)!==String(data.bounds) || data.begin<this.data.begin
   this.data=data
   if (reset || data.format==='time-f32le-v1') this.history=[]
   if (data.format==='time-f32le-v1') return this.repaint()
   if (reset && this.w) this.clear()
   while(this.history.length && this.history[0].stop<=data.begin) {
     const expired=this.history.shift()
     if (this.w) {
       this.bridge(expired,this.history[0],-1)
       this.apply(expired,-1)
     }
   }
   for (const b of data.batches) {
     for (const encoded of b.paths) {
       if (!encoded) continue
       const path={stop:b.stop,...decode(encoded)}
       if (this.w) {
         this.bridge(this.history.at(-1),path,1)
         this.apply(path,1)
       }
       this.history.push(path)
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
