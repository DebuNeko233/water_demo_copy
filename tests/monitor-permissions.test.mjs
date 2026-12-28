import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import ts from 'typescript'

const read = file => readFileSync(new URL('../' + file, import.meta.url), 'utf8')
const js = ts.transpileModule(read('src/main/monitor-api.ts'), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText
const { monitorRequestAllowed: allowed } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'))

test('desktop exposes only the monitor routes and expected methods', () => {
  for (const [method, path] of [['GET', '/api/waveform/algorithms'], ['POST','/api/users/operations'],
    ['POST','/api/waveform/open'], ['POST','/api/video/align'], ['POST','/api/video/detection/stop']]) {
    assert.equal(allowed(method, path), true)
    assert.equal(allowed(method === 'GET' ? 'POST' : 'GET', path), false)
    for (const suffix of ['/', '?x', '/../open', '%2f']) assert.equal(allowed(method, path+suffix), false)
  }
  for (const path of ['/api/recordings/storage','/api/recordings/storage/save','/api/users/developer/check','/api/video/open','/api/stations','/internal/shutdown',
    '/api/detection/start','/api/users/settings','/api/raw-signal/analyze']) {
    for (const method of ['GET','POST','DELETE']) assert.equal(allowed(method, path), false)
  }
})
test('privileged desktop dialogs check the sender and developer role', () => {
  const main = read('src/main/index.ts')
  assert.match(main, /!monitorRequestAllowed\(method, apiPath\)/)
  for (const name of ['select-file','choose-profile-archive','save-profile-archive','open-logs','data-folder','open-recordings']) {
    const block = main.split("ipcMain.handle('system:"+name+"'")[1].split('ipcMain.handle(')[0]
    assert.match(block, /checkSender\(event\)\s+await requireDeveloper\(token\)/)
  }
})

test('live waveforms share the monitor, with status read over the existing bridge', () => {
  const view = read('src/renderer/src/WaveformMonitor.vue')
  const settings = read('src/renderer/src/components/settings/SourceSettings.vue')
  assert.match(view, /<MonitorSettings v-if="modal==='settings'&&isAdmin&&draft"/)
  assert.match(settings, /option value="live_demo"/)
  assert.match(settings, /key:'hantek', title:'实时采集'/)
  assert.match(view, /v-if="!isLive" class="progress-range"/)
  assert.match(view, /acquisition\.dropped/)
  assert.match(view, /ACQUISITION_OFFLINE/)
  assert.match(view, /x\.acquisition\?\.gaps===last\.acquisition\?\.gaps/)
  assert.equal(allowed('POST','/api/waveform/acquisition/status'), true)
  assert.equal(allowed('POST','/api/waveform/alarm'), true)
  assert.equal(allowed('POST','/api/waveform/acquisition/execute'), false)
})

test('recording controls require the developer UI and use fixed IPC and POST endpoints', () => {
  const monitor = read('src/renderer/src/WaveformMonitor.vue')
  const tools = ['components/RecordingTools.vue','collector/Collector.vue','collector/PlaybackPanel.vue'].map(file => read('src/renderer/src/' + file)).join('\n')
  assert.match(monitor, /<RecordingTools v-if="isAdmin"/)
  assert.doesNotMatch(tools, /setWaveDetection|openWaveVideo|saveVideoSource|saveWaveProfile/)
  for (const verb of ['start','stop','status','preview','list','open','view','export']) {
    assert.ok(allowed('POST', '/api/recordings/'+verb))
    assert.ok(!allowed('GET', '/api/recordings/'+verb))
  }
  const main = read('src/main/index.ts')
  assert.match(main,/system:open-recordings'[\s\S]*?checkSender\(event\)\s+await requireDeveloper\(token\)/)
  assert.ok(!allowed('POST','/api/recordings/delete'))
})

test('account management and read-only incident endpoints are restricted to exact POST paths', () => {
  for (const path of ['users/accounts','users/accounts/create','users/accounts/delete','users/password',
    'incidents/list','incidents/detail','incidents/view','incidents/replay']) {
    assert.equal(allowed('POST','/api/'+path),true)
    assert.equal(allowed('GET','/api/'+path),false)
    assert.equal(allowed('POST','/api/'+path+'/'),false)
  }
  for (const path of ['users/dev-login','users/supervisor/login','incidents/delete','incidents/export']) {
    assert.equal(allowed('POST','/api/'+path),false)
  }
  const handler=read('src/main/index.ts').split("ipcMain.handle('backend:dev-login'")[1].split('ipcMain.handle(')[0]
  assert.match(handler,/checkSender\(event\)\s+if \(app.isPackaged\) return null/)
  const preload=read('src/preload/index.ts')
  assert.doesNotMatch(preload,/localStorage|sessionStorage/)
  assert.match(preload,/path === '\/api\/users\/logout' && sent === account/)
})

test('the monitor checks the signed-in role for detection, history and device actions', () => {
  const view=read('src/renderer/src/WaveformMonitor.vue')
  assert.match(view, /<LoginDialog v-if="loginOpen && !token"/)
  assert.match(view, /const canDetect=computed\(\(\)=>!!token.value && !!user.value\)/)
  assert.doesNotMatch(view, /v-if="!supervisor"/)
  assert.match(read('src/renderer/src/services/accounts.ts'), /supervisor:'设备'/)
  for (const action of ['runDetection','stopDetection','openVideo']) {
    const handler=view.split('async function '+action+'(')[1].split('\n}')[0]
    assert.match(handler, /if\(!canDetect.value.*\)return/)
  }
  assert.match(view, /role==='developer'/)
  assert.match(view, /role==='supervisor'/)
  assert.match(view, /<IncidentHistory v-if="incidentsOpen && canReview"/)
  assert.match(view, /<OperationHistory v-if="operationsOpen&&canReview"/)
  assert.doesNotMatch(read('src/renderer/src/components/LoginDialog.vue'),/<select/)
})
