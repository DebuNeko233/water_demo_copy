<script setup lang="ts">
import { framingControls, resetScopeFraming, scopeFraming } from '../../services/scope-framing'

function displayValue(key: keyof typeof scopeFraming) {
  const value = scopeFraming[key]
  if (key === 'ratio') return value.toFixed(2) + ' ∶ 1'
  return (key !== 'size' && value > 0 ? '+' : '') + value + '%'
}
</script>

<template>
  <div class="display-controls" role="group" aria-label="显示调整">
    <div class="row">
      <h3>显示调整</h3>
      <button type="button" aria-label="恢复默认显示" @click="resetScopeFraming">恢复默认</button>
    </div>
    <div class="sliders">
      <label v-for="{ key, label, min, max, step } in framingControls" :key="key"
        :title="key==='ratio'?'点击检测画面的「适应当前波形」应用比例':undefined">
        <span>{{ label }}<strong>{{ displayValue(key) }}</strong></span>
        <input type="range" v-model.number="scopeFraming[key]" :min="min" :max="max" :step="step"
          :aria-label="label" :aria-valuetext="displayValue(key)">
      </label>
    </div>
  </div>
</template>

<style scoped>
.display-controls{display:grid;gap:8px}
.display-controls button{min-height:30px;padding:3px 12px}
.sliders{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr));gap:10px 28px}
.sliders label{gap:2px}
.sliders span{display:flex;align-items:baseline;justify-content:space-between;gap:6px}
.sliders strong{font-weight:500;color:var(--accent);white-space:nowrap}
.sliders input[type=range]{height:22px;margin:0;padding:0;border:0;background:transparent;accent-color:var(--accent);cursor:pointer}
</style>
