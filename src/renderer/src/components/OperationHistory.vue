<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { loadOperations, type Operation } from '../services/user-management'

const props = defineProps<{token:string}>()
const emit = defineEmits<{close:[]}>()
const rows = ref<Operation[]>([])
const more = ref(false), busy = ref(false), error = ref(false)
const roles = { anonymous:'未登录',operator:'晶圆生产员', supervisor:'主管', developer:'开发者' }
async function load(older=false) {
  if (busy.value) return
  busy.value=true
  error.value=false
  try {
    const data=await loadOperations(props.token,older?rows.value.at(-1)?.id:undefined)
    rows.value=older?[...rows.value,...data.rows]:data.rows
    more.value=data.more
  } catch { error.value=true }
  finally { busy.value=false }
}
onMounted(()=>load())
</script>

<template>
  <div class="modal-mask" @click.self="emit('close')">
    <section class="calibration-modal history" role="dialog" aria-modal="true" aria-label="操作记录">
      <header class="modal-header"><h2>操作记录</h2><button class="modal-close" aria-label="关闭" @click="emit('close')">×</button></header>
      <div class="scroll">
        <table>
          <thead><tr><th>本地时间</th><th>账号</th><th>角色</th><th>操作</th><th>结果</th></tr></thead>
          <tbody><tr v-for="r in rows" :key="r.id">
            <td>{{new Date(r.at).toLocaleString()}}</td><td :title="r.account_id??undefined">{{r.username??'—'}}</td><td>{{roles[r.role]}}</td><td>{{r.action}}</td>
            <td :class="{failed:r.status>=400}">{{r.status<400?'成功':'未完成 · '+r.status}}</td>
          </tr></tbody>
        </table>
        <p v-if="error" role="alert">读取失败，请检查连接和登录状态。</p>
        <p v-else-if="!busy&&!rows.length">暂无记录</p>
      </div>
      <footer class="modal-footer"><div>
        <button class="btn" :disabled="busy" @click="load()">刷新</button>
        <button v-if="more" class="btn" :disabled="busy" @click="load(true)">更早记录</button>
      </div></footer>
    </section>
  </div>
</template>

<style scoped>
.history .modal-footer{justify-content:flex-end}
.history{width:min(810px,94vw)}.scroll{overflow:auto;max-height:60vh;padding:0 20px}
table{width:100%;text-align:left;border-collapse:collapse;font-size:14px}
th,td{padding:10px;border-bottom:1px solid #29455a}th{position:sticky;top:0;background:#142b40}
.failed{color:#ffb785}
</style>
