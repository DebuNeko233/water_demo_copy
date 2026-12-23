import assert from 'node:assert/strict'
import test from 'node:test'
import {readFileSync} from 'node:fs'
import ts from 'typescript'

const code=readFileSync(new URL('../src/renderer/src/utils/incident-replay.ts',import.meta.url),'utf8')
const {outputText}=ts.transpileModule(code,{
  compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022},
})
const {frameAt,abnormalBands,replayDisplay}=await import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))
const frames=[-.6,-.12,0,.03,.09,.4].map((time,i)=>({
  time,ng:i===2||i===3||i===5,trigger:i===2||i===5,indices:[i,i+1],
  display:{reset:true,bounds:[0,2,0,3],capture:{view:{level:1},restart:false}},
}))
const clip={frames,batches:[0,1,2,3,4,5,6].map(stop=>({stop}))}

test('source time clamps irregular frames and marks each NG interval',()=>{
  assert.deepEqual([-9,-.31,-.01,0,.03,.2,1].map(t=>frameAt(frames,t)),[0,0,1,2,3,4,5])
  const bands=abnormalBands(frames)
  assert.equal(bands.length,2)
  assert.equal(bands[0].left,60)
  assert.equal(bands[0].width,9)
  assert.equal(bands[1].left,100)
})

test('seek and NG restore full windows, sequential playback sends new blocks only',()=>{
  assert.deepEqual(replayDisplay(clip,1,0).batches,[clip.batches[2]])
  assert.deepEqual(replayDisplay(clip,1).batches,clip.batches.slice(1,3))
  assert.equal(replayDisplay(clip,2,1).reset,true)
  assert.equal(replayDisplay(clip,3,0).reset,true)
  assert.equal(replayDisplay(clip,4,2).reset,false)
  const warmed=replayDisplay({...clip,warmup:[frames[0]],frames:frames.slice(1)},0)
  assert.equal(warmed.warmup[0].reset,true)
  assert.deepEqual(warmed.batches,[clip.batches[2]])
})
