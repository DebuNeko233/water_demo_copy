<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { changePassword, createAccount, deleteAccount, listAccounts, roles, type Account, type Role } from '../../services/accounts'
const props=defineProps<{token:string}>()
const accounts=ref<Account[]>([]), name=ref(''), role=ref<Role>('operator')
const password=ref(''), repeat=ref(''), busy=ref(false), error=ref(''), note=ref('')
const mode=ref<'list'|'new'|'password'>('list')
function edit(action:typeof mode.value){
  name.value=password.value=repeat.value=error.value=note.value=''
  role.value='operator'
  mode.value=action
}
async function refresh(){
  accounts.value=await listAccounts(props.token)
}
async function run(fn:()=>Promise<void>){
  if(busy.value)return
  busy.value=true
  error.value=note.value=''
  try{await fn()}
  catch(e){
    const s=String(e)
    error.value=s.includes('USERNAME_EXISTS')?'用户名已存在':s.includes('INVALID_USERNAME')?'用户名可使用中文、字母、数字、点、下划线和短横线':s.includes('ACCOUNT_CHANGED')?'账号已变更，请重新打开账户管理':'操作失败，请检查权限和连接'
  }finally{busy.value=false}
}
function save(){
  if(password.value!==repeat.value||password.value.length<8)return
  void run(async()=>{
    const adding=mode.value==='new'
    if(adding)await createAccount(props.token,name.value.trim(),password.value,role.value)
    else await changePassword(props.token,password.value)
    edit('list')
    note.value=adding?'账号已创建':'密码已修改'
    await refresh()
  })
}
function remove(item:Account){
  if(!window.confirm('删除账号「'+item.username+'」？历史操作和异常记录将保留。'))return
  void run(async()=>{await deleteAccount(props.token,item);await refresh()})
}
onMounted(()=>void run(refresh))
</script>
<template>
  <section>
    <template v-if="mode==='list'">
      <div class="bar"><button :disabled="busy" @click="edit('password')">修改本人密码</button><button class="save" :disabled="busy" @click="edit('new')">创建账号</button></div>
      <div v-for="item in accounts" :key="item.id" class="account">
        <strong>{{item.username}}</strong><span>{{roles[item.role]}}</span>
        <button v-if="!item.protected" class="delete" :disabled="busy" :aria-label="'删除 '+item.username" @click="remove(item)">删除</button>
      </div>
    </template>
    <template v-else>
      <h3>{{mode==='new'?'创建账号':'修改本人密码'}}</h3>
      <div class="form-grid two" v-if="mode==='new'">
        <label>用户名<input v-model="name" maxlength="32" autocomplete="off"></label>
        <label>角色<select v-model="role" aria-label="角色"><option v-for="(label,key) in roles" :key="key" :value="key">{{label}}</option></select></label>
      </div>
      <div class="form-grid two">
        <label>新密码<input type="password" v-model="password" maxlength="128" autocomplete="new-password" placeholder="至少 8 位"></label>
        <label>确认密码<input type="password" v-model="repeat" maxlength="128" autocomplete="new-password"></label>
      </div>
      <p v-if="repeat&&password!==repeat" class="warn">两次输入的密码不一致</p>
      <div class="bar">
        <button :disabled="busy" @click="edit('list')">取消</button>
        <button class="save" :disabled="busy||password.length<8||password!==repeat||(mode==='new'&&!name.trim())" @click="save">{{mode==='new'?'确认创建':'保存密码'}}</button>
      </div>
    </template>
    <p v-if="error" class="warn" role="alert">{{error}}</p><p v-else-if="note" role="status">{{note}}</p>
  </section>
</template>
<style scoped>
.account{display:grid;align-items:center;grid-template-columns:minmax(0,1fr) 120px 70px;gap:12px;border-top:1px solid #294458;padding-top:12px;min-height:48px}
.account strong{overflow-wrap:anywhere}.account span{color:#a3bbcd}.account .delete{color:#ffabae}
.bar{display:flex;gap:10px;justify-content:flex-end}
</style>
