import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { setImmediate as tick } from 'node:timers/promises'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { defaultLayout } from '../src/renderer/src/utils/waveform-layout.mjs'

let vite, useWaveAlarm
before(async () => {
  vite = await createServer({
    configFile: false, plugins: [vue()], appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
  ;({useWaveAlarm} = await vite.ssrLoadModule('/src/renderer/src/composables/useWaveAlarm.ts'))
})
after(async () => { delete globalThis.window; await vite?.close() })

test('报警弹窗保留波形、原因和时间，不显示标定框和框号', async () => {
  const {default:Dialog}=await vite.ssrLoadModule('/src/renderer/src/components/WaveAlarmDialog.vue')
  const display={format:'xy-f32le-link-v1', bounds:[-3,3,-.2,2.2], batches:[{paths:[]}]}
  const alarm={id:1,titles:['中央内弧交叉'],time_s:1.5,display,layout:defaultLayout(640,480),regions:[3,7]}
  const html=await renderToString(h(Dialog,{alarm,pending:[alarm],detailed:true}))
  assert.match(html,/中央内弧交叉.*00:01.5.*<canvas.*1分钟内不再提醒.*已读/s)
  assert.match(html,/区域 3、7/)
  assert.doesNotMatch(html,/<rect|框 [12]/)
  const pending=[alarm,{...alarm,id:2,time_s:5.3,titles:['基线下移']}]
  const compact=await renderToString(h(Dialog,{alarm,pending,detailed:false}))
  assert.match(compact,/00:01.5.*00:05.3.*波形异常.*1分钟内不再提醒.*已读/s)
  assert.doesNotMatch(compact,/中央内弧交叉|基线下移|区域|<canvas|无可显示/)
})

test('重复帧只取图一次，未读时不覆盖，已读后只补取新报警', async () => {
  const calls = []
  globalThis.window = {desktop:{backend:{request:async (method,url,body) => {
    calls.push([method,url,body.session_id,body.after])
    return {id:body.after+1}
  }}}}
  const queue = useWaveAlarm()
  for(let i=0;i<227;i++) queue.notify('live',1)
  await tick()
  assert.equal(queue.alarm.value.id,1)
  queue.notify('live',2)
  await tick()
  assert.equal(queue.alarm.value.id,1)
  queue.acknowledge()
  await tick()
  assert.equal(queue.alarm.value.id,2)
  queue.acknowledge()
  queue.clear(true)
  queue.notify('live',2)
  await tick()
  assert.equal(queue.alarm.value,undefined)
  assert.deepEqual(calls,[0,1].map(n=>['POST','/api/waveform/alarm','live',n]))
})

test('切换会话后丢弃迟到的报警画面', async () => {
  let finish
  globalThis.window = {desktop:{backend:{request:(_,__,body) => body.session_id==='old'
    ? new Promise(resolve=>{finish=resolve}) : Promise.resolve({id:2})}}}
  const queue = useWaveAlarm()
  queue.notify('old',1)
  queue.notify('new',2)
  await tick()
  finish({id:1})
  await tick()
  assert.equal(queue.alarm.value.id,2)
  queue.clear()
  assert.equal(queue.alarm.value,undefined)
})

test('可切换未读报警，先读第二条也不丢第一条或重复弹出', async () => {
  globalThis.window = {desktop:{backend:{request:async (_,__,body)=>({id:body.after+1})}}}
  const queue=useWaveAlarm()
  queue.notify('live',2)
  await tick()
  assert.deepEqual(queue.pending.value.map(x=>x.id),[1,2])
  assert.equal(queue.alarm.value.id,1)
  queue.select(2)
  queue.notify('live',3)
  await tick()
  assert.equal(queue.alarm.value.id,2)
  queue.acknowledge()
  assert.equal(queue.alarm.value.id,3)
  queue.clear(true)
  queue.notify('live',3)
  await tick()
  assert.deepEqual(queue.pending.value.map(x=>x.id),[1,3])
  queue.acknowledge()
  queue.acknowledge()
  queue.notify('live',3)
  await tick()
  assert.equal(queue.alarm.value,undefined)
})

test('同一事件按新提醒刷新未读波形，已读后再次命中仍弹出，不抢其他事件选中状态', async () => {
  const alerts = [
    {id:1,incident_id:1}, {id:2,incident_id:2},
    {id:3,incident_id:2}, {id:4,incident_id:2}, {id:5,incident_id:2},
  ]
  globalThis.window = {desktop:{backend:{request:async (_,__,body)=>alerts[body.after]}}}
  const queue=useWaveAlarm()
  queue.notify('live',2)
  await tick()
  queue.notify('live',3)
  await tick()
  assert.deepEqual(queue.pending.value.map(x=>x.id),[1,3])
  assert.equal(queue.alarm.value.id,1)
  queue.select(3)
  queue.notify('live',4)
  await tick()
  assert.equal(queue.alarm.value.id,4)
  queue.acknowledge()
  queue.acknowledge()
  queue.notify('live',4)
  await tick()
  assert.equal(queue.alarm.value,undefined)
  queue.notify('live',5)
  await tick()
  assert.equal(queue.alarm.value.id,5)
})

test('读确认期间的迟到画面不会使原事件立即重弹',async()=>{
  let reply
  globalThis.window={desktop:{backend:{request:(_,__,body)=>body.after===0
    ? Promise.resolve({id:1,incident_id:1}):new Promise(resolve=>{reply=resolve})}}}
  const queue=useWaveAlarm()
  queue.notify('live',1)
  await tick()
  queue.notify('live',2)
  queue.acknowledge()
  reply({id:2,incident_id:1})
  await tick()
  assert.equal(queue.alarm.value,undefined)
  queue.notify('live',3)
  reply({id:3,incident_id:1})
  await tick()
  assert.equal(queue.alarm.value.id,3)
})

test('满 12 条未读时原位更新，第 13 个事件在已读后再补取',async()=>{
  let calls=0
  globalThis.window={desktop:{backend:{request:async(_,__,body)=>{
    calls++
    const id=body.after+1
    return {id,incident_id:id===13?12:id}
  }}}}
  const queue=useWaveAlarm()
  queue.notify('live',12)
  await tick()
  queue.notify('live',13)
  await tick()
  assert.equal(queue.pending.value.length,12)
  assert.equal(queue.pending.value.at(-1).id,13)
  queue.notify('live',14)
  await tick()
  queue.notify('live',14)
  await tick()
  assert.equal(calls,14)
  queue.acknowledge()
  await tick()
  assert.equal(queue.pending.value.length,12)
  assert.equal(queue.pending.value.at(-1).id,14)
})

test('一分钟内不再提醒关闭所有标签，丢弃在途画面，到期只弹新提醒', async t => {
  let now = 1000, finish
  t.mock.method(Date, 'now', () => now)
  const calls = []
  globalThis.window = {desktop:{backend:{request:async (_,__,body) => {
    calls.push(body.after)
    if (body.after === 2) return new Promise(resolve => { finish = resolve })
    const id = body.after + 1
    return {id, incident_id:id === 5 ? 1 : id}
  }}}}
  const queue = useWaveAlarm()
  queue.notify('live',3)
  await tick()
  assert.equal(queue.pending.value.length,2)
  queue.select(2)
  queue.snooze()
  assert.equal(queue.pending.value.length,0)
  finish({id:3})
  await tick()
  assert.equal(queue.alarm.value,undefined)
  now += 59_999
  queue.notify('live',4)
  queue.notify('live',3)
  await tick()
  assert.equal(queue.alarm.value,undefined)
  now += 1
  queue.notify('live',4)
  await tick()
  assert.equal(queue.alarm.value,undefined)
  assert.deepEqual(calls,[0,1,2])
  queue.notify('live',5)
  await tick()
  assert.deepEqual(calls,[0,1,2,4])
  assert.equal(queue.alarm.value.id,5)
})

test('切换检测会话或换班后恢复提醒，已跳过的报警不重弹', async () => {
  globalThis.window = {desktop:{backend:{request:async (_,__,body) => ({id:body.after+1})}}}
  const queue = useWaveAlarm()
  queue.notify('first',1)
  await tick()
  queue.snooze()
  queue.notify('second',1)
  await tick()
  assert.equal(queue.alarm.value.id,1)
  queue.snooze()
  queue.notify('second',2)
  queue.clear(true)
  queue.notify('second',3)
  await tick()
  assert.deepEqual(queue.pending.value.map(item=>item.id),[3])
})
