import type { ReplayClip, ReplayFrame } from '../services/incidents'
import type { XYDisplay } from '../services/scope-data'

// 用源时间定位，不能假定独立触发、合帧和文件回放都有相同帧间隔。
export function frameAt(frames:ReplayFrame[], time:number) {
  const next=frames.findIndex(f=>f.time>time)
  return next<0 ? frames.length-1 : Math.max(0,next-1)
}

export function replayDisplay(clip:ReplayClip, index:number, previous=-1):XYDisplay {
  if(index===0 && clip.warmup?.length){
    const frames=[...clip.warmup,clip.frames[0]]
    const sequence=frames.map((_,i)=>replayDisplay({frames,batches:clip.batches},i,i-1))
    return {...sequence.pop()!,warmup:sequence}
  }
  const frame=clip.frames[index], prior=clip.frames[previous]
  const view=frame.display.capture?.view, last=prior?.display.capture?.view
  // 顺播只送新增块，让主画布自己处理余辉。拖动、首个 NG 和视野切换均恢复整窗。
  if(prior && previous<index && !clip.frames.slice(previous+1,index+1).some(f=>f.trigger||f.display.capture?.restart) &&
     view?.level===last?.level && String(view?.bounds??frame.display.bounds)===String(last?.bounds??prior.display.bounds)){
    const retained=new Set(prior.indices)
    return {...frame.display,reset:false,capture:undefined,
            batches:frame.indices.filter(i=>!retained.has(i)).map(i=>clip.batches[i])}
  }
  return {...frame.display,batches:frame.indices.map(i=>clip.batches[i])}
}

export function abnormalBands(frames:ReplayFrame[]) {
  const start=frames[0].time, span=frames[frames.length-1].time-start
  const bands:{left:number;width:number}[]=[]
  for(let i=0;i<frames.length;i++){
    if(!frames[i].ng)continue
    const left=frames[i].time
    while(frames[i+1]?.ng)i++
    const right=frames[i+1]?.time??frames[i].time
    bands.push({left:100*(left-start)/span,width:100*(right-left)/span})
  }
  return bands
}
