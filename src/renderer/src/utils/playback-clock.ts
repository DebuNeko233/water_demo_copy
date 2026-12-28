// 文件播放慢一帧时合并请求。后端逐帧检测，在报警帧提前返回，不能按请求帧数计时。
export function playbackClock(fps: number, start: number) {
  const frame = 1000 / Math.max(1, fps)
  const base = Math.min(6, Math.max(1, Math.ceil(fps / 30)))
  const interval = frame * base
  let due = start + interval
  return {
    interval,
    batch(now: number) {
      // 最多追两个显示周期。暂停、跳转或重新打开文件后从当前画面重新起算。
      const missed = Math.max(0, Math.min(2, Math.floor((now - due) / interval)))
      return Math.min(6, base * (1 + missed))
    },
    received(now: number, frames: number) {
      due = Math.max(due + frames * frame, now - 2 * interval)
      return Math.max(0, due - now)
    },
  }
}
