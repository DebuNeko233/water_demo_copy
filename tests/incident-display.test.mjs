import test from 'node:test'
import assert from 'node:assert/strict'
import { Scope } from '../src/renderer/src/utils/scope-renderer.mjs'

function canvas(level) {
  const ctx = {createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),putImageData(){}}
  const scope = new Scope({getContext:()=>ctx,getBoundingClientRect:()=>({width:240,height:180})},level)
  scope.resize()
  return scope
}

function batch(i) {
  const xy=new Float32Array(200)
  for(let j=0;j<100;j++){
    xy[2*j]=(j-50)*.05
    xy[2*j+1]=1+Math.cos(xy[2*j])+Math.sin(j)*.02
  }
  const path=Buffer.concat([Buffer.from(xy.buffer),Buffer.alloc(100,1)]).toString('base64')
  return {start:i,stop:i+1,paths:[path],ranges:[[-2.5,2.45,-.1,2.1,-2.4,2.4,0,2,100]]}
}

test('first NG and fresh history canvas project identical pixels after automatic or manual fit',t=>{
  const previous=globalThis.window
  t.after(()=>{if(previous===undefined) delete globalThis.window;else globalThis.window=previous})
  globalThis.window={devicePixelRatio:1}
  for(const manual of [false,true]){
    const monitor=canvas(3), history=canvas(0)
    const data={format:'xy-f32le-link-v1',sample_rate:10000,bounds:[-1,1,0,1],viewport:{auto:true,span:1},
      begin:0,end:1,reset:true,batches:[batch(0)]}
    monitor.update(data)
    if(manual)assert.ok(monitor.fitView())
    const trigger={...data,begin:1,end:2,batches:[batch(1)],protect_crossings:true,
      capture:{view:monitor.viewState,restart:false}}
    monitor.update(trigger)
    history.update(JSON.parse(JSON.stringify(trigger)))
    assert.ok(monitor.viewBounds[1]>2)
    assert.deepEqual(history.viewBounds,monitor.viewBounds)
    assert.equal(history.fitLevel,3)
    assert.ok(history.sum.some(x=>x>0))
    assert.deepEqual(history.frame.data,monitor.frame.data)
  }
})
