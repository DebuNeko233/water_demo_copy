// 只处理从基线伸向中央、在同一侧中断的半弧。用全窗序号跨包追踪，不改样点或 link。
/** @typedef {{xy:Float32Array,link:Uint8Array,steps?:Uint16Array|null,raw:{xy:Float32Array,link:Uint8Array}}} Path */
/** @typedef {{start:number,end:number}} Run */
/** @typedef {{tip:number,foot:number,step:number}} Tail */

/** @param {Float64Array} x @param {Float64Array} y @param {Run} run */
function halfArc(x,y,{start,end}){
  const tip=y[start]>y[end]?start:end
  const foot=tip===start?end:start
  if(y[foot]>.075 || y[tip]<=.10 || y[tip]>=.985 || Math.abs(x[tip])>=.16)return
  // 窗口边缘不能证明断点，跨过中心、越过峰顶再回落的曲线也保留。
  if(tip===0 || tip===x.length-1)return
  for(let j=start;j<=end;j++){
    if(y[j]>y[tip]+.045 || (y[j]>=.075 && x[j]*x[tip]<=0))return
  }
  return {tip,foot,step:tip===start?1:-1}
}

// 只在候选点所在高度查询保留曲线，避免为密集侧边生成整张栅格图。
/** @param {Float64Array} x @param {Float64Array} y @param {Tail[]} tails @param {Run[]} kept */
function junctions(x,y,tails,kept){
  const resolution=1200
  const heads=new Int32Array(resolution+1).fill(-1)
  const next=new Int32Array(x.length),join=new Uint8Array(x.length)
  for(const {tip,foot,step} of tails){
    for(let j=tip+step;j!==foot+step;j+=step){
      if(y[j]<=.018)break
      if(y[j]>=y[tip]-.055)continue
      const row=Math.round(y[j]*resolution)
      next[j]=heads[row]
      heads[row]=j
    }
  }
  for(const {start,end} of kept){
    for(let j=start+1;j<=end;j++){
      let a=j-1,b=j
      if(y[a]>y[b])[a,b]=[b,a]
      if(y[b]<=.018 || Math.min(x[a],x[b])>.29 || Math.max(x[a],x[b])<-.29)continue
      const last=Math.min(resolution,Math.round(y[b]*resolution))
      for(let row=Math.max(0,Math.round(y[a]*resolution));row<=last;row++){
        if(heads[row]<0)continue
        // 行号只用于检索。按真实高度插值，保留恰好落在局部峰顶上的汇入点。
        for(let i=heads[row];i>=0;i=next[i]){
          if(join[i])continue
          const t=Math.min(1,Math.max(0,(y[i]-y[a])/(y[b]-y[a]||1)))
          const u=x[a]+(x[b]-x[a])*t
          if(Math.abs(x[i]-u)<.0018)join[i]=1
        }
      }
    }
  }
  return join
}

/** @template {Path} T
 * @param {T[]} paths @param {number[]} range @param {Map<T,Set<number>>} hidden */
export function hideTails(paths,range,hidden){
  const [left,right,base,top]=range
  const n=paths.reduce((total,p)=>total+p.link.length,0)
  const x=new Float64Array(n),y=new Float64Array(n)
  const cx=(left+right)/2
  const boundary=new Uint8Array(n),guard=new Uint8Array(n)
  /** @type {Run[]} */
  const kept=[]
  /** @type {Tail[]} */
  const tails=[]
  let index=0,start=0,arches=0
  function finish(){
    const end=index-1
    const run={start,end}
    // 过远的相邻点也会在屏幕上断开。只接受原始链接或采样步长明确标记的断点。
    const cut=y[start]>y[end]?start:end+1
    const tail=boundary[cut] && halfArc(x,y,run)
    if(tail)tails.push(tail)
    else{
      kept.push(run)
      if(y[start]<=.075 && y[end]<=.075){
        for(let j=start+1;j<end;j++)if(y[j]>.15){arches++;break}
      }
    }
    start=index
  }
  for(const p of paths){
    for(let j=0;j<p.link.length;j++,index++){
      boundary[index]=+(!p.raw.link[j] || p.steps?.[j]===0)
      if(index && !p.link[j])finish()
      const level=(p.raw.xy[2*j+1]-base)/(top-base)
      // 用未拟合的显示点保护上下沿，避免平滑把削顶边缘拉进中央。
      if(level>=.985 || Math.abs(p.raw.xy[2*j]-cx)>.30*(right-left))guard[index]=2
      else if(level<=.01)guard[index]=1
      x[index]=(p.xy[2*j]-cx)/(right-left)
      y[index]=(p.xy[2*j+1]-base)/(top-base)
    }
  }
  if(index)finish()
  if(arches<2 || !tails.length)return
  const join=junctions(x,y,tails,kept)
  const mask=new Uint8Array(n)
  for(const {tip,foot,step} of tails){
    if(guard[tip])continue
    // 到首个汇入点或基线为止。若需要切进两侧主体，整段保留。
    for(let j=tip+step;j!==foot+step;j+=step){
      if(guard[j]===2)break
      if(join[j] || y[j]<=.018 || guard[j]===1){
        mask.fill(1,Math.min(tip,j-step),Math.max(tip,j-step)+1)
        break
      }
      if(Math.abs(x[j])>.28)break
    }
  }
  index=0
  for(const p of paths){
    let indices=hidden.get(p)
    for(let j=0;j<p.link.length;j++,index++)if(mask[index]){
      if(!indices){indices=new Set();hidden.set(p,indices)}
      indices.add(j)
    }
  }
}
