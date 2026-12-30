import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
test('active waveform monitor video action is icon-only, accessible, and supports live reconnect', () => {
  const entry = readFileSync(path.join(root, 'src/renderer/src/main.ts'), 'utf8')
  assert.match(entry, /import App from '\.\/WaveformMonitor\.vue'/)
  const monitor = readFileSync(path.join(root, 'src/renderer/src/WaveformMonitor.vue'), 'utf8')
  const heading = monitor.match(/<div class="heading-actions">[\s\S]*?<\/div>/)?.[0]
  assert.ok(heading)
  const button = heading.match(/<button[^>]*class="btn btn-muted video-open-icon"[\s\S]*?<\/button>/)?.[0]
  assert.ok(button, 'The active monitor must expose the video action')
  assert.match(button, /:title="openSourceLabel"/)
  assert.match(button, /:aria-label="openSourceLabel"/)
  assert.match(button, /@click="openVideo\(\)"/)
  assert.match(button, /<svg v-if="!sourceIsLive"[^>]*aria-hidden="true"/)
  assert.match(button, /<svg v-else[^>]*aria-hidden="true"/)
  assert.equal(button.replace(/<svg[\s\S]*?<\/svg>/g, '').replace(/<[^>]*>/g, '').trim(), '')
  const smoke = readFileSync(path.join(root, 'src/main/index.ts'), 'utf8')
  assert.match(smoke, /\[\s*'打开数据'\s*,\s*'连接采集源'\s*\]\.includes\(btn\.getAttribute\('aria-label'\)\s*\?\?\s*''\)/)
  assert.match(smoke, /btn\.querySelector\('svg\[aria-hidden="true"\]'\)/)
  assert.match(smoke, /!btn\.textContent\?\.trim\(\)/)
  assert.doesNotMatch(smoke, /btn\.textContent\?\.trim\(\)\s*===\s*'打开视频'/)
})

const renderer = file => readFileSync(path.join(root, 'src/renderer/src', file), 'utf8')

test('imported SCAN/BEAM files keep the source label without a footer notice', () => {
  const monitor = renderer('WaveformMonitor.vue')
  const notice = monitor.match(/const sourceNotice=computed\(\(\)=>\{[\s\S]*?\n\}\)/)?.[0]
  assert.match(notice, /if\(source\.value\.kind==='csv'\)return ''/)
  assert.match(monitor, /<strong>{{sourceLabel}}<\/strong>/)
})

test('live monitoring keeps actionable warnings outside collapsed diagnostics', () => {
  const monitor = renderer('WaveformMonitor.vue')
  const details = monitor.match(/<SignalDiagnostics[\s\S]*?<\/SignalDiagnostics>/)?.[0]
  assert.ok(details)
  const diagnostics = renderer('components/SignalDiagnostics.vue')
  assert.match(diagnostics, /<summary>[\s\S]*?traceTitle[\s\S]*?诊断明细[\s\S]*?<\/summary>/)
  assert.match(details, /:hits="observationHits"/)
  assert.match(details, /acquisition\.queued/)
  assert.match(details, /acquisition\.queue_peak/)
  assert.match(details, /acquisition\.queue_ms/)
  assert.match(details, /acquisition\.dropped_full.*acquisition\.dropped_expired.*acquisition\.dropped_restart/)
  assert.match(details, /acquisition\.processing_ms/)
  const visible = monitor.replace(details, '')
  assert.match(visible, /role="alert">采集断开/)
  assert.match(visible, /丢块 {{acquisition\.dropped}}/)
  assert.match(visible, /row.status==='执行失败'/)
  assert.doesNotMatch(visible, /trace-diagnostic|trace-row/)
  assert.match(visible, /波形正常.*波形异常/)
  assert.doesNotMatch(visible, /准备中|acquisition\.queued/)
})

test('playback reserves its footer for feedback and retains recording integrity warnings', () => {
  const playback = renderer('components/RecordingTools.vue') + renderer('collector/PlaybackPanel.vue') + renderer('collector/Collector.vue')
  assert.match(playback, /<footer v-if="problem \|\| notice" role="status">/)
  assert.doesNotMatch(playback, /回看不影响现场检测|只读回放 ·|选择左侧录制/)
  for (const issue of ['部分录制', '无触发索引', '处断点', '写入失败', '采集离线']) {
    assert.ok(playback.includes(issue), issue)
  }
})

test('recording tools open one Wave Collector workspace with persistent playback', () => {
  const shell = renderer('components/RecordingTools.vue')
  const collector = renderer('collector/Collector.vue')
  const player = renderer('collector/PlaybackPanel.vue')
  assert.match(shell, /<div v-if="open" class="collector-frame">[\s\S]*?<Collector ref="workbench"/)
  assert.doesNotMatch(shell + collector, /scope-mask|返回录制与回放/)
  for (const label of ['实时采集','录制回放','CSV 导出','显示设置']) {
    assert.ok(collector.includes("label:'" + label + "'"), label)
  }
  assert.match(collector, /<PlaybackPanel v-show="page==='playback'"/)
  assert.match(collector, /@click="reviewLatest".*回看本次录制/)
  assert.match(player, /if\(!visible\)\{pause\(\);return\}/)
  assert.match(player, /physical:item.source!=='external'/)
  assert.match(collector, /generation!==pollGeneration/)
  assert.match(shell, /if\(props.detecting\|\|active.value/)
})

test('follow mode reuses the live monitor canvas and keeps transport and playback separate',()=>{
  const monitor=renderer('WaveformMonitor.vue')
  const collector=renderer('collector/Collector.vue')
  const playback=renderer('collector/PlaybackPanel.vue')
  assert.match(monitor,/scopeStage=computed\(\(\)=>settingsStage.value \?\? collectorStage.value\)/)
  assert.match(monitor,/<Teleport v-else-if="renderedFrame"[\s\S]*?:disabled="!scopeStage"[\s\S]*?<WaveScope :display="renderedFrame"/)
  assert.match(collector,/props.session\?'monitor':'overlay'/)
  assert.match(collector,/if\(monitorView.value\)return\s+const bytes/)
  assert.doesNotMatch(collector,/空格 暂停画面|显示参数不改变原始数据|分箱包络/)
  assert.match(playback,/data.channels.length<2\?'split':'monitor'/)
  assert.match(playback,/selected.value.x===x.value && selected.value.y===y.value/)
})

test('incident review switches annotations on the same waveform and keeps evidence accessible', () => {
  const view = renderer('components/IncidentHistory.vue')
  assert.doesNotMatch(view, /仅覆盖已采窗口|连续性未验证|continuity_unverified/)
  assert.match(view, /v-model="annotated".*role="switch"/)
  assert.match(view, /:layout="annotated\?selected.layout:null"/)
  for (const name of ['上一条','下一条','同步波形','判定依据','邻近操作','仅判定窗','样点游标']) {
    assert.ok(view.includes(name), name)
  }
})
