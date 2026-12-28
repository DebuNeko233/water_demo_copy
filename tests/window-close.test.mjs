import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { setImmediate as tick } from 'node:timers/promises'
import test from 'node:test'
import ts from 'typescript'

function loadMain(name, mocks) {
  const source = readFileSync(new URL(`../src/main/${name}.ts`, import.meta.url), 'utf8')
  const compiled = ts.transpileModule(source.replaceAll('import.meta.url', JSON.stringify(import.meta.url)), {
    compilerOptions:{target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS, esModuleInterop:true},
  }).outputText
  const require = createRequire(import.meta.url)
  const exports = {}
  new Function('exports', 'require', compiled)(exports, key => mocks[key] ?? require(key))
  return exports
}

test('combined launcher keeps a clean desktop exit and forwards a real failure', t => {
  const root = mkdtempSync(path.join(tmpdir(), 'zv dev '))
  t.after(() => rmSync(root, {recursive:true, force:true}))
  const scripts = path.join(root, 'scripts')
  mkdirSync(scripts)
  for (const name of ['dev.mjs', 'windows-terminal.mjs']) {
    copyFileSync(new URL('../scripts/' + name, import.meta.url), path.join(scripts, name))
  }
  writeFileSync(path.join(scripts, 'uv-bootstrap.mjs'), 'export async function ensureUv() {}')
  writeFileSync(path.join(root, 'package.json'), JSON.stringify({scripts:{
    'dev:frontend': 'node -e "process.exit(Number(process.env.TEST_EXIT))"',
    'dev:backend': 'node -e "setTimeout(()=>{}, 3000)"',
  }}))
  for (const code of [0, 7]) {
    const result = spawnSync(process.execPath, ['scripts/dev.mjs', '--combined'], {
      cwd:root, encoding:'utf8', timeout:15000, env:{...process.env, TEST_EXIT:String(code)},
    })
    assert.equal(result.status, code, result.error?.message || result.stderr || result.stdout)
  }
})

// Exercise the real IPC and quit listeners with delayed device and Python cleanup.
test('window close waits for cleanup once, even if quit repeats during backend retry', async () => {
  const app = new EventEmitter()
  const ipc = new Map()
  const collector = Promise.withResolvers()
  const python = Promise.withResolvers()
  let browser, quits = 0, stops = 0, starts = 0, connections = 0
  app.requestSingleInstanceLock = app.hasSingleInstanceLock = () => true
  app.whenReady = () => Promise.resolve()
  app.quit = () => {
    const event = new Event('before-quit', {cancelable:true})
    app.emit('before-quit', event)
    if (!event.defaultPrevented) quits++
  }
  class BrowserWindow extends EventEmitter {
    constructor() {
      super()
      browser = this
      this.webContents = Object.assign(new EventEmitter(), {mainFrame:{}, setWindowOpenHandler(){}})
    }
    isDestroyed() { return false }
    loadFile() {}
    loadURL() {}
    close() {
      this.emit('closed')
      app.emit('window-all-closed')
    }
  }
  const mocks = {
    '../shared/monitor-title':loadMain('../shared/monitor-title', {}),
    electron:{app, BrowserWindow, ipcMain:{handle:(key, fn) => ipc.set(key,fn)}},
    './collector':{registerCollector(){}, stopCollector(){ stops++; return collector.promise }},
    './monitor-api':{},
    './backend-manager':{BackendManager:class {
      async start() { starts++ }
      stop() { return python.promise }
    }},
    './event-stream':{EventStream:class { connect() { connections++ } stop() {} }},
    './logging':{installLogging(){}},
  }
  loadMain('index', mocks)
  await tick()
  const sender = {sender:browser.webContents, senderFrame:browser.webContents.mainFrame}
  const retry = ipc.get('backend:retry')(sender)
  ipc.get('system:close-window')(sender)
  app.quit()
  assert.equal(quits, 0)
  assert.equal(stops, 1)
  python.resolve()
  await retry
  assert.equal(starts, 1)
  assert.equal(connections, 1)
  assert.equal(quits, 0)
  collector.resolve()
  await tick()
  assert.equal(quits, 1)
})

test('closing during Python startup joins pending shutdown and cancels the old handshake', async t => {
  const root = mkdtempSync(path.join(tmpdir(), 'zv start '))
  t.after(() => rmSync(root, {recursive:true, force:true}))
  const child = Object.assign(new EventEmitter(), {pid:123, exitCode:null, signalCode:null})
  const {BackendManager} = loadMain('backend-manager', {
    electron:{app:{isPackaged:true, getPath:()=>root}},
    'node:child_process':{spawn:()=>child},
  })
  const statuses = []
  const backend = new BackendManager(status => statuses.push(status))
  backend.packagedPython = () => process.execPath
  const start = backend.start()
  const pending = backend.stop()
  await tick()
  assert.equal(backend.status, 'stopping')
  assert.equal(backend.stop(), pending)
  child.exitCode = 0
  child.emit('exit', 0, null)
  await Promise.all([pending, start])
  assert.deepEqual(statuses, ['starting', 'stopping', 'offline'])
  assert.equal(backend.ownedPid, null)
})
