import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const app = readFileSync(path.join(root, 'src/renderer/src/App.vue'), 'utf8')

test('settings uses a recognizable toothed gear SVG instead of radial lines', () => {
  assert.match(app, /class="algorithm-gear"[^>]*aria-label="系统设置"/)
  const gear = app.match(/<button[^>]*class="algorithm-gear"[\s\S]*?<\/button>/)?.[0]
  assert.ok(gear, 'Settings button must exist')
  assert.match(gear, /<circle cx="12" cy="11\.5" r="3"\s*\/>/)
  assert.match(gear, /<path d="M9\.671 4\.136/)
  assert.doesNotMatch(gear, /M12 2v3M12 19v3/)
})

test('normal monitor UI omits redundant prose while preserving useful controls', () => {
  const removed = [
    'VISION INSPECTION', '● 已完成标注', '● 视频预览',
    'Python\/OpenCV 逐帧检测', '原算法 ·', '1.0×',
    '灰色虚线：晶圆边缘', '参考帧 {{ formatTime',
    '选择视频后标注晶圆位置',
  ]
  for (const phrase of removed) assert.ok(!app.includes(phrase), 'Redundant UI text: ' + phrase)
  for (const essential of [
    '标注晶圆位置', '重新标注', '打开视频', '水流异常系数', 'NG 阈值',
    '导出检测结果', '确认', '系统设置', 'videoError', 'calibrationPhase',
    '开始检测', '停止检测', '异常谱线', '视频参数',
  ]) assert.ok(app.includes(essential), 'Essential UI text missing: ' + essential)
  assert.match(app, /v-if="resultStatus === 'ERROR' \|\| resultStatus === '连接中' \|\| resultStatus === 'WARMUP' \|\| resultStatus === 'PAUSED'"/)
  assert.ok(!app.includes('S_water 历史曲线'))
  assert.ok(!app.includes('从头播放'))
  assert.ok(!app.includes('暂停显示'))
  assert.ok(app.includes('暂停播放'))
  assert.ok(!app.includes('检测区域'))
  assert.ok(!app.includes('<div class="data-label">S_water</div>'))
  assert.ok(!app.includes('S_water · 当前值'))
  assert.ok(!app.includes('<i/> S_water'))
  assert.ok(app.includes('<div class="data-label">水流异常系数 · 当前值</div>'))
  assert.ok(app.includes('<i/> 水流异常系数'))
  assert.ok(!app.includes('<div class="data-label">NG 阈值</div>'))
  assert.match(app, /<span>视频参数<\/span><strong :title="sourceLabel">\{\{ sourceLabel \}\}<\/strong>/)
})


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
  assert.match(smoke, /\[\s*'打开视频'\s*,\s*'打开数据'\s*,\s*'连接摄像头'\s*\]\.includes\(btn\.getAttribute\('aria-label'\)\s*\?\?\s*''\)/)
  assert.match(smoke, /btn\.querySelector\('svg\[aria-hidden="true"\]'\)/)
  assert.match(smoke, /!btn\.textContent\?\.trim\(\)/)
  assert.doesNotMatch(smoke, /btn\.textContent\?\.trim\(\)\s*===\s*'打开视频'/)
})

test('monitor four data cells scale typography while retaining the responsive grid', () => {
  const css = readFileSync(path.join(root, 'src/renderer/src/styles/zebovision.css'), 'utf8')
  const panel = app.match(/<section class="panel data-panel">[\s\S]*?<\/section>/)?.[0]
  assert.ok(panel)
  assert.equal((panel.match(/class="metric"/g) ?? []).length, 4)
  assert.match(css, /\.data-panel \.metric-value\s*\{\s*font-size:clamp\(24px,/)
  assert.match(css, /\.data-panel \.metric \.data-label\s*\{\s*font-size:clamp\(13px,/)
  assert.match(css, /grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/)
  assert.match(css, /grid-template-rows:repeat\(2,minmax\(0,1fr\)\)/)
  assert.match(css, /@media\(max-height:760px\)/)
  assert.match(css, /\.video-panel \.heading-actions \.video-open-icon/)
})

const renderer = file => readFileSync(path.join(root, 'src/renderer/src', file), 'utf8')

test('live monitoring keeps actionable warnings outside collapsed diagnostics', () => {
  const monitor = renderer('WaveformMonitor.vue')
  const details = monitor.match(/<details[^>]*class="signal-summary"[\s\S]*?<\/details>/)?.[0]
  assert.ok(details)
  assert.match(details, /诊断明细/)
  assert.match(details, /acquisition\.queued/)
  assert.match(details, /acquisition\.processing_ms/)
  const visible = monitor.replace(details, '')
  assert.match(visible, /role="alert">采集断开/)
  assert.match(visible, /丢块 {{acquisition\.dropped}}/)
  assert.match(visible, /多轨迹 · 待复核/)
  assert.doesNotMatch(visible, /波形正常|acquisition\.queued/)
})

test('playback reserves its footer for feedback and retains recording integrity warnings', () => {
  const playback = renderer('components/RecordingTools.vue')
  assert.match(playback, /<footer v-if="problem \|\| notice" role="status">/)
  assert.doesNotMatch(playback, /回看不影响现场检测|只读回放 ·|选择左侧录制/)
  for (const issue of ['部分录制', '无触发索引', '处断点', '写入失败', '采集离线']) {
    assert.ok(playback.includes(issue), issue)
  }
})
