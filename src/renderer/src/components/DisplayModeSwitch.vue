<script setup lang="ts">
import { detailedMode } from '../services/display-mode'

defineEmits<{change:[detailed:boolean]}>()
</script>
<template>
  <div class="mode-switch" role="group" aria-label="检测显示模式">
    <button type="button" :aria-pressed="!detailedMode" @click="$emit('change',false)">简易模式</button>
    <button type="button" :aria-pressed="detailedMode" @click="$emit('change',true)">详细模式</button>
  </div>
</template>
<style scoped>
.mode-switch{display:inline-flex;width:max-content;align-items:center;padding:2px;border:1px solid #314c63;background:#091b2b;border-radius:7px}
.mode-switch button{font:inherit;font-size:13px;white-space:nowrap;line-height:1.4;cursor:pointer;border:0;color:#aac2d5;background:transparent;padding:5px 10px;min-height:28px;border-radius:4px}
.mode-switch button:hover{color:white;background:#203e55}
.mode-switch button[aria-pressed=true]{color:white;background:#126b99;box-shadow:inset 0 0 0 1px #329bcb}
</style>
