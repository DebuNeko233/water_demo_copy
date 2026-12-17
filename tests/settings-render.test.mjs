import test, { before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'

let vite, Source, Detection, Diagnostics, defaults
before(async () => {
  vite = await createServer({
    configFile: false, plugins: [vue()], appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
  const base = '/src/renderer/src/'
  Diagnostics = (await vite.ssrLoadModule(base+'components/SignalDiagnostics.vue')).default
  Source = (await vite.ssrLoadModule(base+'components/settings/SourceSettings.vue')).default
  Detection = (await vite.ssrLoadModule(base+'components/settings/DetectionSettings.vue')).default
  defaults = (await vite.ssrLoadModule(base+'services/video-source.ts')).DEFAULT_VIDEO_SOURCE
})
after(async () => { await vite?.close() })

function source(kind) {
  return renderToString(h(Source, {
    source: { ...defaults, kind }, scenarios: [], file: null, info: null,
    previewError: '', manual: false, recording: false,
  }))
}

test('hardware shows the continuity warning with channel controls and accessible bounds', async () => {
  const html = await source('hantek')
  assert.match(html, /独立触发连续性未验证/)
  assert.doesNotMatch(html, /独立触发连续性未验证.*UNKNOWN/)
  assert.match(html, /V\/div/)
  for (const axis of ['SCAN', 'BEAM']) {
    for (const bound of ['下限', '上限']) assert.ok(html.includes('aria-label="'+axis+' '+bound+'"'))
  }
  assert.doesNotMatch(html, /显示参数已修改|横轴 SCAN，纵轴 BEAM/)
})

test('simulated sources show sample limits without hardware or playback instructions', async () => {
  for (const kind of ['demo', 'live_demo']) {
    const html = await source(kind)
    assert.match(html, /240,000 点/)
    assert.doesNotMatch(html, /生成固定时长|独立触发连续性未验证|显示参数已修改/)
  }
})

test('observation hints remain on the controls and UNKNOWN only appears without a decision rule', async () => {
  const render = mode => renderToString(h(Detection, {
    settings: { algorithm_modes: { example: mode }, ng_hold_s: 1, recover_hold_s: 1 },
    algorithms: [{ key: 'example', title: '测试算法', decision_allowed: true }],
    csv: false, unverified: false, canPreset: false,
  }))
  const active = await render('decide')
  assert.match(active, /title="只显示结果，不影响总判定"/)
  assert.doesNotMatch(active, /无判定算法|仅观察的算法会显示结果/)
  for (const mode of ['observe', 'off']) assert.match(await render(mode), /无判定算法.*UNKNOWN/)
})

test('signed-out startup shows the monitor with disabled controls and no login overlay', async () => {
  const Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
  const html = await renderToString(h(Monitor))
  assert.match(html, /class="panel-title"[^>]*>检测画面/)
  assert.match(html, /class="role-switch"[^>]*aria-label="登录"/)
  assert.doesNotMatch(html, /<dialog|系统设置|操作记录|异常记录|导出结果|区域标定|<input/)
  assert.match(html, /<button [^>]*disabled[^>]*>开始检测<\/button>/)
  assert.match(html, /<button [^>]*disabled[^>]*>停止检测<\/button>/)
})

test('raw decision settings show effective region modes without competing verdict controls', async () => {
  const html = await renderToString(h(Detection, {
    settings: {raw_check:{mode:'decide'}, algorithm_modes:{contour:'decide'},ng_hold_s:1,recover_hold_s:1},
    algorithms: [{key:'contour',title:'轮廓',decision_allowed:true}], csv: true, unverified: true, canPreset:false
  }))
  assert.match(html,/主判定/)
  assert.match(html,/七区只展示/)
  assert.match(html,/七区观察/)
  assert.match(html,/aria-pressed="true"[^>]*>仅观察/)
  assert.doesNotMatch(html,/七区状态切换|参与判定<|UNKNOWN/)
  assert.match(html,/结果仅覆盖已采窗口/)
})

test('a selected ZWRAW part exposes the full duration and individual segments', async () => {
  const parts=['part_0001.zwraw','part_0002.zwraw','part_0003.zwraw']
  const html=await renderToString(h(Source,{
    source: {...defaults,kind:'csv'}, scenarios:[], file:{name:parts[1]},
    info:{parts,part:'*',channels:['X1','Y1'],duration_s:10,rate_hz:10000,mapping:null},
    part:'*',previewError:'',manual:false,recording:true,
  }))
  assert.match(html,/整次录制（共 3 段）/)
  assert.match(html,/10\.0000 s/)
  for (const part of parts) assert.ok(html.includes('value="'+part+'"'))
})


const diagnostic = (signal, extra={}) => renderToString(h(Diagnostics, {
  signal, source:'csv', collector:true, hits:[], ...extra
}))

test('collapsed trace hint keeps the gap visible and reserves evidence for review',async()=>{
  const html=await diagnostic({
    trace_state:'candidate',trace_groups:2,trace_centers:[-.1,.166],trace_gaps:[.266],
    trace_count:636,trace_confidence:'high',trace_shares:[.5,.5],trace_begin_s:4,
    trace_end_s:4.5,trace_switches:151,trace_repeats:3
  },{hits:[{key:'expansion',title:'外扩 · 区域 1 / 2'}]})
  const [summary,body]=html.split('</summary>')
  assert.match(summary,/交叉.*间距.*266 mV.*诊断明细/s)
  assert.doesNotMatch(summary,/观察命中|置信度|切换|复现|<table| open[ >]|NG/)
  for (const value of ['外扩','636 条轮廓','置信度高','-100','166','50.0%','4.00–4.50 s','151 次','3/3 段']) assert.ok(body.includes(value),value)
})

test('multi-group review uses the closest pair and respects signal units and missing evidence',async()=>{
  const signal={trace_state:'candidate',trace_groups:3,trace_gaps:[.266,.121]}
  assert.match(await diagnostic(signal),/三重交叉.*最小间距.*121 mV/s)
  assert.match(await diagnostic(signal,{source:'live_demo'}),/0.121 a.u./)
  assert.match(await diagnostic(signal,{collector:false}),/0.121 原单位/)
  assert.doesNotMatch(await diagnostic({trace_state:'no_evidence',trace_gap:.266}),/交叉|间距|<table/)
  assert.doesNotMatch(await diagnostic({trace_state:'candidate',trace_groups:2}),/undefined|NaN|间距/)
})

test('crossing labels follow the number of centers when the count is absent', async () => {
  for (const [count, title] of [[2,'交叉'],[3,'三重交叉'],[4,'四重交叉'],[5,'五重交叉'],[0,'多重交叉']]) {
    const html = await diagnostic({trace_state:'candidate',trace_centers:Array.from({length:count},(_,i)=>i)})
    const label = html.match(/<strong class="trace-title"[^>]*>(.*?)<\/strong>/s)?.[1]
    assert.equal(label?.replace(/<[^>]*>/g, '').trim(), title)
  }
})
