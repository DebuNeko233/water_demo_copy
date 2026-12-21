<script setup lang="ts">
import { computed } from 'vue'
import type { AlgorithmMode, SampleRule, SampleSettings } from '../../services/waveform-video'
import { groupRules } from './sample-rules'

const props=defineProps<{rules:SampleRule[]; mode:AlgorithmMode}>()
const switches=defineModel<SampleSettings['check_modes']>({required:true})
const modes=[['off','关闭'],['observe','观察'],['decide','开启']] as const
const groups=computed(()=>groupRules(props.rules))
const counts=computed(()=>modes.map(([key])=>props.rules.filter(r=>switches.value[r.key]===key).length))
function reset(){
  switches.value=Object.fromEntries(props.rules.map(r=>[r.key,r.default]))
}
</script>

<template>
  <p v-if="!groups.length" class="warn">未加载检测项</p>
  <template v-else>
    <div class="row">
      <span>{{counts[2]}} 开启 · {{counts[1]}} 观察 · {{counts[0]}} 关闭</span>
      <button type="button" @click="reset">恢复默认</button>
    </div>
    <p v-if="mode!=='decide'" class="warn">原始波形{{mode==='off'?'已停用':'仅观察'}}</p>
    <p v-else-if="!counts[2]" class="warn">未启用判定项</p>
    <section v-for="[group,items] in groups" :key="group" class="switches">
      <h3>{{group}}</h3>
      <div v-for="rule in items" :key="rule.key" class="row switch-line">
        <span>{{rule.title}}</span>
        <div class="segment" role="group" :aria-label="rule.title">
          <button v-for="[key,title] in modes" :key="key" :aria-pressed="switches[rule.key]===key"
            @click="switches={...switches,[rule.key]:key}">{{title}}</button>
        </div>
      </div>
    </section>
  </template>
</template>

<style scoped>
section.switches{gap:0;padding-block:12px}
.switches h3{color:var(--accent);margin-bottom:4px}
.switch-line{padding:7px 0;flex-wrap:wrap}
.switch-line+.switch-line{border-top:1px solid var(--edge)}
.segment button:nth-child(2)[aria-pressed=true]{background:#453925;color:#ffd48a}
.segment button:first-child[aria-pressed=true]{background:#334252;color:#dde5ef}
</style>
