<script setup lang="ts">
import { ref } from 'vue'
const props=defineProps<{configured:boolean|null;busy:boolean;error:string}>()
const emit=defineEmits<{submit:[name:string,password:string];retry:[]}>()
const name=ref(''), password=ref(''), repeat=ref('')
function submit(){
  if(props.busy || props.configured===null || (!props.configured && repeat.value!==password.value))return
  emit('submit',props.configured?name.value.trim():'admin',password.value)
  password.value=repeat.value=''
}
</script>

<template>
  <main class="login-screen">
    <form @submit.prevent="submit">
      <h1>{{configured===null?'连接服务':configured?'账号登录':'初始化开发者账号'}}</h1>
      <template v-if="configured!==null">
        <label>用户名
          <input v-if="configured" v-model="name" maxlength="32" required autofocus autocomplete="username">
          <input v-else value="admin" readonly>
        </label>
        <label>密码<input type="password" required minlength="8" maxlength="128" v-model="password" :autocomplete="configured?'current-password':'new-password'" :placeholder="configured?'':'至少 8 位'"></label>
        <label v-if="!configured">确认密码<input v-model="repeat" type="password" required autocomplete="new-password"></label>
        <span v-if="!configured && repeat && password!==repeat" role="alert">两次输入的密码不一致</span>
        <button class="btn btn-primary" :disabled="busy||password.length<8||(configured?!name.trim():password!==repeat)">{{busy?'处理中…':configured?'登录':'创建并登录'}}</button>
      </template>
      <span v-if="error" role="alert">{{error}}</span>
      <button v-if="configured===null && error" class="btn" type="button" @click="emit('retry')">重试连接</button>
    </form>
  </main>
</template>
<style scoped>
.login-screen{display:grid;place-items:center;flex:1;overflow:auto;padding:18px}
form{width:min(360px,90vw);display:grid;gap:18px;padding:30px;background:#102133;border:1px solid #29465e;border-radius:12px}
h1{margin:0 0 3px;font-size:21px}label{display:grid;gap:7px;color:#b3c9da;font-size:14px}
input{background:#0a1927;color:#e5f3fc;border:1px solid #37566f;padding:10px 12px;border-radius:6px;font-size:15px}
input:focus{outline:1px solid #32caff}span{font-size:13px;color:#ffc082}
</style>
