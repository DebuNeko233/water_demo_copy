// 只保存电压极值，取景与标定、采集量程和判定状态独立。
const PAD_X = .01, PAD_Y = .07
// 投影在画布两侧留 3.75%，上下留 5%。设置中的宽高比指绿色轨迹本身。
export const planeRatioFactor = (.9 / (1 + 2*PAD_Y)) / (.925 / (1 + 2*PAD_X))

function envelope(parts, minHeight) {
  const full=[Infinity,-Infinity,Infinity,-Infinity], stable=full.slice()
  let count=0
  for(const {ranges} of parts){
    for(const row of ranges){
      count+=row[8]
      for(let i=0;i<4;i++){
        const edge=i%2?Math.max:Math.min
        full[i]=edge(full[i],row[i])
        stable[i]=edge(stable[i],row[i+4])
      }
    }
  }
  if(!count)return
  // 换片时 SCAN 仍可能满幅。稀疏或基线窗只能扩展，不能放大噪声。
  const active=count>=32 && stable[1]-stable[0]>=.01 && stable[3]-stable[2]>=minHeight
  return {full,stable,active}
}

function padded(bounds,i) {
  const axis=i&~1
  const pad=axis===0 ? PAD_X : PAD_Y
  return bounds[i]+(i%2 ? 1 : -1)*pad*Math.max(.01,bounds[axis+1]-bounds[axis])
}

export class ScopeViewport {
  constructor(bounds,view){
    this.original=bounds
    this.bounds=view?.bounds??bounds
    this.minHeight=view?.min_height??.05
    this.checked=view?.checked
    this.previous=view?.previous
    this.end=view?.end
    this.parts=[]
  }
  update({begin,end,reset,batches,viewport:{auto,span}}){
    if(reset || this.checked==null || end<this.end || end-this.end>2*span){
      this.parts=[]
      this.checked=begin
      this.previous=null
    }
    this.end=end
    this.parts=this.parts.filter(b=>b.stop>begin)
    for(const {stop,ranges} of batches)if(ranges?.length && stop>=begin)this.parts.push({stop,ranges})
    const sample=envelope(this.parts,this.minHeight)
    this.activeRange=sample?.active ? sample.full : undefined
    if(!sample){
      this.checked=end
      return this.bounds
    }
    const {full,active}=sample
    if(auto && active && !this.previous){
      this.fit(sample)
      return this.bounds
    }

    // 先兜住当前窗的所有有效点，包括孤立尖峰。关闭自动取景时保留设定范围作下限。
    const next=this.bounds.map((limit,i)=>{
      if(i%2 ? full[i]<=limit : full[i]>=limit)return limit
      return padded(full,i)
    })
    if(next.some((v,i)=>v!==this.bounds[i])){
      this.bounds=next
      this.checked=end
    }else{
      // 仅在大幅缩小持续两个窗口后收回余量。换片、空窗及小幅波动都不追踪。
      const smaller=auto && active && [0,2].some(i=>
        padded(full,i+1)-padded(full,i)<.75*(next[i+1]-next[i]))
      if(!smaller)this.checked=end
      else if(end-this.checked>=2*span)this.fit(sample)
    }
    return this.bounds
  }
  fit(sample=envelope(this.parts,this.minHeight)){
    if(!sample?.active)return false
    this.bounds=sample.full.map((_,i)=>padded(sample.full,i))
    this.minHeight=Math.max(.05,.08*(sample.stable[3]-sample.stable[2]))
    this.checked=this.end
    this.previous=sample.stable
    return true
  }
}
