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
