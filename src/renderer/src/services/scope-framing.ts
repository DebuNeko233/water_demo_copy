import { reactive, watch } from 'vue'

const storageKey = 'zebovision.xy-framing.v1'
const defaults = { ratio: 2.12, size: 100, x: 0, y: 0 }
export const framingControls = [
  { key: 'ratio', label: '波形宽高比', min: 1.2, max: 3, step: 0.01 },
  { key: 'size', label: '画面缩放', min: 60, max: 100, step: 1 },
  { key: 'x', label: '水平位置', min: -100, max: 100, step: 1 },
  { key: 'y', label: '垂直位置', min: -100, max: 100, step: 1 },
] as const

function readFraming() {
  const settings = { ...defaults }
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
    for (const { key, min, max, step } of framingControls) {
      const value = saved?.[key]
      if (Number.isFinite(value) && value >= min && value <= max) {
        settings[key] = step === 1 ? Math.round(value) : Number(value.toFixed(2))
      }
    }
  } catch { /* 本机偏好不可用时保留默认值。 */ }
  return settings
}

// 只调整显示，不改变采样范围、检测参数或标定。
export const scopeFraming = reactive(readFraming())
export function resetScopeFraming() {
  Object.assign(scopeFraming, defaults)
}

watch(scopeFraming, value => {
  try { localStorage.setItem(storageKey, JSON.stringify(value)) }
  catch { /* 禁用存储时仍可在当前会话调整。 */ }
})

// 按画布长度归一化。居中时忽略框在边距内的细微变化，靠边时用足安全留白。
export function frameAxis(start: number, end: number, offset: number) {
  // 两侧对称预留框线空间，避免基线框或偏置标定框推偏波形中心。
  const center = 0.5
  const span = 2 * Math.max(center, center - start, end - center)
  const anchor = center + ((offset < 0 ? start : end) - center) * Math.abs(offset) / 100
  return { span, position: 50 + offset / 2, translate: -100 * anchor }
}
