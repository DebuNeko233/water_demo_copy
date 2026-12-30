import { computed, ref, shallowRef } from 'vue'
import { readWaveAlarm, type WaveAlarm } from '../services/waveform-video'

// 新事件追加标签，持续命中只更新本事件的画面。旧后端每次提醒即一个独立事件。
const incident = (item:WaveAlarm) => item.incident_id ?? item.id
export function useWaveAlarm() {
  const pending = shallowRef<WaveAlarm[]>([])
  const selected = ref(0)
  const alarm = computed(() => pending.value.find(item => item.id === selected.value) ?? pending.value[0])
  let session = '', latest = 0, fetched = 0, read = 0, generation = 0
  let snoozedUntil = 0
  const readAhead = new Map<number, number>()
  let loading = false, waitingForSlot = false
  let retry: ReturnType<typeof setTimeout> | undefined

  function clear(keepRead = false) {
    generation++
    snoozedUntil = 0
    clearTimeout(retry)
    retry = undefined
    loading = waitingForSlot = false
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
    if (loading || waitingForSlot || retry || fetched >= latest) return
    const current = generation
    loading = true
    try {
      // 长时间无人值守时限制前端常驻波形数量，读完再从会话缓存补取。
      while (fetched < latest) {
        const item = await readWaveAlarm(session, fetched)
        if (current !== generation) return
        if (!item || item.id <= fetched) {
          latest = fetched
          break
        }
        const key = incident(item)
        const existing = pending.value.find(row => incident(row) === key)
        // 标签已满时仍可原位刷新现有事件。新事件留在后端，腾出位置后再取。
        if (!existing && pending.value.length >= 12) {
          waitingForSlot = true
          break
        }
        fetched = item.id
        if (item.id <= (readAhead.get(key) ?? 0)) continue
        if (existing) {
          pending.value = pending.value.map(row => row === existing ? item : row)
          if (selected.value === existing.id) selected.value = item.id
        } else {
          pending.value = [...pending.value, item]
        }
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
    if (Date.now() < snoozedUntil) {
      // 只跳过弹窗，不取图，到期后也不补弹这段时间的提醒。
      read = fetched = Math.max(fetched, latest)
      return
    }
    void load()
  }

  function snooze() {
    if (!alarm.value) return
    // 包括所有标签、正在取图和等待空位的提醒。保留当前会话的读取位置。
    read = Math.max(fetched, latest)
    readAhead.clear()
    clear(true)
    snoozedUntil = Date.now() + 60_000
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
    // 已通知但取图仍在路上的同一事件也归本次已读。不同事件不受影响。
    readAhead.set(incident(item), Math.max(item.id, latest))
    read = rest.length ? rest[0]!.id - 1 : fetched
    for (const [key, id] of readAhead) if (id <= read) readAhead.delete(key)
    waitingForSlot = false
    pending.value = rest
    selected.value = (rest[index] ?? rest[index - 1])?.id ?? 0
    void load()
  }

  return { alarm, pending, select, notify, clear, acknowledge, snooze }
}
