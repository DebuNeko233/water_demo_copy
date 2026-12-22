import { ref, watch, type Ref } from 'vue'
import type { Session } from '../services/accounts'
import { listIncidents, type Incident } from '../services/incidents'

const storageKey=(account:Session)=>'zebovision.incidents.seen.'+account.username
const marker=(item?:Incident)=>item ? item.id+'@'+item.at : ''

export function useIncidentNotice(reader:()=>Session|undefined, open:Ref<boolean>) {
  const unread=ref(false)
  const seen=new Map<string,string>()

  function markViewed(latest?:Incident) {
    const account=reader()
    if(!account || !open.value)return
    const key=storageKey(account)
    const value=marker(latest)
    seen.set(key,value)
    try { window.localStorage.setItem(key,value) } catch { /* 仍保留本次运行的已读位置 */ }
    unread.value=false
  }

  watch([reader,open],([account,opened],_,cleanup)=>{
    unread.value=false
    if(!account || opened)return
    const key=storageKey(account)
    let last=seen.get(key)
    if(last===undefined){
      try { last=window.localStorage.getItem(key) ?? '' } catch { last='' }
    }
    const token=account.admin_token
    let cancelled=false
    let timer:ReturnType<typeof setTimeout>|undefined
    cleanup(()=>{cancelled=true;clearTimeout(timer)})
    async function check(){
      try {
        const {rows}=await listIncidents(token,undefined,1)
        if(cancelled)return
        if(rows.length && marker(rows[0])!==last){
          unread.value=true
          return
        }
      } catch { /* 短暂断线不改变已读位置 */ }
      if(!cancelled)timer=setTimeout(check,2000)
    }
    void check()
  },{immediate:true})

  return {unread,markViewed}
}
