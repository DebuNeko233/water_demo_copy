// Retain only expired ink. It never enters the active sample sum or geometry.
export class Trail {
  constructor(size,origin,span) {
    this.origin=origin
    this.span=span
    this.ids=new Uint32Array(size)
    this.until=new Float32Array(size)
    this.ink=new Uint8Array(size)
    this.count=0
  }
  time(t) { return (t-this.origin)/this.span }
  keep(i,weight) {
    if (!this.ink[i]) this.ids[this.count++]=i
    this.ink[i]=weight
    this.until[i]=this.deadline
  }
  fade(now,sum,rgba,ramp) {
    let count=0
    for(let j=0;j<this.count;j++){
      const i=this.ids[j]
      if(sum[i]) { this.ink[i]=0; continue }
      const f=Math.max(0,Math.min(1,this.until[i]-now))
      const k=4*Math.round(.45*this.ink[i]*f*f)
      if(k) this.ids[count++]=i
      else this.ink[i]=0
      rgba[4*i]=ramp[k]; rgba[4*i+1]=ramp[k+1]; rgba[4*i+2]=ramp[k+2]
    }
    this.count=count
  }
}

// Robust bounds of newly arrived measured points. Ignore isolated outliers.
export function extent(paths) {
  const x=[],y=[]
  for (const {raw:{xy}} of paths) {
    const step=2*Math.max(1,Math.ceil(xy.length/256))
    for(let i=0;i<xy.length;i+=step) { x.push(xy[i]); y.push(xy[i+1]) }
  }
  if(x.length<16) return null
  x.sort((a,b)=>a-b); y.sort((a,b)=>a-b)
  const k=Math.floor(.04*x.length)
  return [x[k],x.at(-1-k),y[k],y.at(-1-k)]
}

export function moved(a,b,bounds) {
  return a && b && a.some((v,i)=>Math.abs(v-b[i])>.25*(i<2?bounds[1]-bounds[0]:bounds[3]-bounds[2]))
}
