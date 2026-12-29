import type { WaveResult, WaveSettings } from '../services/waveform-video'

type Tone = 'normal' | 'bad' | 'observed' | 'invalid'
interface Feature {
  text: string
  tone: Tone
  title: string
  level: number | null
}

function ratio(value: number | null | undefined, limit: number) {
  return value != null && Number.isFinite(value) && limit > 0 ? value / limit : null
}

// 只做显示换算。是否命中取自后端，避免四舍五入、严格大于和跨过整个基线框造成误判。
function feature(level: number | null, tone: Tone, source: string): Feature {
  const state = { normal: '', bad: ' · 判定命中', observed: ' · 观察命中', invalid: ' · 数据不足' }
  return {
    level,
    text: level == null ? '--' : level.toFixed(2),
    tone,
    title: source + state[tone],
  }
}

const regionChecks = [
  ['left_expansion'], ['right_expansion'],
  ...Array(2).fill(['central_cross','dispersion','inner_cross','protrusion','inner_shift','flank']),
  ...Array(2).fill(['shoulder','depression','notch','imbalance','top_shift']),
  ['base_drop','base_noise']
] as string[][]

// 与 wave_alarm.describe 的区域号一致。全局异常关联主体六区，不能归到基线。
export function alarmRegions(r?:WaveResult|null):number[] {
  if (r?.status!=='NG') return []
  const raw=r.raw_check
  if (raw?.mode!=='decide') {
    const ids=new Set(r.bad_regions)
    if (r.baseline_bad) ids.add(7)
    for (const pair of r.bad_pairs??[]) for (const id of pair.split('-')) ids.add(Number(id))
    return [...ids]
  }
  const hits=Object.entries(raw.checks??{}).filter(([,c])=>c.mode==='decide' && c.hit)
  const body=[1,2,3,4,5,6]
  if (!hits.length && (raw.phase==='timeout' || raw.multi_hit || raw.center_hit)) return body
  const ids=new Set<number>()
  for (const [key] of hits) {
    const regions=regionChecks.flatMap((keys,i)=>keys.includes(key)?[i+1]:[])
    for (const id of regions.length?regions:key.startsWith('base_')?[7]:body) ids.add(id)
  }
  return [...ids]
}

function sampleFeature(raw:NonNullable<WaveResult['raw_check']>, index:number) {
  const candidates=regionChecks[index].flatMap(key=>{
    const item=raw.checks?.[key]
    if (!item || item.mode==='off') return []
    const level=key==='dispersion' ? raw.side_levels?.[index-2]
      : key==='inner_cross' ? raw.cross_levels?.[index-2] : item.level
    if (level==null || !Number.isFinite(level)) return []
    const hit=item.hit && level>=1
    const alarm=hit && item.mode==='decide' && raw.status==='NG' && raw.hit
    const tone:Tone=alarm?'bad':hit?'observed':'normal'
    return [{level,tone,title:item.title,priority:alarm?2:hit?1:0}]
  })
  // 优先呈现实际判定命中，其次是观察命中。同级取最大的归一化读数。
  const best=candidates.sort((a,b)=>b.priority-a.priority || b.level-a.level)[0]
  return best ? feature(best.level,best.tone,best.title+' / 阈值') : feature(null,'normal','未检测')
}

export function regionFeatures(result?: WaveResult | null, settings?: WaveSettings | null): Feature[] {
  return Array.from({length: 7}, (_, i) => {
    const n = i + 1
    const r = result
    if (!r || !settings || r.status === 'PAUSED') return feature(null, 'normal', '未检测')
    const key = n <= 2 ? 'expansion' : n <= 6 ? 'contour' : 'baseline'
    const report = r.role_detection ? r.algorithms?.[key] : undefined
    const raw = r.raw_check?.mode === 'decide' ? r.raw_check : undefined
    if (raw?.checks) return sampleFeature(raw,i)
    const invalid = r.invalid_regions.includes(n) || report?.invalid?.includes(n)
    const hit = r.bad_regions.includes(n) || (n === 7 && r.baseline_bad) || report?.hits.includes(n)
    const tone: Tone = hit ? (raw || report?.mode === 'observe' ? 'observed' : 'bad')
      : invalid ? 'invalid' : 'normal'

    if (n === 7) {
      // 原始主判定使用本片基准和采样量化步长确定的实际下移限值。
      if (raw) {
        if (!raw.drop_limit_v || raw.drop_v == null) return feature(null, 'normal', '暂无基线下移量')
        const level = ratio(raw.drop_v, raw.drop_limit_v)
        const active = raw.hit && level != null && level >= 1
        return feature(level, active ? (raw.status === 'NG' ? 'bad' : 'observed') : 'normal', '基线下移 / 下移限值')
      }
      return feature(ratio(r.baseline_pixels, settings.baseline_min_pixels), tone, '基线入侵量 / 入侵阈值')
    }

    if (!r.role_detection) {
      const value = r.entropy[i]
      const range = settings.entropy_ranges[i]
      if (value == null || !range) return feature(null, tone, '缺少熵值或参考范围')
      const [lo, hi] = range
      return feature(ratio(Math.abs(2 * value - lo - hi), hi - lo), tone, '熵值偏离中心的幅度 / 参考半宽')
    }
    if (report?.mode === 'off' || (!report && settings.algorithm_modes[key] === 'off')) {
      return feature(null, 'normal', '已停用')
    }
    const score = r.role_scores[i]
    if (n <= 2) return feature(ratio(score, settings.expansion_min_pixels), tone, '外扩量 / 外扩阈值')

    // 原始主判定且没有参考分数时，左右分开取同一采样窗的交点离散度。
    if (n <= 4 && raw && score == null) {
      const value = raw.side_levels?.[i - 2]
      const level = value != null && Number.isFinite(value) && value >= 0 ? value : null
      return feature(level, tone, '侧边偏差 / 侧边阈值')
    }
    // 顶部和传统七区模式保留 60% 轮廓覆盖下限。
    if (score == null && report?.reason === 'REFERENCE_REQUIRED') {
      const coverage = r.role_features?.coverage[i-2]
      if (coverage != null && r.pixel_counts.some(count => count > 0)) {
        return feature(ratio(1 - coverage, 0.4), tone, '轮廓缺失比例 / 允许缺失比例')
      }
    }
    const limit = n <= 4 ? settings.side_error_px : settings.top_error_px
    return feature(ratio(score, limit), tone, n <= 4 ? '侧边偏差 / 侧边阈值' : '顶端偏差 / 顶端阈值')
  })
}

export function rawHitLabel(raw: NonNullable<WaveResult['raw_check']>) {
  if (raw.hit === false && raw.status === 'NG') return '等待恢复'
  if (!raw.hit) return ''
  if (raw.checks) {
    const active=Object.values(raw.checks).filter(c=>c.mode==='decide' && c.hit)
    if (active.length) return active.map(c=>c.title).join(' · ')
  }
  const labels = []
  if (raw.center_hit) labels.push('轮廓中心分散')
  else if (raw.outer_hit) labels.push('双侧外扩')
  if (raw.multi_hit) labels.push('交叉')
  if (raw.shape_hit) labels.push('轮廓异常')
  if (raw.nest_hit) labels.push(raw.inner_shift_hit ? '内轨偏移' : '内轨外伸')
  if (raw.stability_hit) {
    if (raw.drop_limit_v && raw.drop_v != null && raw.drop_v >= raw.drop_limit_v) labels.push('基线下移')
    else labels.push('扫描偏差')
  }
  return labels.join(' · ')
}

export function isSideCheck(raw: WaveResult['raw_check']) {
  return raw?.quality === 'top_clipped' || raw?.quality === 'legacy_sides'
}

export function sideLabel(raw: NonNullable<WaveResult['raw_check']>) {
  if (raw.status === 'OK') return '仅判断侧边'
  const prefix = raw.quality === 'top_clipped' ? '削顶 · ' : ''
  if (raw.hit) return prefix + rawHitLabel(raw) + (raw.phase === 'confirming' ? ' · 正在确认' : '')
  if (raw.status === 'WARMUP') return '侧边确认中'
  return prefix + (raw.sparse ? '轮廓不足' : '侧边证据不足')
}

type Reading = number | null
function mean(values: Reading[]) {
  const items=values.filter((v):v is number=>v!=null && Number.isFinite(v))
  return items.length ? items.reduce((a,b)=>a+b,0)/items.length : null
}

// 连续轮廓的折返与弯曲。缺测处断开，按每一条轮廓的跨度归一。
function smoothness(profiles: Reading[][]) {
  const scores: number[]=[]
  for(const line of profiles) {
    const values=line.filter((v):v is number=>v!=null && Number.isFinite(v))
    if (values.length<5)continue
    const scale=Math.max(Math.max(...values)-Math.min(...values),1)
    const bends:number[]=[]
    for(let j=2;j<line.length;j++){
      const a=line[j-2], b=line[j-1], c=line[j]
      if (a!=null && b!=null && c!=null) bends.push(Math.abs(a-2*b+c)/scale)
    }
    const bend=mean(bends)
    if(bend!=null && bends.length>=3)scores.push(1/(1+bend))
  }
  return mean(scores)
}

export const scoreLabels=['框 1 · 轮廓稳定度','框 2 · 基线稳定度','镜像对称性','平滑度','形态复杂度','填充均匀性']

// 六项仅作摘要，始终由后端独立确认判定。稳定度以偏离量/阈值换算，
// 形态复杂度取有效分区的平均归一化熵，均匀性比较左右对应区的填充量。
export function monitorScores(r?:WaveResult|null, settings?:WaveSettings|null) {
  const empty:Reading[]=Array(6).fill(null)
  if (!r || r.status==='PAUSED' || r.status==='UNKNOWN')return empty
  const raw=r.raw_check?.mode==='decide'?r.raw_check:undefined
  if (raw && ['filling','changeover','standby','timeout'].includes(raw.phase))return empty
  const levels:number[][]=[[],[]]
  if(raw){
    for(const [key,c] of Object.entries(raw.checks??{})){
      if(c.mode==='off'||!Number.isFinite(c.level))continue
      levels[key.startsWith('base_')?1:0].push(Math.max(0,c.level))
    }
  } else if (settings) {
    regionFeatures(r,settings).forEach(({level},i)=>{
      if(level!=null)levels[i===6?1:0].push(Math.max(0,level))
    })
  }
  const symmetry=mean(r.symmetry??[])
  const complexity=mean(r.entropy??[])
  const counts=r.pixel_counts??[]
  const balance:Reading[]=[]
  for(let i=0;i<6;i+=2){
    const a=counts[i], b=counts[i+1]
    if(a+b>0) balance.push(2*Math.min(a,b)/(a+b))
  }
  return [
    ...levels.map(list=>list.length?1/(1+Math.max(...list)):null),
    symmetry,smoothness(r.role_features?.profiles??[]),complexity,mean(balance),
  ].map(x=>x==null || !Number.isFinite(x)?null:Math.min(100,Math.max(0,100*x)))
}
