<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { AlertTriangle, Download, FolderInput, Layers, Plug, RefreshCw, Search, ShieldCheck, SlidersHorizontal, Star, Trash2, UploadCloud, X, Zap, ZoomIn } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

type Amount = string | null
interface Dimensions { length_mm?: Amount; width_mm?: Amount; height_mm?: Amount; weight_g?: Amount }
interface Source {
  id: string; source_key: string; offer_id: string; spec_name: string; title: string
  image_url: string; url: string; price_cny: Amount; verify_status: string; verification_origin: string
}
interface Safety { level: string; label: string; reason: string; priceRatio: number | null; reference: number | null }
interface Asset {
  id: string; title: string; competitor_sku: string; category: string; task_id: string
  product_url: string; image_url: string; current_price_rub: Amount; follow_min_price_rub: Amount
  purchase_price_cny: Amount; domestic_freight_cny: Amount; suggested_price_rub: Amount
  profit_cny: Amount; commission_rate: Amount; profit_rate: Amount; cny_to_rub: Amount
  commission_fee_cny: Amount; freight_cny: Amount; last_mile_fee_cny: Amount
  ad_fee_cny: Amount; other_fee_cny: Amount; label_fee_cny: Amount
  competitor_dimensions: Dimensions; supplier_package: Dimensions; selected_source: Source | null
  inquiry_status: string; reply_status: string; is_favorite: number; safety?: Safety
  listing_success_count: number; listing_pending_count: number; listing_total_count: number
  listing_fail_reason: string | null; catalog_status?: string | null; version: number; observed_at: string
}
const router = useRouter()
const rows = ref<Asset[]>([])
const total = ref(0)
const page = ref(1)
// 每页条数：20/50/100，以及“全部”（0 表示取全部）。
const pageSize = ref(20)
const PAGE_SIZE_OPTIONS = [
  { value: 20, label: '20 条/页' },
  { value: 50, label: '50 条/页' },
  { value: 100, label: '100 条/页' },
  { value: 0, label: '全部' },
]
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const selected = ref<Set<string>>(new Set())
const filters = reactive({ keyword: '', category: '', task_id: '', connector_id: '', verify_status: '', inquiry_status: '',
  reply_status: '', listing_status: '', safety_level: '', offer_id: '', has_source: '', favorite: '', sort: '', price_min: '', price_max: '',
  profit_min: '', profit_max: '' })
const showAdvanced = ref(false)
const labels: Record<string, string> = { unconfirmed: '未确认', confirmed: '已确认', mismatch: '不匹配' }
const statuses: Record<string, { value: string; label: string }[]> = {
  verify_status: [
    { value: 'unconfirmed', label: '未确认' }, { value: 'confirmed', label: '已确认' }, { value: 'mismatch', label: '不匹配' },
  ],
  inquiry_status: ['未询盘', '询盘中', '待解析', '解析中', '询盘成功', '询盘失败'].map(v => ({ value: v, label: v })),
  reply_status: ['未回盘', '回盘中', '已回盘', '回盘失败'].map(v => ({ value: v, label: v })),
  listing_status: [
    { value: 'none', label: '未上架' },
    { value: 'imported_ozon', label: '已导入Ozon采集箱' },
    { value: 'pending', label: '上架中' },
    { value: 'listed', label: '已上架' },
    { value: 'failed', label: '上架失败' },
  ],
  safety_level: [
    { value: 'safe', label: '安全' }, { value: 'warn', label: '留意' }, { value: 'risk', label: '存疑' },
    { value: 'danger', label: '高风险' }, { value: 'unknown', label: '未知' },
  ],
}
// 安全度等级 → 颜色（与 BCS 一致：安全绿、留意黄、存疑橙、高风险红、未知灰）。
const SAFETY_CLASS: Record<string, string> = { safe: 'safe', warn: 'warn', risk: 'risk', danger: 'danger', unknown: 'unknown' }
const SAFETY_LEVELS = [
  { value: 'safe', label: '安全' }, { value: 'warn', label: '留意' },
  { value: 'risk', label: '存疑' }, { value: 'danger', label: '高风险' },
]
const sortOptions = [
  { value: '', label: '默认排序' }, { value: 'profit_desc', label: '利润从高到低' }, { value: 'profit_asc', label: '利润从低到高' },
  { value: 'price_desc', label: '预设售价从高到低' }, { value: 'price_asc', label: '预设售价从低到高' },
  { value: 'purchase_asc', label: '采购价从低到高' }, { value: 'purchase_desc', label: '采购价从高到低' },
]
const taskOptions = ref<{ taskId: string; taskName: string; count: number }[]>([])
const connectorOptions = ref<{ connector_id: string; name: string; eventCount: number }[]>([])
const categoryOptions = ref<string[]>([])
const offerOptions = ref<{ offerId: string; count: number }[]>([])
const activeFilterCount = computed(() => Object.entries(filters)
  .filter(([key, value]) => value !== '' && !['keyword', 'price_min', 'price_max'].includes(key)).length)
const effectiveSize = computed(() => pageSize.value > 0 ? pageSize.value : Math.max(1, total.value))
const pages = computed(() => Math.max(1, Math.ceil(total.value / effectiveSize.value)))
const allSelected = computed(() => rows.value.length > 0 && rows.value.every(row => selected.value.has(row.id)))
let requestId = 0

// 悬浮对比框（对应 BCS ImageCompareHover）：hover 主图时在右侧弹出 Ozon 与 1688 两张图。
// 位置对齐 BCS 的 placement=rightTop：顶部对齐触发元素、出现在其右侧；越界时回退到左侧/上移。
const hoverRow = ref<Asset | null>(null)
const hoverPosition = reactive({ x: 0, y: 0 })
const COMPARE_WIDTH = 220 * 2 + 12 + 24 + 2 // 两列 220 + gap 12 + padding 24 + 边框 2
const COMPARE_HEIGHT = 220 + 6 + 16 + 24 + 2 // 图 220 + 标题 6+16 + padding 24 + 边框 2
function showCompare(row: Asset, event: MouseEvent) {
  const cell = (event.currentTarget as HTMLElement).getBoundingClientRect()
  hoverRow.value = row
  // 优先右侧（rightTop），空间不足则放左侧
  const rightSpace = window.innerWidth - cell.right
  hoverPosition.x = rightSpace >= COMPARE_WIDTH + 12 ? cell.right + 12 : Math.max(8, cell.left - COMPARE_WIDTH - 12)
  // 顶部对齐；下方空间不足则上移，保证完整可见
  const maxY = window.innerHeight - COMPARE_HEIGHT - 8
  hoverPosition.y = Math.max(8, Math.min(cell.top, maxY))
}
function hideCompare() { hoverRow.value = null }

// 点击放大预览（Ozon 主图与 1688 货源图都可点）。
const zoom = ref<{ src: string; label: string } | null>(null)
function openZoom(src: string | null | undefined, label: string) {
  if (!src) return
  zoom.value = { src, label }
}

function money(value: Amount | undefined) {
  return value == null ? '—' : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}
function cny(value: Amount | undefined, rate: Amount | undefined) {
  const r = Number(rate)
  return value == null || !Number.isFinite(r) || r <= 0 ? '—' : money(String(Number(value) / r))
}
function percent(value: Amount | undefined) { return value == null ? '—' : `${(Number(value) * 100).toFixed(2)}%` }
function dimsCm(value: Dimensions) {
  const parts = [value.length_mm, value.width_mm, value.height_mm].map(Number)
  return parts.every(v => Number.isFinite(v) && v > 0) ? `${parts.map(v => Math.round(v / 10)).join('x')} cm` : '—'
}
function kg(value: Dimensions) {
  const weight = Number(value.weight_g)
  return Number.isFinite(weight) && weight > 0 ? `${(weight / 1000).toFixed(2)}kg` : '—'
}
function totalCost(row: Asset) {
  const parts = [row.purchase_price_cny, row.commission_fee_cny, row.freight_cny, row.domestic_freight_cny,
    row.label_fee_cny, row.last_mile_fee_cny, row.ad_fee_cny, row.other_fee_cny]
  if (parts.every(v => v == null)) return null
  return parts.reduce((sum, v) => sum + (v == null ? 0 : Number(v)), 0)
}
function listing(row: Asset) {
  if (row.listing_success_count > 0) return { label: '已上架', color: 'green' }
  if (row.listing_pending_count > 0) return { label: '上架中', color: 'blue' }
  if (row.listing_total_count > 0 && row.listing_success_count === 0 && row.listing_pending_count === 0) return { label: '上架失败', color: 'red' }
  if (row.catalog_status === 'ozon') return { label: '已导入Ozon采集箱', color: 'purple' }
  if (row.catalog_status === 'amazon') return { label: '已导入亚马逊采集箱', color: 'orange' }
  if (row.catalog_status) return { label: `已导入${row.catalog_status}采集箱`, color: 'purple' }
  return { label: '未上架', color: 'default' }
}
function inquiryColor(status: string) {
  if (status === '询盘成功') return 'green'
  if (status === '询盘失败') return 'red'
  if (status === '询盘中' || status === '解析中' || status === '待解析') return 'blue'
  return 'default'
}
function toggleAll() { selected.value = allSelected.value ? new Set() : new Set(rows.value.map(row => row.id)) }
function toggle(id: string) {
  const next = new Set(selected.value)
  next.has(id) ? next.delete(id) : next.add(id)
  selected.value = next
}

async function load(reset = false) {
  if (reset) page.value = 1
  const id = ++requestId
  loading.value = true
  error.value = ''
  selected.value = new Set()
  try {
    // “全部”传 0：用总数作为页大小一次取完（后端上限 5000）。
    const size = pageSize.value > 0 ? pageSize.value : Math.max(1, total.value)
    const params = Object.fromEntries(Object.entries({ ...filters, page: page.value, pageSize: size })
      .filter(([, value]) => value !== ''))
    const response = await http.get<{ list: Asset[]; total: number }>('/api/selection/assets', { params })
    if (id !== requestId) return
    rows.value = response.data.list
    total.value = response.data.total
  } catch (e) {
    if (id === requestId) { error.value = (e as Error).message; rows.value = [] }
  } finally { if (id === requestId) loading.value = false }
}
function reset() {
  Object.keys(filters).forEach(k => filters[k as keyof typeof filters] = '')
  void load(true)
}
// 输入框回车即搜索；下拉改动立即筛选（“逻辑要有”）。
function apply() { void load(true) }

async function loadOptions() {
  try {
    const response = await http.get<{ tasks: typeof taskOptions.value; categories: string[]; connectors: typeof connectorOptions.value }>('/api/selection/filter-options')
    taskOptions.value = response.data.tasks
    categoryOptions.value = response.data.categories
    connectorOptions.value = response.data.connectors || []
  } catch { /* 选项失败不阻塞列表 */ }
}
async function loadOffers() {
  if (!filters.offer_id.trim()) { offerOptions.value = []; return }
  try {
    const response = await http.get<{ offers: typeof offerOptions.value }>('/api/selection/offers', { params: { keyword: filters.offer_id.trim() } })
    offerOptions.value = response.data.offers
  } catch { offerOptions.value = [] }
}
function pickOffer(offerId: string) { filters.offer_id = offerId; offerOptions.value = []; apply() }

// 导出：有勾选导出勾选，否则导出当前筛选结果。
function exportCsv() {
  const params = new URLSearchParams()
  if (selected.value.size) params.set('ids', [...selected.value].join(','))
  else Object.entries(filters).forEach(([key, value]) => { if (value !== '') params.set(key, String(value)) })
  window.open(`/api/selection/export?${params.toString()}`, '_blank')
}

const deleting = ref(false)
function removeSelected() {
  if (!selected.value.size) { toast('请先勾选要删除的资产', 'info'); return }
  const count = selected.value.size
  if (!window.confirm(`确定删除勾选的 ${count} 项资产？只删本地记录，不影响采集器与 Ozon。`)) return
  deleting.value = true
  void http.post('/api/selection/assets/delete', { ids: [...selected.value] })
    .then(() => { toast(`已删除 ${count} 项`, 'success'); return load() })
    .catch(e => toast((e as Error).message, 'error'))
    .finally(() => { deleting.value = false })
}
// 上架至 Ozon：智能多店铺分配（配额上满/平均分配/全量铺货/手动微调）
type AllocationMode = 'quota_fill' | 'average' | 'full_copy' | 'manual'
const publishDialog = ref(false)
const publishing = ref(false)
const publishLoadingOptions = ref(false)
const publishMode = ref<AllocationMode>('quota_fill')

interface StorePublishOption {
  id: number
  name: string
  storeId: string
  currency: string
  warehouses: { warehouseId: number; name: string }[]
  warehouseError: string | null
  limits: {
    dailyRemain: number
    dailyLimit: number
    dailyUsage: number
    totalRemain: number
    totalLimit: number
  } | null
  limitError: string | null
  // UI 交互状态
  checked: boolean
  warehouseId: number | ''
  stock: number | ''
  count: number
}

const storeOptions = ref<StorePublishOption[]>([])

const allStoresChecked = computed({
  get: () => storeOptions.value.length > 0 && storeOptions.value.every((s) => s.checked),
  set: (val: boolean) => {
    storeOptions.value.forEach((s) => { s.checked = val })
    recalculateAllocation()
  },
})

const checkedStoreCount = computed(() => storeOptions.value.filter((s) => s.checked).length)

const totalPlanned = computed(() => {
  if (publishMode.value === 'full_copy') {
    return checkedStoreCount.value > 0 ? selected.value.size : 0
  }
  return storeOptions.value.filter((s) => s.checked).reduce((sum, s) => sum + (Number(s.count) || 0), 0)
})

const unallocatedRemaining = computed(() => {
  if (publishMode.value === 'full_copy') return 0
  return Math.max(0, selected.value.size - totalPlanned.value)
})

const overAllocated = computed(() => {
  if (publishMode.value === 'full_copy') return false
  return totalPlanned.value > selected.value.size
})

const hasOverQuotaWarning = computed(() => {
  return storeOptions.value.some((s) => s.checked && s.limits && s.count > s.limits.dailyRemain)
})

function recalculateAllocation() {
  const totalAssets = selected.value.size
  const checked = storeOptions.value.filter((s) => s.checked)
  if (!checked.length) {
    storeOptions.value.forEach((s) => { s.count = 0 })
    return
  }

  if (publishMode.value === 'quota_fill') {
    // ⚡ 配额上满模式：根据各店铺今日剩余额度自动把各店塞满，商品互不重复
    let remaining = totalAssets
    for (const store of storeOptions.value) {
      if (!store.checked) {
        store.count = 0
        continue
      }
      const remainQuota = store.limits?.dailyRemain ?? 100
      const alloc = Math.min(remainQuota, remaining)
      store.count = alloc
      remaining -= alloc
    }
  } else if (publishMode.value === 'average') {
    // ⚖️ 平均分配模式：勾选的店铺平分总商品数（多余的逐个分派），商品互不重复
    const count = checked.length
    const base = Math.floor(totalAssets / count)
    let extra = totalAssets % count
    for (const store of storeOptions.value) {
      if (!store.checked) {
        store.count = 0
        continue
      }
      store.count = base + (extra > 0 ? 1 : 0)
      if (extra > 0) extra--
    }
  } else if (publishMode.value === 'full_copy') {
    // 📦 全量铺货模式：所有勾选店铺均获得全部商品
    for (const store of storeOptions.value) {
      if (!store.checked) {
        store.count = 0
        continue
      }
      store.count = totalAssets
    }
  }
}

function handleModeChange(mode: AllocationMode) {
  publishMode.value = mode
  recalculateAllocation()
}

function onStoreCheckChanged() {
  recalculateAllocation()
}

async function openPublish() {
  if (!selected.value.size) { toast('请先勾选要上架的资产', 'error'); return }
  try {
    const status = await http.get<{ hint: string }>('/api/media/image-engine/status')
    if (status.data.hint) {
      if (!window.confirm(`${status.data.hint}\n\n仍要继续上架吗？`)) return
    }
    publishLoadingOptions.value = true
    publishDialog.value = true

    const res = await http.get<{ stores: any[] }>('/api/publish/stores-publish-options')
    const rawStores = res.data.stores || []
    if (!rawStores.length) {
      toast('没有可用的已授权店铺，请先在店铺管理中添加并绑定 API 密钥', 'error')
      publishDialog.value = false
      return
    }

    storeOptions.value = rawStores.map((s) => ({
      id: s.id,
      name: s.name,
      storeId: s.storeId,
      currency: s.currency || 'RUB',
      warehouses: s.warehouses || [],
      warehouseError: s.warehouseError,
      limits: s.limits,
      limitError: s.limitError,
      checked: true,
      warehouseId: (s.warehouses && s.warehouses.length) ? s.warehouses[0].warehouseId : '',
      stock: 5,
      count: 0,
    }))

    recalculateAllocation()
  } catch (e) {
    toast((e as Error).message, 'error')
    publishDialog.value = false
  } finally {
    publishLoadingOptions.value = false
  }
}

async function confirmPublish() {
  const ids = [...selected.value]
  if (!ids.length) return
  const checked = storeOptions.value.filter((s) => s.checked && Number(s.count) > 0)
  if (!checked.length) {
    toast('请至少勾选一家店铺并分配大于 0 的商品数量', 'error')
    return
  }

  if (publishMode.value !== 'full_copy' && totalPlanned.value > ids.length) {
    toast(`分配总数 (${totalPlanned.value}) 超出了已勾选商品数 (${ids.length})`, 'error')
    return
  }

  publishing.value = true
  try {
    const targets = []
    let offset = 0
    for (const store of checked) {
      const cnt = Number(store.count) || 0
      let sliceIds: string[] = []
      if (publishMode.value === 'full_copy') {
        sliceIds = [...ids]
      } else {
        sliceIds = ids.slice(offset, offset + cnt)
        offset += cnt
      }
      targets.push({
        storeId: store.id,
        warehouseId: store.warehouseId || null,
        stock: store.stock === '' ? null : Number(store.stock),
        count: sliceIds.length,
        assetIds: sliceIds,
      })
    }

    const res = await http.post<{
      converted: number
      skipped: number
      taskIds: string[]
      storeSummary: { storeId: number; count: number }[]
      errors: { storeId?: number; productId?: string; error: string }[]
    }>('/api/selection/assets/publish', {
      ids,
      mode: publishMode.value,
      targets,
    })

    const data = res.data
    const ok = data.taskIds?.length || 0
    const summaryText = (data.storeSummary || [])
      .map((sm) => {
        const found = storeOptions.value.find((s) => s.id === sm.storeId)
        return found ? `${found.name}: ${sm.count}款` : `${sm.count}款`
      })
      .join(' · ')

    const msg = `成功创建 ${ok} 个发布任务${summaryText ? ` (${summaryText})` : ''}${data.skipped ? `，跳过 ${data.skipped} 条` : ''}${data.errors?.length ? `，部分异常 ${data.errors.length} 项` : ''}`
    toast(msg, ok ? 'success' : 'error')
    if (data.errors?.length) console.warn('[上架] 异常明细:', data.errors)
    publishDialog.value = false
    selected.value = new Set()
    if (ok) router.push('/publish')
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    publishing.value = false
  }
}

function listingHandled() { void openPublish() }

// 链路 B：智选商品批量导入采集箱（自动调用补全引擎拉取多图、长描述与标签）
const importingToCatalog = ref(false)
async function importSelectedToCatalog() {
  const ids = [...selected.value]
  if (!ids.length) {
    toast('请先勾选要导入采集箱的商品', 'error')
    return
  }
  importingToCatalog.value = true
  try {
    const res = await http.post<{ converted?: number; skipped?: number; products?: any[]; jobId?: string }>('/api/selection/assets/to-catalog', { ids })
    let d = res.data
    if (d.jobId) {
      toast(`已提交 ${ids.length} 款商品，后台正在导入；完成后会显示结果`, 'success')
      selected.value = new Set()
      for (;;) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500))
        const jobRes = await http.get<{ status: string; result?: { converted: number; skipped: number; products: any[] }; error?: string }>(`/api/jobs/${d.jobId}`)
        const job = jobRes.data
        if (job.status === 'completed' && job.result) {
          d = job.result
          break
        }
        if (job.status === 'failed' || job.status === 'interrupted') {
          throw new Error(job.error || '后台导入任务失败，请查看系统任务记录')
        }
      }
    }
    const msg = `已成功导入 ${d.converted} 款商品至采集箱${d.skipped ? `，跳过 ${d.skipped} 款` : ''}（已自动补全买家前台高清图、长描述与标签）`
    toast(msg, 'success')
    selected.value = new Set()
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    importingToCatalog.value = false
  }
}

// 询盘配置 / 安全度设置弹窗
const configDialog = ref<'inquiry' | 'safety' | null>(null)
const inquiryConfig = reactive({ enabled: false, weekdays: [1, 2, 3, 4, 5] as number[], startTime: '08:00', endTime: '17:00', question: '', batchSize: 5, dailyLimit: 200 })
const safetyTiers = ref<{ minPriceRatio: number; level: string }[]>([])
const savingConfig = ref(false)
const weekdaysList = [{ v: 1, l: '一' }, { v: 2, l: '二' }, { v: 3, l: '三' }, { v: 4, l: '四' }, { v: 5, l: '五' }, { v: 6, l: '六' }, { v: 7, l: '日' }]
// 按当前档位举例：默认跟卖最低价 242₽，可改预设售价看落点。
const safetyExamplePrice = ref(150)
const safetyExample = computed(() => {
  const reference = 242
  const price = Number(safetyExamplePrice.value) || 0
  const ratio = reference > 0 ? price / reference : 0
  let level = 'danger'
  for (const tier of sortedTiers.value) {
    if (ratio >= tier.minPriceRatio) { level = tier.level; break }
  }
  return { ratio, level, label: SAFETY_LABEL[level] ?? level }
})
const SAFETY_LABEL: Record<string, string> = { safe: '安全', warn: '留意', risk: '存疑', danger: '高风险' }
const sortedTiers = computed(() => [...safetyTiers.value].sort((a, b) => b.minPriceRatio - a.minPriceRatio))
async function openConfig(kind: 'inquiry' | 'safety') {
  configDialog.value = kind
  try {
    if (kind === 'inquiry') Object.assign(inquiryConfig, await http.get('/api/selection/inquiry-config').then(r => r.data))
    else safetyTiers.value = (await http.get<{ tiers: typeof safetyTiers.value }>('/api/selection/safety-config')).data.tiers
  } catch (e) { toast((e as Error).message, 'error') }
}
function addTier() { safetyTiers.value.push({ minPriceRatio: 0, level: 'risk' }) }
function removeTier(index: number) { safetyTiers.value.splice(index, 1) }

// 采集器管理（令牌在 ERP 内生成，可随时查看/复制）
const connectorDialog = ref(false)
const connectorList = ref<{ connector_id: string; name: string; note: string; token: string; enabled: boolean; eventCount: number; lastSeenAt: string | null }[]>([])
const newConnector = reactive({ name: '', note: '' })
const issuedToken = ref<{ name: string; token: string } | null>(null)
const creatingConnector = ref(false)
async function openConnectors() {
  connectorDialog.value = true
  issuedToken.value = null
  await loadConnectors()
}
async function loadConnectors() {
  try {
    connectorList.value = (await http.get<{ list: typeof connectorList.value }>('/api/selection/connectors')).data.list
  } catch (e) { toast((e as Error).message, 'error') }
}
async function createConnector() {
  if (!newConnector.name.trim()) { toast('请填写采集器名称（如“1号机”）', 'error'); return }
  creatingConnector.value = true
  try {
    const response = await http.post<{ name: string; token: string }>('/api/selection/connectors', { name: newConnector.name.trim(), note: newConnector.note.trim() })
    issuedToken.value = { name: response.data.name, token: response.data.token }
    newConnector.name = ''; newConnector.note = ''
    await loadConnectors(); await loadOptions()
  } catch (e) { toast((e as Error).message, 'error') } finally { creatingConnector.value = false }
}
async function rotateConnector(connectorId: string) {
  try {
    const response = await http.post<{ name: string; token: string }>(`/api/selection/connectors/${connectorId}/rotate`)
    issuedToken.value = { name: response.data.name, token: response.data.token }
    await loadConnectors()
  } catch (e) { toast((e as Error).message, 'error') }
}
async function renameConnector(connectorId: string, name: string) {
  const value = name.trim()
  if (!value) { toast('名称不能为空', 'error'); await loadConnectors(); return }
  try { await http.put(`/api/selection/connectors/${connectorId}`, { name: value }); await loadConnectors(); await loadOptions() }
  catch (e) { toast((e as Error).message, 'error'); await loadConnectors() }
}
async function toggleConnector(connectorId: string, enabled: boolean) {
  try { await http.put(`/api/selection/connectors/${connectorId}`, { enabled: !enabled }); await loadConnectors() }
  catch (e) { toast((e as Error).message, 'error') }
}
async function deleteConnector(connectorId: string) {
  try { await http.delete(`/api/selection/connectors/${connectorId}`); await loadConnectors(); await loadOptions() }
  catch (e) { toast((e as Error).message, 'error') }
}
async function copyText(text: string) {
  if (!text) return
  try { await navigator.clipboard.writeText(text); toast('已复制', 'success') }
  catch { toast('复制失败，请手动选择文本复制', 'error') }
}
async function copyToken() {
  if (issuedToken.value) await copyText(issuedToken.value.token)
}
function toggleWeekday(day: number) {
  const index = inquiryConfig.weekdays.indexOf(day)
  if (index >= 0) inquiryConfig.weekdays.splice(index, 1)
  else inquiryConfig.weekdays.push(day)
}
function saveConfig() {
  savingConfig.value = true
  const request = configDialog.value === 'inquiry'
    ? http.put('/api/selection/inquiry-config', inquiryConfig)
    : http.put('/api/selection/safety-config', { tiers: safetyTiers.value })
  void request.then(() => { toast('已保存', 'success'); configDialog.value = null; return load() })
    .catch(e => toast((e as Error).message, 'error'))
    .finally(() => { savingConfig.value = false })
}

function batchVerify(status: 'unconfirmed' | 'confirmed' | 'mismatch') {
  const usable = rows.value.filter(row => selected.value.has(row.id) && row.selected_source)
  if (!usable.length) { toast('所选资产没有可核验的货源', 'info'); return }
  busy.value = true
  void http.post<{ results: { status: string }[] }>('/api/selection/verify/batch',
    { items: usable.map(row => ({ asset_id: row.id, status, source_id: row.selected_source!.id, version: row.version })) })
    .then(response => {
      const ok = response.data.results.filter(item => item.status === 'ok').length
      const conflict = response.data.results.filter(item => item.status === 'conflict').length
      toast(`已提交 ${ok} 条${conflict ? `，${conflict} 条资料已更新需刷新` : ''}`, conflict ? 'info' : 'success')
      return load()
    })
    .catch(e => toast((e as Error).message, 'error'))
    .finally(() => { busy.value = false })
}
function openWorkbench() {
  const ids = [...selected.value]
  const query: Record<string, string> = {}
  if (ids.length) query.ids = ids.join(',')
  else {
    if (filters.task_id) query.task_id = filters.task_id
    if (filters.verify_status) query.verify_status = filters.verify_status
    if (filters.keyword) query.keyword = filters.keyword
  }
  router.push({ path: '/selection/verify', query })
}
function previous() { if (page.value > 1) { page.value--; void load() } }
function next() { if (page.value < pages.value) { page.value++; void load() } }
function changePageSize(event: Event) {
  pageSize.value = Number((event.target as HTMLSelectElement).value)
  page.value = 1
  void load()
}
function goto(target: number) {
  if (target >= 1 && target <= pages.value && target !== page.value) { page.value = target; void load() }
}
// 页码窗口：首页、尾页、当前页 ±2，中间用省略号（对齐 BCS 的 1 2 3 4 5 … 173）。
const pageNumbers = computed(() => {
  const last = pages.value
  const current = page.value
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1)
  const wanted = new Set<number>([1, 2, last - 1, last, current - 1, current, current + 1])
  const sorted = [...wanted].filter(n => n >= 1 && n <= last).sort((a, b) => a - b)
  const result: (number | 'gap')[] = []
  let previousNumber = 0
  for (const number of sorted) {
    if (previousNumber && number - previousNumber > 1) result.push('gap')
    result.push(number)
    previousNumber = number
  }
  return result
})

// 让整页固定在可视区域内：页头/工具栏/页脚常驻，只有表格内部滚动（对齐 BCS）。
const shellHeight = ref<number | null>(null)
function syncHeight() {
  const page = document.querySelector('.selection-page') as HTMLElement | null
  const scroller = page?.closest('main') as HTMLElement | null
  if (!scroller) return
  const style = getComputedStyle(scroller)
  const available = scroller.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom)
  if (available > 240) shellHeight.value = available
}
onMounted(() => { void load(); void loadOptions(); syncHeight(); window.addEventListener('resize', syncHeight) })
onBeforeUnmount(() => window.removeEventListener('resize', syncHeight))
</script>

<template>
  <section class="selection-page" :style="shellHeight ? { height: shellHeight + 'px' } : {}">
    <header class="page-heading">
      <h1>智选商品</h1>
      <div class="heading-actions">
        <button class="button primary" :disabled="busy" @click="openWorkbench"><ShieldCheck :size="15" />核验货源</button>
        <button class="button" @click="listingHandled"><UploadCloud :size="15" />上架至 Ozon</button>
        <button class="button" :disabled="importingToCatalog || !selected.size" @click="importSelectedToCatalog"><FolderInput :size="15" />{{ importingToCatalog ? '补全导入中…' : '导入采集箱' }}</button>
        <button class="button" :disabled="deleting || !selected.size" @click="removeSelected"><Trash2 :size="15" />删除</button>
        <button class="button" @click="exportCsv"><Download :size="15" />导出</button>
        <button class="button" @click="openConfig('inquiry')"><SlidersHorizontal :size="15" />询盘配置</button>
        <button class="button" @click="openConfig('safety')"><ShieldCheck :size="15" />安全度设置</button>
        <button class="button" @click="openConnectors"><Plug :size="15" />采集器</button>
        <button class="button" :disabled="loading" aria-label="刷新" @click="load()"><RefreshCw :size="15" /></button>
      </div>
    </header>
    <form class="filters" @submit.prevent="apply">
      <label class="search"><Search :size="15" /><input v-model="filters.keyword" placeholder="搜索 SKU / 商品名 / 任务名" aria-label="搜索" /></label>
      <div class="offer-field">
        <input v-model="filters.offer_id" placeholder="货源 ID" aria-label="货源ID" @input="loadOffers" />
        <ul v-if="offerOptions.length" class="offer-hints">
          <li v-for="item in offerOptions" :key="item.offerId"><button type="button" @click="pickOffer(item.offerId)">{{ item.offerId }}<span>{{ item.count }} 条</span></button></li>
        </ul>
      </div>
      <select v-model="filters.task_id" aria-label="任务" @change="apply">
        <option value="">全部任务</option>
        <option v-for="task in taskOptions" :key="task.taskId" :value="task.taskId">{{ task.taskName }}（{{ task.count }}）</option>
      </select>
      <select v-model="filters.connector_id" aria-label="采集器" @change="apply">
        <option value="">全部采集器</option>
        <option v-for="item in connectorOptions" :key="item.connector_id" :value="item.connector_id">{{ item.name || item.connector_id }}</option>
      </select>
      <button class="button primary" type="submit">搜索</button>
      <button class="button" type="button" @click="reset">重置</button>
      <button class="button" type="button" :class="{ active: showAdvanced }" @click="showAdvanced = !showAdvanced"><SlidersHorizontal :size="15" />高级筛选<span v-if="activeFilterCount" class="filter-count">{{ activeFilterCount }}</span></button>
      <span class="result-total">共 {{ total }} 条商品</span>
    </form>
    <div v-if="showAdvanced" class="advanced">
      <label>核验状态<select v-model="filters.verify_status" @change="apply"><option value="">全部</option><option v-for="item in statuses.verify_status" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>询盘状态<select v-model="filters.inquiry_status" @change="apply"><option value="">全部</option><option v-for="item in statuses.inquiry_status" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>回盘状态<select v-model="filters.reply_status" @change="apply"><option value="">全部</option><option v-for="item in statuses.reply_status" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>上架状态<select v-model="filters.listing_status" @change="apply"><option value="">全部</option><option v-for="item in statuses.listing_status" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>安全度<select v-model="filters.safety_level" @change="apply"><option value="">全部</option><option v-for="item in statuses.safety_level" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>类目<select v-model="filters.category" @change="apply"><option value="">全部</option><option v-for="item in categoryOptions" :key="item" :value="item">{{ item }}</option></select></label>
      <label>是否匹配货源<select v-model="filters.has_source" @change="apply"><option value="">全部</option><option value="true">已匹配</option><option value="false">未匹配</option></select></label>
      <label>采购价 ¥ 区间<span class="range"><input v-model="filters.price_min" type="number" min="0" step="0.01" placeholder="最低" /><i>—</i><input v-model="filters.price_max" type="number" min="0" step="0.01" placeholder="最高" /></span></label>
      <label>利润 ¥ 区间<span class="range"><input v-model="filters.profit_min" type="number" step="0.01" placeholder="最低" /><i>—</i><input v-model="filters.profit_max" type="number" step="0.01" placeholder="最高" /></span></label>
      <label>排序<select v-model="filters.sort" @change="apply"><option v-for="item in sortOptions" :key="item.value" :value="item.value">{{ item.label }}</option></select></label>
      <label>只看收藏<select v-model="filters.favorite" @change="apply"><option value="">全部</option><option value="true">仅收藏</option></select></label>
      <div class="advanced-actions"><button class="button primary" type="button" @click="apply">应用筛选</button><button class="button" type="button" @click="reset">清空</button></div>
    </div>

    <div class="toolbar">
      <span>共 <strong>{{ total }}</strong> 项资产 <span class="muted">· 已选本页 {{ selected.size }} 项</span></span>
      <div class="batch">
        <button class="button" :disabled="importingToCatalog || !selected.size" @click="importSelectedToCatalog"><FolderInput :size="13" />导入采集箱</button>
        <button class="button" :disabled="busy || !selected.size" @click="batchVerify('confirmed')">批量确认</button>
        <button class="button" :disabled="busy || !selected.size" @click="batchVerify('mismatch')">批量不匹配</button>
        <button class="button" :disabled="busy || !selected.size" @click="batchVerify('unconfirmed')">批量未确认</button>
      </div>
    </div>

    <div v-if="error" class="error" role="alert">{{ error }} <button @click="load()">重试</button></div>
    <div class="table-scroll" :aria-busy="loading">
      <table>
        <colgroup>
          <col style="width:38px" /><col style="width:300px" /><col style="width:200px" /><col style="width:100px" />
          <col style="width:110px" /><col style="width:100px" /><col style="width:100px" /><col style="width:140px" />
          <col style="width:120px" /><col style="width:120px" /><col style="width:96px" /><col style="width:110px" />
        </colgroup>
        <thead>
          <tr>
            <th class="check"><input type="checkbox" :checked="allSelected" aria-label="选择本页" @change="toggleAll" /></th>
            <th class="product">商品</th><th>货源</th><th>上架</th><th>询盘状态</th><th>回盘状态</th><th>核验状态</th>
            <th>预设售价</th><th>利润</th><th>成本</th><th class="center">安全度</th>
            <th class="actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td class="check"><input type="checkbox" :checked="selected.has(row.id)" :aria-label="`选择 ${row.competitor_sku}`" @change="toggle(row.id)" /></td>
            <td class="product">
              <div class="product-cell">
                <button class="thumb" type="button" :aria-label="`放大 ${row.competitor_sku} 的 Ozon 主图`" @mouseenter="showCompare(row, $event)" @mouseleave="hideCompare" @click="openZoom(row.image_url, 'Ozon 商品图')">
                  <img v-if="row.image_url" :src="row.image_url" alt="" loading="lazy" referrerpolicy="no-referrer" />
                  <span v-else class="thumb-empty">—</span>
                  <span class="zoom-hint"><ZoomIn :size="13" /></span>
                </button>
                <div class="product-meta"><a :href="row.product_url" target="_blank" rel="noopener noreferrer" class="product-title" :title="row.title">{{ row.title }}</a><div class="product-sub">{{ row.competitor_sku }}<Star v-if="row.is_favorite" :size="12" class="fav" /><span class="dim">{{ dimsCm(row.competitor_dimensions) }} · {{ kg(row.competitor_dimensions) }}</span></div></div>
              </div>
            </td>
            <td>
              <div class="source-cell">
                <button class="thumb" type="button" :disabled="!row.selected_source?.image_url" :aria-label="`放大货源图`" @click="openZoom(row.selected_source?.image_url, '1688 货源图')">
                  <img v-if="row.selected_source?.image_url" :src="row.selected_source.image_url" alt="" loading="lazy" referrerpolicy="no-referrer" />
                  <span v-else class="thumb-empty">—</span>
                  <span v-if="row.selected_source?.image_url" class="zoom-hint"><ZoomIn :size="13" /></span>
                </button>
                <div class="source-meta"><a v-if="row.selected_source" :href="row.selected_source.url" target="_blank" rel="noopener noreferrer" class="cell-link" :title="row.selected_source.title">{{ row.selected_source.offer_id }}</a><span v-else class="muted">未匹配</span><div class="source-price">¥ {{ money(row.selected_source?.price_cny ?? null) }}<span class="dim">{{ dimsCm(row.supplier_package) }} · {{ kg(row.supplier_package) }}</span></div></div>
              </div>
            </td>
            <td class="center"><span class="tag" :class="listing(row).color">{{ listing(row).label }}</span></td>
            <td class="center"><span class="tag" :class="inquiryColor(row.inquiry_status)">{{ row.inquiry_status }}</span></td>
            <td class="center"><span class="tag">{{ row.reply_status }}</span></td>
            <td class="center"><span class="tag" :class="row.selected_source ? row.selected_source.verify_status : 'unconfirmed'">{{ labels[row.selected_source?.verify_status ?? 'unconfirmed'] }}</span></td>
            <td><div class="price-cell"><span class="amount">¥ {{ cny(row.suggested_price_rub, row.cny_to_rub) }}</span><small class="muted">{{ money(row.suggested_price_rub) }} ₽</small></div></td>
            <td><div class="price-cell"><span class="amount" :class="{ negative: row.profit_cny != null && Number(row.profit_cny) < 0 }">¥ {{ money(row.profit_cny) }}</span><small class="muted">{{ percent(row.profit_rate) }}</small></div></td>
            <td><div class="price-cell"><span class="amount">¥ {{ money(totalCost(row) == null ? null : String(totalCost(row))) }}</span><small class="muted">佣金 {{ money(row.commission_fee_cny) }}</small></div></td>
            <td class="center"><span class="tag safety" :class="SAFETY_CLASS[row.safety?.level ?? 'unknown']" :title="row.safety?.reason">{{ row.safety?.label ?? '未知' }}</span></td>
            <td class="actions"><div class="action-buttons"><button class="link" @click="openWorkbench">详情</button><button class="link" @click="router.push({ path: '/selection/verify', query: { ids: row.id } })">更多 ∨</button></div></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="12" class="empty">{{ loading ? '正在加载商品…' : error ? '加载失败，请重试' : '暂无匹配商品。' }}</td></tr>
        </tbody>
      </table>
    </div>
    <footer>
      <span class="total">共 {{ total }} 条</span>
      <div class="pagination">
        <button class="page-btn" :disabled="page <= 1 || loading" aria-label="上一页" @click="previous">‹</button>
        <template v-for="(item, i) in pageNumbers" :key="`${item}-${i}`">
          <span v-if="item === 'gap'" class="page-gap">…</span>
          <button v-else class="page-btn" :class="{ active: item === page }" :disabled="loading" @click="goto(item)">{{ item }}</button>
        </template>
        <button class="page-btn" :disabled="page >= pages || loading" aria-label="下一页" @click="next">›</button>
      </div>
      <select class="page-size" :value="pageSize" aria-label="每页条数" @change="changePageSize">
        <option v-for="option in PAGE_SIZE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
      </select>
    </footer>

    <teleport to="body">
      <div v-if="hoverRow" class="compare-tip" :style="{ left: hoverPosition.x + 'px', top: hoverPosition.y + 'px' }" role="tooltip">
        <figure><figcaption>Ozon 商品图</figcaption><div class="compare-img"><img v-if="hoverRow.image_url" :src="hoverRow.image_url" alt="Ozon 商品图" referrerpolicy="no-referrer" /><span v-else>暂无图片</span></div></figure>
        <figure><figcaption>1688 货源图</figcaption><div class="compare-img"><img v-if="hoverRow.selected_source?.image_url" :src="hoverRow.selected_source!.image_url" alt="1688 货源图" referrerpolicy="no-referrer" /><span v-else>暂无图片</span></div></figure>
      </div>
      <div v-if="zoom" class="zoom-mask" @click.self="zoom = null" @keydown.esc="zoom = null">
        <figure class="zoom-box"><figcaption>{{ zoom.label }}<button class="button" aria-label="关闭放大图" @click="zoom = null"><X :size="18" /></button></figcaption><img :src="zoom.src" :alt="zoom.label" referrerpolicy="no-referrer" /></figure>
      </div>
      <div v-if="configDialog" class="mask" @click.self="configDialog = null">
        <section class="dialog" role="dialog" aria-modal="true">
          <header><h2>{{ configDialog === 'inquiry' ? '询盘配置' : '安全度设置' }}</h2><button class="button" aria-label="关闭" @click="configDialog = null"><X :size="18" /></button></header>
          <template v-if="configDialog === 'inquiry'">
            <label class="row"><input type="checkbox" v-model="inquiryConfig.enabled" /> 启用自动询盘</label>
            <label class="row">询盘日<div class="weekdays"><button v-for="day in weekdaysList" :key="day.v" type="button" class="chip" :class="{ on: inquiryConfig.weekdays.includes(day.v) }" @click="toggleWeekday(day.v)">{{ day.l }}</button></div></label>
            <div class="row-2"><label>开始时间<input type="time" v-model="inquiryConfig.startTime" /></label><label>结束时间<input type="time" v-model="inquiryConfig.endTime" /></label></div>
            <div class="row-2"><label>每批条数<input type="number" min="1" max="50" v-model.number="inquiryConfig.batchSize" /></label><label>每日上限<input type="number" min="1" v-model.number="inquiryConfig.dailyLimit" /></label></div>
            <label class="row">询盘话术<textarea v-model="inquiryConfig.question" rows="3" placeholder="发送给 1688 商家的问题（留空用默认话术）"></textarea></label>
            <p class="hint">配置仅用于后续询盘任务；本页不发送真实询盘。</p>
          </template>
          <template v-else>
            <p class="safety-note">预设售价是按目标利润率反推出来的，利润率必然达标，所以看利润率判断不了风险。真正要盯的是：利润率达标了，但预设售价离这个商品在 Ozon 的跟卖最低价还差很多 —— 这通常说明阶段三匹配到了错误的便宜货源。</p>
            <div class="safety-formula">安全度 ＝ 预设售价 ÷ 市场参考价（跟卖最低价优先，没有跟卖数据时用商品现价）</div>
            <div class="tiers">
              <div class="tiers-head"><span>售价达到参考价</span><span>安全度</span></div>
              <div v-for="(tier, index) in safetyTiers" :key="index" class="tier-row">
                <div class="tier-ratio"><span>≥</span><input type="number" step="1" min="0" :value="Math.round(tier.minPriceRatio * 100)" @input="tier.minPriceRatio = Number(($event.target as HTMLInputElement).value) / 100" /><span>%</span></div>
                <select v-model="tier.level"><option v-for="item in SAFETY_LEVELS" :key="item.value" :value="item.value">{{ item.label }}</option></select>
                <button class="tier-del" type="button" @click="removeTier(index)">删除</button>
              </div>
              <div class="tier-rest">低于以上所有档位<span class="tier-danger">高风险</span></div>
              <button class="tier-add" type="button" @click="addTier">+ 添加档位</button>
            </div>
            <p class="hint">按比例从高到低匹配，命中的第一档即为该商品的安全度；保存时会自动排序。</p>
            <div class="example">
              <div class="example-title">按当前档位举例</div>
              <div class="example-row">跟卖最低价 242₽，预设售价
                <input type="number" min="0" step="1" v-model.number="safetyExamplePrice" /> ₽ →
                <span class="tag safety" :class="SAFETY_CLASS[safetyExample.level]">{{ safetyExample.label }}</span>
                <span class="example-pct">（{{ Math.round(safetyExample.ratio * 100) }}%）</span>
              </div>
            </div>
          </template>
          <footer class="dialog-actions"><button class="button" @click="configDialog = null">取消</button><button class="button primary" :disabled="savingConfig" @click="saveConfig">保存</button></footer>
        </section>
      </div>
      <div v-if="connectorDialog" class="mask" @click.self="connectorDialog = false">
        <section class="dialog connector-dialog" role="dialog" aria-modal="true">
          <header><h2>采集器管理</h2><button class="button" aria-label="关闭" @click="connectorDialog = false"><X :size="18" /></button></header>
          <p class="hint">每台采集器一套凭据：<code>connector_id</code> + 令牌。发送数据时带 <code>Authorization: Bearer &lt;令牌&gt;</code>，ERP 据此识别是哪台机。</p>
          <div v-if="issuedToken" class="token-issued">
            <div class="token-head">「{{ issuedToken.name }}」的新令牌（已生效，旧令牌作废）</div>
            <div class="token-row"><code>{{ issuedToken.token }}</code><button class="button primary" @click="copyToken">复制</button></div>
          </div>
          <div class="add-row">
            <input v-model="newConnector.name" maxlength="64" placeholder="名称，如 1号机" />
            <input v-model="newConnector.note" maxlength="255" placeholder="备注（可选），如 操作人" />
            <button class="button primary" :disabled="creatingConnector" @click="createConnector">新增并生成令牌</button>
          </div>
          <div class="connector-list">
            <div class="connector-head"><span>名称</span><span>connector_id</span><span>令牌</span><span>事件</span><span>最近活动</span><span>状态</span><span>操作</span></div>
            <div v-for="item in connectorList" :key="item.connector_id" class="connector-row">
              <div class="cell-name">
                <input :value="item.name" maxlength="64" placeholder="未命名" @change="renameConnector(item.connector_id, ($event.target as HTMLInputElement).value)" />
              </div>
              <div class="cell-id"><code class="mini">{{ item.connector_id }}</code></div>
              <div class="cell-token">
                <code class="mini token">{{ item.token || '（旧令牌，请重置）' }}</code>
                <button v-if="item.token" class="link" type="button" title="复制令牌" @click="copyText(item.token)">复制</button>
              </div>
              <div class="cell-num">{{ item.eventCount }}</div>
              <div class="cell-time">{{ item.lastSeenAt ? item.lastSeenAt.slice(0, 19).replace('T', ' ') : '—' }}</div>
              <div class="cell-state"><span :class="['tag', item.enabled ? 'safety' : '']">{{ item.enabled ? '启用' : '停用' }}</span></div>
              <div class="cell-ops">
                <button class="button" type="button" @click="rotateConnector(item.connector_id)">重置令牌</button>
                <button class="button" type="button" @click="toggleConnector(item.connector_id, item.enabled)">{{ item.enabled ? '停用' : '启用' }}</button>
                <button class="button" type="button" @click="deleteConnector(item.connector_id)">删除</button>
              </div>
            </div>
            <div v-if="!connectorList.length" class="empty">还没有采集器，先在上方新增一台并生成令牌。</div>
          </div>
        </section>
      </div>
      <div v-if="publishDialog" class="mask" @click.self="publishDialog = false">
        <section class="dialog publish-dialog-pro" role="dialog" aria-modal="true">
          <header class="pub-header">
            <div class="pub-title-group">
              <span class="pub-badge">多店铺智能上架</span>
              <h2>批量发布至 Ozon</h2>
            </div>
            <button class="button icon-btn" aria-label="关闭" @click="publishDialog = false"><X :size="18" /></button>
          </header>

          <!-- 模式切换 Segmented Control -->
          <div class="mode-tabs">
            <button
              type="button"
              class="mode-tab"
              :class="{ active: publishMode === 'quota_fill' }"
              @click="handleModeChange('quota_fill')"
            >
              <Zap :size="14" />
              <span>配额上满</span>
              <span class="tab-tag rec">推荐</span>
            </button>
            <button
              type="button"
              class="mode-tab"
              :class="{ active: publishMode === 'average' }"
              @click="handleModeChange('average')"
            >
              <SlidersHorizontal :size="14" />
              <span>平均分配</span>
            </button>
            <button
              type="button"
              class="mode-tab"
              :class="{ active: publishMode === 'full_copy' }"
              @click="handleModeChange('full_copy')"
            >
              <Layers :size="14" />
              <span>全量铺货</span>
            </button>
            <button
              type="button"
              class="mode-tab"
              :class="{ active: publishMode === 'manual' }"
              @click="handleModeChange('manual')"
            >
              <span>手动微调</span>
            </button>
          </div>

          <!-- 汇总信息卡片 -->
          <div class="pub-summary-banner">
            <div class="sum-item">
              <span class="sum-lbl">已勾选商品</span>
              <span class="sum-val val-primary">{{ selected.size }} <small>款</small></span>
            </div>
            <div class="sum-divider"></div>
            <div class="sum-item">
              <span class="sum-lbl">计划上传</span>
              <span class="sum-val val-success">{{ totalPlanned }} <small>款</small></span>
            </div>
            <div class="sum-divider"></div>
            <div class="sum-item">
              <span class="sum-lbl">参与店铺</span>
              <span class="sum-val">{{ checkedStoreCount }} <small>家</small></span>
            </div>
            <div class="sum-divider" v-if="publishMode !== 'full_copy'"></div>
            <div class="sum-item" v-if="publishMode !== 'full_copy'">
              <span class="sum-lbl">剩余未分</span>
              <span class="sum-val val-muted">{{ unallocatedRemaining }} <small>款</small></span>
            </div>
          </div>

          <!-- 警告提示条 -->
          <div v-if="overAllocated" class="alert-strip danger">
            <AlertTriangle :size="15" />
            <span>分配总数 ({{ totalPlanned }}) 超过了已勾选商品数 ({{ selected.size }})，请减少分配数量。</span>
          </div>
          <div v-else-if="hasOverQuotaWarning" class="alert-strip warning">
            <AlertTriangle :size="15" />
            <span>部分店铺分配数超过了今日剩余额度，提交后可能被 Ozon 官方阻断，建议切换至「配额上满」。</span>
          </div>

          <!-- 店铺配置表格 -->
          <div class="pub-table-wrap">
            <table class="pub-table">
              <thead>
                <tr>
                  <th style="width: 36px; text-align: center;">
                    <input type="checkbox" v-model="allStoresChecked" />
                  </th>
                  <th>店铺名称</th>
                  <th style="width: 150px;">发货仓库</th>
                  <th style="width: 160px;">今日上品额度</th>
                  <th style="width: 110px;">分配款数</th>
                  <th style="width: 95px;">初始库存</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="publishLoadingOptions">
                  <td colspan="6" style="text-align: center; padding: 24px; color: #64748b;">
                    <span>正在拉取各店铺实时仓库与上品配额…</span>
                  </td>
                </tr>
                <tr v-else-if="!storeOptions.length">
                  <td colspan="6" style="text-align: center; padding: 24px; color: #94a3b8;">
                    <span>暂无可用店铺，请前往店铺管理添加并授权</span>
                  </td>
                </tr>
                <tr v-for="s in storeOptions" :key="s.id" :class="{ disabled: !s.checked }">
                  <td style="text-align: center;">
                    <input type="checkbox" v-model="s.checked" @change="onStoreCheckChanged" />
                  </td>
                  <td>
                    <div class="store-cell">
                      <span class="store-name">{{ s.name }}</span>
                      <span class="store-id-tag">{{ s.storeId }}</span>
                      <span class="store-cur-tag">{{ s.currency }}</span>
                    </div>
                  </td>
                  <td>
                    <select v-model="s.warehouseId" :disabled="!s.checked" class="mini-select">
                      <option v-for="w in s.warehouses" :key="w.warehouseId" :value="w.warehouseId">{{ w.name }}</option>
                      <option v-if="!s.warehouses.length" value="">暂无可用仓库</option>
                    </select>
                  </td>
                  <td>
                    <div v-if="s.limits" class="limit-pill" :class="{ tight: s.limits.dailyRemain < 20, zero: s.limits.dailyRemain === 0 }">
                      <span>今日剩 <strong>{{ s.limits.dailyRemain }}</strong></span>
                      <small>/ 上限 {{ s.limits.dailyLimit }}</small>
                    </div>
                    <span v-else-if="s.limitError" class="limit-err" :title="s.limitError">无法读取额度</span>
                    <span v-else class="limit-na">未配置 API 限制</span>
                  </td>
                  <td>
                    <div class="count-input-wrap">
                      <input
                        type="number"
                        min="0"
                        step="1"
                        v-model.number="s.count"
                        :disabled="!s.checked || publishMode === 'full_copy'"
                        class="mini-input"
                        :class="{ 'over-quota': s.limits && s.count > s.limits.dailyRemain }"
                      />
                    </div>
                  </td>
                  <td>
                    <input
                      type="number"
                      min="0"
                      step="1"
                      v-model.number="s.stock"
                      :disabled="!s.checked"
                      class="mini-input"
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="pub-notes">
            <span>💡 提示：不加水印直接上架将采用 Ozon 原 CDN 直发，零图床成本；已审核入库的商品将自动配置设定的库存件数。</span>
          </div>

          <footer class="dialog-actions">
            <button class="button" @click="publishDialog = false">取消</button>
            <button
              class="button primary pub-submit-btn"
              :disabled="publishing || !checkedStoreCount || totalPlanned === 0 || overAllocated"
              @click="confirmPublish"
            >
              <UploadCloud :size="16" v-if="!publishing" />
              <span>{{ publishing ? '提交任务中…' : `确定上架 (${totalPlanned} 款 · ${checkedStoreCount} 店)` }}</span>
            </button>
          </footer>
        </section>
      </div>
    </teleport>
  </section>
</template>

<style scoped>
/* 布局对齐 BCS：页头/筛选/工具条/页脚固定，只有表格内部纵向滚动 */
.selection-page{padding:0;color:#1f2d3d;background:#f5f7fa;height:100%;display:flex;flex-direction:column}
.page-heading,.toolbar,footer,.pagination,.heading-actions,.batch{display:flex;align-items:center;justify-content:space-between;gap:12px}
.heading-actions,.batch{justify-content:flex-end}
.page-heading{margin-bottom:14px;flex-shrink:0}
h1{font-size:22px;font-weight:700;color:#1f2d3d}
.page-heading p,.muted,small{color:#8492a6;font-size:12px}
.button{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:4px;padding:7px 14px;font-size:13px;color:#5a6a7d;cursor:pointer;white-space:nowrap}
.button:hover:not(:disabled){color:#1a5fb4;border-color:#b9d4f5}
.button:disabled{opacity:.45;cursor:default}
.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.primary:hover:not(:disabled){background:#1667d1;color:white}
.filters{display:flex;align-items:center;flex-wrap:wrap;gap:10px;background:#f5f7fa;padding:0 0 12px;flex-shrink:0}
.filters input,.filters select{background:white;border:1px solid #dcdfe6;border-radius:4px;padding:7px 10px;font-size:13px;color:#1f2d3d;width:190px}
.filters input::placeholder{color:#a3aebd}
.search{display:flex;align-items:center;gap:6px;background:white;border:1px solid #dcdfe6;border-radius:4px;padding:0 10px;color:#a3aebd}
.search input{border:0;width:250px;padding:7px 0}
.search input:focus{box-shadow:none}
.offer-field{position:relative}
.offer-hints{position:absolute;top:100%;left:0;right:0;background:white;border:1px solid #e4e8ee;border-radius:4px;box-shadow:0 8px 24px #1f2d3d1f;z-index:20;margin-top:2px;max-height:220px;overflow:auto;list-style:none;padding:4px}
.offer-hints button{display:flex;justify-content:space-between;width:100%;border:0;background:none;padding:6px 8px;cursor:pointer;font-size:13px;color:#1f2d3d;border-radius:4px}
.offer-hints button:hover{background:#ecf5ff}
.offer-hints span{color:#8492a6;font-size:12px}
.filter-count{background:#1a73e8;color:white;border-radius:9px;font-size:11px;padding:0 6px;margin-left:4px}
.result-total{margin-left:auto;color:#8492a6;font-size:13px}
.advanced{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px 18px;background:white;border:1px solid #e4e8ee;border-radius:4px;padding:14px;margin-bottom:12px;flex-shrink:0}
.advanced label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.advanced select,.advanced input{border:1px solid #dcdfe6;border-radius:4px;padding:6px 8px;font-size:13px;color:#1f2d3d;background:white}
.advanced .range{display:flex;align-items:center;gap:6px}
.advanced .range input{width:100%}
.advanced .range i{color:#a3aebd}
.advanced-actions{display:flex;align-items:flex-end;gap:8px}
.range{display:flex;gap:7px;align-items:center}
.range input{width:118px}
.toolbar{padding:0 0 10px;font-size:13px;color:#5a6a7d;flex-shrink:0}
.table-scroll{overflow:auto;border:1px solid #e4e8ee;border-radius:4px;background:white;flex:1;min-height:0}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px;table-layout:fixed}
th,td{padding:10px 12px;border-bottom:1px solid #ebeef5;vertical-align:middle}
th{font-weight:600;background:#fafbfc;color:#606266;position:sticky;top:0;z-index:2;text-align:left}
th,.center{text-align:center}
.product,.check{position:sticky;left:0;background:white;z-index:1}
.check{left:0;width:38px;background:#fafbfc}
th.check{background:#fafbfc;z-index:3}
.product{left:38px}
th.product{background:#fafbfc;z-index:3}
.actions{position:sticky;right:0;background:white;z-index:1;text-align:right}
th.actions{background:#fafbfc;z-index:3;text-align:center}
.action-buttons{display:flex;gap:12px;justify-content:flex-end;align-items:center;white-space:nowrap}
.product-cell{display:flex;gap:10px;align-items:flex-start}
.thumb{position:relative;border:0;padding:0;background:#f5f7fa;border-radius:4px;width:56px;height:56px;flex-shrink:0;cursor:zoom-in;overflow:hidden}
.thumb:disabled{cursor:default}
.thumb img{width:100%;height:100%;object-fit:contain;display:block}
.thumb-empty{display:grid;place-items:center;height:100%;color:#a3aebd}
.zoom-hint{position:absolute;right:2px;bottom:2px;background:#1f2d3dcc;color:white;border-radius:3px;padding:1px;display:grid;place-items:center;opacity:0;transition:opacity .15s}
.thumb:hover .zoom-hint,.thumb:focus-visible .zoom-hint{opacity:1}
.product-meta{min-width:0;flex:1}
.product-title{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;line-height:1.45;font-weight:400;color:#1f2d3d}
.product-title:hover{color:#1a73e8}
.product-sub{display:flex;align-items:center;gap:6px;margin-top:4px;font-size:12px;color:#8492a6}
.fav{color:#f2b21b}
.dim{margin-left:auto;color:#a3aebd}
.source-cell{display:flex;gap:8px;align-items:flex-start}
.source-meta{min-width:0}
.cell-link{display:block;overflow:hidden;text-overflow:ellipsis;color:#1a73e8}
.source-price,.price-cell{display:flex;flex-direction:column;gap:2px;font-size:13px}
.source-price{color:#5a6a7d;margin-top:3px}
.source-price .dim{margin-left:6px}
.amount{font-variant-numeric:tabular-nums;font-weight:600;color:#1f2d3d}
.price-cell small{font-variant-numeric:tabular-nums}
.negative{color:#e64545}
.tag{display:inline-block;border-radius:3px;padding:3px 8px;font-size:12px;background:#f4f4f5;color:#909399;border:1px solid #ececf0}
.tag.green,.tag.confirmed{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.tag.purple{background:#f5f3ff;color:#7c3aed;border-color:#ddd6fe}
.tag.orange{background:#fff7ed;color:#ea580c;border-color:#fed7aa}
.tag.red,.tag.mismatch{background:#fef0f0;color:#e64545;border-color:#fde2e2}
.tag.blue{background:#ecf5ff;color:#1a73e8;border-color:#d9ecff}
.tag.unconfirmed{background:#f4f4f5;color:#909399;border-color:#ececf0}
.tag.safety.safe{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.tag.safety.warn{background:#fdf6ec;color:#e6a23c;border-color:#faecd8}
.tag.safety.risk{background:#fdf0e6;color:#f08a24;border-color:#fbe0c8}
.tag.safety.danger{background:#fef0f0;color:#e64545;border-color:#fde2e2}
.tag.safety.unknown{background:#f4f4f5;color:#909399;border-color:#ececf0}
.link{border:0;background:none;color:#1a73e8;cursor:pointer;font-size:13px;padding:0}
.link:hover{text-decoration:underline}
.empty{text-align:center;padding:55px 20px;color:#909399}
.pagination{display:flex;align-items:center;gap:6px;font-size:13px;color:#5a6a7d}
.total{font-size:13px;color:#5a6a7d}
.page-btn{min-width:30px;height:30px;padding:0 8px;border:1px solid #dcdfe6;background:white;border-radius:4px;color:#5a6a7d;font-size:13px;cursor:pointer}
.page-btn:hover:not(:disabled):not(.active){color:#1a73e8;border-color:#b9d4f5}
.page-btn.active{background:#1a73e8;border-color:#1a73e8;color:white;cursor:default}
.page-btn:disabled{opacity:.45;cursor:default}
.page-gap{min-width:20px;text-align:center;color:#a3aebd}
.page-size{height:30px;border:1px solid #dcdfe6;border-radius:4px;background:white;color:#5a6a7d;font-size:13px;padding:0 6px;cursor:pointer}
.error{padding:10px;background:#fef0f0;color:#e64545;margin-bottom:8px;border-radius:4px}
.error button{text-decoration:underline}
footer{padding:10px 2px 0;flex-shrink:0}
input:focus,select:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
.compare-tip{position:fixed;z-index:90;display:flex;gap:12px;background:white;border:1px solid #e4e8ee;border-radius:8px;padding:12px;box-shadow:0 12px 38px #1f2d3d26;pointer-events:none}
.compare-tip figure{margin:0}
.compare-tip figcaption{color:#334155;margin-bottom:6px;font-size:12px;font-weight:600}
.compare-tip .compare-img{box-sizing:border-box;width:220px;height:220px;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;background:#fff;display:grid;place-items:center}
.compare-tip .compare-img img{width:100%;height:100%;object-fit:contain;display:block}
.compare-tip .compare-img span{color:#94a3b8;font-size:12px}
.zoom-mask{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.zoom-box{margin:0;background:white;border-radius:8px;padding:14px;max-width:min(90vw,900px);max-height:92vh;display:flex;flex-direction:column}
.zoom-box figcaption{display:flex;align-items:center;justify-content:space-between;gap:16px;font-size:14px;font-weight:600;color:#1f2d3d;margin-bottom:10px}
.zoom-box img{max-width:100%;max-height:80vh;object-fit:contain;background:#f5f7fa;border-radius:4px}
.mask{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.dialog{width:min(560px,94vw);max-height:88vh;overflow:auto;background:white;border-radius:8px;padding:20px}
.dialog header{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.dialog h2{font-size:17px;font-weight:700}
.dialog .row{display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:13px;color:#5a6a7d;margin-bottom:12px}
.dialog .row-2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:12px}
.dialog .row-2 label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
/* 采集器管理：定宽网格，逐列对齐 */
.connector-dialog{width:min(1080px,96vw)}
.connector-dialog .hint{margin-bottom:14px}
.add-row{display:grid;grid-template-columns:1fr 1.4fr auto;gap:10px;margin-bottom:14px}
.add-row input{border:1px solid #dcdfe6;border-radius:4px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white}
.token-issued{background:#f0f9eb;border:1px solid #e1f3d8;border-radius:6px;padding:10px 12px;margin-bottom:14px}
.token-head{font-size:12px;color:#4caf50;margin-bottom:6px}
.token-row{display:flex;align-items:center;gap:8px}
.token-row code{flex:1;word-break:break-all;background:white;border:1px solid #dcdfe6;border-radius:4px;padding:6px 8px;font-size:12px}
.connector-list{border:1px solid #ebeef5;border-radius:6px;overflow-x:auto}
.connector-head,.connector-row{display:grid;grid-template-columns:110px 235px 330px 44px 125px 52px 172px;align-items:center;gap:10px;padding:9px 12px;min-width:1120px}
.connector-head{background:#f5f7fa;font-size:12px;color:#8492a6;font-weight:600;white-space:nowrap}
.connector-row{border-top:1px solid #ebeef5;font-size:12px;color:#1f2d3d}
.connector-row:nth-child(odd){background:#fafbfc}
.connector-row input{border:1px solid transparent;background:transparent;border-radius:4px;padding:5px 6px;font-size:12px;color:#1f2d3d;width:100%}
.connector-row input:hover{border-color:#e4e7ed;background:white}
.connector-row input:focus{border-color:#1a73e8;background:white;outline:none}
.cell-token{display:flex;align-items:center;gap:8px;min-width:0}
.cell-token .token{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;background:#f5f7fa;border-radius:3px;padding:4px 6px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11px;letter-spacing:-0.2px}
.cell-token .link{flex:none;white-space:nowrap}
.cell-id .mini,.cell-token .mini{font-size:11px;color:#5a6a7d}
.cell-num{text-align:center}
.cell-time{color:#8492a6;white-space:nowrap}
.cell-state{text-align:center}
.cell-ops{display:flex;gap:6px;flex-wrap:nowrap;justify-content:flex-end}
.cell-ops .button{padding:4px 8px;font-size:12px;white-space:nowrap}
.link{border:none;background:none;color:#1a73e8;cursor:pointer;font-size:12px;padding:0}
.link:hover{text-decoration:underline}
.dialog code{background:#f5f7fa;border-radius:3px;padding:1px 4px}
.publish-dialog{width:min(520px,94vw)}
.publish-form{display:grid;grid-template-columns:1fr 1fr;gap:12px 14px;margin:14px 0}
.publish-form .pf-field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.publish-form .pf-field:first-child{grid-column:1/-1}
.publish-form select,.publish-form input{border:1px solid #dcdfe6;border-radius:6px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white;width:100%}
.dialog textarea,.dialog input[type=time],.dialog input[type=number],.dialog select{border:1px solid #dcdfe6;border-radius:4px;padding:7px 9px;font-size:13px;color:#1f2d3d;width:100%;background:white}
.dialog textarea{margin-top:6px}
.weekdays{display:flex;gap:6px}
.chip{width:30px;height:30px;border:1px solid #dcdfe6;background:white;border-radius:4px;cursor:pointer;color:#5a6a7d;font-size:13px}
.chip.on{background:#1a73e8;border-color:#1a73e8;color:white}
.tiers{width:100%;border-collapse:collapse;font-size:13px}
.tiers th,.tiers td{padding:8px;border-bottom:1px solid #ebeef5;text-align:left}
.safety-note{background:#eef5ff;border:1px solid #d9ecff;border-radius:6px;padding:12px 14px;font-size:12px;color:#4b5563;line-height:1.7;margin-bottom:14px}
.safety-formula{background:#f7f8fa;border:1px solid #eef0f3;border-radius:6px;padding:10px 14px;font-size:13px;color:#5a6a7d;margin-bottom:16px}
.tiers-head,.tier-row{display:grid;grid-template-columns:1fr 160px 60px;gap:12px;align-items:center}
.tiers-head{font-size:12px;color:#8492a6;padding:0 0 8px}
.tier-row{padding:6px 0}
.tier-ratio{display:flex;align-items:center;gap:8px}
.tier-ratio input{width:90px;text-align:right}
.tier-ratio span{color:#8492a6}
.tier-del{border:0;background:none;color:#e64545;cursor:pointer;font-size:13px;padding:0;text-align:left}
.tier-rest{display:flex;align-items:center;gap:12px;font-size:13px;color:#8492a6;padding:8px 0}
.tier-danger{background:#fef0f0;color:#e64545;border:1px solid #fde2e2;border-radius:3px;padding:2px 8px;font-size:12px}
.tier-add{width:100%;border:1px dashed #c8d0da;background:white;border-radius:6px;padding:8px;color:#5a6a7d;cursor:pointer;font-size:13px;margin-top:4px}
.tier-add:hover{color:#1a73e8;border-color:#91caff}
.example{background:#f7f8fa;border:1px solid #eef0f3;border-radius:6px;padding:14px;margin-top:14px}
.example-title{font-size:13px;font-weight:600;color:#1f2d3d;margin-bottom:10px}
.example-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13px;color:#5a6a7d}
.example-row input{width:90px;text-align:right}
.example-pct{color:#8492a6}
.dialog-actions{display:flex;justify-content:flex-end;gap:10px;margin-top:16px}
.hint{font-size:12px;color:#8492a6;margin-top:10px}

/* 多店铺智能上架高级弹窗样式 */
.publish-dialog-pro{width:min(860px,96vw);max-height:90vh;display:flex;flex-direction:column;padding:22px;background:#ffffff;border-radius:12px;box-shadow:0 20px 48px rgba(15,23,42,0.18)}
.pub-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid #edf2f7}
.pub-title-group{display:flex;align-items:center;gap:10px}
.pub-badge{background:linear-gradient(135deg,#e0edff,#d1e4ff);color:#1a73e8;font-size:11px;font-weight:600;padding:3px 8px;border-radius:6px;border:1px solid #c2dbff}
.pub-header h2{font-size:18px;font-weight:700;color:#1e293b;margin:0}

/* Segmented Control 模式切换栏 */
.mode-tabs{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;background:#f1f5f9;padding:4px;border-radius:8px;margin-bottom:14px}
.mode-tab{display:flex;align-items:center;justify-content:center;gap:6px;padding:8px 12px;border:none;background:transparent;border-radius:6px;color:#64748b;font-size:13px;font-weight:500;cursor:pointer;transition:all .18s ease}
.mode-tab:hover{color:#0f172a;background:rgba(255,255,255,0.6)}
.mode-tab.active{background:#ffffff;color:#1a73e8;font-weight:600;box-shadow:0 2px 6px rgba(0,0,0,0.06)}
.tab-tag.rec{background:#22c55e;color:#ffffff;font-size:10px;padding:1px 5px;border-radius:4px;font-weight:600}

/* 汇总数据卡片 */
.pub-summary-banner{display:flex;align-items:center;justify-content:space-around;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 16px;margin-bottom:12px}
.sum-item{display:flex;flex-direction:column;align-items:center;gap:2px}
.sum-lbl{font-size:12px;color:#64748b}
.sum-val{font-size:18px;font-weight:700;color:#0f172a;background:none;border:none}
.sum-val small{font-size:11px;font-weight:400;color:#94a3b8;margin-left:2px}
.sum-val.val-primary{color:#2563eb}
.sum-val.val-success{color:#16a34a}
.sum-val.val-muted{color:#94a3b8}
.sum-divider{width:1px;height:24px;background:#e2e8f0}

/* 警示条 */
.alert-strip{display:flex;align-items:center;gap:8px;padding:8px 12px;border-radius:6px;font-size:12px;margin-bottom:12px;line-height:1.5}
.alert-strip.warning{background:#fffbeb;color:#b45309;border:1px solid #fef3c7}
.alert-strip.danger{background:#fef2f2;color:#b91c1c;border:1px solid #fee2e2}

/* 店铺表格 */
.pub-table-wrap{border:1px solid #e2e8f0;border-radius:8px;overflow-x:auto;max-height:280px;overflow-y:auto;margin-bottom:10px}
.pub-table{width:100%;border-collapse:collapse;font-size:13px;text-align:left}
.pub-table thead{background:#f8fafc;position:sticky;top:0;z-index:2}
.pub-table th{padding:10px 12px;font-weight:600;color:#475569;border-bottom:1px solid #e2e8f0}
.pub-table td{padding:9px 12px;border-bottom:1px solid #f1f5f9;color:#334155;vertical-align:middle}
.pub-table tr:hover td{background:#fafafa}
.pub-table tr.disabled td{opacity:.45;background:#fcfcfc}

.store-cell{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.store-name{font-weight:600;color:#1e293b}
.store-id-tag{font-size:11px;color:#64748b;background:#f1f5f9;padding:1px 5px;border-radius:3px}
.store-cur-tag{font-size:10px;color:#0284c7;background:#e0f2fe;padding:1px 4px;border-radius:3px}

.mini-select,.mini-input{border:1px solid #cbd5e1;border-radius:4px;padding:5px 8px;font-size:12px;color:#1e293b;background:#ffffff;width:100%}
.mini-select:focus,.mini-input:focus{border-color:#3b82f6;outline:none;box-shadow:0 0 0 2px rgba(59,130,246,0.15)}
.mini-input.over-quota{border-color:#ef4444;color:#b91c1c;background:#fff5f5}

.limit-pill{display:inline-flex;align-items:center;gap:4px;background:#f0fdf4;color:#15803d;border:1px solid #bbf7d0;padding:2px 8px;border-radius:12px;font-size:11px}
.limit-pill strong{color:#16a34a;font-weight:700}
.limit-pill small{color:#64748b}
.limit-pill.tight{background:#fffbeb;color:#b45309;border-color:#fde68a}
.limit-pill.tight strong{color:#d97706}
.limit-pill.zero{background:#fef2f2;color:#b91c1c;border-color:#fecaca}
.limit-pill.zero strong{color:#dc2626}
.limit-err{font-size:11px;color:#ef4444}
.limit-na{font-size:11px;color:#94a3b8}

.pub-notes{font-size:12px;color:#64748b;background:#f8fafc;padding:8px 12px;border-radius:6px;line-height:1.5;margin-bottom:12px}
.pub-submit-btn{display:inline-flex;align-items:center;gap:6px;padding:8px 20px;font-weight:600}
</style>
