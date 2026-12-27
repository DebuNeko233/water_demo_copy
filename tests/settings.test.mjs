import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'

async function load(name) {
  const file = new URL('../src/renderer/src/'+name, import.meta.url)
  const code = ts.transpileModule(readFileSync(file,'utf8'), {
    compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022},
  }).outputText
  return import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
}

const { sourceForSave, sourceProblem, detectorProblem } = await load('components/settings/validation.ts')
const { DEFAULT_VIDEO_SOURCE: saved } = await load('services/video-source.ts')
const problem = (fields, file=null, info=null) => sourceProblem({...saved,...fields}, saved, file, info)

test('saving a source only uses fields belonging to that input', () => {
  const edit = {...saved,kind:'csv',demo_duration:'',scan_min:-3}
  assert.deepEqual(sourceForSave(saved,edit),saved)
  const hw = {...edit,kind:'hantek',device_ranges:[0,2,3,4],device_rate:2500000,ttlb_channel:'X2',scan_min:-1}
  const value = sourceForSave(saved,hw)
  assert.equal(value.device_rate,2500000)
  assert.deepEqual(value.device_ranges,[0,2,3,4])
  assert.equal(value.ttlb_channel,'X2')
  assert.equal(value.scan_min,-1)
  assert.equal(value.demo_duration,saved.demo_duration)
})
test('all waveform sources are selectable', () => {
  for (const kind of ['demo','live_demo','hantek','csv']) {
    assert.equal(problem({kind,raw_id:'a'.repeat(32)}),'')
  }
})
test('hardware block size defaults to 8192 at 1.25 MSa/s and accepts only the two tested lengths', () => {
  assert.equal(saved.device_rate,1_250_000)
  assert.equal(saved.device_block_size,8192)
  const hw = {...saved,kind:'hantek'}
  for (const n of [8192,4096]) {
    const edit = {...hw,device_block_size:n}
    assert.equal(problem(edit),'')
    const value = sourceForSave(hw,edit)
    assert.equal(value.device_block_size,n)
    assert.equal(value.device_rate,1_250_000)
    assert.equal(value.capture_window_ms,250)
    assert.equal(sourceForSave(value,{...saved,kind:'live_demo'}).device_block_size,n)
  }
  for (const n of [16384,4097,0,'4096',null]) assert.match(problem({...hw,device_block_size:n}),/单次采样点数/)
})
test('simulation limits and display axes are checked before saving', () => {
  assert.equal(problem({kind:'demo',demo_duration:12,demo_sample_rate:20000}),'')
  assert.match(problem({kind:'demo',demo_duration:12,demo_sample_rate:20001}),/240,000/)
  assert.match(problem({kind:'live_demo',raw_window_s:2,demo_duration:1}),/统计窗口/)
  assert.match(problem({kind:'hantek',scan_min:3}),/SCAN/)
  assert.match(problem({kind:'demo',beam_max:''}),/BEAM/)
  assert.match(problem({kind:'demo',raw_window_s:.01}),/统计窗口/)
})
test('channel conflicts and bad recording ranges are rejected', () => {
  const csv={kind:'csv'}
  const info={channels:['X1','Y1'],duration_s:2}
  assert.match(problem(csv),/选择/)
  assert.match(problem({...csv,raw_id:'abc',beam_channel:'Y2'}),/重选|重新选择/)
  assert.match(problem({...csv,ttlb_channel:'X2'},{},info),/实际存在/)
  assert.match(problem({...csv,recording_start_s:2},{},info),/超出/)
  assert.equal(problem({...csv,recording_start_s:1.99},{},info),'')
  assert.match(problem({kind:'hantek',scan_channel:'Y1'}),/不同通道/)
  assert.match(problem({kind:'hantek',ttlb_channel:'X1'}),/不同通道/)
})
test('both contour and legacy entropy profiles retain valid settings', () => {
  const base={role_detection:true,ng_hold_s:0,recover_hold_s:30,tolerance_ratio:.15,baseline_min_pixels:10,
    expansion_min_pixels:1,side_error_px:2,top_error_px:2,min_pixels:1,max_fill:.5,grid_size:6,
    hue_min:1,hue_max:90,saturation_min:0,value_min:0,green_margin:0,symmetry_min:[0,0,0],entropy_ranges:[]}
  assert.equal(detectorProblem(base),'')
  assert.equal(detectorProblem({...base,role_detection:false}),'')
  assert.match(detectorProblem({...base,role_detection:false,entropy_ranges:[[.8,.5]]}),/熵值/)
  assert.match(detectorProblem({...base,side_error_px:-2}),/容差/)
  assert.match(detectorProblem({...base,baseline_min_pixels:1.2}),/区域 7/)
  assert.match(detectorProblem({...base,ng_hold_s:''}),/确认/)
})

test('hardware capture window uses whole milliseconds and stays independent across source changes', () => {
  assert.equal(saved.capture_window_ms, 250)
  const hw = { ...saved, kind:'hantek', capture_window_ms:375, raw_window_s:.04 }
  const value = sourceForSave(saved,hw)
  assert.equal(value.capture_window_ms,375)
  assert.equal(value.raw_window_s,saved.raw_window_s)
  for (const n of [20,250,375,2000]) assert.equal(problem({...hw,capture_window_ms:n}),'')
  for (const n of [19,2001,250.1,'',null]) assert.match(problem({...hw,capture_window_ms:n}),/采集窗口/)
  const demo = sourceForSave(value,{...hw,kind:'demo',capture_window_ms:''})
  assert.equal(demo.capture_window_ms,375)
  assert.equal(demo.raw_window_s,.04)
})

test('imported data keeps its own capture window when switching sources', () => {
  assert.equal(saved.import_window_ms,250)
  const base = {...saved, raw_id:'a'.repeat(32), capture_window_ms:375}
  const csv = {...base, import_window_ms:125, capture_window_ms:'', raw_window_s:.04}
  const value = sourceForSave(base,csv)
  assert.equal(value.import_window_ms,125)
  assert.equal(value.capture_window_ms,375)
  assert.equal(value.raw_window_s,.04)
  for (const n of [20,125,250,2000]) assert.equal(problem({...csv,import_window_ms:n}),'')
  for (const n of [19,2001,250.1,'',null]) assert.match(problem({...csv,import_window_ms:n}),/采集窗口/)
  for (const kind of ['hantek','demo','live_demo']) {
    assert.equal(sourceForSave(value,{...value,kind,import_window_ms:''}).import_window_ms,125)
  }
})
