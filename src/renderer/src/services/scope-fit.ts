import { computed, reactive, watch } from 'vue'

const storageKey='zebovision.xy-smoothing.v1'
export const fitLevels=['轻','中','强'] as const
const settings={enabled:true, level:1}
try {
  const saved=JSON.parse(localStorage.getItem(storageKey) ?? 'null')
  if(typeof saved?.enabled==='boolean') settings.enabled=saved.enabled
  if([1,2,3].includes(saved?.level)) settings.level=saved.level
} catch { /* 无法读取本机显示偏好时使用默认值。 */ }

// 只影响本机绘图，不经过保存来源或保存检测参数的会话重启流程。
export const scopeFit=reactive(settings)
export const fitLevel=computed(()=>scopeFit.enabled?scopeFit.level:0)
watch(scopeFit,value=>{
  try { localStorage.setItem(storageKey,JSON.stringify(value)) }
  catch { /* 存储被禁用时，本次运行仍允许调节。 */ }
})
