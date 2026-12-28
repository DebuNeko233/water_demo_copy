// Retain only expired ink. It never enters the active sample sum or geometry.
export class Trail {
  /** @param {number} size @param {number} origin @param {number} span */
  constructor(size,origin,span) {
    this.origin=origin
    this.span=span
    this.deadline=0
    this.ids=new Uint32Array(size)
    this.until=new Float32Array(size)
    this.ink=new Uint8Array(size)
    this.count=0
  }
  /** @param {number} t */
  time(t) { return (t-this.origin)/this.span }
  /** @param {number} i @param {number} weight */
  keep(i,weight) {
    if (!this.ink[i]) this.ids[this.count++]=i
    this.ink[i]=weight
    this.until[i]=this.deadline
  }
  /** @param {number} now @param {Int32Array} sum @param {Uint8ClampedArray} rgba @param {Uint8Array} ramp */
  fade(now,sum,rgba,ramp,first=0,end=sum.length) {
    let count=0
    for(let j=0;j<this.count;j++){
      const i=this.ids[j]
      if(sum[i]) { this.ink[i]=0; continue }
      const f=i<first || i>=end ? 0 : Math.max(0,Math.min(1,this.until[i]-now))
      const k=4*Math.round(.45*this.ink[i]*f*f)
      if(k) this.ids[count++]=i
      else this.ink[i]=0
      rgba[4*i]=ramp[k]; rgba[4*i+1]=ramp[k+1]; rgba[4*i+2]=ramp[k+2]
    }
    this.count=count
  }
}

// Robust bounds of newly arrived measured points. Ignore isolated outliers.
/** @param {{raw:{xy:Float32Array}}[]} paths @returns {number[] | null} */
export function extent(paths) {
  const x=[],y=[]
  for (const {raw:{xy}} of paths) {
    const step=2*Math.max(1,Math.ceil(xy.length/256))
    for(let i=0;i<xy.length;i+=step) { x.push(xy[i]); y.push(xy[i+1]) }
  }
  if(x.length<16) return null
  x.sort((a,b)=>a-b); y.sort((a,b)=>a-b)
  const k=Math.floor(.04*x.length)
  const last=x.length-1-k
  return [x[k],x[last],y[k],y[last]]
}

/** @param {number[] | null} a @param {number[] | null} b @param {number[]} bounds */
export function moved(a,b,bounds) {
  return a && b && a.some((v,i)=>Math.abs(v-b[i])>.25*(i<2?bounds[1]-bounds[0]:bounds[3]-bounds[2]))
}
