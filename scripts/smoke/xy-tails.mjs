// 逐帧核查新增隐藏点。原始采集链接和绘图链接各走一遍，统计按窗口计数。
import { createInterface } from 'node:readline'
import { Scope } from '../../src/renderer/src/utils/scope-renderer.mjs'
import { extent } from '../../src/renderer/src/utils/scope-trail.mjs'
import { floatingFragments } from '../../src/renderer/src/utils/scope-fragments.mjs'
import { matchArcs } from '../../src/renderer/src/utils/scope-arcs.mjs'

const scope=new Scope({getContext:()=>({})})
const stats={frames:0,changed:0,tails:0,points:0,rawArches:0,rawTouched:0,displayArches:0,displayTouched:0,
  outer:0,top:0,base:0,examples:[]}

// 独立查找从低位抬升并回到低位的连续拱形，允许同一条扫描内存在多个峰。
function check(paths,removed,range,raw){
  const [left,right,low,high]=range
  const h=high-low,w=right-left,cx=(left+right)/2
  let anchored=false,peak=0,touched=false,last=false
  for(const path of paths){
    const {xy,link}=raw?path.raw:path
    const mask=removed.get(path)
    for(let j=0;j<link.length;j++){
      if(!link[j] || (raw && path.steps?.[j]===0)){anchored=false;peak=0;touched=false;last=false}
      const y=(xy[2*j+1]-low)/h
      const hidden=mask?.has(j)
      if(raw && hidden){
        if(Math.abs(xy[2*j]-cx)>.30*w)stats.outer++
        if(y>=.99)stats.top++
        if(y<=.01)stats.base++
      }
      if(!raw && hidden && !last)stats.tails++
      last=hidden
      if(y<=.075){
        if(anchored && peak>.15){
          if(raw)stats.rawArches++
          else stats.displayArches++
          if(touched){
            if(raw)stats.rawTouched++
            else stats.displayTouched++
            if(stats.examples.length<12)stats.examples.push({frame:stats.frames-1,raw,peak})
          }
        }
        anchored=true;peak=0;touched=false
      }else{
        if(hidden)touched=true
        peak=Math.max(peak,y)
      }
    }
  }
}
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  const data=JSON.parse(line)
  scope.update(data)
  stats.frames++
  const paths=scope.history,range=extent(paths)
  if(!range || !data.sample_rate)continue
  const removed=new Map()
  if(!data.protect_crossings && !matchArcs(paths).length){
    const prior=floatingFragments(paths,data.bounds,false)
    for(const [p,indices] of floatingFragments(paths,data.bounds)){
      for(const j of prior.get(p)??[])indices.delete(j)
      if(!indices.size)continue
      removed.set(p,indices)
      stats.points+=indices.size
    }
  }
  if(removed.size)stats.changed++
  check(paths,removed,range,true)
  check(paths,removed,range,false)
}
if(!stats.frames)throw new Error('未收到显示包')
console.log(JSON.stringify(stats))
if(stats.rawTouched || stats.displayTouched || stats.outer || stats.top || stats.base)process.exitCode=1
