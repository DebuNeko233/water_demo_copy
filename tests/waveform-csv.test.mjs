import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import ts from 'typescript'

const file = new URL('../src/renderer/src/services/waveform-csv.ts', import.meta.url)
const compiled = ts.transpileModule(readFileSync(file, 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
})
const { waveformCSV } = await import('data:text/javascript;base64,' + Buffer.from(compiled.outputText).toString('base64'))

test('multi-trace lists occupy one CSV column each, preserving video and insufficient rows', () => {
  const frame = {
    time_s: 0, frame_index: 1, status: 'UNKNOWN', entropy: Array(6).fill(null),
    symmetry: Array(3).fill(null), abnormal_run_s: 0, bad_regions: [], bad_pairs: [], invalid_regions: [],
  }
  const candidate = {
    trace_state: 'candidate', trace_gap: .1, trace_groups: 4, trace_centers: [-.1, 0, .1, .22],
    trace_shares: [.2, .3, .3, .2], trace_gaps: [.1, .1, .12], trace_repeats: 3, trace_confidence: 'high',
  }
  const insufficient = { trace_state: 'insufficient', trace_groups: 0, trace_centers: [], trace_confidence: null }
  const [header, row, short, video] = waveformCSV([{ ...frame, signal: candidate },
    { ...frame, signal: insufficient }, frame]).split('\r\n').map(line => line.split(','))
  assert.equal(header.length, 56)
  for (const cells of [row, short, video]) assert.equal(cells.length, header.length)
  assert.equal(row[header.indexOf('trace_gap')], '0.1')
  assert.deepEqual(row.slice(-6), ['4', '-0.1;0;0.1;0.22', '0.2;0.3;0.3;0.2', '0.1;0.1;0.12', '3', 'high'])
  assert.deepEqual(short.slice(-6), ['0', '', '', '', '', ''])
  assert.ok(video.slice(header.indexOf('start_index')).every(value => value === ''))
})

test('raw windows keep host boundaries and multiple decisions even when the primary status is unknown', () => {
  const record = {
    time_s: 1, frame_index: 12, status: 'UNKNOWN', entropy: Array(6).fill(null),
    symmetry: Array(3).fill(null), abnormal_run_s: 0, bad_regions: [], bad_pairs: [], invalid_regions: [],
    raw_check: { mode:'decide', windows:[
      {start: 497,stop:498,status:'WARMUP',hit:true,fine_gap_v:0.08,inner_shift_hit:false},
      {start: 498,stop:499,status:'NG',hit:true,inner_shift_hit:true,center_hit:true,center_spread50:.35,n50:21,core_sections:[25,45,65]}
    ] }
  }
  const [header, row] = waveformCSV([record]).split('\r\n').map(line=>line.split(','))
  assert.equal(row.length,header.length)
  assert.equal(row[header.indexOf('raw_start')],'497;498')
  assert.equal(row[header.indexOf('raw_status')],'WARMUP;NG')
  assert.equal(row[header.indexOf('raw_fine_gap_v')],'0.08;')
  assert.equal(row[header.indexOf('raw_inner_shift_hit')],'false;true')
  assert.equal(row[header.indexOf('raw_center_spread50')],';0.35')
  assert.equal(row[header.indexOf('raw_center_hit')],';true')
  assert.equal(row[header.indexOf('raw_core_sections')],';25/45/65')
  assert.equal(row[header.indexOf('raw_n50')],';21')
  assert.equal(row[header.indexOf('status')],'UNKNOWN')
})

test('independent trigger exports preserve both the verdict and the continuity flag',()=>{
  const frame={time_s:5,frame_index:150,status:'NG',entropy:Array(6).fill(null),
    symmetry:Array(3).fill(null),abnormal_run_s:1,bad_regions:[],bad_pairs:[],invalid_regions:[],
    continuity_unverified:true,reason:'RAW_MEASURING'}
  const [header,row]=waveformCSV([frame]).split('\r\n').map(line=>line.split(','))
  assert.equal(row.length,header.length)
  assert.equal(row[header.indexOf('status')],'NG')
  assert.equal(row[header.indexOf('continuity_unverified')],'true')
  assert.equal(row[header.indexOf('abnormal_run_s')],'1.000000')
})

test('one export row can carry two raw windows including central, signed offset and paired shoulder votes',()=>{
  const row = {time_s:2,frame_index:60,status:'NG',entropy:Array(6).fill(null),symmetry:Array(3).fill(null),
    abnormal_run_s:0,bad_regions:[],bad_pairs:[],invalid_regions:[],
    raw_check:{mode:'decide',windows:[{central_cross_share:32,center_offset_pct:-2,shoulder_votes:[2,9]},
                                    {central_cross_share:26,center_offset_pct:3,shoulder_votes:[1,8]}]}}
  const [columns,values]=waveformCSV([row]).split('\r\n').map(line=>line.split(','))
  assert.equal(columns.length,values.length)
  assert.equal(values[columns.indexOf('raw_center_offset_pct')],'-2;3')
  assert.equal(values[columns.indexOf('raw_central_cross_share')],'32;26')
  assert.equal(values[columns.indexOf('raw_shoulder_votes')],'2/9;1/8')
})
