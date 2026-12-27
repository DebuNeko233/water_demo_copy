import { computed, ref, shallowRef } from 'vue'
import { readWaveAlarm, type WaveAlarm } from '../services/waveform-video'

// 取图与读帧独立。收到新报警时只追加到左侧，不覆盖正在查看的波形。
export function useWaveAlarm() {
  const pending = shallowRef<WaveAlarm[]>([])
  const selected = ref(0)
  const alarm = computed(() => pending.value.find(item => item.id === selected.value) ?? pending.value[0])
  let session = '', latest = 0, fetched = 0, read = 0, generation = 0
  const readAhead = new Set<number>()
  let loading = false
  let retry: ReturnType<typeof setTimeout> | undefined

  function clear(keepRead = false) {
    generation++
    clearTimeout(retry)
    retry = undefined
    loading = false
    selected.value = 0
    pending.value = []
    latest = 0
    if (!keepRead) {
      read = 0
      session = ''
      readAhead.clear()
    }
    fetched = read
  }

  async function load() {
    if (loading || retry || fetched >= latest) return
    const current = generation
    loading = true
    try {
      // 长时间无人值守时限制前端常驻波形数量，读完再从会话缓存补取。
      while (fetched < latest && pending.value.length < 12) {
        const item = await readWaveAlarm(session, fetched)
        if (current !== generation) return
        if (!item || item.id <= fetched) {
          latest = fetched
          break
        }
        fetched = item.id
        if (!readAhead.has(item.id)) pending.value = [...pending.value, item]
      }
    } catch {
      if (current === generation) {
        retry = setTimeout(() => { retry = undefined; void load() }, 1000)
      }
    } finally {
      if (current === generation) loading = false
    }
  }

  function notify(sid: string, id?: number) {
    if (!id || !sid) return
    if (session !== sid) clear()
    session = sid
    latest = Math.max(latest, id)
    void load()
  }

  function select(id:number) {
    selected.value = id
  }

  function acknowledge() {
    const item = alarm.value
    if (!item) return
    const index = pending.value.indexOf(item)
    const rest = pending.value.filter(row => row !== item)
    // 允许先读后来的报警。换班重取未读画面时，不能重新弹出已处理的项。
    readAhead.add(item.id)
    read = rest.length ? rest[0]!.id - 1 : fetched
    for (const id of readAhead) if (id <= read) readAhead.delete(id)
    pending.value = rest
    selected.value = (rest[index] ?? rest[index - 1])?.id ?? 0
    void load()
  }

  return { alarm, pending, select, notify, clear, acknowledge }
}
