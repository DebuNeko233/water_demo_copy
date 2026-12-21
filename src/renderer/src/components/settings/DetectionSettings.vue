<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { Algorithm, WaveSettings, WaveDefaults } from '../../services/waveform-video'
import SampleChecks from './SampleChecks.vue'
import SampleThresholds from './SampleThresholds.vue'
import { extraction } from './validation'

const props = defineProps<{
  defaults?: WaveDefaults|null
  advanced?: boolean
  settings: WaveSettings
  algorithms: Algorithm[]
  csv: boolean
  unverified: boolean
  canPreset: boolean
}>()
const emit = defineEmits<{ preset: [], learn: [], ranges:[e:Event] }>()
const s = computed(()=>props.settings)
const basicPages = ['原始波形','检测项']
const pages = computed(()=>props.advanced ? [...basicPages,'算法与时序','七区阈值','波形提取'] : basicPages)
const page = ref(0)
watch(pages, tabs=>{
  if(page.value>=tabs.length) page.value=0
})
const modeHints = {decide:'参与总判定',observe:'只显示结果，不影响总判定',off:'停止计算该项'}
const modes = [['decide','参与判定'],['observe','仅观察'],['off','停用']] as const
const rawPrimary = computed(()=>s.value.raw_check?.mode==='decide')
const regionModes = computed(()=>rawPrimary.value ? modes.slice(1) : modes)
function effectiveMode(key:string) {
  const mode=s.value.algorithm_modes[key]
  return rawPrimary.value && mode==='decide' ? 'observe' : mode
}
const deciding = computed(()=>props.algorithms.filter(a=>s.value.algorithm_modes[a.key]==='decide').length)
</script>

<template>
  <div class="subtabs" role="group" aria-label="检测参数分类">
    <button v-for="(title,i) in pages" :key="title" :aria-pressed="page===i" @click="page=i">{{title}}</button>
  </div>
  <SampleThresholds v-if="page===0" :settings="s.raw_check" :defaults="defaults" />
  <SampleChecks v-else-if="page===1" v-model="s.raw_check.check_modes"
    :mode="s.raw_check.mode" :rules="defaults?.sample_rules??[]" />
  <template v-else-if="advanced && page===2">
    <section v-if="s.raw_check">
      <div class="algorithm-line">
        <span>原始波形</span>
        <div class="segment" role="group" aria-label="原始波形">
          <button v-for="[key,title] in modes" :key="key" :aria-pressed="s.raw_check.mode===key"
            @click="s.raw_check.mode=key">{{key==='decide'?'主判定':title}}</button>
        </div>
      </div>
      <small v-if="rawPrimary">SCAN / BEAM 直接判定，七区只展示。无需正常轮廓参考。</small>
      <small v-else>七区负责判定。原始波形{{s.raw_check.mode==='observe'?'仅观察':'已停用'}}。</small>
      <p class="warn" v-if="unverified">采集连续性未验证，结果仅覆盖已采窗口。</p>
    </section>
    <section>
      <h3 v-if="rawPrimary">七区观察</h3>
      <h3 v-else>七区判定 <small>{{deciding}} / {{algorithms.length}} 参与判定</small></h3>
      <div class="algorithm-line" v-for="a in algorithms" :key="a.key">
        <span>{{a.title}}</span>
        <div class="segment" role="group" :aria-label="a.title">
          <button v-for="[key,title] in regionModes" :key="key" :disabled="key==='decide'&&!a.decision_allowed"
             :title="key==='decide'&&!a.decision_allowed?'仅供复核':modeHints[key]"
            :aria-pressed="effectiveMode(a.key)===key" @click="s.algorithm_modes[a.key]=key">{{title}}</button>
        </div>
      </div>
      <p v-if="!rawPrimary&&!deciding" class="warn">七区无判定算法 · 七区状态为 UNKNOWN</p>
    </section>
    <section v-if="!rawPrimary">
      <h3>七区状态切换</h3>
      <div class="form-grid two">
        <label>异常确认时间 (s)<input v-model.number="s.ng_hold_s" type="number" min="0" max="30" step=".1"/></label>
        <label>正常恢复时间 (s)<input v-model.number="s.recover_hold_s" type="number" min="0" max="30" step=".01"/></label>
      </div>
    </section>
  </template>
  <template v-else-if="advanced && page===3">
    <section>
      <h3>正常参考<small>{{s.role_detection?'轮廓模式':'熵值模式'}}</small></h3>
      <div class="row">
        <span v-if="s.role_detection">{{s.role_reference.length?'已建立两侧及顶端正常参考':'尚未建立正常轮廓参考'}}</span>
        <label v-else class="row"><input type="checkbox" :checked="s.entropy_ranges.length===6" @change="emit('ranges',$event)"/>设置正常熵值范围</label>
        <button v-if="!unverified" @click="emit('learn')">使用最近正常样本</button>
      </div>
      <p v-if="unverified&&!rawPrimary" class="warn">采集连续性未验证，无法学习参考</p>
      <div v-if="csv&&!unverified" class="row"><small>模拟预设会一并调整显示窗、量程和七区位置</small><button :disabled="!canPreset" @click="emit('preset')">使用模拟测试默认值</button></div>
      <div v-if="!s.role_detection&&s.entropy_ranges.length" class="entropy">
        <small>区域</small><small>熵值下限</small><small>熵值上限</small>
        <template v-for="(r,i) in s.entropy_ranges" :key="i">
          <span>区域 {{i+1}}</span>
          <input v-model.number="r[0]" :aria-label="'区域'+(i+1)+'熵值下限'" type="number" min="0" max="1" step=".01"/>
          <input v-model.number="r[1]" :aria-label="'区域'+(i+1)+'熵值上限'" type="number" min="0" max="1" step=".01"/>
        </template>
      </div>
      <p v-else-if="!s.role_detection" class="warn">未设正常范围，无法判定 OK</p>
    </section>
    <section>
      <h3>区域阈值</h3>
      <div class="form-grid">
        <template v-if="s.role_detection">
          <label>1 / 2 最少扩展像素<input v-model.number="s.expansion_min_pixels" type="number" min="1" max="4194304"/></label>
          <label>3 / 4 侧边容差 (px)<input v-model.number="s.side_error_px" type="number" min="0" max="4096" step=".5"/></label>
          <label>5 / 6 顶端容差 (px)<input v-model.number="s.top_error_px" type="number" min="0" max="4096" step=".5"/></label>
        </template>
        <template v-else><label v-for="(pair,i) in ['1 / 2','3 / 4','5 / 6']" :key="pair">{{pair}} 最低对称性<input v-model.number="s.symmetry_min[i]" type="number" min="0" max="1" step=".01"/></label></template>
        <label>区域 7 最少入侵像素<input v-model.number="s.baseline_min_pixels" type="number" min="1" max="4194304"/></label>
        <label>镜像位置容差比例<input v-model.number="s.tolerance_ratio" type="number" min="0" max=".15" step=".01"/></label>
      </div>
    </section>
  </template>
  <section v-else-if="advanced && page===4">
    <div class="form-grid">
      <label v-for="[key,title,min,max,step] in extraction" :key="key">{{title}}
        <input v-model.number="s[key]" type="number" :min="min" :max="max" :step="step"/>
      </label>
    </div>
    <p class="warn">更改网格会清除七区参考。</p>
  </section>
</template>
