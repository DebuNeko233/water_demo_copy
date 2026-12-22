// 从 stdin 逐帧读取 xy_arc_packets.py 的输出，不写入录制、标定或生产配置。
import { createInterface } from 'node:readline'
import {Scope} from '../../src/renderer/src/utils/scope-renderer.mjs'
import {matchArcs,arcY} from '../../src/renderer/src/utils/scope-arcs.mjs'
import {extent} from '../../src/renderer/src/utils/scope-trail.mjs'
// 可额外按峰高挑选困难反例，默认保持原来的配对顺序。
const closest=process.argv.includes('--closest')
globalThis.window={devicePixelRatio:1}
const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){},beginPath(){},moveTo(){},bezierCurveTo(){},stroke(){}}
const canvas={getBoundingClientRect:()=>({width:960,height:720}),getContext:()=>ctx}
const check=new Scope(canvas,1)
check.resize()
function sample(data,from,to){
 const p={raw:{xy:data.raw.xy.slice(2*from,2*to),link:data.raw.link.slice(from,to)},steps:data.steps.slice(from,to),seams:[]}
 p.steps[0]=0;p.raw.link[0]=0
 return p
}
// 从实测连续段中选择未削顶、单调扫过中心的弧线。参照值为遮挡前的显示点。
function getTruth(paths,width){
 const [lo,hi,b,t]=extent(paths),cx=(lo+hi)/2, h=t-b, w=hi-lo
 const found=[]
 for(const p of paths){
 const {xy,link}=p
 let begin=0
 for(let j=1;j<=link.length;j++)if(!link[j]){
  if(j-begin>14){
   let top=begin
   for(let k=begin+1;k<j;k++)if(xy[2*k+1]>xy[2*top+1])top=k
   const level=(xy[2*top+1]-b)/h
   if(level>.3 && level<.97 && Math.abs(xy[2*top]-cx)<w*.04){
    let l=top,r=top,dx=width*w
    while(l>begin && xy[2*l]>cx-dx)l--
    while(r<j-1 && xy[2*r]<cx+dx)r++
    if(l-begin>=3 && j-r>=4 && r-l>=4 && xy[2*l]<=cx-dx && xy[2*r]>=cx+dx){
     let mono=true
     for(let k=l+1;k<=r;k++) if(xy[2*k]<=xy[2*k-2])mono=false
     if(mono) found.push({p,l,r,begin,j,level})
    }
   }
  }
  begin=j
 }
 }
 return found
}
function cut(path,from,to){
 const p=sample(path,from,to)
 p.seams=(path.seams??[]).filter(i=>i>from&&i<to).map(i=>i-from)
 check.prepare(p)
 return p
}
// 正例移除同一弧线中部，反例仅保留两条不同弧线各一侧。先切原始点再重新拟合。
function experiment(paths,truth,negative,stats){
 const input=[]
 for(const p of paths){
   const list=truth.filter(z=>z.p===p).sort((a,b)=>a.begin-b.begin)
   if(!list.length) {input.push(p);continue}
   let last=0
   for(const z of list){
     if(last<z.begin)input.push(cut(p,last,z.begin))
     last=z.j
   }
   if(last<p.link.length) input.push(cut(p,last,p.link.length))
 }
 const z=truth[0],r=truth.at(-1)
 const left=cut(z.p,z.begin,z.l+1),right=cut(r.p,r.r,r.j)
 right.seams=[0]
 input.push(left,right)
 const arc=matchArcs(input).find(a=>a.l.path===left)
 if(!arc)return
 const key=negative?'neg':'pos'
 stats[key+'Fit']++
 check.history=input
 check.repaint()
 const displayed=check.arcs.find(a=>a.l.path===left)
 if(!displayed)return
 stats[key+'Draw']++
 if(!negative){
  stats.matchedFrames.push(frame)
  const xy=z.p.xy
  let err=0
  for(let j=z.l+1;j<z.r;j++)err+=Math.abs(arcY(arc,xy[2*j])-xy[2*j+1])
  stats.totalError+=err/(z.r-z.l-1)
 }
 if(negative) stats.falseFrames.push(frame)
}

const cases=[.045,.03].map(width=>({width,pos:0,neg:0,posFit:0,negFit:0,posDraw:0,negDraw:0,totalError:0,matchedFrames:[],falseFrames:[]}))
const scope=new Scope(canvas)
let frame=-1
const accepted=[]
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  const data=JSON.parse(line)
  frame++
  scope.update(data)
  if(data.reset)continue
  const paths=scope.history
  check.data=data
  if(matchArcs(paths).length) {
    // 只对候选帧生成 1920×1440 像素缓冲区，运行与界面一致的相交复查。
    check.history=paths
    check.repaint()
    if(check.arcs.length)accepted.push({frame,count:check.arcs.length})
  }
  if(!extent(paths))continue
  for(const stats of cases){
    const truth=getTruth(paths,stats.width)
    if(!truth.length) continue
    const shorter=stats.width===.03
    const index=(shorter?frame+1:frame>>1)%truth.length
    const target=truth.splice(index,1)[0]
    stats.pos++
    experiment(paths,[target],false,stats)
    if(truth.length){
      stats.neg++
      const other=closest
        ? truth.reduce((a,b)=>Math.abs(a.level-target.level)<=Math.abs(b.level-target.level)?a:b)
        : shorter?truth.at(-1):truth[0]
      experiment(paths,[target,other],true,stats)
    }
  }
}
if(frame<0)throw new Error('未收到显示包')
console.log(JSON.stringify({frames:frame+1,accepted,cases},null,2))
