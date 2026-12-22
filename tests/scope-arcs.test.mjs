import test from 'node:test'
import assert from 'node:assert/strict'
import { Scope } from '../src/renderer/src/utils/scope-renderer.mjs'
import { matchArcs, arcY } from '../src/renderer/src/utils/scope-arcs.mjs'

function trace(points,cuts=[],seams=cuts){
  const xy=Float32Array.from(points.flat())
  const link=Uint8Array.from(points,(_,i)=>+(i!==0 && !cuts.includes(i)))
  return {xy,link,steps:Uint16Array.from(link),raw:{xy,link},seams}
}
const envelope=trace(Array.from({length:64},(_,i)=>[(i%2?1:-1)*1.6,+(i%4<2)*2]),
  Array.from({length:64},(_,i)=>i),[])
function arch(height=1.4) {
  const x=Array.from({length:34},(_,i)=>.16+i*.02)
  const right=x.map(u=>[u,height-2*(u-.16)])
  return trace([...right.map(([u,v])=>[-u,v]).reverse(),...right],[x.length])
}

test('only eligible seams are matched, with no edits to samples or original links',()=>{
  const p=arch(),copy=structuredClone(p)
  const [arc]=matchArcs([envelope,p])
  assert.ok(arc)
  assert.ok(Math.abs(arcY(arc,0)-1.56)<1e-5)
  assert.deepEqual(p,copy)
  assert.equal(matchArcs([envelope,{...p,seams:[]}]).length,0)
  assert.equal(matchArcs([envelope,{...p,steps:null}]).length,0)
  assert.equal(matchArcs([envelope,arch(),arch(1.401)]).length,0)
})

test('reject a crossing even when both ends of the other segment lie above the proposed arc',()=>{
  const bar=trace([[-.2,1.49],[.2,1.49]])
  assert.equal(matchArcs([envelope,arch(),bar]).length,0)
  const disjoint=trace([[-.2,1.8],[.2,1.8]])
  assert.equal(matchArcs([envelope,arch(),disjoint]).length,1)
  const broken=arch()
  broken.link[36]=0
  assert.equal(matchArcs([envelope,broken]).length,0)
  const turn=arch()
  turn.xy[72]=.12
  assert.equal(matchArcs([envelope,turn]).length,0)
})

function batch(p,stop){
  const data=Buffer.concat([Buffer.from(p.xy.buffer),Buffer.from(p.link)])
  return {stop,paths:[data.toString('base64')],steps:[Buffer.from(p.steps.buffer).toString('base64')],seams:[p.seams]}
}

test('arcs span packets, never feed the glow and disappear on fit off, expiry or reset',()=>{
  globalThis.window={devicePixelRatio:1}
  let draws=0
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),
    putImageData(){draws=0},beginPath(){},moveTo(){},bezierCurveTo(){draws++},stroke(){}}
  const s=new Scope({getBoundingClientRect:()=>({width:480,height:360}),getContext:()=>ctx})
  const p=arch(),points=Array.from(p.link,(_,i)=>[p.xy[2*i],p.xy[2*i+1]])
  const left=trace(points.slice(0,34)),right=trace(points.slice(34),[],[0])
  const d={format:'xy-f32le-link-v1',bounds:[-2,2,-.2,2.2],sample_rate:100000,trail_span:100,
    reset:true,begin:0,batches:[batch(envelope,1),batch(left,1)]}
  s.resize()
  s.update(d)
  assert.equal(draws,0)
  s.update({...d,reset:false,batches:[batch(right,2)]})
  assert.equal(draws,1)
  const mid=480+Math.round(684-1.76*270)*960
  assert.equal(s.sum[mid],0)
  s.setFit(0)
  assert.equal(draws,0)
  s.setFit(1)
  assert.equal(draws,1)
  s.update({...d,begin:1,reset:false,batches:[]})
  assert.equal(draws,0)
  assert.equal(s.frame.data[mid*4+1],24)
  s.update({...d,batches:[]})
  assert.equal(draws,0)
})

function timedArch() {
  const p=arch()
  for(let k=1;k<=33;k++) p.steps[34-k]=p.steps[34+k]=4+k%2
  return p
}

test('recover a unique pair near a short fragment only with supporting intervals on both sides',()=>{
  const fragment=trace([[-.2,1.25],[-.16,1.30],[.16,.2]],[2])
  const p=timedArch(),copy=structuredClone(p)
  assert.equal(matchArcs([envelope,arch(),fragment]).length,0)
  assert.equal(matchArcs([envelope,p,fragment]).length,1)
  assert.deepEqual(p,copy)
  const close=trace([[-.16,1.39],[.16,.2]],[1])
  assert.equal(matchArcs([envelope,p,close]).length,0)
  assert.equal(matchArcs([envelope,p,timedArch()]).length,0)
  assert.equal(matchArcs([envelope,p,fragment,trace([[-.2,1.49],[.2,1.49]])]).length,0)
  const sparse=timedArch()
  sparse.steps[48]=0
  assert.equal(matchArcs([envelope,sparse,fragment]).length,0)
})

test('reject conflicting interval distributions even when the end tangents agree',()=>{
  const p=timedArch()
  p.steps.fill(12,41)
  assert.equal(matchArcs([envelope,p]).length,0)
})

test('similar average intervals do not override inconsistent local scan speeds',()=>{
  const fragment=trace([[-.16,1.30],[.16,.2]],[1])
  const p=timedArch()
  // 保持两侧斜率和步长分布一致，仅缩小右端前五步的水平位移。
  for(let i=35;i<=39;i++) {
    p.xy[2*i]=.16+(i-34)*.015
    p.xy[2*i+1]=1.4-2*(i-34)*.015
  }
  assert.equal(matchArcs([envelope,p,fragment]).length,0)
})

test('recheck the nearest intervals when the two longer cadence distributions agree',()=>{
  const p=timedArch()
  const fragment=trace([[-.16,1.30],[.16,.2]],[1])
  p.steps.set([5,5,5,5,5,4,4,4,4,4],35)
  p.steps.set([4,4,4,4,4,5,5,5,5,5],24)
  assert.equal(matchArcs([envelope,p,fragment]).length,1)
  p.steps.set([4,4,4,4,4,5,5,5,5,5],35)
  assert.equal(matchArcs([envelope,p,fragment]).length,0)
})

test('a shallow, unstable tip cannot use the wider recovery tolerances',()=>{
  const p=timedArch(),fragment=trace([[-.16,1.30],[.16,.2]],[1])
  for(const [i,drop] of [.002,.012,.065,.10,.16].entries()) {
    p.xy[2*(32-i)+1]=p.xy[2*(35+i)+1]=1.4-drop
  }
  assert.equal(matchArcs([envelope,p,fragment]).length,0)
})

function shallowArch(){
  const p=timedArch()
  for(let i=0;i<p.link.length;i++) p.xy[2*i+1]=.53-.75*(Math.abs(p.xy[2*i])-.16)
  return p
}
function neighbor(h=.83){
  return trace(Array.from({length:25},(_,i)=>{
    const x=(i-12)*.02
    return [x,h-1.75*x*x]
  }))
}

test('use both full flanks and a nested measured arch to recover a low peak',()=>{
  const p=shallowArch(), outer=neighbor()
  const paths=[envelope,p,outer], copy=structuredClone(paths)
  assert.deepEqual(matchArcs([envelope,p]),[])
  const arcs=matchArcs(paths)
  assert.equal(arcs.length,1)
  const [arc]=arcs
  assert.ok(arcY(arc,0)>.53 && arcY(arc,0)<.62)
  assert.ok(Math.abs(arcY(arc,arc.x)-arc.l.y)<1e-6)
  assert.ok(Math.abs(arcY(arc,arc.r.x)-arc.r.y)<1e-6)
  assert.deepEqual(paths,copy)
  assert.deepEqual(matchArcs([envelope,p,neighbor(),shallowArch()]),[])
  assert.deepEqual(matchArcs([envelope,{...p,seams:[]},outer]),[])
})

test('reject a partial neighbor, a crossing and inconsistent long flanks',()=>{
  const p=shallowArch(), outer=neighbor()
  outer.link[12]=0
  assert.deepEqual(matchArcs([envelope,p,outer]),[])
  const bar=trace([[-.2,.55],[.2,.55]])
  assert.deepEqual(matchArcs([envelope,p,neighbor(),bar]),[])
  const broken=shallowArch()
  broken.link[49]=0
  assert.deepEqual(matchArcs([envelope,broken,neighbor()]),[])
  const timing=shallowArch()
  timing.steps.fill(9,51)
  assert.deepEqual(matchArcs([envelope,timing,neighbor()]),[])
  const flat=shallowArch()
  flat.steps=Uint16Array.from(flat.link)
  assert.deepEqual(matchArcs([envelope,flat,neighbor()]),[])
})

test('two long segments do not qualify as a measured neighbor, even across nine sections',()=>{
  const triangle=trace([[-.2,.75],[0,.83],[.2,.75]])
  assert.deepEqual(matchArcs([envelope,shallowArch(),triangle]),[])
})
