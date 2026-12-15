<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

const props=defineProps<{configured:boolean|null;busy:boolean;error:string}>()
const emit=defineEmits<{submit:[name:string,password:string];retry:[];cancel:[]}>()
const dialog=ref<HTMLDialogElement>()
const name=ref(''), password=ref(''), repeat=ref('')

function focusInput(){
  dialog.value?.querySelector<HTMLInputElement>('input:not([readonly])')?.focus()
}
onMounted(()=>{
  dialog.value?.showModal()
  focusInput()
})
watch(()=>props.configured,focusInput,{flush:'post'})

function submit(){
  if(props.busy || props.configured===null || (!props.configured && repeat.value!==password.value))return
  emit('submit',props.configured?name.value.trim():'admin',password.value)
  password.value=repeat.value=''
}
</script>

<template>
  <dialog ref="dialog" class="role-dialog login-dialog" aria-labelledby="login-title" @cancel.prevent="!busy && emit('cancel')">
    <header class="role-dialog-header">
      <h2 id="login-title">{{configured===null?'连接服务':configured?'账号登录':'初始化开发者账号'}}</h2>
      <button class="modal-close" aria-label="关闭登录" :disabled="busy" @click="emit('cancel')">×</button>
    </header>
    <form class="role-form" @submit.prevent="submit">
      <template v-if="configured!==null">
        <label class="role-input-label">用户名
          <input v-if="configured" v-model="name" maxlength="32" required autocomplete="username">
          <input v-else value="admin" readonly autocomplete="username">
        </label>
        <label class="role-input-label">密码<input type="password" required minlength="8" maxlength="128" v-model="password" :autocomplete="configured?'current-password':'new-password'" :placeholder="configured?'':'至少 8 位'"></label>
        <label v-if="!configured" class="role-input-label">确认密码<input v-model="repeat" type="password" required maxlength="128" autocomplete="new-password"></label>
        <span v-if="!configured && repeat && password!==repeat" class="role-error" role="alert">两次输入的密码不一致</span>
        <button class="btn btn-primary" :disabled="busy||password.length<8||(configured?!name.trim():password!==repeat)">{{busy?'处理中…':configured?'登录':'创建并登录'}}</button>
      </template>
      <span v-if="error" class="role-error" role="alert">{{error}}</span>
      <button v-if="configured===null && error" class="btn" type="button" @click="emit('retry')">重试连接</button>
    </form>
  </dialog>
</template>

<style scoped>
.login-dialog{padding:0}
.login-dialog::backdrop{background:#020a1399;backdrop-filter:blur(3px)}
.modal-close{width:32px;height:32px;flex-basis:32px;font-size:22px}
input:focus{outline:1px solid #32caff}
.btn{padding:10px}
</style>
