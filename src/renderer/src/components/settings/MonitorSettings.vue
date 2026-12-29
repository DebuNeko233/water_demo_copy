<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import type { VideoSourceSettings, RecordingInfo, SourceGroup, SourceProfiles } from '../../services/video-source'
import type { WaveProfile } from '../../services/waveform-video'
import { sourceProblem, sourceForSave, detectorProblem, sourceGroup, switchSourceDraft } from './validation'
import DisplayModeSwitch from '../DisplayModeSwitch.vue'
import SplineControls from '../SplineControls.vue'
import DisplayControls from './DisplayControls.vue'
import StorageSettings from './StorageSettings.vue'
import AccountSettings from './AccountSettings.vue'
import './settings.css'

const props = defineProps<{
  source: VideoSourceSettings
  profiles?: SourceProfiles
  sourceLabel: string
  profile: WaveProfile
  file: File | null
  info: RecordingInfo | null
  previewError: string
  preset: boolean
  token: string
  liveSession: boolean
  message: string
  busy: boolean
}>()
const emit = defineEmits<{
  close: []
  clear: []
  sourceSave: [source:VideoSourceSettings]
  detectorSave: []
  modeChange: [detailed:boolean]
  archive: [action:'import'|'export']
}>()
const pages = {
  source: { title:'数据来源', action:'保存来源', icon:'M2 12h5l2-8 5 16 3-8h5' },
  display: { title:'波形显示', action:'', icon:'M3 4h18v14H3z M8 21h8 M5 12h3l2-5 4 8 2-5h3' },
  detector: { title:'检测参数', action:'保存检测参数', icon:'M4 6h6m4 0h6M4 18h10m4 0h2M4 12h2m4 0h10 M10 4h4v4h-4z M6 10h4v4H6z M14 16h4v4h-4z' },
  storage: { title:'数据文件夹', action:'', icon:'M3 8V5h7l2 2h9v12H3z M3 10h18' },
  access: { title:'账户管理', action:'', icon:'M12 3l8 3v6q0 6-8 9-8-3-8-9V6z M9 12l2 2 4-5' },
  archive: { title:'配置迁移', action:'', icon:'M3 4h18v5H3z M5 9v11h14V9 M10 13h4' },
}
type Page = keyof typeof pages
const page = ref<Page>('source')
const advanced = ref(false)
const detectorClicks:number[] = []
const dialog = ref<HTMLDialogElement>()
const body = ref<HTMLElement>()
const saved = JSON.parse(JSON.stringify(props.source)) as VideoSourceSettings
const initialProfile = JSON.stringify(props.profile)
const group = computed(()=>sourceGroup(props.source.kind))
const initialSource = computed(()=>props.profiles?.[group.value] ?? saved)
const drafts = reactive<Partial<SourceProfiles>>({})
function chooseSource(next: SourceGroup) {
  if (props.busy || !props.profiles || next===group.value) return
  switchSourceDraft(props.source, next, props.profiles, drafts)
  emit('clear')
}
const value = computed(()=>sourceForSave(initialSource.value,props.source))
const selectedChanged = computed(()=>JSON.stringify(saved)!==JSON.stringify(value.value) || (group.value==='csv' && !!props.file))
const otherSourcesEdited = computed(()=>Object.entries(drafts).some(([key,draft])=>
  key!==group.value && ((key==='csv' && !!props.file) || JSON.stringify(draft)!==JSON.stringify(props.profiles?.[key as SourceGroup]))
))
const dirty = computed(()=>({
  source: selectedChanged.value || otherSourcesEdited.value,
  detector: props.preset || JSON.stringify(props.profile)!==initialProfile,
  display: false,
  storage: false,
  access: false,
  archive: false
}))
const edits = computed(()=>(Object.keys(pages) as Page[]).filter(k=>dirty.value[k]))
const issue = computed(()=>{
  if (page.value==='source') return props.source.kind==='csv' && props.previewError ? '请核对录制文件或手动匹配通道' : sourceProblem(value.value,initialSource.value,props.file,props.info)
  if (page.value==='detector') return detectorProblem(props.profile.settings)
  return ''
})
const canSave = computed(()=>!props.busy && !issue.value &&
  (page.value==='source' ? selectedChanged.value : dirty.value[page.value]))
function navigate(key:Page, now=performance.now()) {
  if (props.busy) return
  // 计入首次进入和已选中时的重复点击，仅在本次停留期间展开。
  if (key!=='detector') {
    detectorClicks.length=0
    advanced.value=false
  } else if (!advanced.value) {
    detectorClicks.push(now)
    while (now-detectorClicks[0]>1200) detectorClicks.shift()
    if (detectorClicks.length===3) advanced.value=true
  }
  if (key===page.value) return
  page.value=key
  if (body.value) body.value.scrollTop=0
  emit('clear')
}
function discard(except?:Page) {
  const names=edits.value.filter(k=>k!==except).map(k=>pages[k].title)
  if (except==='source' && otherSourcesEdited.value) names.push('其他数据来源')
  return !names.length || window.confirm('继续将放弃「'+names.join('、')+'」中未保存的更改。确定继续吗？')
}
function close() {
  if (!props.busy && discard()) emit('close')
}
function save() {
  if (!canSave.value || !discard(page.value)) return
  if (page.value==='source') emit('sourceSave',value.value)
  else if (page.value==='detector') emit('detectorSave')
}
onMounted(()=>dialog.value?.showModal())
onBeforeUnmount(()=>dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" class="monitor-settings" aria-label="系统设置" @cancel.prevent="close">
    <aside>
      <h2>系统设置</h2>
      <nav aria-label="设置分类">
        <button v-for="(item,key) in pages" :key="key" :disabled="busy"
          :aria-description="dirty[key]?'未保存':undefined" :aria-current="page===key?'page':undefined" @click="navigate(key)">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon"/></svg>{{item.title}}
          <i v-if="dirty[key] && key!==page" aria-hidden="true" title="未保存"/>
        </button>
      </nav>
      <div class="saved-source"><small>当前来源</small><strong>{{sourceLabel}}</strong></div>
    </aside>
    <div class="editor">
      <header><h2>{{pages[page].title}}</h2>
        <span v-if="dirty[page]" class="warn">尚未保存</span>
        <button aria-label="关闭设置" :disabled="busy" @click="close"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg></button>
      </header>
      <div ref="body" class="settings-scroll">
        <fieldset :disabled="busy" @input="emit('clear')">
          <div v-show="page==='source'" class="stack"><slot name="source" :choose-source="chooseSource" :initial-source="initialSource"/></div>
          <div v-show="page==='detector'" class="stack"><slot name="detector" :advanced="advanced"/></div>
          <section v-if="page==='display'">
            <DisplayModeSwitch @change="emit('modeChange',$event)"/>
            <h3>SCAN / BEAM</h3>
            <SplineControls/>
            <slot name="display"/>
            <DisplayControls/>
          </section>
          <StorageSettings v-if="page==='storage'" :token="token"/>
          <AccountSettings v-if="page==='access'" :token="token"/>
          <div v-if="page==='archive'" class="stack">
            <section>
              <h3>七区域标定与检测参数 <small>ZIP</small></h3>
              <div class="archive-actions">
                <button @click="emit('archive','export')">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/></svg>
                  导出配置
                </button>
                <button @click="discard() && emit('archive','import')">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v13m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>
                  导入配置
                </button>
              </div>
              <p v-if="dirty.detector" class="warn">导出不包含未保存的检测参数</p>
            </section>
          </div>
        </fieldset>
      </div>
      <footer>
        <div role="status">
          <span v-if="issue || message" class="warn">{{issue || message}}</span>
          <span v-else-if="page==='source' && otherSourcesEdited && !selectedChanged" class="warn">其他来源有未保存的修改</span>
          <span v-else-if="liveSession && dirty[page] && page!=='access'" class="warn">保存将关闭当前采集会话</span>
        </div>
        <button @click="close" :disabled="busy">{{edits.length?'取消':'关闭'}}</button>
        <button v-if="pages[page].action" class="save" @click="save" :disabled="!canSave">{{busy?'处理中…':pages[page].action}}</button>
      </footer>
    </div>
  </dialog>
</template>
