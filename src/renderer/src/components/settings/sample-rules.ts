import type { SampleRule, SampleSettings, WaveProfile } from '../../services/waveform-video'

export function groupRules(rules:SampleRule[] = []) {
  const items=new Map<string,SampleRule[]>()
  for(const rule of rules){
    if(!items.has(rule.group)) items.set(rule.group,[])
    items.get(rule.group)!.push(rule)
  }
  return Array.from(items)
}

// 检测项只更新已保存配置中的开关，不带入其他页面的草稿。
export function withCheckModes(saved:WaveProfile, modes:SampleSettings['check_modes']):WaveProfile {
  const raw_check={...saved.settings.raw_check,check_modes:{...modes}}
  return {...saved,settings:{...saved.settings,raw_check}}
}

export function resetThresholds(settings:SampleSettings, defaults:SampleSettings) {
  const {mode,check_modes}=settings
  Object.assign(settings, defaults, {mode,check_modes,sections:[...defaults.sections]})
}
