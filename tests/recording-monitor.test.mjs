import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as flush } from 'node:timers/promises'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { h } from 'vue'
import { renderToString } from 'vue/server-renderer'

test('检测样式按采样时间滚动，跳转重读整窗，单路录制仍默认分轨', async t => {
  const vite = await createServer({
    configFile:false, plugins:[vue()], appType:'custom',
    server:{middlewareMode:true, hmr:false, watch:null},
    optimizeDeps:{noDiscovery:true},
  })
  t.after(async()=>{ delete globalThis.window; await vite.close() })
  const Panel = (await vite.ssrLoadModule('/src/renderer/src/collector/PlaybackPanel.vue')).default
  let page
  const requests=[]
  globalThis.window={desktop:{backend:{request:async (_,url,body)=>{
    if(url==='/api/recordings/list')return []
    if(url==='/api/recordings/open')return {
      handle:body.id, rate:1250000, frames:12500992, x:'X1', y:'Y1', ttl:'X2',
      channels:body.id==='single'?['X1']:['X1','Y1','X2'], window_s:.5, display_window_ms:250,
    }
    assert.equal(url,'/api/recordings/view')
    requests.push(body)
    return {start:body.start,count:body.count,cursor:body.mode==='monitor'?String(requests.length):undefined}
  }}}}
  await renderToString(h({...Panel,setup(props,ctx){
    page=Panel.setup(props,ctx)
    return page
  }},{visible:true,token:'dev',recent:[],revision:''}))
  await page.load({id:'multi'})
  assert.equal(page.playing.value,false)
  assert.equal(requests[0].mode,'monitor')
  assert.equal(requests[0].count,312500)
  assert.equal(requests[0].ttl,'X2')
  for(let i=1;i<=3;i++){
    page.play()
    await flush()
    page.pause()
    assert.equal(requests[i].cursor,String(i))
    assert.equal(requests[i].start,Math.ceil(i*1250000/30))
  }
  page.start.value=12500991
  page.move(0)
  await flush()
  assert.equal(requests.at(-1).cursor,undefined)
  assert.equal(requests.at(-1).start,12500992-312500)
  page.play()
  await flush()
  page.pause()
  assert.equal(requests.at(-1).start,0)
  assert.equal(requests.at(-1).cursor,undefined)
  for (const mode of ['xy','crt','overlay','split']) {
    page.mode.value=mode
    await page.draw()
    const req=requests.at(-1)
    assert.equal(req.count,250000)
    assert.equal(req.mode,mode)
    assert.equal(req.cursor,undefined)
    assert.equal(req.ttl,['xy','crt'].includes(mode)?'X2':undefined)
  }
  page.mode.value='monitor'
  await page.draw()
  assert.equal(requests.at(-1).cursor,undefined)
  assert.equal(requests.at(-1).count,312500)
  await page.load({id:'single'})
  assert.equal(requests.at(-1).mode,'split')
  assert.equal(requests.at(-1).x,undefined)
})
