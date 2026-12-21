import type { SampleRule, SampleSettings } from '../../services/waveform-video'

export function groupRules(rules:SampleRule[] = []) {
  const items=new Map<string,SampleRule[]>()
  for(const rule of rules){
    if(!items.has(rule.group)) items.set(rule.group,[])
    items.get(rule.group)!.push(rule)
  }
  return Array.from(items)
}

export function resetThresholds(settings:SampleSettings, defaults:SampleSettings) {
  const {mode,check_modes}=settings
  Object.assign(settings, defaults, {mode,check_modes,sections:[...defaults.sections]})
}
