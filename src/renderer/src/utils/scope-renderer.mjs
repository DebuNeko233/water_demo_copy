// Each path carries interleaved little-endian voltage pairs followed by one link byte per point.
function bytes(encoded) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(encoded)
  const s = atob(encoded), out = new Uint8Array(s.length)
  for (let i=0; i<s.length; i++) out[i]=s.charCodeAt(i)
  return out
}

export function decode(encoded, smooth=true) {
  const buf=bytes(encoded), n=buf.length/9
  if (!Number.isInteger(n)) throw new Error('波形数据长度错误')
  const raw=new Float32Array(buf.buffer,buf.byteOffset,n*2), link=buf.subarray(n*8)
  const xy=smooth ? new Float32Array(raw.length) : raw
  // Demo's weighted local linear fit, bounded by the current uninterrupted stroke.
  // Use a shorter support at low sample density to retain the corners.
  for(let start=0; smooth && start<n;) {
    let end=start+1
    while(end<n && link[end]) end++
    const radius=Math.min(13,Math.floor((end-start)/40))
    for(let j=start;j<end;j++) {
      let w0=0,w1=0,w2=0,x0=0,x1=0,y0=0,y1=0
      for(let k=Math.max(start,j-radius); k<Math.min(end,j+radius+1); k++) {
        const d=k-j,w=radius+1-Math.abs(d)
        w0+=w; w1+=w*d; w2+=w*d*d
        x0+=w*raw[2*k]; x1+=w*raw[2*k]*d
        y0+=w*raw[2*k+1]; y1+=w*raw[2*k+1]*d
      }
      const det=w0*w2-w1*w1
      xy[2*j]=det?(x0*w2-x1*w1)/det:raw[2*j]
      xy[2*j+1]=det?(y0*w2-y1*w1)/det:raw[2*j+1]
    }
    start=end
  }
  return {xy,link}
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
 apply(batch,dir) {
   const [left,right,low,high]=this.data.bounds
   const dx=this.w*.925/(right-left), dy=this.h*.9/(high-low)
   for (const {xy,link} of batch.paths) {
     let lastX=0,lastY=0
     for(let i=0;i<link.length;i++) {
       const x=this.w*.0375+(xy[2*i]-left)*dx, y=this.h*.95-(xy[2*i+1]-low)*dy
       if (link[i] && i) {
         const n=Math.ceil(Math.max(Math.abs(x-lastX),Math.abs(y-lastY))/.78)
         for(let a=1;a<n;a++) this.stamp(lastX+(x-lastX)*a/n,lastY+(y-lastY)*a/n,dir)
       }
       this.stamp(x,y,dir)
       lastX=x; lastY=y
     }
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
   for (const b of this.history) this.apply(b,1)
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
     if (this.w) this.apply(expired,-1)
   }
   for (const b of data.batches) {
     const batch={stop:b.stop,paths:b.paths.map(p=>decode(p,data.mode!=='xy'))}
     this.history.push(batch)
     if (this.w) this.apply(batch,1)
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
    let from=0
    ctx.beginPath()
    for (const end of [...data.cuts,n]) {
      let first=true
      for(let j=from;j<end;) {
        const x=Math.floor(j*dx)
        let a=Infinity,b=-Infinity
        do {
          const y=top+row*(hi-values[j*m+i])/(hi-lo)
          if(data.dots) ctx.fillRect(x,y,2,2)
          a=Math.min(a,y); b=Math.max(b,y)
          j++
        } while(j<end && Math.floor(j*dx)===x)
        if(data.dots) continue
        if(first) ctx.moveTo(x,a)
        else ctx.lineTo(x,a)
        ctx.lineTo(x,b+.5)
        first=false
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
