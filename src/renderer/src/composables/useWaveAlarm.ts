import { shallowRef } from 'vue'
import { readWaveAlarm, type WaveAlarm } from '../services/waveform-video'

// 帧与冻结时的健康查询只传编号。按需异步取首帧，后续帧和更新的报警都不能覆盖未读画面。
export function useWaveAlarm() {
  const alarm = shallowRef<WaveAlarm>()
  let session = '', latest = 0, read = 0, generation = 0
  let loading = false
  let retry: ReturnType<typeof setTimeout> | undefined

  function clear(keepRead = false) {
    generation++
    clearTimeout(retry)
    retry = undefined
    loading = false
    alarm.value = undefined
    latest = 0
    if (!keepRead) { read = 0; session = '' }
  }

  async function load() {
    if (alarm.value || loading || retry || read >= latest) return
    const current = generation
    loading = true
    try {
      const item = await readWaveAlarm(session, read)
      if (current !== generation) return
      if (item && item.id > read) alarm.value = item
      else latest = read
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

  function acknowledge() {
    if (!alarm.value) return
    read = alarm.value.id
    alarm.value = undefined
    void load()
  }

  return { alarm, notify, clear, acknowledge }
}
