// 仅撤销显示层的隐藏。跨包延续同一个编号，遇到断点才开始下一条轨迹。
/** @typedef {{link:Uint8Array,xy:Float32Array}} Trace */
/** @typedef {{id:number,lo:number,hi:number,at:Float64Array}} Branch */
const rows=128
const margin=.0029

// 分别在交点上下各取两个高度，横向次序必须稳定互换。相切、贴合和单点毛刺不算。
/** @param {Branch} a @param {Branch} b */
function crosses(a,b){
  const last=Math.min(a.hi,b.hi)
  for(let i=Math.max(a.lo,b.lo);i+8<=last;i++){
    const dx=a.at[i]-b.at[i]
    if(Math.abs(dx)<margin)continue
    const sign=Math.sign(dx)
    if((a.at[i+2]-b.at[i+2])*sign>=margin &&
       (b.at[i+6]-a.at[i+6])*sign>=margin &&
       (b.at[i+8]-a.at[i+8])*sign>=margin)return true
  }
  return false
}

/** @param {Trace[]} paths @param {number[]} range */
function branches(paths,range){
  const [left,right,base,top]=range
  const cx=(left+right)/2,w=right-left,h=top-base
  /** @type {Branch[]} */
  const result=[]
  let buffer=new Float64Array(rows)
  let id=0,x=0,y=0,direction=0
  /** @type {Branch | undefined} */
  let part
  for(const path of paths){
    const xy=path.xy
    for(let i=0;i<path.link.length;i++){
      const u=(xy[2*i]-cx)/w,v=(xy[2*i+1]-base)*rows/h
      if(!path.link[i] || !id){
        id++;part=undefined
      }else if(v!==y){
        // 将同一拱形上升、下降的两边分开，不能把不同侧的横坐标拼成一次反序。
        const dir=Math.sign(v-y)
        if(dir!==direction){part=undefined;direction=dir}
        const lo=Math.max(10,Math.ceil(Math.min(v,y))),hi=Math.min(122,Math.floor(Math.max(v,y)))
        if(lo<=hi){
          if(!part){
            part={id,lo,hi,at:buffer}
          }
          part.lo=Math.min(part.lo,lo);part.hi=Math.max(part.hi,hi)
          // 短转折复用工作区，只保存覆盖四个截面的分支。
          if(part.at===buffer && part.hi-part.lo>=8){
            if(result.length>=2048)return null
            result.push(part)
            buffer=new Float64Array(rows)
          }
          for(let j=lo;j<=hi;j++)part.at[j]=x+(u-x)*(j-y)/(v-y)
        }
      }
      x=u;y=v
    }
  }
  return result
}

/** @template {Trace} T
 * @param {T[]} paths @param {number[]} range @param {Map<T,Set<number>>} hidden */
export function protectCrossings(paths,range,hidden){
  if(!hidden.size)return
  const candidates=new Set()
  let id=0
  for(const p of paths){
    const mask=hidden.get(p)
    for(let i=0;i<p.link.length;i++){
      if(!p.link[i] || !id)id++
      if(mask?.has(i))candidates.add(id)
    }
  }
  const keep=new Set()
  // 复核当前实际绘制的坐标。关闭拟合时 xy 本身就是原始点。
  const sides=branches(paths,range)
  if(!sides){hidden.clear();return}
  const affected=sides.filter(b=>candidates.has(b.id))
  // 极密窗口优先保留证据，限制两两比较的工作量。
  if(affected.length*sides.length>50000){hidden.clear();return}
  for(const a of affected){
    if(keep.has(a.id))continue
    for(const b of sides){
      if(a.id!==b.id && crosses(a,b)){keep.add(a.id);break}
    }
  }
  if(keep.size===candidates.size){hidden.clear();return}
  if(!keep.size)return
  id=0
  for(const p of paths){
    const mask=hidden.get(p)
    for(let i=0;i<p.link.length;i++){
      if(!p.link[i] || !id)id++
      if(mask && keep.has(id))mask.delete(i)
    }
    if(mask && !mask.size)hidden.delete(p)
  }
}
