<script setup lang="ts">
import { computed } from 'vue'
import type { SignalSummary } from '../services/waveform-video'
import type { VideoSourceKind } from '../services/video-source'

const props = defineProps<{
  signal?: SignalSummary
  source: VideoSourceKind
  collector?: boolean
  crossingAlarm?: boolean
  hits: { key: string; title: string }[]
}>()
const grades = {high:'高',medium:'中',low:'低'}
const candidate = computed(() => props.signal?.trace_state==='candidate' ? props.signal : undefined)
const groups = computed(() => candidate.value?.trace_groups || candidate.value?.trace_centers?.length || 0)
const traceTitle = computed(() => {
  const count = groups.value
  if (count === 2) return '交叉'
  if (!Number.isInteger(count) || count < 3) return '多重交叉'
  return `${'零一二三四五六七八九'[count] ?? count}重交叉`
})
// 沿用原来的采集数值精度，模拟和普通 CSV 保留原始刻度。
const measured = computed(() => props.source==='hantek' ||
  (props.collector && props.source!=='demo' && props.source!=='live_demo'))
function value(n?: number | null) {
  if (n==null || !Number.isFinite(n)) return '—'
  return measured.value ? (1000*n).toFixed(0) : n.toFixed(3)
}
const gap = computed(() => {
  const s = candidate.value
  if (s?.trace_gap!=null) return s.trace_gap
  if (s?.trace_gaps?.length) return Math.min(...s.trace_gaps)
  return undefined
})
</script>

<template>
  <details class="signal-summary" :class="{crossing:crossingAlarm}">
    <summary>
      <template v-if="candidate">
        <strong class="trace-title">
          <svg viewBox="0 0 20 18" aria-hidden="true"><path d="M1 15h1c2 0 2-12 5-12h2c3 0 3 12 5 12h1M5 15h1c2 0 2-12 5-12h2c3 0 3 12 5 12h1"/></svg>
          {{traceTitle}}
        </strong>
        <span v-if="gap!=null" class="gap">{{groups>2?'最小间距':'间距'}} <b>{{value(gap)}}</b></span>
      </template>
      <span v-else-if="hits.length" class="hit">{{hits.length===1 ? '观察 · '+hits[0].title : '观察命中 '+hits.length}}</span>
      <span class="toggle" :class="{end:candidate || hits.length}">
        诊断明细
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>
      </span>
    </summary>
    <div class="body">
      <template v-if="candidate || hits.length>1">
        <div v-for="hit in hits" :key="hit.key" class="hit">{{hit.title}} · 观察命中</div>
      </template>
      <section v-if="candidate">
        <div class="line">
          <span>半高分组 · 轮廓 {{candidate.trace_count ?? '—'}}</span>
          <span v-if="candidate.trace_confidence">置信度{{grades[candidate.trace_confidence]}}</span>
        </div>
        <table v-if="candidate.trace_centers?.length" aria-label="半高轨迹分组">
          <thead><tr><th>中心</th><th>占比</th><th>相邻间距</th></tr></thead>
          <tbody>
            <tr v-for="(center,i) in candidate.trace_centers" :key="i">
              <td>{{value(center)}}</td>
              <td>
                <template v-if="candidate.trace_shares?.[i]!=null">
                  <span class="bar" aria-hidden="true"><i :style="{width:100*candidate.trace_shares[i]+'%'}"/></span>
                  {{(100*candidate.trace_shares[i]).toFixed(1)}}
                </template>
                <template v-else>—</template>
              </td>
              <td>{{i ? value(candidate.trace_gaps?.[i-1]) : '—'}}</td>
            </tr>
          </tbody>
        </table>
        <div class="line muted">
          <span v-if="candidate.trace_begin_s!=null && candidate.trace_end_s!=null">{{candidate.trace_begin_s.toFixed(2)}}–{{candidate.trace_end_s.toFixed(2)}}</span>
          <span v-if="candidate.trace_switches!=null">切换 {{candidate.trace_switches}}</span>
          <span v-if="candidate.trace_repeats!=null">复现 {{candidate.trace_repeats}}/3</span>
        </div>
      </section>
      <slot/>
    </div>
  </details>
</template>

<style scoped>
.signal-summary{margin:0 12px;font-size:12px;line-height:1.65;font-variant-numeric:tabular-nums;container-type:inline-size}
summary,.line,.trace-title,.toggle{display:flex;align-items:center}
summary{min-height:38px;gap:4px 14px;flex-wrap:wrap;cursor:pointer;list-style:none;border-top:1px solid #294156;padding:5px 0}
summary::-webkit-details-marker{display:none}
summary:focus-visible{outline:2px solid #56caff;outline-offset:-1px}
svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.trace-title,.hit{color:#f2c478}
.crossing .trace-title,.crossing .gap b{color:#ff9198}
.trace-title{gap:6px;font-size:13px}
.trace-title svg{width:19px;stroke-width:1.35}
.gap,.muted,th{color:#9ab4c9}
.gap b{margin-left:2px;color:#e3effa;font-size:13px}
.toggle{color:#a7c5dc;gap:4px}
.toggle.end{margin-left:auto}
summary:hover .toggle,details[open] .toggle{color:#63ceff}
details[open] .toggle svg{transform:rotate(180deg)}
.body{padding:0 0 10px;color:#c2d6e6;overflow-wrap:anywhere}
section{padding:6px 0 9px;margin-bottom:8px;border-bottom:1px solid #294156}
.line{justify-content:space-between;gap:2px 12px;flex-wrap:wrap}
table{width:100%;margin:5px 0 7px;border-collapse:collapse;table-layout:fixed;text-align:right}
th,td{padding:3px 0;border-bottom:1px solid #23394b;font-weight:400}
th:first-child,td:first-child{text-align:left;width:27%}
th:last-child,td:last-child{width:36%}
td{color:#e3effa}
.bar{display:inline-block;vertical-align:middle;width:calc(100% - 58px);max-width:86px;height:4px;border-radius:2px;background:#284154;overflow:hidden;margin-right:5px}
.bar i{display:block;height:100%;background:#52c3ed}
@container (max-width:340px){
  summary{column-gap:8px}
  .trace-title svg,.bar{display:none}
  .gap b,.trace-title{font-size:12px}
  .toggle{gap:0}
}
</style>
