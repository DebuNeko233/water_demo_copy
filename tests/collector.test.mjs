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
const {supportedSampleRates,preferredSampleRate}=await load('renderer/src/collector/sampleRates')
const {hardwareBlockSizes,validHardwareBlockSize}=await load('shared/hardwareRanges')

test('independent Hantek captures use the same rate and length options as the monitor',()=>{
  for (const mask of [1,3,7,15]) assert.equal(preferredSampleRate(supportedSampleRates('hantek',mask)),1_250_000)
  assert.equal(preferredSampleRate(supportedSampleRates('mock',7)),1_000_000)
  assert.deepEqual(hardwareBlockSizes,[8192,4096])
  for (const n of hardwareBlockSizes) assert.ok(validHardwareBlockSize(n))
  for (const n of [0,4095,8193,16384,'8192',null]) assert.equal(validHardwareBlockSize(n),false)
})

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
    const buf=readFileSync(new URL('../backend/src/zhuru_wave_backend/services/hantek/'+name,import.meta.url))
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
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { EventEmitter, once } from 'node:events'
import { PassThrough } from 'node:stream'

const root=fileURLToPath(new URL('..',import.meta.url))
const executable=path.join(root,'backend/src/zhuru_wave_backend/services/hantek',process.platform==='win32'?'zw_acq.exe':'zw_acq')

async function collectorIpc(t, overrides={}, monitorActive=true) {
    const temp=mkdtempSync(path.join(tmpdir(),'zv-collector-'))
    const commands=new Map(), events=new EventEmitter()
    const fakeElectron={
      app:{getPath:()=>temp,getAppPath:()=>root,isPackaged:false},
      ipcMain:{handle:(key,fn)=>commands.set(key,fn),on:()=>{}},
    }
    const require=createRequire(import.meta.url)
    const modules={electron:fakeElectron,...overrides,
      './collector-access':{CollectorAccess},'../shared/hardwareRanges':await load('shared/hardwareRanges')}
    const src=readFileSync(path.join(root,'src/main/collector.ts'),'utf8')
    const compiled=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2022,
      module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText
    const main={}
    new Function('exports','require',compiled)(main,key=>modules[key]??require(key))
    const sender={isDestroyed:()=>false,webContents:{send:(_,data)=>events.emit('native:'+data.type,data)}}
    const storage={directory:temp,custom:false,available:true,invalid:false}
    main.registerCollector(()=>sender,e=>assert.equal(e,sender),async token=>assert.equal(token,'dev'),async()=>monitorActive,
      async token=>{assert.equal(token,'dev');return storage})
    t.after(async()=>{await main.stopCollector();rmSync(temp,{recursive:true,force:true})})
    const call=(key,...args)=>commands.get('collector:'+key)(sender,'dev',...args)
    return {call,commands,events,main,sender,storage,temp,fakeElectron}
}

test('open output only opens authorized recording directories for the active developer',async t=>{
  const {call,commands,sender,storage,temp,main,fakeElectron}=await collectorIpc(t)
  const opened=[]
  fakeElectron.shell={openPath:async folder=>{opened.push(folder);return ''}}
  const {defaultOutput}=await call('status')
  await assert.rejects(commands.get('collector:open-output')(sender,'',defaultOutput))
  await assert.rejects(call('open-output',temp),/重新选择/)
  await call('open-output',defaultOutput)
  assert.ok(existsSync(defaultOutput))
  storage.custom=true
  const custom=(await call('status')).defaultOutput
  mkdirSync(custom)
  await call('open-output',custom)
  const selected=path.join(temp,'chosen')
  mkdirSync(selected)
  fakeElectron.dialog={showOpenDialog:async()=>({filePaths:[selected]})}
  await call('open-output',await call('directory'))
  rmSync(selected,{recursive:true})
  writeFileSync(selected,'not a folder')
  await assert.rejects(call('open-output',selected),/不可用/)
  await main.stopCollector()
  await assert.rejects(call('open-output',custom),/重新选择/)
  assert.deepEqual(opened,[defaultOutput,custom,selected])
})

test('independent preview and recording send only valid hardware block sizes to zw_acq',async t=>{
  let child
  const {call}=await collectorIpc(t,{
    'node:fs':{existsSync:()=>true},
    'node:child_process':{spawn:(_,args)=>{
      child=Object.assign(new EventEmitter(),{args,stdin:new PassThrough(),stdout:new PassThrough(),stderr:new PassThrough()})
      return child
    }}
  },false)
  const cfg={source:'hantek',mask:7,rate:1_250_000,names:['SCAN','BEAM','TTLB','Y2'],unit:'V',
    output:(await call('status')).defaultOutput,segmentSeconds:1,segmentMb:1}
  for (const mode of ['display','record']) {
    for (const blockSize of [null,16384,'8192']) await assert.rejects(call(mode,{...cfg,blockSize}),/单次采样点数/)
    for (const blockSize of [undefined,4096,8192]) {
      await call(mode,{...cfg,blockSize})
      child.emit('close',0)
      const args=child.args
      assert.equal(args[args.indexOf('--block-size')+1],String(blockSize??8192))
      assert.equal(args[args.indexOf('--rate')+1],'1250000')
    }
    await call(mode,{...cfg,source:'mock',blockSize:8192})
    child.emit('close',0)
    assert.equal(child.args.includes('--block-size'),false)
  }
})

test('developer IPC uses the native mock, blocks a second device owner and can replay or export the result',
  {skip: !existsSync(executable),timeout:30000}, async t=>{
    const {call,commands,events,main,sender,storage,temp}=await collectorIpc(t)
    await assert.rejects(commands.get('collector:status')(sender,''))
    await assert.rejects(commands.get('collector:status')({},'dev'))
    const defaults=await call('status')
    assert.equal(defaults.defaultOutput,path.join(temp,'ZhuruWaveRecordings'))
    assert.equal(defaults.defaultExport,defaults.defaultOutput)
    storage.custom=true
    storage.available=false
    assert.equal((await call('status')).defaultOutput,'')
    storage.available=true
    mkdirSync(path.join(temp,'recordings','exports'),{recursive:true})
    const {defaultOutput:output,defaultExport}=await call('status')
    assert.equal(output,path.join(temp,'recordings'))
    assert.equal(defaultExport,path.join(output,'exports'))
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
    const result=await call('export',{input:folder,output:defaultExport,unit:'mV',mask:3,start:0,count:256,pointsPerFile:256})
    assert.equal(result.frames,256)
})

const {ScopeHistory,projectSamples,scopeWindow}=await load('renderer/src/collector/scopeDisplay')
test('shared preview keeps the trailing edge in each full three-channel capture',()=>{
  for (const n of [4096,8192]) {
    const history=new ScopeHistory()
    const values=new Float32Array(n*3)
    values[(n-2)*3+1]=2
    assert.ok(history.ingestRaw(0,1_250_000,[0,1,2],values))
    const view=scopeWindow(history.latest,0,0)
    assert.equal(view.right-view.left,n)
    const trace=projectSamples(history.slices,1,view,320)
    assert.equal(trace.covered,n)
    assert.equal(trace.peak,2)
    assert.equal(trace.paths[0].at(-1),0)
    assert.equal(history.ingestRaw(n,1_250_000,[0,1,2],new Float32Array(8193*3)),false)
  }
})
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

const {projectEnvelope, autoVoltsPerDiv, divisionLabel}=await load('renderer/src/collector/scopeDisplay')

test('native time plots join square-wave shoulders, slopes and boundaries in a single trigger',()=>{
  const history=new ScopeHistory()
  const bins=[[0,0],[0,.25],[.28,.65],[.7,1],[1,1],[0,0],[0,1],[0,0]]
  assert.ok(history.ingest({start_index:0,rate:1e6,frames:80,data:[bins]},[1]))
  const view=scopeWindow(history.latest,0,0)
  const {paths,covered,peak}=projectEnvelope(history.slices,1,view,800)
  assert.equal(paths.length,1)
  assert.equal(covered,8)
  assert.equal(peak,1)
  const points=paths[0]
  assert.deepEqual(points.slice(0,2),[0,0])
  assert.deepEqual(points.slice(-2),[800,0])
  for(let i=2;i<points.length;i+=2){
    assert.ok(points[i]>=points[i-2])
    // Every level change is vertical, and no value outside the envelope is added.
    if(points[i+1]!==points[i-1])assert.equal(points[i],points[i-2])
    assert.ok(points[i+1]>=0&&points[i+1]<=1)
  }
  for (const level of bins.flat())assert.ok(points.some((v,i)=>i%2&&v===level))
  const zoom=projectEnvelope(history.slices,1,{...view,left:1,right:2},1000)
  assert.deepEqual(zoom.paths,[[0,0,1000,0]])
  const compressed=projectEnvelope(history.slices,1,view,1)
  assert.equal(compressed.peak,1)
  assert.ok(compressed.paths[0].some((v,i)=>i%2&&v===1))
})

test('native bands never bridge trigger windows, missing packets or physical channels',()=>{
  const history=new ScopeHistory()
  for(const start of [0,10,30]){
    history.ingest({start_index:start,rate:100,frames:10,data:[[[0,0]],[[5,6]]]},[0,2])
  }
  const view={left:0,right:40,rate:100,secondsPerDiv:.04}
  const plot=projectEnvelope(history.slices,2,view,400,5)
  assert.deepEqual(plot.paths.map(p=>[p[0],p.at(-2)]),[[0,100],[100,200],[300,400]])
  assert.equal(plot.peak,1)
  assert.equal(projectEnvelope(history.slices,2,view,1).paths.length,3)
  assert.equal(projectEnvelope(history.slices,1,view,400).covered,0)
  assert.equal(projectEnvelope(history.slices,0,view,400).peak,0)
})

test('auto divisions round up on the 1-2-5 scale and format engineering units',()=>{
  for(const [peak,step,label] of [
    [0,.001,'1 mV/格'],[.32,.1,'100 mV/格'],[-.66,.2,'200 mV/格'],
    [.701,.5,'500 mV/格'],[3.5,1,'1 V/格'],[3.51,2,'2 V/格'],[15,5,'5 V/格'],[50,20,'20 V/格']
  ]){
    assert.equal(autoVoltsPerDiv(peak),step)
    assert.ok(Math.abs(peak)<=3.5*step)
    assert.equal(divisionLabel(step),label)
  }
  assert.equal(divisionLabel(.1,'V'),'0.1 V/格')
  assert.equal(divisionLabel(1,'mV'),'1000 mV/格')
  assert.equal(divisionLabel(.2,'a.u.'),'0.2 a.u./格')
})
