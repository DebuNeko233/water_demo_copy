// 只保存电压极值，缩放与标定、采集量程和判定状态独立。
function envelope(parts, after, minHeight) {
  const full=[Infinity,-Infinity,Infinity,-Infinity], stable=full.slice()
  let count=0
  for(const {stop,ranges} of parts){
    if(stop<=after)continue
    for(const row of ranges){
      count+=row[8]
      for(let i=0;i<4;i++){
        const edge=i%2?Math.max:Math.min
        full[i]=edge(full[i],row[i])
        stable[i]=edge(stable[i],row[i+4])
      }
    }
  }
  // 换片时 SCAN 仍可能满幅，必须确认 BEAM 也有足够起伏。
  if(count<32 || stable[1]-stable[0]<.01 || stable[3]-stable[2]<minHeight)return
  return {full,stable}
}

function padded(bounds,i) {
  const axis=i&~1
  return bounds[i]+(i%2 ? .1 : -.1)*(bounds[axis+1]-bounds[axis])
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
  update({begin,end,reset,batches,viewport:{auto,span,initialPreview}}){
    if(reset || this.checked==null || end<this.end || end-this.end>2*span){
      this.parts=[]
      this.checked=begin
      this.previous=null
    }
    this.end=end
    this.parts=this.parts.filter(b=>b.stop>begin)
    for(const {stop,ranges} of batches)if(ranges?.length && stop>begin)this.parts.push({stop,ranges})
    if(!auto || (!initialPreview && end-this.checked<span-1e-8))return this.bounds
    // 两次判断不能重复使用同一批采样。跳转、空窗、基线窗均中断确认。
    const sample=envelope(this.parts,this.checked,this.minHeight)
    this.checked=end
    if(!sample){
      this.previous=null
      return this.bounds
    }
    const {stable}=sample
    this.minHeight=Math.max(.05,.08*(stable[3]-stable[2]))
    // 暂停的文件首帧只扩展越界一侧。播放和采集仍要求两个独立窗口确认。
    const previous=initialPreview ? stable : this.previous
    if(previous){
      const next=this.bounds.map((limit,i)=>{
        const dir=i%2?1:-1
        const eps=1e-6*Math.max(1,Math.abs(limit))
        if((stable[i]-limit)*dir<=eps || (previous[i]-limit)*dir<=eps)return limit
        return (i%2?Math.max:Math.min)(padded(stable,i),padded(previous,i))
      })
      if(next.some((v,i)=>v!==this.bounds[i]))this.bounds=next
    }
    this.previous=stable
    return this.bounds
  }
  fit(){
    const sample=envelope(this.parts,-Infinity,this.minHeight)
    if(!sample)return false
    this.bounds=sample.full.map((_,i)=>padded(sample.full,i))
    this.checked=this.end
    this.previous=null
    return true
  }
}
