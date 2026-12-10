<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { Loader2, Sparkles, X } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'
import AttributeCompletionDetails, { type AttributeCompletionReport } from './AttributeCompletionDetails.vue'
import AttributeGroupRating, { type AttributeGroupResult, type AttributeWriteResult } from './AttributeGroupRating.vue'

import MediaOptimizationDetails, { type MediaResults, type ScoreGroups } from './MediaOptimizationDetails.vue'

const props = defineProps<{ ids: number[]; retry?: boolean; items: { id: number; sku: string; title: string; image?: string; offerId?: string }[] }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'finished'): void }>()
// 列表刷新会清空父组件的选择；任务身份与数量以本次快照为准。
const selectedIds = [...props.ids]
const selectedItems = props.items.filter(item => selectedIds.includes(item.id)).map(item => ({ ...item }))
const STORAGE_KEY = 'geekozon.content-optimizer.active'
const OPT_GROUPS = [
  { key: '01', label: '文案与属性', options: [
    { flag: 'optimizeTitle', label: '优化商品标题（俄语）', tip: '基于真实商品信息生成俄语标题，≤200 字符', checked: true },
    { flag: 'optimizeDescription', label: '补全商品描述（俄语）', tip: '按内容评级缺口补全描述，保留商品事实', checked: true },
    { flag: 'optimizeAttributes', label: '智能补全特征属性', tip: '结合商品原始资料和 Ozon 官方字典，让 AI 找出有依据的空属性值；提交后回读验证。', checked: true },
  ] },
  { key: '02', label: '媒体内容', options: [
    { flag: 'optimizeImages', label: '优化图片（4–7 张）', tip: '生成成品图并套用水印模板打水印，追加到 8 张，不替换主图与附图。', checked: true },
    { flag: 'generateVideo', label: '生成视频', tip: '有 1 张原图即可合成 MP4；已有视频保留不改。', checked: true },
    { flag: 'optimizeRichContent', label: '生成富内容', tip: '无富内容时用同款原图和俄语卖点生成图文；已有内容不覆盖。', checked: true },
    { flag: 'completeImageSet', label: '使用 AI 补全套图（1–3 张）', tip: '使用「生图」用途的模型和同款原图补图。没有原图或已满 8 张时跳过。', checked: false },
  ] },
]
const flags = reactive<Record<string, boolean>>({ skipOptimized: !props.retry })
for (const g of OPT_GROUPS) for (const o of g.options) flags[o.flag] = o.checked
interface RetouchTemplate { id: number; name: string; isDefault?: boolean }
const retouchTemplateId = ref(0)
const templates = ref<RetouchTemplate[]>([])
const templatesError = ref(false)
let loadingTemplates = false
let loadedTemplates = false
async function loadTemplates() {
  if (loadingTemplates || loadedTemplates) return
  loadingTemplates = true
  templatesError.value = false
  try {
    const { data } = await http.get<{ list: RetouchTemplate[] }>('/api/media/watermark/templates', { params: { kind: 'watermark' } })
    templates.value = data.list ?? []
    if (!retouchTemplateId.value) {
      const preferred = templates.value.find((item) => item.isDefault) ?? templates.value[0]
      if (preferred) retouchTemplateId.value = preferred.id
    }
    loadedTemplates = true
  } catch { templatesError.value = true }
  finally { loadingTemplates = false }
}
interface ProgressItem {
  id: number; sku: string; title: string; offerId?: string; ratingBefore?: number | null; ratingAfter?: number | null
  scoreBefore?: number | null; scoreExpected?: number | null; scoreSynced?: boolean
  stage?: string; status: string; note: string; warning?: string; taskId?: string; historyId?: number; canRefresh?: boolean
  attributeGroup?: AttributeGroupResult | null; attributeCompletion?: AttributeCompletionReport | null
  media?: MediaResults | null; scoreGroups?: ScoreGroups | null
  attributes?: AttributeWriteResult | null; platformRating?: { value?: number; status?: string; message?: string } | null
}
interface Progress {
  status: string; total: number; done: number; running: number; skipped: number; failed: number
  percent?: number; previouslyOptimized?: number; partial?: number; cancelled?: number; pending_submission?: number; items: ProgressItem[]
}
interface Check { key: string; label: string; ok: boolean; required: boolean; message: string }
const starting = ref(false)
const cancelling = ref(false)
const refreshing = reactive(new Set<number>())
const attributeOnly = computed(() => flags.optimizeAttributes && OPT_GROUPS.every(group =>
  group.options.every(option => option.flag === 'optimizeAttributes' || !flags[option.flag])))
const groupId = ref('')
const progress = ref<Progress | null>(null)
const checks = ref<Check[]>([])
const startError = ref('')
const pollError = ref('')
let pollTimer: number | undefined
let polling = false
let disposed = false
let finishNotified = false
const activeStates = ['pending', 'running', 'cancelling']
const itemCount = computed(() => progress.value?.total ?? selectedIds.length)
const isRunning = computed(() => activeStates.includes(progress.value?.status ?? ''))
const interrupted = computed(() => progress.value?.items.filter(item => item.status === 'interrupted').length ?? 0)
const pendingPlatform = computed(() => progress.value?.pending_submission ?? 0)
const hasRefreshableRows = computed(() => progress.value?.items.some(item => item.canRefresh) ?? false)
const priorCount = computed(() => progress.value?.previouslyOptimized)
// 汇总条必须是"实时账"：批次跑完后已优化应等于成功数，待优化归零（启动时的历史数只作参考）。
const SETTLED = ['done', 'partial', 'skipped', 'failed', 'cancelled', 'interrupted', 'pending_submission']
const optimizedCount = computed(() => {
  const p = progress.value
  if (!p) return null
  return p.items.filter(item => ['done', 'partial', 'pending_submission'].includes(item.status)).length
})
const pendingCount = computed(() => {
  const p = progress.value
  if (!p) return null
  const settled = p.items.filter(item => SETTLED.includes(item.status)).length
  return Math.max(p.total - settled, 0)
})
const percent = computed(() => Math.min(100, Math.max(0, progress.value?.percent ?? 0)))
const submittedCount = computed(() => {
  const p = progress.value
  if (!p) return 0
  return (p.done ?? 0) + (p.partial ?? 0) + (p.pending_submission ?? 0)
})
const showDoneBanner = computed(() => !isRunning.value && submittedCount.value > 0)
const progressLabel = computed(() => {
  const status = progress.value?.status ?? ''
  if (status.startsWith('finished') && pendingPlatform.value) return '本地处理结束 · 待 Ozon 确认'
  return { running: '处理中', pending: '等待执行', cancelling: '正在取消', cancelled: '已取消', interrupted: '执行中断' }[status] ?? '处理结束'
})
const stats = computed(() => {
  const p = progress.value
  if (!p) return []
  return [
    { value: p.total, label: '总数', tone: '' }, { value: p.done, label: '成功', tone: 'ok' },
    ...(isRunning.value ? [{ value: p.running, label: '进行中', tone: 'running' }] : []),
    { value: p.partial ?? 0, label: '部分完成', tone: 'running' },
    { value: p.skipped, label: '跳过', tone: '' }, { value: p.failed, label: '失败', tone: 'err' },
    { value: pendingPlatform.value, label: '待平台确认', tone: 'running' },
    { value: p.cancelled ?? 0, label: '已取消', tone: '' },
    { value: interrupted.value, label: '已中断', tone: 'err' },
  ].filter((stat, index) => index < (isRunning.value ? 3 : 2) || stat.value > 0)
})
function attributeNote(it: ProgressItem): string | null {
  const group = it.attributeGroup
  if (!group) return null
  const before = group.before
  const after = group.after ?? group.before
  if (!before || !after) return null
  const from = Number(before.rating ?? 0)
  const to = Number(after.rating ?? from)
  if (to >= 100 || to > from) return null
  const need = Number(after.improveAtLeast ?? before.improveAtLeast ?? 0)
  const written = Number(it.attributes?.verifiedCount ?? 0)
  if (!need && !written) return null
  return `属性组本次未加分：写入 ${written} 项，Ozon 要求至少补 ${need} 项才进入下一档（当前 ${from} 分）`
}

function clearChecks() { checks.value = []; startError.value = '' }
function onOptionChange(flag: string) {
  clearChecks()
  if (flag === 'optimizeImages' && flags.optimizeImages) void loadTemplates()
}
function selectOnlyAttributes() {
  for (const group of OPT_GROUPS) for (const option of group.options) flags[option.flag] = option.flag === 'optimizeAttributes'
  clearChecks()
}
async function refreshItem(item: ProgressItem) {
  const id = item.historyId
  if (id == null || refreshing.size || polling) return
  refreshing.add(id)
  try {
    await http.post(`/api/content-optimizer/history/${id}/refresh`)
    await pollProgress()
  } catch (e) { toast('刷新失败：' + (e as Error).message, 'error') }
  finally { refreshing.delete(id) }
}
function saveActive() {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ groupId: groupId.value, total: itemCount.value })) } catch { /* 私密模式仍可跟踪当前任务 */ }
}
function clearActive() { try { sessionStorage.removeItem(STORAGE_KEY) } catch { /* 忽略存储限制 */ } }
function stopPolling() { if (pollTimer !== undefined) { window.clearTimeout(pollTimer); pollTimer = undefined } }
async function pollProgress() {
  if (disposed || !groupId.value || polling) return
  stopPolling()
  polling = true
  try {
    const resp = await http.get<Progress>(`/api/content-optimizer/batch/progress/${groupId.value}`)
    if (disposed) return
    progress.value = resp.data
    pollError.value = ''
    if (!isRunning.value) {
      clearActive()
      if (!finishNotified && !pendingPlatform.value) {
        finishNotified = true
        const p = resp.data
        const text = `处理结束：写入成功 ${p.done}，部分完成 ${p.partial ?? 0}，跳过 ${p.skipped}，失败 ${p.failed}`
          + (p.cancelled ? `，取消 ${p.cancelled}` : '')
          + (interrupted.value ? `，中断 ${interrupted.value}` : '')
        const level = p.failed || p.partial || p.status === 'interrupted' ? 'error'
          : !p.done || p.status === 'cancelled' ? 'info' : 'success'
        toast(text, level)
        emit('finished')
      }
      return
    }
    saveActive()
  } catch (e) {
    if (disposed) return
    pollError.value = '进度读取失败：' + (e as Error).message + '；正在重试。'
  } finally { polling = false }
  if (!disposed) pollTimer = window.setTimeout(pollProgress, pollError.value ? 4000 : 1500)
}
async function start() {
  if (starting.value) return
  if (!selectedIds.length) { toast('请先选择商品', 'info'); return }
  if (!Object.entries(flags).some(([k, v]) => k !== 'skipOptimized' && v)) { toast('至少勾选一项优化内容', 'info'); return }
  starting.value = true
  clearChecks()
  const body = { ids: selectedIds, flags: { ...flags, ...(flags.optimizeImages && retouchTemplateId.value ? { retouchTemplateId: retouchTemplateId.value } : {}) } }
  try {
    const preflight = await http.post<{ ready: boolean; checks: Check[] }>('/api/content-optimizer/preflight', body)
    checks.value = preflight.data.checks
    if (!preflight.data.ready) {
      startError.value = '这次没有启动任务。请处理下方标红项目，或取消勾选缺少条件的优化项。'
      return
    }
    const resp = await http.post<{ groupId: string; total: number }>('/api/content-optimizer/batch', body)
    groupId.value = resp.data.groupId
    progress.value = { status: 'running', total: resp.data.total, done: 0, running: 0, skipped: 0, failed: 0, items: selectedItems.map(item => ({ ...item, status: 'pending', note: '' })) }
    saveActive()
    void pollProgress()
  } catch (e) { startError.value = '启动失败：' + (e as Error).message } finally { starting.value = false }
}
async function cancelBatch() {
  if (!groupId.value || cancelling.value) return
  cancelling.value = true
  try { await http.post(`/api/content-optimizer/batch/cancel/${groupId.value}`); toast('已请求取消，当前商品处理后停止', 'info'); void pollProgress() }
  catch (e) { toast('取消失败：' + (e as Error).message, 'error') } finally { cancelling.value = false }
}
function stopTracking() { clearActive(); emit('close') }
const STATUS_META: Record<string, { label: string; cls: string }> = {
  pending: { label: '等待中', cls: 'muted' }, running: { label: '进行中', cls: 'running' },
  done: { label: '已成功', cls: 'ok' }, partial: { label: '部分完成', cls: 'warn' },
  skipped: { label: '已跳过', cls: 'muted' }, failed: { label: '失败', cls: 'err' },
  cancelled: { label: '已取消', cls: 'muted' }, interrupted: { label: '已中断', cls: 'err' },
  pending_submission: { label: '待平台确认', cls: 'warn' },
}
function resetToOptions() {
  stopPolling()
  progress.value = null
  groupId.value = ''
  finishNotified = false
  pollError.value = ''
  clearActive()
}
onMounted(async () => {
  if (flags.optimizeImages) void loadTemplates()
  // A row retry has an explicit target; keep any stored task untouched until a new task starts.
  if (props.retry) return
  let saved: { groupId?: string; total?: number } | null = null
  try { saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || 'null') } catch { saved = null }
  if (!saved?.groupId) return
  // 只有仍在执行的批次才续接进度；已结束的批次一律回到勾选页，避免一开窗就显示上次结果。
  try {
    const resp = await http.get<Progress>(`/api/content-optimizer/batch/progress/${saved.groupId}`)
    if (disposed) return
    if (['running', 'cancelling', 'pending'].includes(resp.data.status)) {
      groupId.value = saved.groupId
      progress.value = resp.data
      void pollProgress()
      return
    }
    clearActive()
  } catch { clearActive() }
})
onBeforeUnmount(() => { disposed = true; stopPolling() })
</script>

<template>
  <div class="opt-mask" @click.self="!starting && !isRunning && emit('close')">
    <section class="opt-dialog" :class="{ 'has-progress': progress }" role="dialog" aria-modal="true" :aria-label="retry ? '重新提交优化' : '批量优化评分'">
      <header class="opt-head">
        <div class="head-icon" aria-hidden="true"><Sparkles :size="17" /></div>
        <div class="head-copy"><h2>{{ retry ? '重新提交优化' : '批量优化评分' }}</h2>
          <p>{{ retry ? `仅重新优化 ${selectedItems[0]?.offerId || selectedItems[0]?.sku || ''}` : 'AI 补全文案、属性与媒体内容' }}</p>
        </div>
        <span class="quota">{{ progress ? 'ERP · 内容优化' : `已选 ${itemCount} 个商品` }}</span>
        <button v-if="!progress" class="x" :disabled="starting" aria-label="关闭优化窗口" @click="emit('close')"><X :size="16" /></button>
      </header>
      <div class="body" :class="{ 'progress-body': progress }">
        <template v-if="!progress">
          <div class="attribute-mode"><button type="button" class="btn" :class="{ chosen: attributeOnly }" :aria-pressed="attributeOnly" :disabled="starting" @click="selectOnlyAttributes">仅优化属性</button><span>只补空属性，不改文案、图片、视频和富内容。</span></div>
          <div v-for="g in OPT_GROUPS" :key="g.key" class="opt-group">
            <div class="group-label">{{ g.key }} {{ g.label }}</div>
            <div class="opt-grid">
              <label v-for="o in g.options" :key="o.flag" class="opt-row" :title="o.tip">
                <input v-model="flags[o.flag]" :disabled="starting" type="checkbox" @change="onOptionChange(o.flag)" />
                <span>{{ o.label }}<small>{{ o.tip }}</small></span>
              </label>
            </div>
            <div v-if="g.key === '02'" class="retouch-template" :class="{ muted: !flags.optimizeImages }">
              <label for="batch-retouch-template">水印模板</label>
              <select id="batch-retouch-template" v-model="retouchTemplateId" :disabled="starting" @change="clearChecks">
                <option :value="0">不加水印（仍裁切放大）</option>
                <option v-for="item in templates" :key="item.id" :value="item.id">{{ item.name }}</option>
              </select>
              <button v-if="templatesError" type="button" class="retry" @click="loadTemplates">重读模板</button>
              <a class="manage" href="/watermark-templates" target="_blank" rel="noopener">管理模板</a>
              <p class="watermark-tip">选「不加水印」只是不叠水印，图片仍会裁切放大成成品图；完全不动图请在 02 里取消勾选「优化图片」。</p>
            </div>
          </div>
          <div class="opt-group">
            <div class="group-label">03 执行策略</div>
            <label class="opt-row"><input v-model="flags.skipOptimized" :disabled="starting" type="checkbox" @change="clearChecks" /><span>跳过已有成功优化记录的商品（仍检查空属性）</span></label>
          </div>
          <p class="hint">按勾选项和实际缺口处理。属性、图片、视频、富内容分别显示回写结果；分数以同一 SKU 的 Ozon 回读为准。</p>
          <p v-if="startError" class="hint error" role="alert">{{ startError }}</p>
          <div v-if="checks.length" class="checks">
            <div v-for="check in checks" :key="check.key" :class="{ error: !check.ok && check.required, advisory: !check.ok && !check.required }"><b>{{ check.ok ? '✓' : check.required ? '缺少依赖 ·' : '提示 ·' }} {{ check.label }}</b><span>{{ check.message }}</span></div>
          </div>
        </template>
        <template v-else>
          <div v-if="showDoneBanner" class="done-banner" role="status">
            <span class="done-icon" aria-hidden="true">✓</span>
            <div><b>全部处理完成</b><p>已提交优化 {{ submittedCount }} 个商品，约 5 分钟后同步官方内容评级（列表展示「预计」分值至同步完成）</p></div>
          </div>
          <div class="selection-summary">
            <div><b>{{ itemCount }}</b><span>已选商品</span></div>
            <div :title="`本批已完成的商品数（启动前已有优化记录 ${priorCount ?? '—'} 个）`"><b>{{ optimizedCount ?? '—' }}</b><span>已优化</span></div>
            <div title="仍在排队或执行中的商品，全部结束后归零"><b>{{ pendingCount ?? '—' }}</b><span>待优化</span></div>
          </div>
          <div class="progress-card">
            <div class="progress-line"><span>批量处理进度</span><span>{{ progressLabel }}</span></div>
            <div class="progress-bar" role="progressbar" aria-label="批量处理进度" :aria-valuenow="percent" aria-valuemin="0" aria-valuemax="100"><span :style="{ width: `${percent}%` }"></span></div>
            <div class="pct">{{ percent }}%</div>
          </div>
          <div class="stats">
            <div v-for="stat in stats" :key="stat.label" class="stat" :class="stat.tone"><b>{{ stat.value }}</b><span>{{ stat.label }}</span></div>
          </div>
          <p v-if="pollError" class="hint error" role="alert">{{ pollError }}<button class="retry" @click="pollProgress">立即重试</button></p>
          <div class="item-list">
            <table class="result-table" aria-label="商品优化进度">
              <colgroup><col class="offer-col" /><col class="title-col" /><col class="score-col" /><col class="status-col" /><col /></colgroup>
              <thead><tr><th scope="col">货号</th><th scope="col">商品</th><th scope="col" class="score">Ozon 总分</th><th scope="col" class="row-status">状态</th><th scope="col">说明</th></tr></thead>
              <tbody>
                <template v-for="it in progress.items" :key="it.id">
                <tr :data-stage="it.stage">
                  <td class="sku" :title="it.sku ? `SKU: ${it.sku}` : ''">{{ it.offerId || '—' }}</td>
                  <td><span class="ititle" :title="it.title">{{ it.title || '—' }}</span></td>
                  <td class="score">{{ it.ratingBefore ?? it.scoreBefore ?? '—' }}<template v-if="(it.ratingAfter ?? it.platformRating?.value) != null"> → {{ it.ratingAfter ?? it.platformRating?.value }}</template><template v-else-if="it.scoreExpected != null"> → <em class="expect" title="约 5 分钟后同步官方内容评级">预计 {{ it.scoreExpected }}</em></template></td>
                  <td class="row-status"><span class="badge" :class="STATUS_META[it.status]?.cls"><Loader2 v-if="it.status === 'running'" :size="11" class="spin" />{{ it.status === 'done' && it.attributes?.verifiedCount ? '写入已确认' : STATUS_META[it.status]?.label || it.status }}</span></td>
                  <td class="inote">
                    <div>{{ it.note || '等待执行…' }}</div>
                    <div v-if="it.warning && it.warning !== it.note" class="item-warning">{{ it.warning }}</div>
                    <div v-if="it.attributes?.verifiedCount != null" class="task-id">属性补 {{ it.attributes.verifiedCount }} 项（Ozon 回读确认）</div>
                    <AttributeGroupRating v-if="it.attributeGroup" :result="it.attributeGroup" />
                    <MediaOptimizationDetails :media="it.media" :scores="it.scoreGroups" />
                    <div v-if="it.platformRating?.status === 'unchanged'" class="task-id">Ozon 总分当前未变</div>
                    <div v-if="it.attributes?.message" class="task-id">{{ it.attributes.message }}</div>
                    <div v-if="attributeNote(it)" class="item-warning">{{ attributeNote(it) }}</div>
                    <div v-if="it.taskId" class="task-id">Ozon 任务号：{{ it.taskId }}</div>
                    <button v-if="it.canRefresh && it.historyId != null" type="button" class="retry row-refresh" :disabled="refreshing.size > 0" @click="refreshItem(it)">
                      {{ refreshing.has(it.historyId) ? '刷新中…' : '刷新 Ozon 结果' }}
                    </button>
                  </td>
                </tr>
                <tr v-if="it.attributeCompletion" class="details-row">
                  <td colspan="5">
                    <AttributeCompletionDetails :report="it.attributeCompletion" :history-id="it.historyId"
                      :verified-ids="it.attributes?.verifiedIds" :preserved-ids="it.attributes?.preservedIds" />
                  </td>
                </tr>
                </template>
                <tr v-if="!progress.items.length"><td colspan="5" class="empty">正在读取批次商品…</td></tr>
              </tbody>
            </table>
          </div>
          <p v-if="!isRunning && pendingPlatform" class="hint advisory">待确认项尚未计为成功，可在该行或在优化历史刷新 Ozon 结果。</p>
        </template>
      </div>
      <footer class="foot">
        <template v-if="!progress"><button class="btn" :disabled="starting" @click="emit('close')">取消</button><button class="btn primary" :disabled="starting" @click="start"><Loader2 v-if="starting" :size="13" class="spin" />{{ starting ? '检查并启动中…' : '开始优化' }}</button></template>
        <template v-else-if="isRunning">
          <div class="secondary-actions"><button class="subtle" @click="emit('close')">收起窗口</button><button class="subtle" :disabled="cancelling || progress.status === 'cancelling'" @click="cancelBatch">{{ cancelling || progress.status === 'cancelling' ? '正在取消…' : '取消任务' }}</button></div>
          <span class="foot-note">后台执行，收起后可继续查看</span><button class="btn primary running-btn" disabled><Loader2 :size="13" class="spin" /> 优化进行中…</button>
        </template>
        <template v-else-if="hasRefreshableRows">
          <button class="subtle" title="结果仍保存在优化历史" @click="stopTracking">结束跟踪</button>
          <span class="foot-note">收起后可从「查看优化任务」返回</span>
          <button class="btn primary" @click="emit('close')">收起窗口</button>
        </template>
        <template v-else>
          <button class="subtle" title="回到勾选页重新选择优化内容" @click="resetToOptions">再优化一次</button>
          <span class="foot-note" :title="groupId">{{ pendingPlatform ? '本地处理结束，部分结果待 Ozon 确认' : '批量处理完成' }}</span>
          <button class="btn primary" @click="emit('close')">完 成</button>
        </template>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.attribute-mode{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;border:1px solid #dce6f4;border-radius:8px;background:#f7faff;padding:8px 10px;margin-bottom:13px;color:#536785;font-size:12px}
.attribute-mode .chosen{border-color:#2464ff;color:#184ace;background:#eaf0ff}
.row-refresh{margin-top:6px}
.details-row td{background:#fbfdff}
.opt-mask{position:fixed;inset:0;background:#0f172a66;display:flex;align-items:center;justify-content:center;z-index:200;padding:12px}
.opt-dialog{width:min(756px,100%);max-height:calc(100dvh - 24px);overflow:hidden;background:#fff;border-radius:11px;display:flex;flex-direction:column;color:#10192b;font-size:13px;box-shadow:0 12px 36px #13223a1c}
.opt-head{display:flex;align-items:flex-start;gap:12px;padding:18px 22px 16px;border-bottom:1px solid #e7edf6;flex-shrink:0;min-height:70px}
.head-icon{color:#2464ff;background:#e3edff;border-radius:9px;display:grid;place-items:center;width:36px;height:36px;flex:none}
.head-copy{flex:1;min-width:0}.head-copy h2{font-size:15px;font-weight:750;margin:0 0 2px;line-height:19px}.head-copy p{font-size:11px;color:#8b9bb3;margin:0;line-height:14px}
.quota{border:1px solid #e2e9f3;border-radius:7px;background:#f6f8fc;padding:5px 10px;color:#536785;font-size:11px;white-space:nowrap;margin-top:1px}
.x{border:0;background:none;color:#899ab2;cursor:pointer;padding:5px;display:grid;place-items:center}
.body{padding:16px 22px;overflow:auto;min-height:0}.progress-body{background:#f5f8fa;padding:17px 22px 8px}
.retouch-template.muted{opacity:.55}.retouch-template{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:4px 0 8px 22px;color:#43516a;font-size:12px}.retouch-template select{padding:5px 7px;border:1px solid #ced7e3;border-radius:6px;background:white}.retouch-template .manage{color:#2464ff;font-size:12px;text-decoration:none}.retouch-template .watermark-tip{flex-basis:100%;margin:2px 0 0;color:#7385a0;font-size:11px;line-height:1.5}.opt-group{margin-bottom:14px}.group-label{font-weight:650;color:#273650;margin-bottom:6px}.opt-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 20px}.opt-grid .opt-row{min-width:0}.opt-row{display:flex;align-items:center;gap:8px;padding:6px 0;cursor:pointer;font-size:14px}.opt-row input{accent-color:#2464ff}.opt-row small{display:block;color:#7385a0;font-size:12px;margin-top:2px}
.selection-summary{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border:1px solid #e1e9f3;background:#fff;border-radius:9px;overflow:hidden;text-align:center;height:61px;margin-bottom:14px}
.done-banner{display:flex;align-items:flex-start;gap:10px;padding:10px 13px;margin-bottom:12px;border:1px solid #b7e2c6;border-radius:9px;background:#eef9f1;color:#1f6b3d}
.done-banner .done-icon{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;margin-top:1px;border-radius:50%;background:#2f9e5d;color:#fff;font-size:12px;line-height:1;flex:none}
.done-banner b{display:block;font-size:13px;line-height:18px}
.done-banner p{margin:2px 0 0;font-size:12px;line-height:17px;color:#337a4f}
.result-table .score .expect{font-style:normal;color:#8a5308;font-weight:700}
.selection-summary>div{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px}.selection-summary>div+div{border-left:1px solid #e1e9f3}.selection-summary b{font-size:21px;line-height:24px}.selection-summary>div:nth-child(2) b{color:#637993}.selection-summary>div:last-child b{color:#245fff}.selection-summary span,.stat span{font-size:11px;color:#8599b7;line-height:16px}
.progress-card{padding:12px 14px 10px;border:1px solid #e1e9f3;background:#fff;border-radius:9px;margin-bottom:14px;min-height:74px}.progress-line{display:flex;justify-content:space-between;color:#344766;font-size:12px;margin-bottom:7px}.progress-line span:last-child{color:#7286a7}.progress-bar{height:5px;background:#e6edf6;border-radius:8px;overflow:hidden}.progress-bar span{display:block;background:#235fff;height:100%;border-radius:8px;transition:width .22s ease}.pct{color:#2464ff;text-align:right;font-size:11px;margin-top:4px;line-height:15px}
.stats{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:11px}.stat{min-width:64px;padding:6px 9px;min-height:57px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;border:1px solid #e1e9f3;border-radius:9px;background:#fff}.stat b{font-size:17px;line-height:21px}.ok{color:#008d63}.running,.warn{color:#c27100}.err{color:#be3434}.muted{color:#6f819a}
.item-list{max-height:310px;overflow:auto;border:1px solid #e1e9f3;border-radius:8px;background:#fff}.result-table{width:100%;min-width:535px;table-layout:fixed;border-collapse:collapse;font-size:12px;text-align:left}.offer-col{width:23%}.title-col{width:23%}.score-col{width:17%}.status-col{width:10%}.result-table th,.result-table td{padding:7px 8px;border-bottom:1px solid #e5edf7;vertical-align:top}.result-table th{position:sticky;top:0;background:#edf3f9;font-size:13px;white-space:nowrap}.result-table tr:last-child td{border-bottom:0}.result-table .score,.result-table .row-status{text-align:center}.result-table .score{font-weight:700}.sku,.ititle{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.sku{display:table-cell}.badge{display:inline-flex;align-items:center;gap:3px;border-radius:999px;padding:1px 6px;background:#f3f6fa;font-size:11px;white-space:nowrap}.badge.ok{background:#e7f9f1}.badge.running,.badge.warn{background:#fff5df}.badge.err{background:#fff0ee}.inote{line-height:17px;white-space:pre-wrap;overflow-wrap:anywhere;color:#263951}.task-id{font-size:11px;color:#8293a9;margin-top:3px}.empty{text-align:center;color:#8293a9}
.foot{flex-shrink:0;min-height:60px;padding:12px 22px 14px;border-top:1px solid #e7edf6;display:flex;align-items:center;justify-content:flex-end;gap:12px}.foot-note{font-size:11px;color:#8195b4}.secondary-actions{margin-right:auto;display:flex;gap:10px}.btn,.subtle,.retry{font-family:inherit;cursor:pointer}.subtle,.retry{padding:4px 0;border:0;background:transparent;color:#627ba0;font-size:11px}.subtle:disabled{cursor:default;opacity:.65}.retry{margin-left:8px;color:#2464ff}.btn{min-height:32px;padding:5px 15px;border:1px solid #dce5f4;border-radius:8px;background:white;font-size:13px;font-weight:650;display:inline-flex;align-items:center;justify-content:center;gap:5px;white-space:nowrap}.btn.primary{background:#2464ff;border-color:#2464ff;color:white;min-width:104px}.btn:disabled{opacity:.65;cursor:default}.btn.running-btn{min-width:136px}
.hint{font-size:12px;color:#7587a1;margin:8px 0 0}.hint.error,.checks .error{color:#c42b2b}.hint.advisory,.checks .advisory,.item-warning{color:#a56810}.checks{margin-top:12px;padding:10px;background:#f7f9fc;border:1px solid #e4e8ee;border-radius:6px;font-size:12px}.checks>div{padding:4px 0}.checks span{display:block;margin-top:2px}.spin{animation:spin 1s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:600px){.opt-head,.body,.foot{padding-left:12px;padding-right:12px}.quota{display:none}.foot-note{display:none}.secondary-actions{gap:8px}}
@media(prefers-reduced-motion:reduce){.spin{animation:none}.progress-bar span{transition:none}}
</style>
