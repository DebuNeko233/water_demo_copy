import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import ts from 'typescript'
import { effectScope, nextTick, ref } from 'vue'

// Exercise the real composable and list request without mounting Electron.
function source(path) {
  return ts.transpileModule(readFileSync(new URL('../src/renderer/src/'+path+'.ts',import.meta.url),'utf8'), {
    compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}
  }).outputText
}
const url=js=>'data:text/javascript;base64,'+Buffer.from(js).toString('base64')
const {useIncidentNotice}=await import(url(source('composables/useIncidentNotice')
  .replace("'vue'",JSON.stringify(import.meta.resolve('vue')))
  .replace("'../services/incidents'",JSON.stringify(url(source('services/incidents'))))))

test('incident notice follows the newest archived event per reader, not changes of status',async t=>{
  t.mock.timers.enable({apis:['setTimeout']})
  const saved=new Map(), scope=effectScope(), reader=ref(), open=ref(false)
  const row={id:1, at:'2026-12-22',outcome:'active'}
  let latest, calls=0, resolve
  globalThis.window={
    localStorage:{getItem:key=>saved.get(key),setItem:(key,value)=>saved.set(key,value)},
    desktop:{backend:{request(method,path,params){
      calls++
      assert.equal(path,'/api/incidents/list')
      assert.equal(params.limit,1)
      if(params.admin_token==='slow')return new Promise(done=>{resolve=done})
      return Promise.resolve({rows:latest?[latest]:[]})
    }}}
  }
  t.after(()=>{scope.stop();delete globalThis.window})
  const {unread,markViewed}=scope.run(()=>useIncidentNotice(()=>reader.value,open))
  async function settle(){await nextTick();await Promise.resolve()}
  const admin={username:'admin',admin_token:'a'}
  assert.equal(calls,0)
  reader.value=admin
  await settle()
  assert.equal(unread.value,false)
  latest=row
  t.mock.timers.tick(2000)
  await settle()
  assert.equal(unread.value,true)
  open.value=true
  await settle()
  assert.equal(unread.value,false)
  markViewed(row)
  latest={...row,outcome:'recovered'}
  open.value=false
  await settle()
  assert.equal(unread.value,false)
  reader.value={username:'other',admin_token:'b'}
  await settle()
  assert.equal(unread.value,true)
  reader.value=admin
  await settle()
  assert.equal(unread.value,false)
  reader.value={username:'slow',admin_token:'slow'}
  await settle()
  reader.value=undefined
  await settle()
  resolve({rows:[latest]})
  await settle()
  assert.equal(unread.value,false)
  reader.value=admin
  await settle()
  open.value=true
  await settle()
  markViewed(row)
  latest={...row,id:2}
  open.value=false
  await settle()
  assert.equal(unread.value,true)
  scope.stop()
  const before=calls
  t.mock.timers.tick(5000)
  assert.equal(calls,before)
})
