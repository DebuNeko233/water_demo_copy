import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { setTimeout as sleep } from 'node:timers/promises'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'

let vite, Monitor
before(async () => {
  vite = await createServer({
    configFile: false, plugins: [vue()], appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
  Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
})
after(async () => { await vite?.close() })

// 调用监控页真实的操作处理函数。仅替代桌面桥，记录会话打开次数和是否继续检测。
async function monitor(t, role='developer') {
  let page
  await renderToString(h({...Monitor, setup(props,ctx) {
    page = Monitor.setup(props,ctx)
    return page
  }}))
  const env = { accept:false, recording:'idle', prompts:[], opens:[], reads:0, errors:0 }
  function packet(detecting) {
    return { detecting, display:{}, time_s:1, result:{ status:'OK', history_ready:true } }
  }
  async function request(_, url, body) {
    if (url==='/api/recordings/status') return {state:env.recording}
    if (url==='/api/video/detection/stop') return {detecting:false}
    if (url==='/api/waveform/open') {
      env.opens.push(body)
      if (env.failOpen) throw Error('initial open failed')
      return { session_id:'wave-'+env.opens.length, fps:30, is_live:true, source_kind:'hantek',
        detecting:body.detecting, frame:packet(body.detecting) }
    }
    if (url==='/api/waveform/acquisition/status') return {offline:false,failed:env.failed}
    if (url==='/api/waveform/alarm') {
      env.alarmRequests = (env.alarmRequests || 0) + 1
      return {id:env.alarm, titles:['交叉'], regions:[], time_s:1}
    }
    if (url==='/api/video/next') {
      env.reads++
      if (env.errors-- > 0) throw Error('transient')
      if (env.alarm) return {...packet(true),alarm_id:env.alarm,result:{status:'NG',history_ready:true}}
      return packet(true)
    }
    throw Error('Unexpected request '+url)
  }
  const previous = globalThis.window
  globalThis.window = {
    confirm: message => { env.prompts.push(message); return env.accept },
    desktop: {backend:{request}},
  }
  t.after(() => { page.d.invalidate(); globalThis.window = previous })
  page.token.value='test'
  page.user.value={role,username:'test',admin_token:'test'}
  page.source.value={kind:'hantek'}
  page.profile.value={layout:null,settings:{raw_check:{mode:'decide'},track_points:true}}
  return { page, env }
}

test('cancel reconnect or source change preserves detection, recording and export history', async t => {
  const {page, env} = await monitor(t)
  await page.runDetection()
  env.recording='recording'
  await page.openVideo()
  await page.applySource({kind:'demo'})
  assert.equal(env.prompts.length,2)
  assert.match(env.prompts[0],/录制.*部分保存.*\n将重新开始检测/)
  assert.match(env.prompts[1],/当前检测将停止/)
  assert.match(env.prompts[1],/未导出/)
  assert.equal(env.opens.length,1)
  assert.equal(page.d.currentSession(),'wave-1')
  assert.equal(page.isDetecting.value,true)
  assert.equal(page.isPlaying.value,true)
  assert.equal(page.records.value.length,1)
  env.accept=true
  await page.openVideo()
  assert.equal(page.d.currentSession(),'wave-2')
  assert.equal(env.opens[1].detecting,true)
})

test('manual reconnect after stopping stays in preview, including when still recording', async t => {
  const {page,env} = await monitor(t)
  page.profile.value.layout={}
  await page.runDetection()
  await page.stopDetection()
  env.recording='recording'
  env.accept=true
  await page.openVideo()
  assert.match(env.prompts[0],/录制将中断/)
  assert.equal(env.opens[1].detecting,false)
  assert.equal(page.isDetecting.value,false)
})

test('a transient read failure retries the same session and clears the stale verdict', async t => {
  const {page,env} = await monitor(t)
  env.errors=1
  await page.runDetection()
  await sleep(100)
  assert.equal(page.state.value,'重试中')
  assert.equal(page.result.value,null)
  await sleep(340)
  assert.equal(page.state.value,'波形正常')
  assert.equal(env.opens.length,1)
  assert.equal(page.isDetecting.value,true)
  assert.ok(env.reads>=2)
})

test('failed live reader offers an explicit restart, even if reopening fails once', async t => {
  const {page,env} = await monitor(t,'operator')
  env.failed=true
  env.errors=1
  await page.runDetection()
  await sleep(110)
  assert.equal(page.state.value,'采集失败')
  assert.equal(page.isPlaying.value,false)
  assert.ok(page.error.value && page.canReopen.value)
  env.accept=true
  env.failOpen=true
  await page.openVideo()
  assert.equal(page.hasSession.value,false)
  assert.equal(page.canReopen.value,true)
  env.failOpen=false
  await page.openVideo()
  assert.equal(page.state.value,'波形正常')
  assert.ok(env.opens.every(req=>req.detecting && req.start_time_s===0 && !req.admin_token))
})

test('a pending recovery cannot resume a replaced session', async t => {
  const {page,env}=await monitor(t)
  env.errors=1
  await page.runDetection()
  await sleep(100)
  page.d.invalidate()
  await sleep(330)
  assert.equal(env.reads,1)
  assert.equal(page.d.currentSession(),null)
  assert.equal(page.isPlaying.value,false)
  assert.equal(page.isDetecting.value,false)
})

test('生产账号报警期间持续读帧，已读不停止检测或录制', async t => {
  const {page,env} = await monitor(t,'operator')
  await page.runDetection()
  env.recording='recording'
  env.alarm=1
  async function waitUntil(test) {
    for (let n=0;n<100&&!test();n++) await sleep(20)
    assert.ok(test())
  }
  await waitUntil(()=>page.alarm.value?.id===1)
  const before=env.reads
  await waitUntil(()=>env.reads>before+2)
  assert.equal(page.alarm.value.id,1)
  page.d.acknowledgeAlarm()
  await waitUntil(()=>env.reads>before+4)
  assert.equal(env.alarmRequests,1)
  assert.equal(page.alarm.value,undefined)
  assert.equal(page.isDetecting.value,true)
  assert.equal(page.isPlaying.value,true)
  assert.equal(env.opens.length,1)
  assert.equal(env.recording,'recording')
})
