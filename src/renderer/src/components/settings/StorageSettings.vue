<script setup lang="ts">
import { onMounted, ref } from 'vue'
import type { DataFolder } from '../../../../shared/bridge'

const props=defineProps<{token:string}>()
const folder=ref<DataFolder>()
const busy=ref(false)
const error=ref('')
async function run(action:'read'|'choose'|'open'|'reset'){
  if(busy.value)return
  busy.value=true
  error.value=''
  try {
    folder.value=await window.desktop.system.dataFolder(props.token,action)
  } catch {
    error.value=action==='read'?'无法读取数据文件夹':action==='open'?'无法打开文件夹':'更改失败，请选择可写入的文件夹'
  } finally {busy.value=false}
}
onMounted(()=>void run('read'))
</script>
<template>
  <section>
    <h3>保存位置 <small v-if="folder">{{folder.custom?'自定义':'默认'}}</small></h3>
    <div class="location">
      <output :title="folder?.directory">{{folder?.directory||(busy?'读取中…':'—')}}</output>
      <button :disabled="busy" @click="run('choose')">更改文件夹</button>
    </div>
    <p class="warn" role="alert" v-if="error">{{error}}</p>
    <p class="warn" v-else-if="folder?.invalid">目录配置读取失败，当前使用默认目录</p>
    <p class="warn" v-else-if="folder&&!folder.available">文件夹不可用，请连接存储设备或更换目录</p>
    <p>仅用于新录制、异常压缩包和波形导出。已有文件保留在原处。</p>
    <div class="actions">
      <button :disabled="busy||!folder?.available" @click="run('open')">打开文件夹</button>
      <button :disabled="busy||!(folder?.custom||folder?.invalid)" @click="run('reset')">恢复默认</button>
    </div>
  </section>
</template>
<style scoped>
.location,.actions{display:flex;align-items:center;gap:10px}
output{flex:1;min-width:0;overflow-wrap:anywhere;background:#081a2a;border:1px solid #36526a;border-radius:6px;padding:10px 12px;color:#e5f4ff;user-select:text}
.actions{margin-top:6px}
</style>
