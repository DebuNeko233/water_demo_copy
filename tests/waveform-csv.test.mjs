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
