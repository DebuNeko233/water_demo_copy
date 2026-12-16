import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import ts from 'typescript'

const load = async name => {
  const source=readFileSync(new URL('../src/'+name+'.ts',import.meta.url),'utf8')
  const mod=ts.transpileModule(source,{compilerOptions:{
    module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022
  }})
  return import('data:text/javascript;base64,'+Buffer.from(mod.outputText).toString('base64'))
}
const {CollectorAccess}=await load('main/collector-access')
const {InjectorCRT,injectorDefaults}=await load('renderer/src/collector/injectorCRT')
const {supportedSampleRates}=await load('renderer/src/collector/sampleRates')

test('permission grants are exact, role-specific and bound to the current developer',()=>{
  const access=new CollectorAccess()
  access.authorize('first','records')
  const epoch=access.generation
  assert.equal(access.check('records','output'),path.resolve('records'))
  assert.throws(()=>access.check('records','input'))
  assert.throws(()=>access.check('records/../secret','output'))
  access.allow('file.zwraw','input',epoch)
  access.authorize('first','records')
  assert.equal(access.check('file.zwraw','input'),path.resolve('file.zwraw'))
  access.authorize('second','records')
  assert.throws(()=>access.check('file.zwraw','input'))
  assert.throws(()=>access.allow('delayed','output',epoch))
  access.reset()
  assert.throws(()=>access.check('records','output'))
})

test('both native workers and their four SDK libraries are x64 PE files',()=>{
  for(const name of ['zw_acq.exe','zv_capture.exe','HTDisplayDll.dll','HTHardDll.dll','HTSoftDll.dll','MeasDll.dll']){
    const buf=readFileSync(new URL('../backend/src/sample_backend/services/hantek/'+name,import.meta.url))
    assert.equal(buf.toString('ascii',0,2),'MZ')
    const offset=buf.readUInt32LE(60)
    assert.equal(buf.readUInt32LE(offset),0x4550)
    assert.equal(buf.readUInt16LE(offset+4),0x8664)
  }
  for (const [mask,max] of [[1,1e9],[10,5e8],[7,2.5e8],[15,2.5e8]])
    assert.equal(supportedSampleRates('hantek',mask)[0],max)
})

test('shared preview preserves remapping, low TTL threshold, delayed gates and bounded history',()=>{
  const crt=new InjectorCRT()
  crt.fit=()=>{ if(!crt.grid.length)crt.grid=new Float32Array(800*500) }
  const cfg={...injectorDefaults,xChannel:2,yChannel:0,ttlChannel:3,ttlMode:'active_low',ttlThresholdV:.2}
  const retention={windowMode:'count',pointLimit:2,windowSeconds:.5}
  const block=Float32Array.of(0,0,0, .1,.5,.2, .2,1,.19)
  const feed=now=>crt.ingestShared(block,[0,2,3],cfg,retention,now)
  assert.deepEqual(feed(0).bounds,[0,1,0,Math.fround(.2)])
  assert.equal(feed(10).points,2)
  assert.equal(feed(30).limited,true)
  crt.reset()
  cfg.ttlDelaySamples=1
  assert.equal(feed(100).points,1)
  retention.windowMode='time'
  assert.equal(feed(800).points,1)
  assert.equal(feed(801).points,2)
  assert.equal(crt.ingestShared(Float32Array.of(0,0),[0,2],cfg,retention),undefined)
})

import { createRequire } from 'node:module'
import { existsSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { EventEmitter, once } from 'node:events'

const root=fileURLToPath(new URL('..',import.meta.url))
const executable=path.join(root,'backend/src/sample_backend/services/hantek',process.platform==='win32'?'zw_acq.exe':'zw_acq')

test('developer IPC uses the native mock, blocks a second device owner and can replay or export the result',
  {skip: !existsSync(executable),timeout:30000}, async t=>{
    const temp=mkdtempSync(path.join(tmpdir(),'zv-collector-'))
    const commands=new Map(), events=new EventEmitter()
    const fakeElectron={
      app:{getPath:()=>temp,getAppPath:()=>root,isPackaged:false},
      ipcMain:{handle:(key,fn)=>commands.set(key,fn),on:()=>{}},
    }
    const require=createRequire(import.meta.url)
    const modules={electron:fakeElectron,
      './collector-access':{CollectorAccess},'../shared/hardwareRanges':await load('shared/hardwareRanges')}
    const src=readFileSync(path.join(root,'src/main/collector.ts'),'utf8')
    const compiled=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,
      module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText
    const main={}
    new Function('exports','require',compiled)(main,key=>modules[key]??require(key))
    const sender={isDestroyed:()=>false,webContents:{send:(_,data)=>events.emit('native:'+data.type,data)}}
    main.registerCollector(()=>sender,e=>assert.equal(e,sender),async token=>assert.equal(token,'dev'),async()=>true)
    t.after(async()=>{await main.stopCollector();rmSync(temp,{recursive:true,force:true})})
    const call=(key,...args)=>commands.get('collector:'+key)(sender,'dev',...args)
    await assert.rejects(commands.get('collector:status')(sender,''))
    await assert.rejects(commands.get('collector:status')({},'dev'))
    const {defaultOutput:output}=await call('status')
    const cfg={source:'mock',mask:7,rate:20000,names:['SCAN','BEAM','TTLB','Y2'],unit:'V',
      output,segmentSeconds:1,segmentMb:1,injector:{...injectorDefaults,ttlMode:'active_low',ttlThresholdV:.2}}
    await assert.rejects(call('record',{...cfg,source:'hantek'}),/监控正在使用/)
    assert.equal(main.collectorOwnsDevice(),false)
    await assert.rejects(call('record',{...cfg,output:temp}),/重新选择/)
    const signal=AbortSignal.timeout(12000)
    const preview=once(events,'native:preview',{signal})
    const stopped=once(events,'native:stopped',{signal})
    const exit=once(events,'native:process_exit',{signal})
    await call('record',cfg)
    await assert.rejects(call('display',cfg),/等待/)
    await preview
    await call('stop')
    const [{folder,written}]=await stopped
    await exit
    assert.ok(written>0)
    assert.ok(existsSync(path.join(folder,'metadata.json')))
    assert.ok(existsSync(path.join(folder,'crt_display_settings.json')))
    assert.equal((await call('replay',{input:folder,ttlChannel:2,ttlDelaySamples:0,injector:cfg.injector})).complete,true)
    const result=await call('export',{input:folder,output,unit:'mV',mask:3,start:0,count:256,pointsPerFile:256})
    assert.equal(result.frames,256)
})

const {ScopeHistory,projectSamples,scopeWindow}=await load('renderer/src/collector/scopeDisplay')
test('live time view retains ordered physical samples, both extrema and singletons without bridging gaps',()=>{
  const history=new ScopeHistory(2)
  const a=Float32Array.of(1,101, 9,102, -7,103, 4,104, 3,105)
  assert.ok(history.ingestRaw(0,100,[2,0],a))
  const view=scopeWindow(history.latest,0,0)
  const volts=p=>p.filter((_,i)=>i%2)
  assert.deepEqual(volts(projectSamples(history.slices,2,view,100).paths[0]),[1,9,-7,4,3])
  assert.deepEqual(volts(projectSamples(history.slices,2,view,1).paths[0]),[1,9,-7,3])
  assert.deepEqual(volts(projectSamples(history.slices,0,view,1).paths[0]),[101,105])
  assert.ok(history.ingestRaw(8,100,[2,0],Float32Array.of(2,106)))
  assert.ok(history.hasGaps)
  const projected=projectSamples(history.slices,2,{...view,right:9},1)
  assert.equal(projected.peak,9)
  assert.equal(projected.covered,6)
  assert.deepEqual(projected.paths.map(volts),[[1,9,-7,3],[2]])
  assert.equal(history.ingestRaw(9,100,[2,0],Float32Array.of(2,NaN)),false)
  assert.equal(history.ingestRaw(9,100,[2,0],Float32Array.of(2)),false)
  assert.ok(history.ingestRaw(0,200,[2,0],Float32Array.of(3,107)))
  assert.equal(history.slices.length,1)
  assert.equal(history.hasGaps,false)
})
