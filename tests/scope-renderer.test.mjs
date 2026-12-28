import test from 'node:test'
import assert from 'node:assert/strict'
import { Scope, decode } from '../src/renderer/src/utils/scope-renderer.mjs'

function path(xy,links) {
  return Buffer.concat([Buffer.from(new Float32Array(xy).buffer),Buffer.from(links)]).toString('base64')
}

test('voltage samples retain their exact order, turns and sharp peaks',()=>{
  const pairs=Array.from({length:200},(_,j)=>[Math.abs(j-80),j===35?13:j%7])
  const encoded=path(pairs.flat(),pairs.map((_,j)=>+(j%100!==0)))
  assert.deepEqual(Array.from(decode(encoded).xy),pairs.flat())
  assert.throws(()=>decode('YQ=='))
})

test('XY history expires, resets and reprojects at device precision',()=>{
  globalThis.window={devicePixelRatio:1}
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const scope=new Scope({getBoundingClientRect:()=>({width:100,height:80}),getContext:()=>ctx})
  scope.resize()
  assert.equal(scope.w,200)
  const data={format:'xy-f32le-link-v1',bounds:[0,1,0,1],begin:0,reset:true,
    batches:[{stop:1,paths:[path([.45,.5,.55,.5],[0,0])]}]}
  scope.update(data)
  assert.equal(scope.sum[80*200+100],0)
  assert.ok(scope.sum.some(x=>x>0))
  data.batches=[{stop:1,paths:[path([.45,.5,.55,.5],[0,1])]}]
  scope.update(data)
  assert.ok(scope.sum[80*200+100]>0)
  window.devicePixelRatio=3
  scope.resize()
  assert.equal(scope.w,300)
  assert.ok(scope.sum[120*300+150]>0)
  scope.update({...data,begin:1,reset:false,batches:[]})
  assert.ok(scope.sum.every(x=>x===0))
})

test('time plots retain peaks in time order and break at acquisition gaps',()=>{
  const commands=[]
  const ctx={createImageData:()=>({}),fillRect(){},fillText(){},beginPath(){},stroke(){},
    moveTo:(x,y)=>commands.push(['M',x,y]),lineTo:(x,y)=>commands.push(['L',x,y])}
  const scope=new Scope({getBoundingClientRect:()=>({width:30,height:80}),getContext:()=>ctx})
  scope.resize()
  const values=new Float32Array(1000)
  values[332]=.25; values[333]=1; values[334]=.125
  scope.update({format:'time-f32le-v1',count:1000,labels:['SCAN'],ranges:[[0,1]],
    times:[0,1],values:Buffer.from(values.buffer).toString('base64'),mode:'split',cuts:[500]})
  assert.equal(commands.filter(c=>c[0]==='M').length,2)
  assert.ok(commands.some(c=>c[2]===0))
  for (let i=1;i<commands.length;i++) assert.ok(commands[i][1]>=commands[i-1][1])
})

test('successive packets draw the same polyline as a single path, without stale bridges',()=>{
  globalThis.window={devicePixelRatio:1}
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const make=()=>{
    const scope=new Scope({getBoundingClientRect:()=>({width:100,height:80}),getContext:()=>ctx})
    scope.resize()
    return scope
  }
  const data={format:'xy-f32le-link-v1',bounds:[0,1,0,1],begin:0,reset:true}
  const parts=make(), whole=make()
  const a=[.3,.2,.38,.4],b=[.44,.7,.53,.9]
  parts.update({...data,batches:[{stop:1,paths:[path(a,[0,1])]}]})
  parts.update({...data,reset:false,batches:[{stop:2,paths:['',path(b,[1,1])]}]})
  whole.update({...data,batches:[{stop:2,paths:[path([...a,...b],[0,1,1,1])]}]})
  assert.deepEqual(parts.sum,whole.sum)
  window.devicePixelRatio=3
  parts.resize();whole.resize()
  assert.deepEqual(parts.sum,whole.sum)
  parts.update({...data,reset:false,begin:1,batches:[]})
  whole.update({...data,batches:[{stop:2,paths:[path(b,[0,1])]}]})
  assert.deepEqual(parts.sum,whole.sum)
  parts.update({...data,reset:false,begin:2,batches:[]})
  assert.ok(parts.sum.every(v=>v===0))
})

function smallScope(){
  globalThis.window={devicePixelRatio:1}
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const scope=new Scope({getBoundingClientRect:()=>({width:90,height:60}),getContext:()=>ctx})
  scope.resize()
  return scope
}
const voltage={format:'xy-f32le-link-v1',bounds:[0,1,0,1],begin:0,reset:true}

test('smooth XY passes through all measured points, with no overshoot or gap interpolation',()=>{
  const scope=smallScope()
  const vertices=[.1,.2, .16,.49, .26,.52, .21,.23, .8,.5, .8,.5, .86,.2]
  const links=[0,1,1,1,0,1,1]
  const trace=[]
  scope.stamp=(x,y)=>trace.push([x,y])
  scope.update({...voltage,batches:[{stop:1,paths:[path(vertices,links)]}]})
  const points=scope.history[0].points
  let index=0, curved=false
  for(let j=0;j<links.length;j++){
    const end=Array.from(points.slice(2*j,2*j+2))
    if (links[j]){
      const [x0,y0]=points.slice(2*j-2,2*j)
      const [x1,y1]=end
      while(index<trace.length && (trace[index][0]!==x1||trace[index][1]!==y1)){
        const [x,y]=trace[index++]
        assert.ok(x>=Math.min(x0,x1)&&x<=Math.max(x0,x1))
        assert.ok(y>=Math.min(y0,y1)&&y<=Math.max(y0,y1))
        if(Math.abs((x-x0)*(y1-y0)-(y-y0)*(x1-x0))>1) curved=true
      }
    }
    assert.deepEqual(trace[index++],end)
  }
  assert.equal(index,trace.length)
  assert.ok(curved)
})

test('single-sample packets, gaps, expiry and resizing match a fresh interpolation',()=>{
  const scope=smallScope(),fresh=smallScope()
  const samples=Array.from({length:28},(_,j)=>[.5+.36*Math.sin(j*.4),.5+.37*Math.cos(j*.7)])
  const links=samples.map((_,j)=>+(j%8!==0))
  for(let j=0;j<samples.length;j++){
    const begin=Math.max(0,j-6)
    scope.update({...voltage,reset:j===0,begin,batches:[{stop:j+1,paths:[path(samples[j],[links[j]])]}]})
    fresh.update({...voltage,begin,batches:[{stop:j+1,paths:[
      path(samples.slice(begin,j+1).flat(),[0,...links.slice(begin+1,j+1)])]}]})
    if(j===10){
      window.devicePixelRatio=2.5
      scope.resize();fresh.resize()
    }
    assert.deepEqual(scope.sum,fresh.sum)
  }
  scope.update({...voltage,reset:false,begin:samples.length,batches:[]})
  assert.ok(scope.sum.every(v=>v===0))
})

test('thin XY traces stay continuous and leave space between close parallel sweeps',()=>{
  const scope=smallScope()
  // At 2x resolution, rows 58.5 and 61.5 have a clear row between their cores.
  const y=r=>(114-r)/108
  const sweep=row=>Array.from({length:9},(_,i)=>[.1+i*.1,y(row)]).flat()
  const links=[0,1,1,1,1,1,1,1,1]
  scope.update({...voltage,batches:[{stop:1,paths:[path([...sweep(58.5),...sweep(61.5)],[...links,...links])]}]})
  for(let x=25;x<155;x++){
    assert.ok(scope.sum[59*scope.w+x]>0)
    assert.equal(scope.sum[60*scope.w+x],0)
    assert.ok(scope.sum[61*scope.w+x]>0)
  }
})

test('XY cuts distant points, preserves both endpoints and resumes at the next close point',()=>{
  const scope=smallScope()
  const xy=[.2,.5, .8,.5, .87,.5, .87,.95, .86,.6, .76,.35, .74,.35]
  scope.update({...voltage,batches:[{stop:1,paths:[path(xy,[0,1,1,1,1,1,0])]}]})
  const line=scope.history[0]
  assert.deepEqual([...line.link],[0,0,1,0,1,0,0])
  for (let i=0;i<line.points.length;i+=2) {
    const x=Math.round(line.points[i]),y=Math.round(line.points[i+1])
    assert.ok(scope.sum[y*scope.w+x]>0)
  }
  assert.equal(scope.sum[60*scope.w+90],0)
  assert.ok(scope.sum[60*scope.w+146]>0)
})

test('large jumps at packet seams behave like explicit cuts even after resizing and expiry',()=>{
  const scope=smallScope(),expected=smallScope()
  const data={...voltage,bounds:[-3,3,-.2,2.2]}
  const a=[-2,.2,-1.7,.4,-1.5,.65],b=[1,.9,1.3,1.25,1.55,1.3]
  scope.update({...data,batches:[{stop:1,paths:[path(a,[0,1,1])]}]})
  scope.update({...data,reset:false,batches:[{stop:2,paths:[path(b,[1,1,1])]}]})
  expected.update({...data,batches:[{stop:2,paths:[path([...a,...b],[0,1,1,0,1,1])]}]})
  assert.deepEqual(scope.sum,expected.sum)
  window.devicePixelRatio=3
  scope.resize();expected.resize()
  assert.deepEqual(scope.sum,expected.sum)
  scope.update({...data,reset:false,begin:1,batches:[]})
  expected.update({...data,batches:[{stop:2,paths:[path(b,[0,1,1])]}]})
  assert.deepEqual(scope.sum,expected.sum)
  scope.update({...data,reset:false,begin:2,batches:[]})
  assert.ok(scope.sum.every(v=>v===0))
})

test('smoothing matches cubic regression at irregular sample times on both axes',async()=>{
  const {smoothPath}=await import('../src/renderer/src/utils/smoothing-spline.mjs')
  const ticks=[0,1,2,1,1,1,2,1,1,1,1,3]
  const raw=Float64Array.from([0,1,4,1,4,3,4,5,6,7,4,2].flatMap(y=>[y,y]))
  const fit=smoothPath(raw,Uint8Array.from(ticks,Boolean),ticks,1e6,2)
  // SciPy make_smoothing_spline on nonuniform times, lambda=band^4/mean(dt).
  const expected=[.465813715636,.244495561717,3.332032210975,3.120320906230,
    4.848633654219,5.151874465217,3.252020705829,2.200025956722]
  const actual=[0,4,7,11].flatMap(i=>[fit[2*i],fit[2*i+1]])
  actual.forEach((v,i)=>assert.ok(Math.abs(v-expected[i])<1e-9))
})

test('three strengths redraw a paused trace from its raw values and restore the old pixels',()=>{
  const scope=smallScope()
  const pts=Array.from({length:60},(_,i)=>[.15+i*.01,.48+.06*(-1)**i])
  const links=pts.map((_,i)=>+(i>0))
  const paths=[path(pts.flat(),links)]
  const steps=[Buffer.from(Uint16Array.from(links).buffer).toString('base64')]
  const data={...voltage,sample_rate:1250000,batches:[{stop:1,paths,steps}]}
  scope.setFit(0)
  scope.update(data)
  const before=scope.sum.slice()
  let variation=Infinity
  for (const level of [1,2,3]){
    scope.setFit(level)
    const xy=scope.history[0].xy
    const noise=pts.reduce((s,_,i)=>s+(xy[2*i+1]-.48)**2,0)
    assert.ok(noise<variation)
    variation=noise
    assert.notDeepEqual(scope.sum,before)
  }
  scope.setFit(0)
  assert.deepEqual(scope.history[0].xy,decode(paths[0]).xy)
  assert.deepEqual(scope.sum,before)
  scope.setFit(2)
  scope.update({...data,reset:false,begin:1,batches:[]})
  assert.ok(scope.sum.every(v=>v===0))
})

test('cuts on raw jumps and trigger boundaries precede fitting, short runs keep their values',()=>{
  const scope=smallScope()
  const pts=Array.from({length:24},(_,i)=>[i<10?.1:.7,i<20?.25+.01*i:.5])
  const links=pts.map((_,i)=>+(i>0))
  const ticks=Uint16Array.from(links)
  ticks[20]=0
  const paths=[path(pts.flat(),links)]
  const steps=[Buffer.from(ticks.buffer).toString('base64')]
  scope.update({...voltage,sample_rate:1e6,batches:[{stop:1,paths,steps}]})
  const line=scope.history[0]
  assert.equal(line.link[10],0)
  assert.equal(line.link[20],0)
  assert.deepEqual(line.xy,line.raw.xy)
  scope.setFit(0)
  assert.equal(line.link[10],0)
  assert.equal(line.link[20],0)
})

test('untimed paths fall back to measured points and time-domain views ignore fit changes',()=>{
  const scope=smallScope()
  const paths=[path([.1,.1,.15,.3,.17,.29],[0,1,1])]
  for (const steps of [undefined,['AAA=']]) {
    scope.update({...voltage,sample_rate:1e6,batches:[{stop:1,paths,steps}]})
    assert.equal(scope.history[0].xy,scope.history[0].raw.xy)
  }
  const time=new Scope({getContext:()=>({})})
  time.update({format:'time-f32le-v1'})
  time.repaint=()=>assert.fail('unexpected time-domain redraw')
  time.setFit(3)
  time.setFit(0)
})

test('recover only supported short gaps, never a turnaround, reset or large jump',()=>{
  const scope=smallScope()
  const render=(gap,tail=.07,allowed=true,x=.5)=>{
    const y=[.015,.085,.155,.225,.675,.675+tail,.675+2*tail,.675+3*tail]
    const paths=[path(y.flatMap((v,i)=>[i<4?.5:x,v]),[0,1,1,1,+allowed,1,1,1])]
    const steps=[Buffer.from(new Uint16Array([0,1,1,1,gap,1,1,1]).buffer).toString('base64')]
    scope.update({...voltage,sample_rate:10000,batches:[{stop:1,paths,steps}]})
    return scope.history[0].link[4]
  }
  for (const level of [0,1,3]) {
    scope.setFit(level)
    assert.equal(render(6),1)
    assert.ok(scope.history[0].bridges.has(4))
    assert.equal(render(6,-.07),0)
    assert.equal(render(6,.07,false),0)
    assert.equal(render(6,.07,true,.7),0)
    assert.equal(render(0),0)
    assert.equal(render(7),0)
  }
})

test('expired ink fades in source time without changing active samples and clears on reset or motion',()=>{
  const scope=smallScope()
  const batch=y=>({stop:.03,paths:[path(Array.from({length:32},(_,i)=>[.3+i*.01,y]).flat(),
    Array.from({length:32},(_,i)=>+(i>0)))]})
  const packet={...voltage,trail_span:.15,batches:[batch(.3)]}
  scope.update(packet)
  const index=scope.sum.indexOf(Math.max(...scope.sum))
  const green=()=>scope.frame.data[4*index+1]
  const active=green()
  const next=(begin,batches=[])=>scope.update({...packet,reset:false,begin,batches})
  next(.04)
  const early=green()
  assert.ok(scope.sum.every(x=>!x) && early>24 && early<active)
  next(.09)
  assert.ok(green()<early && green()>24)
  next(.181)
  assert.equal(green(),24)
  scope.update(packet)
  next(.04,[{...batch(.8),stop:.08}])
  assert.equal(green(),24)
  scope.update(packet)
  next(.04)
  scope.update({...packet,batches:[]})
  assert.equal(green(),24)
})

test('time gaps caused by reducing a slow continuous trace are not dropped samples',()=>{
  const scope=smallScope()
  const paths=[path([.1,.2,.11,.21,.12,.22],[0,1,1])]
  const steps=[Buffer.from(new Uint16Array([0,10,10]).buffer).toString('base64')]
  for (const thinned of [true,false]) {
    scope.update({...voltage,sample_rate:10000,batches:[{stop:1,paths,steps,thinned:[thinned]}]})
    assert.deepEqual([...scope.history[0].link],[0,+thinned,+thinned])
  }
})

test('a short gap at a packet seam needs four supporting points on each side',()=>{
  const packet=(ys,ticks,stop)=>({
    stop, paths:[path(ys.flatMap(y=>[.5,y]),ticks.map(t=>+!!t))],
    steps:[Buffer.from(Uint16Array.from(ticks).buffer).toString('base64')]
  })
  for(const first of [0,1]){
    const scope=smallScope()
    const data={...voltage,sample_rate:1e6}
    scope.update({...data,batches:[packet([.015,.085,.155,.225],[0,first,1,1],1)]})
    scope.update({...data,reset:false,batches:[packet([.675,.745,.815,.885],[6,1,1,1],2)]})
    assert.equal(scope.history[1].link[0],first)
    scope.update({...data,reset:false,begin:2,batches:[]})
    assert.ok(scope.sum.every(v=>v===0))
  }
})

function xyBatch(stop,points,links){
  return {stop,paths:[path(points.flat(),links)],steps:[Buffer.from(Uint16Array.from(links).buffer).toString('base64')]}
}
function backdrop(stop){
  const dots=Array.from({length:64},(_,i)=>[i%2?.1:.9,i%4<2?.1:.9])
  return xyBatch(stop,dots,dots.map(()=>0))
}

test('sparse or uncertain baseline leaves the measured fragment visible',()=>{
  const scope=smallScope()
  const run=xyBatch(2,[[.48,.5],[.51,.54],[.8,.5]],[0,1,0])
  const dots=Array.from({length:64},(_,i)=>[i%2?.1:.9,i<4?.1:.9])
  for(const batches of [[run],[xyBatch(1,dots,dots.map(()=>0)),run]]){
    scope.update({...voltage,sample_rate:5e6,batches})
    assert.equal(scope.history.at(-1).hidden,undefined)
  }
})

test('hide only short isolated XY fragments, without altering measured data or connected flanks',()=>{
  const scope=smallScope()
  scope.setFit(0)
  const points=[
    [.48,.50],[.51,.54], // isolated
    [.18,.53],[.19,.54], // left
    [.80,.55],[.81,.56], // right
    [.47,.12],[.50,.15], // baseline
    [.49,.86],[.50,.85], // top
    [.49,.32],[.50,.45],[.50,.59], // long
    [.30,.51],[.40,.52],[.50,.53], // connected to a side
    [.45,.10],[.48,.22],[.52,.10] // small arch
  ]
  const links=[0,1,0,1,0,1,0,1,0,1,0,1,1,0,1,1,0,1,1]
  const batch=xyBatch(1,points,links)
  scope.update({...voltage,sample_rate:5e6,batches:[backdrop(1),batch]})
  const p=scope.history[1]
  assert.deepEqual([...p.hidden],[0,1])
  assert.deepEqual(p.raw,decode(batch.paths[0]))
  assert.deepEqual([...p.link],links)
  const expected=smallScope()
  expected.setFit(0)
  expected.update({...voltage,sample_rate:5e6,batches:[backdrop(1),xyBatch(1,points.slice(2),links.slice(2))]})
  assert.deepEqual(scope.sum,expected.sum)
  const sums=scope.sum.slice()
  scope.repaint()
  assert.deepEqual(scope.sum,sums)
  scope.update({...voltage,reset:false,begin:1,sample_rate:5e6,batches:[]})
  assert.ok(scope.sum.every(v=>v===0))
})

test('an open tail can still join a side, and an isolated run can span two batches',()=>{
  const data={...voltage,sample_rate:5e6,trail_span:.15}
  for(const continues of [false,true]){
    const scope=smallScope()
    scope.setFit(0)
    const first=xyBatch(2,[[.47,.5],[.49,.52]],[0,1])
    scope.update({...data,batches:[backdrop(1),first]})
    assert.equal(scope.history[1].hidden,undefined)
    const next=xyBatch(3,[[.51,.53],[.60,.52],[.70,.51],[.8,.51]],[1,+continues,1,1])
    scope.update({...data,reset:false,batches:[next]})
    assert.deepEqual([...(scope.history[1].hidden??[])],continues?[]:[0,1])
    assert.deepEqual([...(scope.history[2].hidden??[])],continues?[]:[0])
    for(const begin of [0,1,2,3]){
      scope.update({...data,reset:false,begin,batches:[]})
      const sum=scope.sum.slice()
      scope.repaint()
      assert.deepEqual(scope.sum,sum)
    }
  }
})

function supportArches(){
  const points=[[.18,.1],[.22,.33],[.25,.1],[.75,.1],[.78,.33],[.82,.1]]
  return xyBatch(1,points,[0,1,1,0,1,1])
}

test('protect a crossing with a returning curve, turns, outer sides and the baseline',()=>{
  const scope=smallScope()
  scope.setFit(0)
  const data={...voltage,sample_rate:5e6}
  const points=[
    [.33,.1],[.37,.30],[.43,.52], // left suffix
    [.57,.52],[.63,.30],[.67,.1], // right prefix
    [.34,.1],[.38,.30],[.46,.40],[.54,.38], // through center
    [.30,.1],[.35,.30],[.40,.54],[.43,.40], // turns back
    [.29,.1],[.30,.32],[.32,.51], // outer
    [.33,.1],[.39,.35],[.42,.59],[.44,.90], // top
    [.32,.1],[.37,.25],[.43,.41] // still open
  ]
  const links=[0,1,1,0,1,1,0,1,1,1,0,1,1,1,0,1,1,0,1,1,1,0,1,1]
  const tail=xyBatch(2,points,links)
  const batches=[backdrop(1),supportArches(),tail]
  scope.update({...data,batches})
  const p=scope.history.at(-1)
  // 左半弧与第 13–14 点之间的回落线交叉，保留整段。
  assert.deepEqual([...p.hidden],[3,4])
  assert.deepEqual(p.raw,decode(tail.paths[0]))
  assert.deepEqual([...p.link],links)
  const initial=scope.sum.slice()
  scope.setFit(1)
  scope.setFit(0)
  assert.deepEqual(scope.sum,initial)
  scope.update({...data,begin:1,reset:false,batches:[]})
  assert.equal(p.hidden,undefined)
  const fresh=smallScope()
  fresh.setFit(0)
  fresh.update({...data,begin:1,batches:[tail]})
  assert.deepEqual(scope.sum,fresh.sum)
  scope.update({...data,batches})
  assert.deepEqual(scope.sum,initial)
})

test('a distance-only split never removes the two halves of a measured arch',()=>{
  const scope=smallScope()
  const points=[[.33,.1],[.37,.3],[.43,.52],[.57,.52],[.63,.3],[.67,.1]]
  for(const gap of [1,0]){
    const batch=xyBatch(2,points,[0,1,1,1,1,1])
    batch.steps=[Buffer.from(Uint16Array.from([0,1,1,gap,1,1]).buffer).toString('base64')]
    scope.update({...voltage,sample_rate:5e6,batches:[backdrop(1),supportArches(),batch]})
    const p=scope.history.at(-1)
    assert.equal(p.link[3],0)
    assert.deepEqual([...(p.hidden??[])],gap?[]:[1,2,3,4])
  }
})

test('trim to a measured junction across packets without losing the outgoing visible edge',()=>{
  const data={...voltage,sample_rate:5e6}
  const scope=smallScope()
  const side=xyBatch(1,[[.57,.52],[.62,.38]],[0,1])
  const carry=xyBatch(2,[[.66,.26],[.71,.1]],[1,1])
  const arch=xyBatch(1,[[.58,.10],[.66,.26],[.73,.10]],[0,1,1])
  const base=[backdrop(1),supportArches(),arch]
  scope.update({...data,batches:[...base,side]})
  assert.equal(scope.history.at(-1).hidden,undefined)
  scope.update({...data,reset:false,batches:[carry]})
  assert.deepEqual([...scope.history.at(-2).hidden],[0,1])
  assert.equal(scope.history.at(-1).hidden,undefined)
  const sum=scope.sum.slice()
  scope.repaint()
  assert.deepEqual(scope.sum,sum)
  scope.update({...data,reset:false,begin:1,batches:[]})
  const remaining=scope.sum.slice()
  scope.repaint()
  assert.deepEqual(scope.sum,remaining)
  scope.update({...data,reset:false,begin:2,batches:[]})
  assert.ok(scope.sum.every(x=>x===0))
})

test('protect both crossing halves across packet seams, still trim the unrelated tail',()=>{
  const scope=smallScope()
  const data={...voltage,sample_rate:5e6}
  const left=xyBatch(2,[[.30,.1],[.36,.29]],[0,1])
  const rest=xyBatch(3,[[.42,.47],[.46,.62],[.38,.1],[.39,.29],[.39,.47],[.4,.62],
                       [.6,.52],[.64,.3],[.68,.1]],[1,1,0,1,1,1,0,1,1])
  scope.update({...data,batches:[backdrop(1),supportArches(),left,rest]})
  assert.equal(scope.history.at(-2).hidden,undefined)
  assert.deepEqual([...scope.history.at(-1).hidden],[6,7])
  const initial=scope.sum.slice()
  const delta={...data,reset:false,batches:[]}
  scope.update({...delta,protect_crossings:true})
  assert.ok(scope.history.every(p=>!p.hidden))
  assert.ok(scope.sum.some((v,i)=>v>initial[i]))
  const full=scope.sum.slice()
  scope.repaint()
  assert.deepEqual(scope.sum,full)
  scope.update(delta)
  assert.deepEqual(scope.sum,initial)
  scope.update({...delta,begin:3})
  assert.ok(scope.sum.every(v=>v===0))
})

test('retain an isolated fragment crossing a continuous line but remove a tangent',()=>{
  for(const crosses of [true,false]){
    const scope=smallScope()
    const fragment=xyBatch(1,[[.46,.40],[.50,.45],[crosses?.54:.46,.50],
                              [.50,.26],[.50,.46],[.50,.65]],[0,1,1,0,1,1])
    scope.update({...voltage,sample_rate:5e6,batches:[backdrop(1),fragment]})
    assert.deepEqual([...(scope.history.at(-1).hidden??[])],crosses?[]:[0,1,2])
  }
})

const baseBounds=[-3,3,-.2,2.2], normalRange=[-2,2,0,2]
function show(scope,end,full,stable=full,count=300,options={}){
  scope.update({format:'xy-f32le-link-v1',bounds:baseBounds,viewport:{span:1,auto:true},
    begin:end-1,end,batches:count?[{stop:end,paths:[],ranges:[[...full,...stable,count]]}]:[],...options})
  return scope.viewBounds
}

test('首个有效窗口按原始点居中，不跟随后续小幅漂移或跳转，手动回零使用当前波形',()=>{
  const scope=new Scope({getContext(){},getBoundingClientRect:()=>({width:800,height:500})})
  assert.equal(show(scope,1,null,null,0),baseBounds)
  assert.equal(show(scope,2,[-1,1,.2,.21]),baseBounds)
  assert.equal(show(scope,3,[-2,2,.1,.8],undefined,6),baseBounds)
  const initial=show(scope,4,[-.5,2.5,.5,2],[-.25,2.25,.6,1.8])
  const close=(a,b)=>assert.ok(Math.abs(a-b)<1e-10,`${a} != ${b}`)
  const check=(b,x,y,w,h)=>{
    close((b[0]+b[1])/2,x)
    close((b[2]+b[3])/2,y)
    close(b[1]-b[0],w)
    close(b[3]-b[2],h)
  }
  check(initial,1,1.25,6,2.4)
  const shifted=[-1,1,.2,1.6]
  assert.equal(show(scope,5,shifted),initial)
  assert.equal(show(scope,8,shifted,undefined,300,{reset:true}),initial)
  scope.adjustView({zoom:.8})
  scope.adjustView({dx:48,dy:48})
  const moved=scope.viewBounds
  assert.equal(show(scope,9,shifted),moved)
  scope.adjustView({center:true})
  check(scope.viewBounds,0,.9,7.5,3)
  assert.equal(scope.viewState.fitted_ratio,undefined)
})

test('已有手动位置和归档视野优先于首帧居中',()=>{
  const scope=new Scope({getContext(){},getBoundingClientRect:()=>({width:800,height:500})})
  show(scope,1,[-1,1,.2,.21])
  scope.adjustView({dx:48})
  const manual=scope.viewBounds
  assert.notEqual(manual,baseBounds)
  const full=[-.5,2,.3,1.5]
  assert.equal(show(scope,2,full),manual)
  const replay=new Scope({getContext(){}})
  const capture={view:scope.viewState,restart:true}
  assert.deepEqual(show(replay,2,full,undefined,300,{reset:true,capture}),manual)
  assert.deepEqual(show(replay,3,full),manual)
})

test('旧设置开启自动适应时，首帧和回落仍不按比例取景，仅越界的一侧扩展',()=>{
  const scope=new Scope({getContext(){}})
  const first=show(scope,1,normalRange)
  assert.deepEqual(first,baseBounds)
  assert.equal(scope.viewState.fitted_ratio,undefined)
  assert.equal(show(scope,1.1,[-2.01,2.01,-.03,2.02]),first)
  const expanded=show(scope,1.2,[-2,2,0,5],normalRange)
  assert.deepEqual(expanded.slice(0,3),first.slice(0,3))
  assert.ok(expanded[3]>5)
  assert.equal(show(scope,2,normalRange),expanded)
  assert.equal(show(scope,3,normalRange),expanded)
  assert.equal(show(scope,4,normalRange),expanded)
  assert.equal(show(scope,5,normalRange,normalRange,300,{reset:true}),expanded)
  assert.ok(scope.fitView(2.12))
  const fitted=scope.viewBounds
  assert.deepEqual(fitted,[-2.04,2.04,-.14,2.14])
  const small=[-1,1,0,.8]
  for(let i=6;i<=12;i++)assert.equal(show(scope,i,small),fitted)
  assert.equal(scope.viewState.fitted_ratio,2.12)
  assert.ok(scope.fitView(1.5))
  assert.equal(scope.viewState.fitted_ratio,1.5)
  assert.ok(scope.viewBounds[3]<1)
})

test('只剩基线或空窗保持视野，稀疏点只扩展，跳转时丢弃旧窗',()=>{
  const scope=new Scope({getContext(){}})
  const first=show(scope,1,normalRange)
  for(let i=2;i<=5;i++)assert.equal(show(scope,i,[-2,2,0,.02]),first)
  assert.equal(scope.fitView(),false)
  assert.equal(show(scope,6,null,null,0),first)
  const out=show(scope,7,[7,7,3,3],undefined,1)
  assert.ok(out[1]>7 && out[3]>3)
  assert.equal(scope.fitView(),false)
  assert.equal(show(scope,7.2,normalRange,undefined,300,{reset:true}),out)
  assert.ok(scope.fitView(2.12))
  assert.deepEqual(scope.viewBounds,[-2.04,2.04,-.14,2.14])
  show(scope,9,null,null,0)
  assert.equal(scope.fitView(3),false)
  assert.equal(scope.viewState.fitted_ratio,2.12)
})

test('多批次共用完整包络，手动取景也不能裁掉未过期的点',()=>{
  const scope=new Scope({getContext(){}})
  const peak=[-9,2,0,3]
  show(scope,1,peak,normalRange)
  show(scope,1.25,normalRange)
  assert.ok(scope.fitView())
  assert.ok(scope.viewBounds[0]<-9 && scope.viewBounds[3]>3)
  show(scope,2,normalRange)
  assert.ok(scope.fitView())
  assert.deepEqual(scope.viewBounds,[-2.04,2.04,-.14,2.14])
})

test('首帧越界后居中保留扩展后的显示跨度，暂停可主动缩放且不改原始电压',()=>{
  globalThis.window={devicePixelRatio:1}
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const scope=new Scope({getBoundingClientRect:()=>({width:150,height:80}),getContext:()=>ctx})
  scope.resize()
  const data={format:'xy-f32le-link-v1',bounds:[-1,1,0,1],viewport:{span:1,auto:false},
    begin:0,end:1,reset:true,batches:[{stop:1,paths:[path([2,2,3,3],[0,0])],
    ranges:[[2,3,2,3,2,3,2,3,100]]}]}
  scope.update(data)
  assert.ok(scope.sum.some(Boolean))
  const [left,right,low,high]=scope.viewBounds
  assert.ok(left<=2 && right>=3 && low<=2 && high>=3)
  assert.ok(Math.abs((right-left)-4.01)<1e-10 && Math.abs((high-low)-3.07)<1e-10)
  assert.ok(Math.abs(left+right-5)<1e-10 && Math.abs(low+high-5)<1e-10)
  assert.ok(scope.fitView())
  assert.ok(scope.viewBounds[0]>1 && scope.viewBounds[1]>3)
  assert.ok(scope.sum.some(Boolean))
  assert.deepEqual(data.bounds,[-1,1,0,1])
  scope.update({...data,begin:1,end:2,reset:false,batches:[]})
  assert.equal(scope.fitView(),false)
  assert.ok(!scope.sum.some(Boolean))
})

test('tracking retires old glow beyond the new sample range, never active points',()=>{
  const batch=(stop,low,high)=>{
    const points=Array.from({length:60},(_,i)=>[.2+i*.01,i<20?low:i<40?.5:high])
    return {stop,paths:[path(points.flat(),points.map(()=>0))],
      ranges:[[.2,.79,low,high,.2,.79,low,high,60]]}
  }
  const data={...voltage,viewport:{auto:false,span:.25},trail_span:.15,
    tracking:{top:.6,bottom:.45,baseline:.42,baseline_bottom:.39}}
  const scope=smallScope(), expected=smallScope()
  scope.update({...data,end:.25,batches:[batch(.03,.2,.8)]})
  const current={...data,begin:.04,end:.29,batches:[batch(.29,.34,.66)]}
  scope.update({...current,reset:false})
  expected.update(current)
  assert.deepEqual(scope.sum,expected.sum)
  assert.deepEqual(scope.frame.data,expected.frame.data)
  assert.ok(scope.sum.some(v=>v>0))
})

test('检测页平移和缩放即时重绘，回零保留倍率，比例仅由手动取景改变',()=>{
  globalThis.window={devicePixelRatio:1.25}
  const ctx={createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const scope=new Scope({getBoundingClientRect:()=>({width:480,height:360}),getContext:()=>ctx})
  scope.resize()
  const raw=path([-2,0,0,1,2,2],[0,1,1])
  show(scope,1,normalRange,normalRange,300,{batches:[{stop:1,paths:[raw],ranges:[[...normalRange,...normalRange,300]]}]})
  const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-9,`${a} != ${b}`)
  const checkBounds=b=>scope.viewBounds.forEach((v,i)=>near(v,b[i]))
  const initial=scope.frame.data.slice()
  scope.adjustView({zoom:.8})
  checkBounds([-3.75,3.75,-.5,2.5])
  assert.ok(scope.frame.data.some((v,i)=>v!==initial[i]))
  for(const [dx,dy] of [[48,0],[-48,0],[0,48],[0,-48]]){
    scope.adjustView({dx,dy})
    const [left,,low]=scope.viewBounds
    near((left+3.75)*480*.925/7.5,-dx)
    near((low+.5)*360*.9/3,dy)
    scope.adjustView({center:true})
    checkBounds([-3.75,3.75,-.5,2.5])
  }
  scope.adjustView({zoom:1.25})
  checkBounds(baseBounds)
  assert.equal(scope.viewState.fitted_ratio,undefined)
  assert.ok(scope.fitView(2.12))
  const fitted=scope.viewBounds
  scope.adjustView({zoom:.8})
  scope.adjustView({dx:48})
  scope.adjustView({center:true})
  scope.adjustView({zoom:1.25})
  checkBounds(fitted)
  assert.equal(scope.viewState.fitted_ratio,2.12)
  assert.deepEqual([...scope.history[0].raw.xy],[-2,0,0,1,2,2])
})

test('反复平移和缩放保留在窗峰值，越界后仍单侧扩展，空窗不漂移',()=>{
  const scope=new Scope({getContext(){},getBoundingClientRect:()=>({width:800,height:500})})
  const peaks=[-2.4,2.1,-.1,2.15]
  show(scope,1,peaks,normalRange)
  for(const change of [{zoom:.8},{dx:48},{dy:-48},{zoom:1.25},{dx:-48},{dy:48},{center:true}]){
    for(let i=0;i<80;i++)scope.adjustView(change)
    const [l,r,b,t]=scope.viewBounds
    assert.ok(l<=peaks[0] && r>=peaks[1] && b<=peaks[2] && t>=peaks[3])
    assert.ok(r-l<=48.00001 && t-b<=19.20001)
  }
  const saved=scope.viewState
  const captured=show(scope,1.1,normalRange,normalRange,300,{reset:true,capture:{view:{bounds:baseBounds,level:1}}})
  assert.deepEqual(captured,saved.bounds)
  const expanded=show(scope,2,[-2,2,0,5])
  assert.deepEqual(expanded.slice(0,3),captured.slice(0,3))
  assert.ok(expanded[3]>5)
  show(scope,4,normalRange,normalRange,0)
  scope.adjustView({zoom:1.25})
  scope.adjustView({dx:48})
  assert.equal(scope.viewBounds,expanded)
})
