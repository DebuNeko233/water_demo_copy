import test from 'node:test'
import assert from 'node:assert/strict'
import { Scope, decode } from '../src/renderer/src/utils/scope-renderer.mjs'

function path(xy,links) {
  return Buffer.concat([Buffer.from(new Float32Array(xy).buffer),Buffer.from(links)]).toString('base64')
}

test('local regression never crosses an unlinked sample',()=>{
  const pairs=Array.from({length:200},(_,j)=>[j,j<100?0:10])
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
    batches:[{stop:1,paths:[path([.2,.5,.8,.5],[0,0])]}]}
  scope.update(data)
  assert.equal(scope.sum[80*200+100],0)
  assert.ok(scope.sum.some(x=>x>0))
  data.batches=[{stop:1,paths:[path([.2,.5,.8,.5],[0,1])]}]
  scope.update(data)
  assert.ok(scope.sum[80*200+100]>0)
  window.devicePixelRatio=3
  scope.resize()
  assert.equal(scope.w,300)
  assert.ok(scope.sum[120*300+150]>0)
  scope.update({...data,begin:1,reset:false,batches:[]})
  assert.ok(scope.sum.every(x=>x===0))
})

test('time plots retain peaks and break at each trigger',()=>{
  const commands=[]
  const ctx={createImageData:()=>({}),fillRect(){},fillText(){},beginPath(){},stroke(){},
    moveTo:(x,y)=>commands.push(['M',x,y]),lineTo:(x,y)=>commands.push(['L',x,y])}
  const scope=new Scope({getBoundingClientRect:()=>({width:30,height:80}),getContext:()=>ctx})
  scope.resize()
  const values=new Float32Array(1000)
  values[333]=1
  scope.update({format:'time-f32le-v1',count:1000,labels:['SCAN'],ranges:[[0,1]],
    times:[0,1],values:Buffer.from(values.buffer).toString('base64'),mode:'split',cuts:[500]})
  assert.equal(commands.filter(c=>c[0]==='M').length,2)
  assert.ok(commands.some(c=>c[2]===0))
})
