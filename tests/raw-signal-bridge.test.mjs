/** Exercise the real request method with only Electron and HTTP replaced. */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { test } from 'node:test'
import ts from 'typescript'

const source = fs.readFileSync(new URL('../src/main/backend-manager.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText
const fakeElectron = 'data:text/javascript,' + encodeURIComponent('export const app = {isPackaged: false}')
const moduleCode = compiled.replace("from 'electron'", `from '${fakeElectron}'`)
const { BackendManager } = await import('data:text/javascript;base64,' + Buffer.from(moduleCode).toString('base64'))

test('large CSV is confined to its route and keeps authentication and JSON transport', async (t) => {
  const manager = new BackendManager(() => {})
  manager.endpoint = 'http://127.0.0.1:8765'
  manager.currentStatus = 'ready'
  manager.sessionToken = 'test-only-token'
  const calls = []
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push({ url, init })
    return new Response('{"accepted":true}', { status: 200 })
  })
  const payload = { csv: 'time_s,scan,beam\n' + '0,1,2\n'.repeat(20000) }
  assert.deepEqual(await manager.request('POST', '/api/raw-signal/csv', payload), { accepted: true })
  assert.equal(calls[0].init.headers['x-session-token'], 'test-only-token')
  assert.deepEqual(JSON.parse(calls[0].init.body), payload)
  await assert.rejects(manager.request('POST', '/api/echo', payload), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/raw-signal/demo', payload), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/raw-signal/csv/other', payload), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/raw-signal/csv', { csv: 'x'.repeat(26_000_000) }), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/raw-signal/csv?path=x', payload), /Invalid API path/)
  const sourcePayload = { admin_token: 'admin-test', source: { kind: 'csv' }, csv_text: payload.csv }
  assert.deepEqual(await manager.request('POST', '/api/video/source/save', sourcePayload), { accepted: true })
  assert.deepEqual(JSON.parse(calls[1].init.body), sourcePayload)
  assert.equal(calls[1].init.headers['x-session-token'], 'test-only-token')
  await assert.rejects(manager.request('POST', '/api/video/source/config', sourcePayload), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/video/source/save/other', sourcePayload), /Request too large/)
  await assert.rejects(manager.request('POST', '/api/video/source/save', { csv_text: 'x'.repeat(26_000_000) }), /Request too large/)
  assert.equal(calls.length, 2)
})
