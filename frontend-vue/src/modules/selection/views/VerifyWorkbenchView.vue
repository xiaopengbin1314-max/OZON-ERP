<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ChevronLeft, ChevronRight, ExternalLink, Pencil, Save, X } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

type Amount = string | null
interface Dimensions { length_mm?: Amount; width_mm?: Amount; height_mm?: Amount; weight_g?: Amount }
interface Source {
  id: string; source_key: string; offer_id: string; spec_name: string; title: string
  image_url: string; url: string; price_cny: Amount; verify_status: string; verification_origin: string
}
interface Row {
  id: string; title: string; competitor_sku: string; category: string; product_url: string; image_url: string
  current_price_rub: Amount; follow_min_price_rub: Amount; purchase_price_cny: Amount
  domestic_freight_cny: Amount; suggested_price_rub: Amount; profit_cny: Amount; profit_rate: Amount
  commission_rate: Amount; cny_to_rub: Amount; label_fee_cny: Amount; ad_fee_rate: Amount
  other_fee_rate: Amount; target_profit_rate: Amount; target_profit_cny: Amount
  freight_cny: Amount; last_mile_fee_cny: Amount; commission_fee_cny: Amount; ad_fee_cny: Amount
  other_fee_cny: Amount; follow_seller_count: number | null
  competitor_dimensions: Dimensions; supplier_package: Dimensions
  selected_source: Source | null; inquiry_status: string; reply_status: string; version: number; sources: Source[]
}
// 计算参数：与 BCS 一致以“文字 + 铅笔”展示，点击后才变成输入框。
const PARAMS: { key: keyof Row & string; label: string; suffix: string; rate: boolean }[] = [
  { key: 'domestic_freight_cny', label: '国内运费', suffix: '¥', rate: false },
  { key: 'label_fee_cny', label: '贴单费', suffix: '¥', rate: false },
  { key: 'ad_fee_rate', label: '广告费率', suffix: '%', rate: true },
  { key: 'other_fee_rate', label: '其他占比', suffix: '%', rate: true },
  { key: 'target_profit_rate', label: '目标利润率', suffix: '%', rate: true },
  { key: 'target_profit_cny', label: '目标利润值', suffix: '¥', rate: false },
  { key: 'cny_to_rub', label: '汇率', suffix: '', rate: false },
]
const route = useRoute()
const router = useRouter()
const pageSize = 20
const rows = ref<Row[]>([])
const total = ref(0)
const page = ref(1)
const index = ref(0)
const loading = ref(false)
const saving = ref(false)
const statuses = reactive<Record<string, 'unconfirmed' | 'confirmed' | 'mismatch'>>({})
const editField = ref<string | null>(null)
const editValue = ref('')
const showSources = ref(false)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const current = computed<Row | null>(() => rows.value[index.value] ?? null)
const currentStatus = computed(() => current.value ? (statuses[current.value.id] ?? normalize(current.value.selected_source?.verify_status)) : 'unconfirmed')
const visited = computed(() => Object.keys(statuses).length)
const labels: Record<string, string> = { unconfirmed: '未确认', confirmed: '已确认', mismatch: '不匹配' }
const position = computed(() => total.value ? index.value + 1 + (page.value - 1) * pageSize : 0)

function normalize(value?: string): 'unconfirmed' | 'confirmed' | 'mismatch' {
  return value === 'confirmed' || value === 'mismatch' ? value : 'unconfirmed'
}
function money(value: Amount | undefined) {
  return value == null ? '—' : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}
// 带 ¥ 前缀：空值只显示“—”，避免出现 “¥—”。
function yuan(value: Amount | undefined) {
  return value == null ? '—' : `¥${money(value)}`
}
function yuanCny(value: Amount | undefined, rate: Amount | undefined) {
  const r = Number(rate)
  return value == null || !Number.isFinite(r) || r <= 0 ? '—' : `¥${money(String(Number(value) / r))}`
}
function percent(value: Amount | undefined) { return value == null ? '—' : `${(Number(value) * 100).toFixed(2)}%` }
// BCS 尺寸写法：长x宽x高 cm（mm÷10）与重量 kg（g÷1000）。
function dimsCm(value: Dimensions) {
  const parts = [value.length_mm, value.width_mm, value.height_mm].map(Number)
  return parts.every(v => Number.isFinite(v) && v > 0) ? `${parts.map(v => Math.round(v / 10)).join('x')} cm` : '—'
}
function kg(value: Dimensions) {
  const weight = Number(value.weight_g)
  return Number.isFinite(weight) && weight > 0 ? `${(weight / 1000).toFixed(2)}kg` : '—'
}
function totalCost(row: Row) {
  const parts = [row.purchase_price_cny, row.freight_cny, row.domestic_freight_cny, row.label_fee_cny,
    row.last_mile_fee_cny, row.commission_fee_cny, row.ad_fee_cny, row.other_fee_cny]
  if (parts.every(v => v == null)) return null
  return String(parts.reduce((sum, v) => sum + (v == null ? 0 : Number(v)), 0))
}
function salePriceCny(row: Row) {
  const rate = Number(row.cny_to_rub)
  return row.suggested_price_rub == null || !Number.isFinite(rate) || rate <= 0
    ? '' : (Number(row.suggested_price_rub) / rate).toFixed(2)
}
// 计算参数展示：空值只显示“—”，不带单位后缀。
function paramText(value: Amount, rate: boolean, suffix: string) {
  if (value == null) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return `${(rate ? number * 100 : number).toFixed(2)}${suffix}`
}

async function load() {
  loading.value = true
  editField.value = null
  try {
    const ids = String(route.query.ids ?? '').split(',').filter(Boolean)
    let response
    if (ids.length) {
      response = await http.post<{ rows: Row[]; total: number }>('/api/selection/assets/by-ids', { ids })
    } else {
      const params: Record<string, string | number> = { page: page.value, pageSize }
      for (const key of ['task_id', 'verify_status', 'keyword'] as const) {
        if (route.query[key]) params[key] = String(route.query[key])
      }
      response = await http.get<{ rows: Row[]; total: number }>('/api/selection/verify/workbench', { params })
    }
    rows.value = response.data.rows
    total.value = response.data.total
    index.value = Math.min(index.value, Math.max(0, rows.value.length - 1))
  } catch (e) { toast((e as Error).message, 'error'); rows.value = [] }
  finally { loading.value = false }
}

function setStatus(status: 'confirmed' | 'mismatch') {
  if (!current.value) return
  statuses[current.value.id] = status
  // 与 BCS 一致：给出结论后自动跳下一条，便于连续核验。
  if (index.value < rows.value.length - 1) index.value += 1
}
function move(step: number) {
  const target = index.value + step
  if (target < 0) {
    if (page.value > 1) { page.value -= 1; void load().then(() => { index.value = rows.value.length - 1 }) }
    return
  }
  if (target >= rows.value.length) {
    if (page.value < pageCount.value) { page.value += 1; void load().then(() => { index.value = 0 }) }
    return
  }
  index.value = target
}
function onKey(event: KeyboardEvent) {
  const tag = (event.target as HTMLElement)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  if (event.key === 'ArrowLeft') { event.preventDefault(); move(-1) }
  if (event.key === 'ArrowRight') { event.preventDefault(); move(1) }
  if (event.key === 'c' || event.key === 'C') setStatus('confirmed')
  if (event.key === 'x' || event.key === 'X') setStatus('mismatch')
}

// 批量保存：只提交翻到过（改过状态）的条目，未提交的保持原状。
async function saveAll() {
  const items = Object.entries(statuses)
    .map(([assetId, status]) => {
      const row = rows.value.find(r => r.id === assetId)
      return row?.selected_source ? { asset_id: assetId, status, source_id: row.selected_source.id, version: row.version } : null
    })
    .filter(Boolean)
  if (!items.length) { toast('还没有改动需要保存', 'info'); return }
  saving.value = true
  try {
    const response = await http.post<{ results: { status: string }[] }>('/api/selection/verify/batch', { items })
    const ok = response.data.results.filter(item => item.status === 'ok').length
    const conflict = response.data.results.filter(item => item.status === 'conflict').length
    toast(`已保存 ${ok} 条${conflict ? `，${conflict} 条资料已更新` : ''}`, conflict ? 'info' : 'success')
    if (String(route.query.ids ?? '')) router.push('/selection')
    else { Object.keys(statuses).forEach(key => delete statuses[key]); await load() }
  } catch (e) { toast((e as Error).message, 'error') }
  finally { saving.value = false }
}

// 行内编辑：展示为文字 + 铅笔，点击进入编辑，失焦或回车提交。
function beginEdit(key: string, value: Amount, rate = false) {
  editField.value = key
  editValue.value = value == null ? '' : (rate ? String(Number(value) * 100) : String(Number(Number(value).toFixed(6))))
}
function commitEdit() {
  if (!current.value || editField.value == null) return
  const key = editField.value
  const raw = editValue.value
  editField.value = null
  if (raw === '') return
  const config = PARAMS.find(item => item.key === key)
  const isRate = key === 'sale_price_cny' ? false : Boolean(config?.rate)
  let value = Number(raw)
  if (!Number.isFinite(value)) return
  const body: Record<string, string | number> = { version: current.value.version }
  if (key === 'sale_price_cny') {
    const rate = Number(current.value.cny_to_rub)
    if (!Number.isFinite(rate) || rate <= 0) return
    body.sale_price_rub = String(value * rate)
  } else {
    body[key] = isRate ? String(value / 100) : String(value)
  }
  void http.post<Row>(`/api/selection/assets/${current.value.id}/fields`, body)
    .then(() => { toast('已保存并重算', 'success'); return load() })
    .catch(e => toast((e as Error).message, 'error'))
}
function useSource(source: Source) {
  if (!current.value) return
  void http.post<Row>(`/api/selection/assets/${current.value.id}/source`, { source_key: source.source_key })
    .then(() => { showSources.value = false; toast('已切换货源并重算', 'success'); return load() })
    .catch(e => toast((e as Error).message, 'error'))
}
// 删除商品：与 BCS 一致，仅删本地记录，不影响采集器与 Ozon。
async function removeCurrent() {
  if (!current.value) return
  const row = current.value
  if (!window.confirm(`确定删除 SKU「${row.competitor_sku}」？删除后本地不再保留，已上传到采集器的数据不受影响。`)) return
  saving.value = true
  try {
    await http.post('/api/selection/assets/delete', { ids: [row.id] })
    toast('已删除', 'success')
    if (rows.value.length <= 1 && page.value > 1) page.value -= 1
    await load()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { saving.value = false }
}
// 上架至 Ozon：走发布模块，先跳转上架记录，避免重复实现发布逻辑。
function listingHandled() {
  toast('上架由发布模块处理，已跳转上架记录', 'info')
  router.push('/publish')
}
function back() { router.push('/selection') }

onMounted(() => { void load(); window.addEventListener('keydown', onKey) })
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <section class="verify-page">
    <header class="bar">
      <div class="bar-left">
        <h1>核验货源</h1>
        <span v-if="current" class="status-tag" :class="currentStatus">{{ labels[currentStatus] }}</span>
        <span class="count">{{ position }} / {{ total }}</span>
        <span class="muted">本页 {{ rows.length }} 条 · 已改 {{ visited }} 条</span>
      </div>
      <div class="bar-right">
        <button class="button" @click="back">返回列表</button>
        <button class="button primary" :disabled="saving || !rows.length" @click="saveAll"><Save :size="15" />保存核验</button>
      </div>
    </header>

    <div v-if="!current" class="empty">{{ loading ? '正在加载…' : '没有可核验的商品，请返回列表勾选或调整筛选条件。' }}</div>

    <template v-else>
      <div class="compare">
        <button class="arrow left" :disabled="page === 1 && index === 0" aria-label="上一条" @click="move(-1)"><ChevronLeft :size="20" /></button>

        <article class="card">
          <div class="card-head"><span class="brand ozon">OZON</span><span class="card-title">Ozon 商品</span></div>
          <div class="card-body">
            <div class="photo"><img v-if="current.image_url" :src="current.image_url" alt="竞品" referrerpolicy="no-referrer" /><span v-else>暂无图片</span></div>
            <div class="meta">
              <a :href="current.product_url" target="_blank" rel="noopener noreferrer" class="title">{{ current.title }}</a>
              <p>类目 {{ current.category || '—' }}</p>
              <p>SKU {{ current.competitor_sku }}</p>
              <p class="dims"><span>{{ dimsCm(current.competitor_dimensions) }}</span><span>{{ kg(current.competitor_dimensions) }}</span></p>
            </div>
          </div>
        </article>

        <article class="card">
          <div class="card-head">
            <span class="brand ali">1688</span><span class="card-title">1688 货源</span>
            <button class="ghost" @click="showSources = true">其他货源</button>
          </div>
          <div class="card-body">
            <div class="photo"><img v-if="current.selected_source?.image_url" :src="current.selected_source.image_url" alt="货源" referrerpolicy="no-referrer" /><span v-else>暂无图片</span></div>
            <div class="meta">
              <template v-if="current.selected_source">
                <a :href="current.selected_source.url" target="_blank" rel="noopener noreferrer" class="title">{{ current.selected_source.title || current.selected_source.offer_id }}</a>
                <p v-if="current.selected_source.spec_name" class="spec">规格 {{ current.selected_source.spec_name }}</p>
                <p class="price">{{ yuan(current.selected_source.price_cny) }}</p>
              </template>
              <span v-else class="muted">未匹配货源</span>
            </div>
          </div>
        </article>

        <button class="arrow right" :disabled="page === pageCount && index === rows.length - 1" aria-label="下一条" @click="move(1)"><ChevronRight :size="20" /></button>
      </div>

      <div class="panels">
        <article class="card">
          <div class="card-title">定价分析</div>
          <div class="kpi-row">
            <div class="kpi">
              <label>预设售价</label>
              <div class="value">
                <template v-if="editField === 'sale_price_cny'">
                  <input v-model="editValue" type="number" step="0.01" autofocus @blur="commitEdit" @keyup.enter="commitEdit" />
                </template>
                <template v-else>
                  <b class="blue">{{ yuanCny(current.suggested_price_rub, current.cny_to_rub) }}</b>
                  <button class="pencil" aria-label="编辑预设售价" @click="beginEdit('sale_price_cny', salePriceCny(current))"><Pencil :size="13" /></button>
                </template>
              </div>
              <small>{{ money(current.suggested_price_rub) }} ₽</small>
            </div>
            <div class="kpi">
              <label>Ozon 原售价</label>
              <div class="value"><b>{{ yuanCny(current.current_price_rub, current.cny_to_rub) }}</b></div>
              <small>{{ money(current.current_price_rub) }} ₽</small>
            </div>
            <div class="kpi profit">
              <label>预估利润</label>
              <div class="value"><b :class="{ negative: current.profit_cny != null && Number(current.profit_cny) < 0 }">{{ yuan(current.profit_cny) }}</b></div>
              <small>利润率 {{ percent(current.profit_rate) }}</small>
            </div>
          </div>
          <div class="sub">成本明细</div>
          <dl class="detail">
            <div><dt>货源价格</dt><dd>{{ yuan(current.purchase_price_cny) }}</dd></div>
            <div><dt>平台佣金</dt><dd>{{ yuan(current.commission_fee_cny) }}</dd></div>
            <div><dt>跨境物流</dt><dd>{{ yuan(current.freight_cny) }}</dd></div>
            <div><dt>国内运费</dt><dd>{{ yuan(current.domestic_freight_cny) }}</dd></div>
            <div><dt>贴单费</dt><dd>{{ yuan(current.label_fee_cny) }}</dd></div>
            <div><dt>尾程费</dt><dd>{{ yuan(current.last_mile_fee_cny) }}</dd></div>
            <div><dt>广告费</dt><dd>{{ yuan(current.ad_fee_cny) }}</dd></div>
            <div><dt>其他费用</dt><dd>{{ yuan(current.other_fee_cny) }}</dd></div>
            <div class="total"><dt>总成本</dt><dd>{{ yuan(totalCost(current)) }}</dd></div>
          </dl>
        </article>

        <article class="card">
          <div class="card-title">跟卖数据</div>
          <div class="kpi-row two">
            <div class="kpi">
              <label>跟卖最低价</label>
              <div class="value"><b>{{ yuanCny(current.follow_min_price_rub, current.cny_to_rub) }}</b></div>
              <small>{{ money(current.follow_min_price_rub) }} ₽</small>
            </div>
            <div class="kpi">
              <label>跟卖数量</label>
              <div class="value"><b>{{ current.follow_seller_count ?? 0 }}</b></div>
              <small>家</small>
            </div>
          </div>
          <div class="sub">计算参数</div>
          <div class="params">
            <div v-for="item in PARAMS" :key="item.key" class="param">
              <span class="param-label">{{ item.label }}</span>
              <template v-if="editField === item.key">
                <input v-model="editValue" type="number" step="0.01" autofocus @blur="commitEdit" @keyup.enter="commitEdit" />
              </template>
              <template v-else>
                <button class="param-value" @click="beginEdit(item.key, (current as unknown as Record<string, Amount>)[item.key], item.rate)">
                  <span>{{ paramText((current as unknown as Record<string, Amount>)[item.key], item.rate, item.suffix) }}</span>
                  <Pencil :size="12" class="pencil-icon" />
                </button>
              </template>
            </div>
            <div class="param ro"><span class="param-label">平台佣金</span><output>{{ percent(current.commission_rate) }}</output></div>
          </div>
        </article>
      </div>

      <footer class="foot">
        <p class="hint">点保存才会生效；未翻到的条目保持原状。快捷键：← → 翻页、C 确认、X 不匹配。</p>
        <div class="foot-actions">
          <button class="act" :disabled="!current" @click="setStatus('confirmed')">确认货源</button>
          <button class="act" :disabled="!current" @click="setStatus('mismatch')">标记不匹配</button>
          <button class="act danger" :disabled="!current || saving" @click="removeCurrent">删除商品</button>
          <button class="act" :disabled="!current" @click="listingHandled">上架至 Ozon</button>
        </div>
      </footer>
    </template>

    <div v-if="showSources && current" class="overlay" @click.self="showSources = false">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>选择货源</h2><button class="button" aria-label="关闭" @click="showSources = false"><X :size="18" /></button></header>
        <table>
          <thead><tr><th>货号</th><th>规格</th><th>标题</th><th>价格 ¥</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="source in current.sources" :key="source.id" :class="{ active: source.source_key === current.selected_source?.source_key }">
              <td><a :href="source.url" target="_blank" rel="noopener noreferrer">{{ source.offer_id }}<ExternalLink :size="12" /></a></td>
              <td>{{ source.spec_name || '—' }}</td>
              <td class="ellipsis">{{ source.title || '—' }}</td>
              <td class="numeric">{{ money(source.price_cny) }}</td>
              <td><button class="button small" :disabled="source.source_key === current.selected_source?.source_key" @click="useSource(source)">设为当前</button></td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  </section>
</template>

<style scoped>
/* 1:1 对齐 BCS 核验页：品牌卡 + 文字/铅笔编辑 + 浅描边按钮 */
.verify-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%}
.bar{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.bar-left,.bar-right,.foot-actions{display:flex;align-items:center;gap:10px}
.bar h1{font-size:22px;font-weight:700}
.status-tag{border-radius:3px;padding:2px 10px;font-size:12px;background:#f4f4f5;color:#909399;border:1px solid #ececf0}
.status-tag.confirmed{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.status-tag.mismatch{background:#fef0f0;color:#e64545;border-color:#fde2e2}
.count{font-variant-numeric:tabular-nums;font-weight:600}
.muted{color:#8492a6;font-size:12px}
.button{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #d9d9d9;background:white;border-radius:6px;padding:5px 16px;font-size:14px;color:#4b5563;cursor:pointer;white-space:nowrap}
.button:hover:not(:disabled){color:#1677ff;border-color:#91caff}
.button:disabled{opacity:.45;cursor:default}
.button.small{padding:3px 10px;font-size:12px}
.primary{background:#1677ff;border-color:#1677ff;color:white}
.primary:hover:not(:disabled){background:#0e5fd8;color:white}
.compare{position:relative;display:grid;grid-template-columns:1fr 1fr;gap:16px}
.arrow{position:absolute;top:50%;transform:translateY(-50%);width:38px;height:38px;border-radius:50%;border:1px solid #e4e8ee;background:white;color:#8a94a6;display:grid;place-items:center;cursor:pointer;box-shadow:0 2px 10px #1f2d3d14;z-index:2}
.arrow:hover:not(:disabled){color:#1677ff;border-color:#91caff}
.arrow:disabled{opacity:.35;cursor:default}
.arrow.left{left:-19px}
.arrow.right{right:-19px}
.card{background:white;border:1px solid #e8ebf0;border-radius:8px}
.card-head{display:flex;align-items:center;gap:8px;padding:14px 18px 0}
.card-title{font-size:15px;font-weight:600;color:#1f2d3d}
.card-head .ghost{margin-left:auto;border:1px solid #e8ebf0;background:white;border-radius:6px;padding:4px 12px;font-size:13px;color:#4b5563;cursor:pointer}
.card-head .ghost:hover{color:#1677ff;border-color:#91caff}
.brand{border-radius:4px;padding:2px 8px;font-size:12px;font-weight:700;color:white;line-height:1.5}
.brand.ozon{background:#1677ff}
.brand.ali{background:#ff6a00}
.card-body{display:flex;gap:20px;padding:18px 20px 22px;align-items:flex-start}
/* 图片区按 BCS 放宽：正方形大图框 + contain，保证竖图/横图都完整不被裁。 */
.photo{width:200px;height:200px;border-radius:6px;background:#f7f8fa;display:flex;align-items:center;justify-content:center;flex-shrink:0;overflow:hidden;padding:6px;box-sizing:border-box}
.photo img{max-width:100%;max-height:100%;width:auto;height:auto;object-fit:contain;display:block}
.photo span{color:#a3aebd;font-size:12px}
.meta{min-width:0;flex:1;display:flex;flex-direction:column;gap:7px;padding-top:4px}
.meta .title{font-weight:600;font-size:14px;line-height:1.55;color:#1f2d3d;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.meta .title:hover{color:#1677ff}
.meta p{font-size:13px;color:#5a6a7d;margin:0}
.meta .dims{display:flex;gap:16px;color:#1f2d3d;font-weight:600}
.meta .spec{color:#8492a6}
.meta .price{color:#ff6a00;font-size:22px;font-weight:700;margin-top:4px}
.panels{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px}
.panels > .card{padding:16px 18px 18px}
.panels > .card > .card-title{padding-bottom:12px;border-bottom:1px solid #f0f2f5;margin-bottom:14px}
.kpi-row{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.kpi-row.two{grid-template-columns:repeat(2,1fr)}
.kpi{background:#f7f8fa;border:1px solid #eef0f3;border-radius:6px;padding:10px 14px;display:flex;flex-direction:column;gap:6px}
.kpi.profit{background:#f0f9eb;border-color:#e1f3d8}
.kpi label{font-size:13px;color:#8492a6}
.kpi .value{display:flex;align-items:center;gap:6px;min-height:30px}
.kpi .value b{font-size:20px;color:#1f2d3d;font-variant-numeric:tabular-nums}
.kpi .value b.blue{color:#1677ff}
.kpi .value b.negative{color:#e64545}
.kpi small{color:#8492a6;font-size:12px}
.kpi input{border:1px solid #d9d9d9;border-radius:4px;padding:4px 8px;font-size:18px;font-weight:600;width:120px;color:#1f2d3d}
.pencil{border:0;background:none;color:#1677ff;cursor:pointer;display:grid;place-items:center;padding:2px}
.sub{font-size:14px;font-weight:600;color:#1f2d3d;margin:18px 0 10px}
.detail{display:grid;grid-template-columns:1fr 1fr;gap:2px 32px;font-size:13px}
.detail>div{display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px dashed #f0f2f5}
.detail dt{color:#5a6a7d}
.detail dd{font-variant-numeric:tabular-nums;color:#1f2d3d}
.detail .total{grid-column:1 / -1;border-top:1px solid #e8ebf0;border-bottom:0;margin-top:6px;padding-top:12px;font-weight:700}
.detail .total dt{color:#1f2d3d}
.detail .total dd{font-size:16px}
.params{display:grid;grid-template-columns:1fr 1fr;gap:2px 32px}
.param{display:flex;align-items:center;justify-content:space-between;padding:6px 0;border-bottom:1px dashed #f0f2f5;font-size:13px}
.param-label{color:#5a6a7d}
.param-value{border:0;background:none;cursor:pointer;display:inline-flex;align-items:center;gap:6px;color:#1f2d3d;font-variant-numeric:tabular-nums;font-size:13px;padding:0}
.param-value:hover{color:#1677ff}
.pencil-icon{color:#1677ff;opacity:.85}
.param input{border:1px solid #d9d9d9;border-radius:4px;padding:3px 8px;font-size:13px;width:110px;text-align:right;color:#1f2d3d}
.param.ro output{font-variant-numeric:tabular-nums;color:#1f2d3d}
.foot{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:16px;flex-wrap:wrap}
.hint{font-size:12px;color:#8492a6}
.foot-actions{gap:10px}
.act{border:1px solid #d9d9d9;background:white;border-radius:6px;padding:6px 20px;font-size:14px;color:#4b5563;cursor:pointer}
.act:hover:not(:disabled){color:#1677ff;border-color:#91caff}
.act:disabled{opacity:.45;cursor:default}
.act.danger{color:#e64545;border-color:#f3b7b7}
.act.danger:hover:not(:disabled){color:#d13434;border-color:#e88b8b;background:#fff5f5}
.empty{text-align:center;padding:60px 20px;color:#909399;background:white;border:1px solid #e8ebf0;border-radius:8px}
.overlay{position:fixed;inset:0;background:#1f2d3d8c;z-index:80;display:grid;place-items:center}
.dialog{width:min(880px,94vw);max-height:80vh;overflow:auto;background:white;border-radius:8px;padding:20px}
.dialog header{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px}
.dialog h2{font-size:18px;font-weight:700}
.dialog table{width:100%;border-collapse:collapse;font-size:13px}
.dialog th,.dialog td{padding:10px;border-bottom:1px solid #f0f2f5;text-align:left}
.dialog th{color:#606266;background:#fafbfc}
.dialog tr.active{background:#eef5ff}
.dialog a{color:#1677ff;display:inline-flex;align-items:center;gap:3px}
.dialog .ellipsis{max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.numeric{text-align:right;font-variant-numeric:tabular-nums}
input:focus{outline:none;border-color:#1677ff;box-shadow:0 0 0 2px #1677ff1f}
@media(max-width:1100px){.compare,.panels{grid-template-columns:1fr}.arrow{display:none}}
</style>
