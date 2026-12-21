<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SampleRule, SampleSettings, WaveDefaults } from '../../services/waveform-video'
import { sectionHeights, sectionPresets } from './validation'

const props=defineProps<{settings: SampleSettings; defaults?: WaveDefaults|null}>()
const s=computed(()=>props.settings)
const modes=[['off','关闭'],['observe','观察'],['decide','开启']] as const
const expanded=ref(new Set<string>())
const groups=computed(()=>{
  const items=new Map<string,SampleRule[]>()
  for(const rule of props.defaults?.sample_rules??[]){
    if(!items.has(rule.group)) items.set(rule.group,[])
    items.get(rule.group)!.push(rule)
  }
  return Array.from(items)
})
const counts=computed(()=>modes.map(([key])=>Object.values(s.value.check_modes).filter(m=>m===key).length))
const selected=computed(()=>sectionPresets.find(p=>
  p.values.length===s.value.sections.length && p.values.every(h=>s.value.sections.includes(h))))
function toggle(height:number){
  const list=s.value.sections
  s.value.sections=list.includes(height) ? list.filter(n=>n!==height) : [...list,height].sort((a,b)=>a-b)
}
function reset(){
  if(!props.defaults)return
  const {mode}=s.value
  Object.assign(s.value,JSON.parse(JSON.stringify(props.defaults.profile.settings.raw_check)),{mode})
  expanded.value.clear()
}
</script>

<template>
  <p v-if="!groups.length" class="warn">未加载检测项</p>
  <template v-else>
    <div class="row">
      <span>{{counts[2]}} 开启 · {{counts[1]}} 观察 · {{counts[0]}} 关闭</span>
      <button type="button" @click="reset">恢复默认</button>
    </div>
    <p v-if="s.mode!=='decide'" class="warn">原始波形{{s.mode==='off'?'已停用':'仅观察'}}</p>
    <p v-else-if="!counts[2]" class="warn">未启用判定项</p>
    <details class="heights">
      <summary>检测截面 · {{selected?.title??'自定义'}} · {{s.sections.length}} 层</summary>
      <div class="segment" role="group" aria-label="截面预设">
        <button v-for="preset in sectionPresets" :key="preset.title" :aria-pressed="selected===preset"
          @click="s.sections=[...preset.values]">{{preset.title}}</button>
      </div>
      <div class="height-list" role="group" aria-label="截面高度">
        <button v-for="h in sectionHeights" :key="h" :aria-pressed="s.sections.includes(h)"
          @click="toggle(h)">{{h}}%</button>
      </div>
    </details>
    <section v-for="[group,rules] in groups" :key="group" class="checks">
      <h3>{{group}}</h3>
      <div v-for="rule in rules" :key="rule.key" class="check-row">
        <div class="check-line">
          <button v-if="rule.extra.length" class="more" :aria-expanded="expanded.has(rule.key)"
            @click="expanded.has(rule.key)?expanded.delete(rule.key):expanded.add(rule.key)">
            {{rule.title}}<span aria-hidden="true">{{expanded.has(rule.key)?'▴':'▾'}}</span>
          </button>
          <span v-else>{{rule.title}}</span>
          <label>
            <input type="number" v-model.number="s[rule.key]" :aria-label="rule.title+'阈值'"
              :min="rule.key==='timeout_s'?1:.01" :max="rule.key==='timeout_s'?600:100"
              :step="rule.key==='timeout_s'?1:.01"/>
            {{rule.key==='timeout_s'?'秒':'%'}}
          </label>
          <div class="segment" role="group" :aria-label="rule.title">
            <button v-for="[key,title] in modes" :key="key" :aria-pressed="s.check_modes[rule.key]===key"
              @click="s.check_modes[rule.key]=key">{{title}}</button>
          </div>
        </div>
        <template v-if="expanded.has(rule.key)">
          <div v-for="[key,title] in rule.extra" :key="key" class="check-line extra">
            <span>{{title}}</span>
            <label><input type="number" v-model.number="s[key]" :aria-label="title" min=".01" max="100" step=".01"/>%</label>
          </div>
        </template>
      </div>
    </section>
  </template>
</template>

<style scoped>
.heights summary{cursor:pointer}
.heights .segment{width:fit-content;margin:14px 0 10px}
.height-list{display:flex;flex-wrap:wrap;gap:5px}
.height-list button{padding:0 5px;flex:1;min-width:42px}
.height-list button[aria-pressed=true]{background:#154563;border-color:#3089bb;color:#abedff}
section.checks{gap:0;padding-block:12px}
.checks h3{color:var(--accent);margin-bottom:4px}
.check-row+.check-row{border-top:1px solid var(--edge)}
.check-line{display:grid;align-items:center;gap:14px;grid-template-columns:minmax(124px,1fr) 113px auto;padding:7px 0}
.check-line label{display:flex;flex-direction:row;align-items:center;gap:7px;color:var(--muted)}
.check-line input[type=number]{width:82px;text-align:right;color:#e6f0fa}
.check-line .more{justify-self:start;background:transparent;padding:0;border:0;font-size:inherit}
.extra,.more span{color:var(--muted)}
.check-line .segment button:nth-child(2)[aria-pressed=true]{background:#453925;color:#ffd48a}
.check-line .segment button:first-child[aria-pressed=true]{background:#334252;color:#dde5ef}
@media(max-width:780px){
  .check-line{grid-template-columns:1fr 113px;gap:6px}
  .check-line .segment{grid-column:1/-1;justify-self:end}
}
</style>
