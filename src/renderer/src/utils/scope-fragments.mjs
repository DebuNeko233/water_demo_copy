// 先处理两端已断开的中央短残段，再检查单端断线。
import { protectCrossings } from './scope-crossings.mjs'
import { hideTails } from './scope-tails.mjs'
import { extent } from './scope-trail.mjs'

/** @typedef {{xy: Float32Array, link: Uint8Array, raw: {xy: Float32Array, link: Uint8Array}}} Trace */
/** @param {Trace[]} paths @param {number[]} bounds */
export function floatingFragments(paths,bounds,trimTails=true) {
  /** @type {Map<Trace, Set<number>>} */
  const hidden=new Map()
  const range=extent(paths)
  if(!range)return hidden
  const [left,right,base,top]=range
  const w=right-left,h=top-base,cx=(left+right)/2
  // 数据过少或接近空闲基线时，保留全部实测点。
  if(w<.10*(bounds[1]-bounds[0]) || h<.08*(bounds[3]-bounds[2]))return hidden
  let start=-1,first=0,lastX=0,lastY=0,length=0
  let low=0,count=0
  for(let k=0;k<paths.length;k++){
    const {xy,link}=paths[k]
    for(let i=0;i<link.length;i++){
      if(!link[i]){
        if(start>=0){
          for(let j=start;j<=k;j++){
            const p=paths[j],end=j===k?i:p.link.length
            for(let t=j===start?first:0;t<end;t++){
              let indices=hidden.get(p)
              if(!indices){indices=new Set();hidden.set(p,indices)}
              indices.add(t)
            }
          }
        }
        start=k;first=i;length=0
      }
      const y=(xy[2*i+1]-base)/h
      count++
      if(y<=.08)low++
      if(start<0)continue
      const x=(xy[2*i]-cx)/w
      if(Math.abs(x)>.20 || y<=.10 || y>=.92){start=-1;continue}
      if(link[i])length+=Math.hypot(x-lastX,y-lastY)
      if(length>.20)start=-1
      lastX=x;lastY=y
    }
  }
  // 最后一个未闭合的段可能延续到下一批，不能提前隐藏。
  if(low<.12*count)hidden.clear()
  else if(trimTails)hideTails(paths,range,hidden)
  protectCrossings(paths,range,hidden)
  return hidden
}
