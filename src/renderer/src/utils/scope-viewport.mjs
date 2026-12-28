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
    this.fittedRatio=view?.fitted_ratio
    this.checked=view?.checked
    this.previous=view?.previous
    this.end=view?.end
    this.parts=[]
  }
  update({begin,end,reset,batches,viewport:{span}}){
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
    if(!sample)return this.bounds

    // 首帧、跳转和幅度回落都不主动取景。只扩展确实越界的一侧，保留其余边界。
    const {full}=sample
    const next=this.bounds.map((limit,i)=>{
      if(i%2 ? full[i]<=limit : full[i]>=limit)return limit
      return padded(full,i)
    })
    if(next.some((v,i)=>v!==this.bounds[i]))this.bounds=next
    return this.bounds
  }
  fit(ratio){
    const sample=envelope(this.parts,this.minHeight)
    if(!sample?.active)return false
    this.fittedRatio=ratio
    this.home=undefined
    this.bounds=sample.full.map((_,i)=>padded(sample.full,i))
    this.minHeight=Math.max(.05,.08*(sample.stable[3]-sample.stable[2]))
    this.checked=this.end
    this.previous=sample.stable
    return true
  }
  adjust(dx,dy,zoom,center){
    const sample=envelope(this.parts,this.minHeight)
    if(!sample)return false
    const {full,active}=sample
    const b=this.bounds, home=this.home??b
    // 两轴等比缩放，给当前窗全部门控点留出空间。换片时避免放大基线噪声。
    let scale=zoom
    for(const i of [0,2]){
      const span=b[i+1]-b[i], start=home[i+1]-home[i]
      const minSpan=active ? full[i+1]-full[i] : Math.max(start,full[i+1]-full[i])
      if(zoom>1)scale=Math.min(scale,Math.max(1,span/minSpan))
      if(zoom<1)scale=Math.max(scale,Math.min(1,span/(8*start)))
    }
    const next=b.slice()
    for(const i of [0,2]){
      const shift=i===0?dx:dy
      if(!center && !shift && scale===1)continue
      const span=b[i+1]-b[i], size=span/scale
      // 回零只恢复本次取景的中心，保留缩放。平移到边界时停止，避免裁掉波形。
      const mid=center ? (home[i]+home[i+1])/2 : (b[i]+b[i+1])/2+shift*span
      next[i]=Math.min(full[i],Math.max(full[i+1]-size,mid-size/2))
      next[i+1]=Math.max(full[i+1],next[i]+size)
    }
    if(next.every((v,i)=>v===b[i]))return false
    this.home=home
    this.bounds=next
    return true
  }
}
