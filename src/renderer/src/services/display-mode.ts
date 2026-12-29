import { ref, readonly } from 'vue'
import type { Session } from './accounts'

// 跟随本机显示偏好，换班时保留。只保存模式，不保存账号和会话。
const key = 'zebovision.monitor-mode.v1'
function load() {
  try { return localStorage.getItem(key) === 'detailed' }
  catch { return false }
}
const detailed = ref(load())
export const detailedMode = readonly(detailed)

export function changeDisplayMode(session:Session | undefined, value:boolean) {
  if (session?.role !== 'developer') return
  try { localStorage.setItem(key, value ? 'detailed' : 'simple') }
  catch { /* 本机存储不可用时仍能在当前运行期间切换。 */ }
  detailed.value = value
}
