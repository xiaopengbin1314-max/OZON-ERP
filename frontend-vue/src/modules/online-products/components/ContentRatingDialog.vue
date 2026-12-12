<script setup lang="ts">
/**
 * 内容评级弹窗（对齐 BCS 卖家后台）：
 * 总分 + 三模块卡片（图片和视频 / 描述和富文本描述 / 其他属性），
 * 每张卡显示 得分/满分、段位提示、逐条评分条件是否达成、推荐补什么。
 *
 * 数据源：GET /api/online-products/{id}/content-rating
 * （后端走 Ozon /v1/product/rating-by-sku，并把规整结果缓存进 content_groups）
 */
import { computed, ref, watch } from 'vue'
import { Loader2, RefreshCw, Sparkles } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface Condition { key: string; description: string; fulfilled: boolean; cost: number }
interface ImproveAttr { id: number | null; name: string }
interface Group {
  key: string
  name: string
  rawName: string
  weight: number
  rating: number
  score: number
  conditions: Condition[]
  improveAttributes: ImproveAttr[]
  improveAtLeast: number | null
}
interface Rating { sku: number | string; rating: number; groups: Group[]; syncedAt: string }

const props = withDefaults(defineProps<{
  item: { id: number; sku: string; title: string; image?: string; contentScore?: number | null; contentGroups?: unknown }
  presentation?: 'dialog' | 'popover'
  position?: { top: number; left: number }
}>(), { presentation: 'dialog' })
const emit = defineEmits<{
  (e: 'close'): void
  (e: 'optimize', id: number): void
  (e: 'enter'): void
  (e: 'leave'): void
  (e: 'updated', id: number, rating: Rating): void
}>()

/** Ozon 的条件 key → 中文说明（接口返回的是俄语原文，这里做本地化） */
const CONDITION_LABELS: Record<string, string> = {
  media_video_or_video_cover: '已添加视频或视频封面',
  media_images_1_2: '已添加 1–2 张图片',
  media_images_3_4: '已添加 3–4 张图片',
  media_images_5_7: '已添加 5–7 张图片',
  'media_images_8+': '已添加 8 张及以上图片',
  text_annotation_100_chars: '商品简介 ≥100 字符（不超过 500）',
  text_annotation_500_chars: '商品简介超过 500 字符',
  text_rich: '已填写 Rich 内容（富文本描述）',
  other__15_to_50_percent: '特征属性填充率 15%–50%',
  other__50_to_70_percent: '特征属性填充率 50%–70%',
  other_70_percent: '特征属性填充率 ≥70%',
}
/** 推荐属性的 id → 中文名（Ozon 属性 id 固定） */
const ATTR_LABELS: Record<number, string> = {
  21841: '视频：链接',
  21845: '视频封面：链接',
  4191: '商品简介（Annotation）',
  11254: 'Rich 内容',
  4194: '图片',
  4195: '图片（第 3 张起）',
  4389: '生产国',
  8449: '商品类型',
  10096: '颜色',
  8448: '尺码',
  4383: '材质',
  6383: '适用人群',
  8415: '生产国',
  4382: '商品净尺寸（毫米）',
  4384: '套装内容／随附配件',
  23171: '主题标签',
}

const loading = ref(false)
const refreshing = ref(false)
const data = ref<Rating | null>(null)
const error = ref('')

const total = computed(() => Math.round(Number(data.value?.rating ?? props.item.contentScore ?? 0) * 10) / 10)
const grade = computed(() => (total.value >= 90 ? '优秀' : total.value >= 70 ? '良好' : total.value >= 50 ? '基础' : '待优化'))
const gradeClass = computed(() => (total.value >= 70 ? 'good' : total.value >= 50 ? 'mid' : 'low'))
const circumference = 2 * Math.PI * 42
const dashOffset = computed(() => circumference * (1 - Math.min(100, Math.max(0, total.value)) / 100))

function condText(cond: Condition) {
  return CONDITION_LABELS[cond.key] || cond.description || cond.key
}
function attrText(attr: ImproveAttr) {
  return (attr.id != null && ATTR_LABELS[attr.id]) || attr.name || `属性 #${attr.id}`
}
function groupHint(group: Group) {
  const hits = group.conditions.filter((c) => c.fulfilled)
  if (group.rating >= 100) return '该模块已满分'
  if (!hits.length) return '至少填写 1 个属性可得最大分数'
  return `已达 ${hits.length}/${group.conditions.length} 项条件`
}

/** 推荐补什么：优先用 improve_attributes，没有则取未达成条件里分值最高的前 3 条 */
const suggestions = computed(() => {
  const out: { group: string; text: string; point: number }[] = []
  for (const group of data.value?.groups ?? []) {
    if (group.rating >= 100) continue
    if (group.improveAttributes.length) {
      for (const attr of group.improveAttributes) out.push({ group: group.name, text: attrText(attr), point: 0 })
      continue
    }
    group.conditions
      .filter((c) => !c.fulfilled)
      .sort((a, b) => b.cost - a.cost)
      .slice(0, 3)
      .forEach((c) => out.push({ group: group.name, text: condText(c), point: c.cost }))
  }
  return out.slice(0, 8)
})

let loadSequence = 0
async function load(refresh = false) {
  const sequence = ++loadSequence
  const item = props.item
  if (refresh) refreshing.value = true
  else loading.value = true
  error.value = ''
  try {
    const resp = await http.get<Rating>(`/api/online-products/${item.id}/content-rating`, {
      params: refresh ? { refresh: true } : {},
    })
    if (sequence !== loadSequence) return
    data.value = resp.data
    emit('updated', item.id, resp.data)
  } catch (e) {
    if (sequence !== loadSequence) return
    const msg = (e as Error).message || '读取失败'
    error.value = msg
    if (refresh) toast('刷新失败：' + msg, 'error')
  } finally {
    if (sequence === loadSequence) {
      loading.value = false
      refreshing.value = false
    }
  }
}

watch(() => props.item.id, () => {
  loadSequence++
  error.value = ''
  loading.value = false
  refreshing.value = false
  const cached = props.item.contentGroups as Rating | null | undefined
  if (cached && typeof cached.rating === 'number' && Array.isArray(cached.groups) && cached.groups.length
    && cached.groups.every(g => Array.isArray(g.conditions) && Array.isArray(g.improveAttributes))) {
    data.value = { ...cached, sku: cached.sku ?? props.item.sku }
  } else {
    data.value = null
    void load()
  }
}, { immediate: true })
</script>

<template>
  <div
    :class="presentation === 'popover' ? 'rating-popover' : 'overlay'"
    :style="presentation === 'popover' && position ? { top: position.top + 'px', left: position.left + 'px', '--rating-panel-max-height': `calc(100vh - ${position.top + 12}px)` } : undefined"
    @click.self="emit('close')"
    @mouseenter="emit('enter')"
    @mouseleave="emit('leave')"
    @focusin="emit('enter')"
    @focusout="emit('leave')"
    @keydown.esc.stop="emit('close')"
  >
    <section class="dialog rating-dialog" role="dialog" :aria-modal="presentation === 'dialog'" aria-label="内容评级">
      <header>
        <div class="head-text">
          <h2>内容评级</h2>
          <p class="sub" :title="item.title">{{ item.title }}</p>
        </div>
        <div class="head-actions">
          <button class="icon-btn" :disabled="refreshing || loading" title="从 Ozon 重新拉取" @click="load(true)">
            <RefreshCw :size="15" :class="{ spin: refreshing }" />
          </button>
          <button class="x" aria-label="关闭" @click="emit('close')">×</button>
        </div>
      </header>

      <div v-if="loading" class="state"><Loader2 :size="18" class="spin" /> 正在读取 Ozon 内容评级…</div>
      <div v-else-if="error" class="state err">
        {{ error }}
        <button class="btn sm" @click="load(true)">重试</button>
      </div>

      <div v-else-if="data" class="dialog-body">
        <div class="hero">
          <div class="rating-gauge">
            <svg viewBox="0 0 100 100">
              <circle class="track" cx="50" cy="50" r="42" />
              <circle
                class="bar"
                :class="gradeClass"
                cx="50"
                cy="50"
                r="42"
                :stroke-dasharray="circumference"
                :stroke-dashoffset="dashOffset"
              />
            </svg>
            <div class="ring-text">
              <strong>{{ total }}</strong>
              <span>/ 100</span>
            </div>
          </div>
          <div class="hero-meta">
            <span class="grade" :class="gradeClass">{{ grade }}</span>
            <div class="sku">Ozon SKU：{{ data.sku }}</div>
            <div class="synced">同步于 {{ data.syncedAt || '—' }}</div>
            <div class="total-line">
              加权总分 = Σ（模块得分率 × 权重）：{{ data.groups.map((g) => `${g.rating}×${g.weight}%`).join(' + ') }}
            </div>
          </div>
        </div>

        <div class="cards">
          <article v-for="group in data.groups" :key="group.key" class="card">
            <div class="card-head">
              <span class="card-name">{{ group.name }}</span>
              <span class="card-score">
                <b>{{ group.score }}</b><i>/ {{ group.weight }}</i>
              </span>
            </div>
            <div class="card-bar"><i :style="{ width: `${Math.min(100, group.rating)}%` }" /></div>
            <p class="card-hint">{{ groupHint(group) }}</p>

            <ul class="conds">
              <li v-for="cond in group.conditions" :key="cond.key" :class="{ done: cond.fulfilled }">
                <span class="tick">{{ cond.fulfilled ? '✓' : '○' }}</span>
                <span class="cond-text">{{ condText(cond) }}</span>
                <span class="cost">+{{ cond.cost }}</span>
              </li>
            </ul>

            <div v-if="group.improveAttributes.length" class="improve">
              <span class="improve-title">建议补充</span>
              <span v-for="attr in group.improveAttributes" :key="String(attr.id)" class="chip">{{ attrText(attr) }}</span>
            </div>
          </article>
        </div>

        <div v-if="suggestions.length" class="suggest">
          <div class="suggest-title"><Sparkles :size="14" /> 推荐优化项（{{ suggestions.length }}）</div>
          <ul>
            <li v-for="(s, i) in suggestions" :key="i">
              <span class="s-group">{{ s.group }}</span>
              <span class="s-text">{{ s.text }}</span>
              <span v-if="s.point" class="s-point">+{{ s.point }}</span>
            </li>
          </ul>
        </div>
      </div>

      <footer class="dialog-foot">
        <span class="foot-note">分数由 Ozon 实时计算，仅统计媒体、描述与其他属性三块</span>
        <button class="btn" @click="emit('close')">关闭</button>
        <button class="btn primary" @click="emit('optimize', item.id)">立即优化</button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.rating-popover { position: fixed; z-index: 130; width: min(760px, calc(100vw - 24px)); }
.rating-popover .rating-dialog { width: 100%; max-height: var(--rating-panel-max-height, calc(100vh - 24px)); border: 1px solid #e3e8ef; }
.overlay { position: fixed; inset: 0; background: #1f2d3d8c; z-index: 120; display: grid; place-items: center; padding: 24px; }
.dialog { width: min(760px, 96vw); max-height: 90vh; background: #fff; border-radius: 8px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 12px 40px #1f2d3d33; }
.dialog > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 16px 20px; border-bottom: 1px solid #ebeef5; }
h2 { font-size: 16px; font-weight: 700; margin: 0; color: #1f2d3d; }
.sub { margin: 4px 0 0; font-size: 12px; color: #8492a6; max-width: 520px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.head-actions { display: flex; align-items: center; gap: 6px; }
.icon-btn { display: grid; place-items: center; width: 26px; height: 26px; border: 1px solid #dcdfe6; background: #fff; border-radius: 4px; color: #5a6a7d; cursor: pointer; }
.icon-btn:hover { border-color: #1a73e8; color: #1a73e8; }
.x { border: 0; background: transparent; font-size: 22px; line-height: 1; color: #8492a6; cursor: pointer; padding: 0 2px; }
.dialog-body { padding: 18px 20px; overflow: auto; }
.state { display: flex; align-items: center; gap: 8px; padding: 40px 20px; color: #5a6a7d; font-size: 13px; }
.state.err { color: #c73535; justify-content: space-between; }
.hero { display: flex; gap: 18px; align-items: center; padding-bottom: 16px; border-bottom: 1px dashed #ebeef5; }
.rating-gauge { position: relative; width: 96px; height: 96px; flex: none; }
.rating-gauge svg { display: block; width: 100%; height: 100%; transform: rotate(-90deg); }
.rating-gauge circle { fill: none; stroke-width: 8; }
.rating-gauge .track { stroke: #eef1f6; }
.rating-gauge .bar { stroke-linecap: round; transition: stroke-dashoffset .4s ease; }
.bar.good { stroke: #16803c; } .bar.mid { stroke: #b36b00; } .bar.low { stroke: #c73535; }
.ring-text { position: absolute; inset: 0; display: grid; place-content: center; text-align: center; }
.ring-text strong { font-size: 26px; line-height: 1; color: #1f2d3d; }
.ring-text span { font-size: 11px; color: #a3aebd; }
.hero-meta { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.grade { align-self: flex-start; font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 10px; }
.grade.good { background: #e8f5ec; color: #16803c; } .grade.mid { background: #fdf3e3; color: #b36b00; } .grade.low { background: #fdeceb; color: #c73535; }
.sku, .synced { font-size: 12px; color: #8492a6; }
.total-line { font-size: 12px; color: #a3aebd; }
.cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-top: 16px; }
@media (max-width: 720px) { .cards { grid-template-columns: 1fr; } }
.card { border: 1px solid #ebeef5; border-radius: 6px; padding: 12px; display: flex; flex-direction: column; gap: 8px; }
.card-head { display: flex; align-items: baseline; justify-content: space-between; gap: 6px; }
.card-name { font-size: 13px; font-weight: 600; color: #1f2d3d; }
.card-score b { font-size: 15px; color: #1f2d3d; }
.card-score i { font-style: normal; font-size: 11px; color: #a3aebd; margin-left: 2px; }
.card-bar { height: 4px; background: #eef1f6; border-radius: 2px; overflow: hidden; }
.card-bar i { display: block; height: 100%; background: #1a73e8; border-radius: 2px; }
.card-hint { margin: 0; font-size: 11px; color: #8492a6; }
.conds { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 5px; }
.conds li { display: grid; grid-template-columns: 14px 1fr auto; gap: 4px; font-size: 11px; color: #5a6a7d; line-height: 1.35; }
.conds li .tick { color: #a3aebd; }
.conds li.done { color: #16803c; }
.conds li.done .tick { color: #16803c; }
.conds .cond-text { word-break: break-word; }
.conds .cost { color: #a3aebd; }
.improve { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; padding-top: 4px; border-top: 1px dashed #ebeef5; }
.improve-title { font-size: 11px; color: #b36b00; }
.chip { font-size: 11px; background: #fdf3e3; color: #b36b00; padding: 1px 6px; border-radius: 9px; }
.suggest { margin-top: 16px; border: 1px solid #e8eefb; background: #f7faff; border-radius: 6px; padding: 12px; }
.suggest-title { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; color: #1a73e8; }
.suggest ul { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.suggest li { display: grid; grid-template-columns: 92px 1fr auto; gap: 8px; font-size: 12px; color: #5a6a7d; }
.s-group { color: #a3aebd; font-size: 11px; }
.s-point { color: #16803c; }
.dialog-foot { display: flex; align-items: center; justify-content: flex-end; gap: 10px; padding: 14px 20px; border-top: 1px solid #ebeef5; }
.foot-note { margin-right: auto; font-size: 11px; color: #a3aebd; }
.btn { border: 1px solid #dcdfe6; background: #fff; color: #5a6a7d; border-radius: 4px; padding: 7px 12px; font-size: 13px; cursor: pointer; }
.btn:hover { border-color: #1a73e8; color: #1a73e8; }
.btn.primary { background: #1a73e8; border-color: #1a73e8; color: #fff; }
.btn.primary:hover { background: #1667cf; color: #fff; }
.btn.sm { padding: 4px 10px; font-size: 12px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
