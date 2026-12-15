<script setup lang="ts">
import { onMounted, ref } from 'vue'

const emit = defineEmits<{
  (event: 'cancel'): void
  (event: 'confirm'): void
}>()
const dialog = ref<HTMLDialogElement | null>(null)
// 原生模态对话框将焦点限制在窗口内，关闭后归还给管理员按钮。
onMounted(() => dialog.value?.showModal())
</script>

<template>
  <dialog ref="dialog" class="role-dialog logout-dialog" aria-labelledby="logout-dialog-title" aria-describedby="logout-dialog-description" @cancel.prevent="emit('cancel')">
    <header class="role-dialog-header">
      <h2 id="logout-dialog-title">退出登录</h2>
      <button type="button" class="modal-close" aria-label="取消退出" @click="emit('cancel')">×</button>
    </header>
    <div class="role-form">
      <p id="logout-dialog-description">退出后将清空当前画面，正在运行的实时检测会继续。</p>
      <footer class="role-dialog-actions">
        <button type="button" class="btn btn-muted" autofocus @click="emit('cancel')">取消</button>
        <button type="button" class="btn btn-primary" @click="emit('confirm')">确认退出</button>
      </footer>
    </div>
  </dialog>
</template>

<style scoped>
.logout-dialog{padding:0}
.logout-dialog::backdrop{background:#020a13c9;backdrop-filter:blur(6px)}
.logout-dialog p{margin:0;font-size:13px;line-height:1.6;color:#c3d8e8}
</style>
