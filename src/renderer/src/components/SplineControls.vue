<script setup lang="ts">
import { fitLevels, scopeFit } from '../services/scope-fit'
</script>
<template>
  <div class="spline-controls">
    <label><input type="checkbox" role="switch" v-model="scopeFit.enabled">分段平滑拟合</label>
    <div class="fit-strength" role="group" aria-label="拟合程度">
      <span>拟合程度</span>
      <button type="button" v-for="(name,i) in fitLevels" :key="name"
        :disabled="!scopeFit.enabled" :aria-pressed="i+1===scopeFit.level"
        @click="scopeFit.level=i+1">{{name}}</button>
    </div>
  </div>
</template>
<style scoped>
.spline-controls,.spline-controls label,.fit-strength{display:flex;align-items:center;gap:10px}
.spline-controls{flex-wrap:wrap;justify-content:space-between;column-gap:24px}
.spline-controls label{cursor:pointer;color:inherit;font-size:14px}
.spline-controls input[type=checkbox]{appearance:none;cursor:pointer;width:34px;height:19px;border:0;border-radius:12px;background:#405367;margin:0;padding:3px}
.spline-controls input:checked{background:#1689bf}
.spline-controls input::before{content:'';display:block;width:13px;height:13px;border-radius:50%;background:white}
.spline-controls input:checked::before{transform:translateX(15px)}
.fit-strength{gap:3px;font-size:13px;color:#b5cbde}
.fit-strength span{margin-right:8px}
.fit-strength button{border:1px solid #36536a;background:#102232;color:#c2d9ea;min-height:30px;padding:3px 14px;border-radius:6px;cursor:pointer}
.fit-strength button[aria-pressed=true]{color:#b4ebff;background:#154465;border-color:#3b98c6}
.fit-strength button:disabled{opacity:.42;cursor:default}
</style>
