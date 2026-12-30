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
    if (url==='/api/video/source/save') {
      if(env.failSave)throw Error('invalid file')
      env.saved=body
      return {source:body.source, reference_invalidated:false}
    }
    if (url==='/api/video/source') return {kind:env.saved.source.kind}
    if (url==='/api/waveform/profile') return page.profile.value
    if (url==='/api/video/detection/start') {
      env.started = body.session_id
      return {detecting:true}
    }
    if (url==='/api/video/detection/stop') return {detecting:false}
    if (url==='/api/waveform/open') {
      env.opens.push(body)
      if (env.failOpen) throw Error('initial open failed')
      if(env.saved?.source.kind==='csv')return {
        session_id:'wave-'+env.opens.length, fps:30, is_live:false, source_kind:'csv',
        duration_s:19.8, detecting:body.detecting,
        frame:{...packet(body.detecting), time_s:0, display:{viewport:Object.freeze({auto:true,span:1})}},
      }
      return { session_id:'wave-'+env.opens.length, fps:30, is_live:true, source_kind:'hantek',
        detecting:body.detecting, frame:packet(body.detecting) }
    }
    if (url==='/api/waveform/acquisition/status') return {offline:false,failed:env.failed}
    if (url==='/api/waveform/alarm') {
      env.alarmRequests = (env.alarmRequests || 0) + 1
      return {id:env.alarm, titles:['交叉'], regions:[], time_s:1}
    }
    if (url==='/api/video/seek') return {...packet(true),result:{status:'WARMUP'}}
    if (url==='/api/video/next') {
      env.reads++
      if (env.frame) return {...packet(true), ...env.frame}
      if (env.errors-- > 0) throw Error('transient')
      if (env.alarm) return {...packet(true),alarm_id:env.alarm,result:{status:'NG',history_ready:true}}
      return packet(true)
    }
    throw Error('Unexpected request '+url)
  }
  const previous = globalThis.window
  globalThis.window = {
    confirm: message => { env.prompts.push(message); return env.accept },
    desktop: {backend:{request},system:{getPathForFile:file=>file.name}},
  }
  t.after(() => { page.d.invalidate(); globalThis.window = previous })
  page.token.value='test'
  page.user.value={role,username:'test',admin_token:'test'}
  page.source.value={kind:'hantek'}
  page.profile.value={layout:null,settings:{raw_check:{mode:'decide'},track_points:true}}
  return { page, env }
}

test('导入成功显示首帧且保持暂停，开始检测才启动同一会话', async t => {
  const {page,env}=await monitor(t)
  page.csvFile.value={name:'metadata.json'}
  page.recordingInfo.value={parts:['part_0001.zwraw','part_0002.zwraw'],part:'*'}
  await page.applySource({kind:'csv'})
  assert.equal(env.saved.recording_part,'*')
  assert.equal(env.opens.length,1)
  assert.equal(env.opens[0].detecting,false)
  assert.equal(env.opens[0].start_time_s,0)
  assert.deepEqual(page.renderedFrame.value.viewport,{auto:true,span:1})
  assert.equal(page.state.value,'等待检测')
  assert.equal(page.duration.value,19.8)
  assert.equal(page.currentTime.value,0)
  assert.equal(page.isPlaying.value,false)
  assert.equal(page.isDetecting.value,false)
  await sleep(100)
  assert.equal(env.reads,0)
  assert.equal(page.result.value,null)
  assert.equal(page.records.value.length,0)
  assert.equal(env.started,undefined)
  await page.runDetection()
  assert.equal(env.started,'wave-1')
  assert.equal(page.isDetecting.value,true)
  assert.equal(page.isPlaying.value,true)
  assert.equal(page.state.value,'等待检测')
  assert.equal(page.reason.value,'')
  await sleep(100)
  assert.ok(env.reads>0)
  assert.equal(env.opens.length,1)
})

test('替换来源失败保留旧画面，重新导入后清空旧结果且不自动续播', async t => {
  const {page,env}=await monitor(t)
  env.accept=true
  await page.runDetection()
  const old=page.renderedFrame.value
  env.failSave=true
  page.csvFile.value={name:'wave.csv'}
  await page.applySource({kind:'csv'})
  assert.equal(page.renderedFrame.value,old)
  assert.equal(page.d.currentSession(),'wave-1')
  env.failSave=false
  await page.applySource({kind:'csv'})
  assert.equal(page.d.currentSession(),'wave-2')
  assert.notEqual(page.renderedFrame.value,old)
  assert.equal(page.records.value.length,0)
  assert.equal(page.isPlaying.value,false)
  assert.equal(page.isDetecting.value,false)
  await page.applySource({kind:'hantek'})
  assert.equal(env.opens.length,2)
  assert.equal(page.renderedFrame.value,undefined)
})

test('cancel reconnect or source change preserves detection, recording and recent samples', async t => {
  const {page, env} = await monitor(t)
  await page.runDetection()
  env.recording='recording'
  await page.openVideo()
  await page.applySource({kind:'demo'})
  assert.equal(env.prompts.length,2)
  assert.match(env.prompts[0],/录制.*部分保存.*\n将重新开始检测/)
  assert.match(env.prompts[1],/当前检测将停止/)
  assert.doesNotMatch(env.prompts.join('\n'),/未导出|导出结果/)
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

test('生产账号报警期间持续读帧，已读和暂停提醒不停止检测或录制', async t => {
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
  env.alarm=2
  await waitUntil(()=>page.alarm.value?.id===2)
  page.d.snoozeAlarms()
  const atSnooze=env.reads
  env.alarm=3
  await waitUntil(()=>env.reads>atSnooze+2)
  assert.equal(page.state.value,'波形异常')
  assert.equal(env.alarmRequests,2)
  assert.equal(page.alarm.value,undefined)
  assert.equal(page.isDetecting.value,true)
  assert.equal(page.isPlaying.value,true)
  assert.equal(env.opens.length,1)
  assert.equal(env.recording,'recording')
})

test('待确认时保持最近一次结论及其时长，判定数据和报警仍使用当前帧', async t => {
  const {page,env}=await monitor(t)
  page.source.value={kind:'csv'}
  env.saved={source:page.source.value}
  await page.d.open(0,false,true)
  const ok={status:'OK',abnormal_run_s:0}
  const ng={status:'NG',abnormal_run_s:2.35}
  const pending={status:'WARMUP',abnormal_run_s:0,raw_check:{mode:'decide',phase:'confirming',hit:true}}
  async function show(result,expected,samples=[]) {
    const reads=env.reads
    env.frame={result,samples}
    page.d.play()
    for(let i=0;i<100 && env.reads===reads;i++)await sleep(10)
    page.d.pause()
    assert.ok(env.reads>reads)
    assert.equal(page.state.value,expected)
    assert.equal(page.result.value.status,result.status)
    if(expected==='仅基线')assert.equal(page.reason.value,'换片等待 1')
    else if(result.status==='WARMUP')assert.equal(page.reason.value,'')
  }
  await show(ok,'波形正常')
  await show(pending,'波形正常')
  await show({status:'UNKNOWN',reason:'ACQUISITION_FILLING'},'波形正常')
  await show(ng,'波形异常')
  await show({...pending,raw_check:{...pending.raw_check,hit:false}},'波形异常')
  assert.equal(page.abnormalTime.value,'2.35')
  await show(ok,'波形正常')
  assert.equal(page.abnormalTime.value,'0.00')
  await show(pending,'波形异常',[ok,ng])
  assert.equal(env.alarmRequests,undefined)
  await page.d.seek(0,false)
  assert.equal(page.state.value,'等待检测')
  await show(ng,'波形异常')
  await page.d.stopDetection()
  await page.d.startDetection()
  await show(pending,'等待检测')
  await show(ok,'波形正常')
  await show({...pending,raw_check:{mode:'decide',phase:'changeover',baseline_s:1}},'仅基线')
  await show(pending,'等待检测')
  await show({...ok,acquisition:{gaps:0,restarts:0}},'波形正常')
  await show({...pending,acquisition:{gaps:1,restarts:0}},'等待检测')
  await show(ng,'波形异常')
  await show({status:'UNKNOWN',reason:'ACQUISITION_GAP'},'采集中断')
  await show(pending,'等待检测')
})

test('late playback batches catch up without advancing past a confirmed alarm frame', async () => {
  const { playbackClock } = await vite.ssrLoadModule('/src/renderer/src/utils/playback-clock.ts')
  const clock = playbackClock(30, 0)
  assert.equal(clock.batch(34), 1)
  assert.equal(clock.batch(70), 2)
  assert.equal(clock.batch(102), 3)
  // 只返回首个报警帧时，余下的两帧仍然待取。
  assert.equal(clock.received(103, 1), 0)
  assert.equal(clock.batch(103), 2)
  assert.equal(Math.round(clock.received(110, 2)), 23)
  assert.equal(clock.batch(134), 1)
  assert.equal(clock.batch(10000), 3)
  const resumed = playbackClock(60, 10000)
  assert.equal(resumed.batch(10034), 2)
  assert.equal(resumed.batch(10200), 6)
})

test('检测中切换显示不重开会话，不暂停读帧，不清空未读报警',async t=>{
  const {page,env}=await monitor(t)
  await page.runDetection()
  const session=page.d.currentSession()
  env.alarm=1
  await sleep(160)
  const current=page.alarm.value
  assert.ok(current)
  const reads=env.reads
  page.beginModal('settings')
  page.setMode(true)
  assert.equal(page.chartSeries.value.length,7)
  assert.equal(page.isPlaying.value,true)
  await sleep(150)
  page.closeModal()
  page.setMode(false)
  assert.equal(page.chartSeries.value.length,7)
  page.beginModal('settings')
  page.setMode(false)
  page.closeModal()
  assert.equal(page.chartSeries.value.length,3)
  assert.ok(env.reads>reads)
  assert.equal(page.d.currentSession(),session)
  assert.equal(page.isDetecting.value,true)
  assert.equal(page.alarm.value,current)
  assert.equal(env.opens.length,1)
})
