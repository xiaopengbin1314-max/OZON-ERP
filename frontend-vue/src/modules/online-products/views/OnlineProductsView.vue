<script setup lang="ts">
/**
 * 在线商品页（纯 Vue 版，替代原 legacy online-products.js 挂载）。
 *
 * 功能对齐老版：状态 Tab 筛选、关键词/分组/店铺筛选、内容评分、批量编辑/分组/删除、
 * 单项「编辑商品」（反向读取 Ozon 完整信息后进共享编辑器）/「价格库存」快速改价改库存并推送、
 * 「同步」单条回读、导出 CSV、查看详情、删除。
 * 价格统一人民币；库存/价格变更推送 Ozon。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import {
  Download, Loader2, MoreHorizontal, Pencil, Search, Trash2, Wand2,
} from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'
import AttributeEditDialog from '../components/AttributeEditDialog.vue'
import BatchOptimizeDialog from '../components/BatchOptimizeDialog.vue'
import MaterialsAutofillDialog from '../components/MaterialsAutofillDialog.vue'
import ContentRatingDialog from '../components/ContentRatingDialog.vue'
import PriceDetailDialog from '../components/PriceDetailDialog.vue'
import ProductOptimizationStatus, { type ListingOptimizationStatus } from '../components/ProductOptimizationStatus.vue'

interface WarehouseItem {
  warehouseId: string
  name: string
  mode?: string
  stock: number
  status?: string
}

interface OnlineItem {
  id: number
  ozonOfferId?: string
  sku: string
  title: string
  image: string
  group: string
  rating: string
  contentScore: number | null
  optimizationStatus?: ListingOptimizationStatus
  contentGroups?: { groups?: unknown[]; rating?: number; syncedAt?: string } | null
  priceDetail?: {
    salePrice?: number | null
    oldPrice?: number | null
    promoPrice?: number | null
    minPrice?: number | null
    minPriceValidUntil?: string | null
    commissionPercent?: number | null
    commissionAmount?: number | null
    saleSchema?: string
    competitorPrice?: number | null
    priceIndexColor?: string
    currency?: string
    syncedAt?: string
  } | null
  status: string
  price: number
  originalPrice: number
  sales: number
  stock: number
  stocks?: WarehouseItem[] | null
  category: string
  store: string
  publisher: string
  time: string
  note: string
  sourceId: string
  productId: string
  mergeNo: string
  skuId: string
  ozonSkuId: string
  platformSku: string
  sourceLink: string
  sourceName: string
  ozonStatus: string
}

const STATUS_TABS = [
  { value: '', label: '全部' },
  { value: 'onsale', label: '在售中' },
  { value: 'ready', label: '准备销售' },
  { value: 'reviewing', label: '审核中' },
  { value: 'rejected', label: '审核不通过' },
  { value: 'offline', label: '已下架' },
  { value: 'archived', label: '已归档' },
]
const STATUS_LABELS: Record<string, string> = {
  onsale: '在售中', ready: '准备销售', reviewing: '审核中',
  rejected: '审核不通过', offline: '已下架', archived: '已归档',
}
const GROUP_OPTIONS = ['3C数码', '家居家纺', '穿戴设备', '美妆工具', '运动户外', '未分组']

const rows = ref<OnlineItem[]>([])
const stats = ref<Record<string, number>>({})
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const loading = ref(false)
const busy = ref(false)
const syncing = ref(false)
const exporting = ref(false)
const error = ref('')
const selected = ref<Set<number>>(new Set())
const attributeEditIds = ref<number[] | null>(null)
const activeStatus = ref('')
const filters = reactive({ keyword: '', group: '', store: '' })
const groups = ref<string[]>([])
const stores = ref<string[]>([])
let requestId = 0

const allSelected = computed(() => rows.value.length > 0 && rows.value.every(r => selected.value.has(r.id)))
const tabCounts = computed<Record<string, number>>(() => ({ ...stats.value, '': total.value }))

function money(value: number | null | undefined) {
  return value == null ? '-' : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}
function scoreColor(score: number) { return score >= 80 ? '#16803c' : score >= 50 ? '#1a73e8' : '#c73535' }
function scoreText(value?: number | null) { return value == null ? '—' : Number(value).toFixed(Number(value) % 1 ? 1 : 0) }
/** 官方还没回读时，列表先展示预计分并明确标注，不把它当成实时分数。 */
function projectedScore(row: OnlineItem): number | null {
  const status = row.optimizationStatus
  if (!status || status.scoreSynced || status.scoreExpected == null) return null
  return status.scoreExpected
}
/** 环上优先显示预计分（与 BCS 一致），官方回读后自然切回官方分。 */
function ringScore(row: OnlineItem): number | null {
  return projectedScore(row) ?? row.contentScore
}

const tableViewport = ref<HTMLDivElement | null>(null)
const productTable = ref<HTMLTableElement | null>(null)
const horizontalRail = ref<HTMLDivElement | null>(null)
const railContentWidth = ref(0)
const canScrollHorizontally = ref(false)
let tableResizeObserver: ResizeObserver | undefined

function measureHorizontalRail() {
  const viewport = tableViewport.value
  const rail = horizontalRail.value
  if (!viewport || !rail) return
  const overflow = viewport.scrollWidth - viewport.clientWidth
  canScrollHorizontally.value = overflow > 0
  // Match both scroll ranges even when the table reserves a vertical scrollbar gutter.
  railContentWidth.value = rail.clientWidth + Math.max(0, overflow)
  void nextTick(syncRailFromTable)
}
function syncRailFromTable() {
  const viewport = tableViewport.value
  const rail = horizontalRail.value
  if (viewport && rail && rail.scrollLeft !== viewport.scrollLeft) rail.scrollLeft = viewport.scrollLeft
}
function onTableScroll() {
  syncRailFromTable()
  closeRatingHover()
  closeMoreMenu()
}
function onRailScroll() {
  const viewport = tableViewport.value
  const rail = horizontalRail.value
  if (viewport && rail && viewport.scrollLeft !== rail.scrollLeft) viewport.scrollLeft = rail.scrollLeft
}
function resetTableVerticalScroll() {
  if (tableViewport.value) tableViewport.value.scrollTop = 0
}

async function load(preserveSelection = false) {
  const id = ++requestId
  loading.value = true
  error.value = ''
  try {
    // 真实分页：889 条全量渲染会让 DOM 膨胀到 13 万像素高、操作列点击明显掉帧，
    // 因此按 page/pageSize 分页拉取（后端 pageSize 上限 5000）。
    const params: Record<string, string | number> = { page: page.value, pageSize: pageSize.value }
    if (activeStatus.value) params.status = activeStatus.value
    if (filters.group) params.group = filters.group
    if (filters.store) params.store = filters.store
    if (filters.keyword) params.keyword = filters.keyword
    const response = await http.get<{ list: OnlineItem[]; total: number }>('/api/online-products', { params })
    if (id !== requestId) return
    rows.value = response.data.list
    total.value = response.data.total
    selected.value = preserveSelection ? new Set(rows.value.filter(row => selected.value.has(row.id)).map(row => row.id)) : new Set()
    const statResponse = await http.get<{ stats: Record<string, number>; total: number }>('/api/online-products/stats')
    if (id === requestId) stats.value = statResponse.data.stats || {}
  } catch (e) {
    if (id === requestId) { error.value = (e as Error).message; rows.value = [] }
  } finally { if (id === requestId) loading.value = false }
}
function goPage(target: number) {
  const max = Math.max(1, Math.ceil(total.value / pageSize.value))
  const next = Math.min(Math.max(1, target), max)
  if (next === page.value) return
  page.value = next
  resetTableVerticalScroll()
  void load()
}
function changePageSize(ev: Event) {
  const next = Number((ev.target as HTMLSelectElement).value) || 50
  pageSize.value = next
  apply()
}
async function loadOptions() {
  try {
    const response = await http.get<{ list: OnlineItem[] }>('/api/online-products', { params: { page: 1, pageSize: 1000 } })
    const list = response.data.list || []
    groups.value = [...new Set(list.map(item => item.group).filter(Boolean))] as string[]
    stores.value = [...new Set(list.map(item => item.store).filter(Boolean))] as string[]
  } catch { /* 忽略：筛选下拉缺失不阻断页面 */ }
}
function applyStatus(value: string) { activeStatus.value = value; apply() }
function apply() {
  page.value = 1
  resetTableVerticalScroll()
  void load()
}
function reset() {
  filters.keyword = ''; filters.group = ''; filters.store = ''
  activeStatus.value = ''
  apply()
}
function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(rows.value.map(r => r.id))
}
function toggle(id: number) {
  const next = new Set(selected.value)
  next.has(id) ? next.delete(id) : next.add(id)
  selected.value = next
}

// ===== 单项：价格库存快速编辑（推送 Ozon）=====
const showPriceStock = ref(false)
const editorItem = ref<OnlineItem | null>(null)
const editForm = reactive({ price: 0, originalPrice: 0, stock: 0, group: '', note: '' })
function openPriceStock(item: OnlineItem) {
  editorItem.value = item
  editForm.price = Number(item.price || 0)
  editForm.originalPrice = Number(item.originalPrice || 0)
  editForm.stock = Number(item.stock || 0)
  editForm.group = item.group || '未分组'
  editForm.note = item.note || ''
  showPriceStock.value = true
}
async function savePriceStock() {
  const item = editorItem.value
  if (!item) return
  if (!Number.isFinite(editForm.price) || editForm.price < 0 || !Number.isInteger(editForm.stock) || editForm.stock < 0) {
    toast('价格和库存格式不正确', 'error'); return
  }
  busy.value = true
  try {
    await http.put(`/api/online-products/${item.id}`, { group: editForm.group, note: editForm.note })
    if (editForm.price !== Number(item.price || 0) || editForm.originalPrice !== Number(item.originalPrice || 0)) {
      await http.put(`/api/online-products/${item.id}/price`, { price: editForm.price, oldPrice: editForm.originalPrice })
    }
    if (editForm.stock !== Number(item.stock || 0)) {
      await http.put(`/api/online-products/${item.id}/stock`, { stock: editForm.stock })
    }
    await http.post(`/api/online-products/${item.id}/sync`)
    showPriceStock.value = false
    toast('已保存并从 Ozon 回读确认', 'success')
    await load()
  } catch (e) { toast('保存失败：' + (e as Error).message, 'error') }
  finally { busy.value = false }
}

// ===== 单项：同步 =====
async function syncOne(item: OnlineItem) {
  busy.value = true
  try {
    await http.post(`/api/online-products/${item.id}/sync`)
    toast('商品信息同步成功', 'success')
    await load()
  } catch (e) { toast('同步失败：' + (e as Error).message, 'error') }
  finally { busy.value = false }
}

// ===== 单项：编辑商品（反向读取 Ozon 完整资料后进共享编辑器）=====
// legacy 编辑器资源（lucide + store + modal + collect.js 约 1.1MB）首次注入较慢，
// 这里做一次预热缓存，后续点击直接命中已加载状态。
let legacyWarmPromise: Promise<{ loadLegacyCollect: () => Promise<void>; installLegacyApi: () => void }> | null = null

function ensureLegacyEditor() {
  if (!legacyWarmPromise) {
    legacyWarmPromise = Promise.all([
      import('@/legacy/collect/loader'),
      import('@/legacy/collect/adapter'),
    ]).then(async ([loader, adapter]) => {
      adapter.installLegacyApi()
      await loader.loadLegacyCollect()
      return { loadLegacyCollect: loader.loadLegacyCollect, installLegacyApi: adapter.installLegacyApi }
    }).catch((e) => {
      legacyWarmPromise = null
      throw e
    })
  }
  return legacyWarmPromise
}

function preloadLegacyEditor() {
  const run = () => { void ensureLegacyEditor().catch(() => {}) }
  const w = window as unknown as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }
  if (typeof w.requestIdleCallback === 'function') w.requestIdleCallback(run, { timeout: 3000 })
  else setTimeout(run, 1200)
}

// 打开编辑器期间的全屏轻量遮罩：legacy 编辑器要注入约 1.1MB 资源并批量拉类目属性，
// 首次点击到面板出现约 9 秒，必须给即时反馈，否则用户会以为按钮没反应。
const editorOpening = ref<OnlineItem | null>(null)

function waitForEditorPanel(maxMs = 25000): Promise<boolean> {
  const start = Date.now()
  return new Promise((resolve) => {
    const tick = () => {
      if (document.querySelector('.modal-overlay')) { resolve(true); return }
      if (Date.now() - start > maxMs) { resolve(false); return }
      setTimeout(tick, 120)
    }
    tick()
  })
}

async function editProduct(item: OnlineItem) {
  if (editorOpening.value) return
  busy.value = true
  editorOpening.value = item
  try {
    const [editor, response] = await Promise.all([
      ensureLegacyEditor(),
      http.get(`/api/online-products/${item.id}/edit-data`),
    ])
    editor.installLegacyApi()
    const editProductFn = (window as unknown as { editProduct?: (id: string, opts: unknown) => void }).editProduct
    if (typeof editProductFn !== 'function') {
      toast('共享编辑器未就绪', 'error')
      return
    }
    if (response.data?._offlineDraft) {
      toast('Ozon 读取超时，已用本地镜像打开只读草稿；恢复网络后请重新打开再更新', 'info')
    }
    editProductFn(String(item.id), { product: response.data, editorMode: 'online', skipFetch: true })
    // 等 legacy 面板真正挂载后再撤遮罩，避免中间出现一段空白无反馈
    const mounted = await waitForEditorPanel()
    if (!mounted) toast('编辑器打开超时，请重试')
  } catch (e) {
    toast('读取失败：' + (e as Error).message, 'error')
  } finally {
    editorOpening.value = null
    busy.value = false
  }
}

// ===== 单项：查看详情 =====
const detailItem = ref<OnlineItem | null>(null)
function viewDetail(item: OnlineItem) { detailItem.value = item }

// ===== 单项：资料自动填写（粘贴资料 → 按类目字典校验 → 直接写属性）=====
const autofillItem = ref<OnlineItem | null>(null)
function openAutofill() {
  const ids = [...selected.value]
  if (ids.length !== 1) { toast('资料自动填写一次只处理一个商品', 'info'); return }
  const target = rows.value.find((row) => String(row.id) === String(ids[0]))
  if (!target) { toast('未找到选中的商品', 'error'); return }
  autofillItem.value = target
}

// ===== 批量：编辑（价格/分组/状态/备注）=====
const showBatch = ref(false)
const batchForm = reactive({ priceMode: '', fixedPrice: '', group: '', status: '', note: '' })
function openBatch() {
  if (!selected.value.size) { toast('请先选择商品', 'info'); return }
  batchForm.priceMode = ''; batchForm.fixedPrice = ''; batchForm.group = ''; batchForm.status = ''; batchForm.note = ''
  showBatch.value = true
}
async function applyBatch() {
  const ids = [...selected.value]
  busy.value = true
  try {
    const updates: Record<string, unknown> = {}
    if (batchForm.group) updates.group = batchForm.group
    if (batchForm.status) updates.status = batchForm.status
    if (batchForm.note) updates.note = batchForm.note
    if (Object.keys(updates).length) await http.post('/api/online-products/batch/update', { ids, updates })
    if (batchForm.priceMode) {
      toast('价格调整需逐个商品推送 Ozon，请在「价格库存」里修改', 'info')
    }
    showBatch.value = false
    toast(`已更新 ${ids.length} 条商品`, 'success')
    await load()
  } catch (e) { toast('批量更新失败：' + (e as Error).message, 'error') }
  finally { busy.value = false }
}
async function batchDelete() {
  const ids = [...selected.value]
  if (!ids.length) { toast('请先选择商品', 'info'); return }
  if (!window.confirm(`确定删除选中的 ${ids.length} 个商品？`)) return
  busy.value = true
  try {
    await http.post('/api/online-products/batch/delete', { ids })
    toast(`已删除 ${ids.length} 个商品`, 'success')
    await load()
  } catch (e) { toast('批量删除失败：' + (e as Error).message, 'error') }
  finally { busy.value = false }
}
async function deleteOne(item: OnlineItem) {
  if (!window.confirm(`确定删除商品「${item.sku}」？不可恢复。`)) return
  try {
    await http.delete(`/api/online-products/${item.id}`)
    toast('商品已删除', 'success')
    await load()
  } catch (e) { toast('删除失败：' + (e as Error).message, 'error') }
}

// ===== 操作列：归档 / 复制 / 监控（均走后端真实接口）=====
const archivingId = ref<number | null>(null)
const duplicatingId = ref<number | null>(null)
const monitoringId = ref<number | null>(null)

/** 已归档的商品再点「归档」= 取消归档。 */
function isArchived(row: OnlineItem) {
  return String(row.status || '') === 'archived'
}

async function archiveOne(row: OnlineItem) {
  if (archivingId.value != null) return
  const archived = !isArchived(row)
  const label = archived ? '归档' : '取消归档'
  if (archived && !window.confirm(`确定把「${row.title || row.sku}」归档到 Ozon？归档后可在同一入口取消归档。`)) return
  archivingId.value = row.id
  try {
    const { data: res } = await http.post<{ message?: string }>(`/api/online-products/${row.id}/archive`, { archived })
    toast(res?.message || `已${label}`, 'success')
    await load()
  } catch (e) {
    toast(`${label}失败：` + (e as Error).message, 'error')
  } finally {
    archivingId.value = null
  }
}

async function duplicateOne(row: OnlineItem) {
  if (duplicatingId.value != null) return
  duplicatingId.value = row.id
  try {
    const { data: res } = await http.post<{ product?: { id?: string }; existed?: boolean; message?: string }>(
      `/api/online-products/${row.id}/duplicate`,
    )
    toast(res?.message || '已复制', 'success')
  } catch (e) {
    toast('复制失败：' + (e as Error).message, 'error')
  } finally {
    duplicatingId.value = null
  }
}

async function monitorOne(row: OnlineItem) {
  if (monitoringId.value != null) return
  monitoringId.value = row.id
  try {
    const { data: res } = await http.post<{ message?: string; created?: boolean }>(`/api/online-products/${row.id}/monitor`)
    toast(res?.message || '已加入监控', 'success')
  } catch (e) {
    toast('加入监控失败：' + (e as Error).message, 'error')
  } finally {
    monitoringId.value = null
  }
}

// ===== BCS 价格列口径（销售 / 划线 / 促销 / 对手 / 最低 / 有效期 / 指数）=====
function saleOf(row: OnlineItem): number {
  return Number(row.priceDetail?.salePrice ?? row.price ?? 0)
}
function oldOf(row: OnlineItem): number {
  return Number(row.priceDetail?.oldPrice ?? row.originalPrice ?? 0)
}
function promoOf(row: OnlineItem): number {
  const promo = Number(row.priceDetail?.promoPrice ?? 0)
  return promo > 0 ? promo : saleOf(row)
}
function competitorOf(row: OnlineItem): number | null {
  const value = row.priceDetail?.competitorPrice
  return value == null || Number(value) <= 0 ? null : Number(value)
}
function minOf(row: OnlineItem): number | null {
  const value = row.priceDetail?.minPrice
  return value == null || Number(value) <= 0 ? null : Number(value)
}
function minValidOf(row: OnlineItem): string {
  const raw = String(row.priceDetail?.minPriceValidUntil || '').trim()
  if (!raw) return ''
  return raw.replace('T', ' ').slice(0, 16)
}
/** 可选价格：null/0 显示「--」（与 BCS 一致），区别于真实 0 价。 */
function optionalMoney(value: number | null | undefined) {
  return value == null || Number(value) <= 0 ? '--' : money(value)
}

/** 币种：取价格明细里的真实 currency_code，缺省按本 ERP 的人民币口径显示 CNY。 */
function currencyOf(row: OnlineItem) {
  const code = String(row.priceDetail?.currency || '').trim().toUpperCase()
  return code || 'CNY'
}

/**
 * Ozon 官方价格指数颜色 → 有利 / 一般 / 不利。
 * Ozon 实际返回的是带前缀的枚举（COLOR_INDEX_RED / COLOR_INDEX_GREEN / COLOR_INDEX_YELLOW），
 * WITHOUT_INDEX 表示 Ozon 尚未给出指数，此时不显示标签（不臆测）。
 */
function priceIndexTag(row: OnlineItem): { text: string; kind: 'good' | 'mid' | 'bad' } | null {
  const raw = String((row.priceDetail as Record<string, unknown> | null | undefined)?.priceIndexColor ?? '')
    .trim()
    .toUpperCase()
  const color = raw.startsWith('COLOR_INDEX_') ? raw.slice('COLOR_INDEX_'.length) : raw
  if (color === 'GREEN') return { text: '有利', kind: 'good' }
  if (color === 'YELLOW') return { text: '一般', kind: 'mid' }
  if (color === 'RED') return { text: '不利', kind: 'bad' }
  return null
}

// ===== BCS 库存列：总量 + 铅笔直改弹窗（按仓）+ 查看更多明细 =====
interface StockEditRow extends WarehouseItem { input: string }

function displayStocks(row: OnlineItem): WarehouseItem[] {
  if (row.stocks?.length) return row.stocks
  return row.stock > 0
    ? [{ warehouseId: '', name: row.store || '默认仓库', mode: 'OGL', stock: row.stock }]
    : []
}
function stockModeLabel(mode?: string): string {
  const raw = String(mode || '').trim()
  if (!raw) return ''
  const key = raw.toLowerCase()
  if (key === 'ogl' || key === 'fbs') return 'OGL'
  if (key === 'rfbs') return 'rFBS'
  if (key === 'fbp') return 'fbp'
  if (key === 'fbo') return 'FBO'
  return raw
}
/** 表格预览按库存从高到低，保证有货仓库优先露出（与 BCS 一致）。 */
function sortedStocks(row: OnlineItem): WarehouseItem[] {
  return [...displayStocks(row)].sort((a, b) => Number(b.stock || 0) - Number(a.stock || 0))
}
function stockPreview(row: OnlineItem): WarehouseItem[] {
  return sortedStocks(row).slice(0, 2)
}
function hasMoreStocks(row: OnlineItem): boolean {
  return displayStocks(row).length > 2
}
function stocksText(row: OnlineItem): string {
  const list = displayStocks(row)
  if (!list.length) return row.stock > 0 ? String(row.stock) : '-'
  return list.map(w => (w.name || w.warehouseId) + (w.mode ? ' - ' + stockModeLabel(w.mode) : '') + '：' + w.stock).join('；')
}

const stockEditItem = ref<OnlineItem | null>(null)
const stockEditRows = ref<StockEditRow[]>([])
const stockEditSaving = ref(false)
const detailStockItem = ref<OnlineItem | null>(null)
/** 弹窗总库存：空输入按原库存计，与 BCS 修改库存弹窗一致。 */
const stockEditTotal = computed(() =>
  stockEditRows.value.reduce((sum, w) => {
    const text = w.input.trim()
    return sum + (text === '' ? Number(w.stock || 0) : Number(text) || 0)
  }, 0),
)
/** BCS：输入框为空表示不改；只要没有真实改动，“确定”保持禁用。 */
const stockEditDirty = computed(() =>
  stockEditRows.value.some(w => {
    const text = w.input.trim()
    return text !== '' && Number(text) !== Number(w.stock || 0)
  }),
)

async function openStockEdit(row: OnlineItem) {
  stockEditItem.value = row
  stockEditRows.value = sortedStocks(row).map(w => ({ ...w, input: '' }))
  try {
    const res = await http.get<{ warehouses?: WarehouseItem[] }>('/api/online-products/' + row.id + '/warehouses')
    const list = res.data?.warehouses || []
    if (list.length) {
      stockEditRows.value = list.map(w => ({
        warehouseId: String(w.warehouseId || ''),
        name: w.name || String(w.warehouseId || ''),
        mode: w.mode || '',
        stock: Number(w.stock || 0),
        input: '',
      })).sort((a, b) => Number(b.stock || 0) - Number(a.stock || 0))
    }
  } catch {
    // 拉取仓库失败时降级用列表已同步的分仓库存，弹窗仍可编辑
  }
}

async function saveStockEdit() {
  const item = stockEditItem.value
  if (!item || stockEditSaving.value) return
  const changed: StockEditRow[] = []
  for (const w of stockEditRows.value) {
    const text = w.input.trim()
    if (text === '') continue
    if (!/^[0-9]+$/.test(text)) {
      toast('仓库「' + (w.name || w.warehouseId) + '」库存必须是非负整数', 'error')
      return
    }
    if (Number(text) !== Number(w.stock || 0)) changed.push(w)
  }
  if (!changed.length) { stockEditItem.value = null; return }
  stockEditSaving.value = true
  try {
    if (changed.some(w => !w.warehouseId)) {
      await http.put('/api/online-products/' + item.id + '/stock', { stock: Number(changed[0].input.trim()) })
    } else {
      await http.put('/api/online-products/' + item.id + '/stock', {
        stocks: changed.map(w => ({ warehouseId: w.warehouseId, stock: Number(w.input.trim()) })),
      })
    }
    await http.post('/api/online-products/' + item.id + '/sync')
    stockEditItem.value = null
    toast('库存已更新并推送 Ozon', 'success')
    await load()
  } catch (e) {
    toast('库存更新失败：' + (e as Error).message, 'error')
  } finally {
    stockEditSaving.value = false
  }
}

function openStockDetail(row: OnlineItem) {
  detailStockItem.value = row
}

/** 类目路径：数据已是 "L1 > L2 > L3"，展示时统一用 ">" 紧凑连接。 */
function categoryPath(value: string) {
  const text = String(value || '').trim()
  if (!text) return ''
  return text.split('>').map(part => part.trim()).filter(Boolean).join(' > ')
}

// ===== 内容评级 / 售价明细弹窗（BCS 同款）=====
const ratingItem = ref<OnlineItem | null>(null)
const priceItem = ref<OnlineItem | null>(null)
/** 圆环周长：r=18 → 2πr ≈ 113.1 */
const RING_LENGTH = 2 * Math.PI * 18
const refreshingId = ref<number | null>(null)

/** 环形单元格右侧的小刷新：强制从 Ozon 重拉该商品评级并就地回填 */
async function refreshRating(item: OnlineItem) {
  if (refreshingId.value != null) return
  refreshingId.value = item.id
  try {
    const res = await http.get<{ rating?: number; groups?: unknown[]; syncedAt?: string }>(
      `/api/online-products/${item.id}/content-rating`,
      { params: { refresh: true } },
    )
    const data = res.data
    if (typeof data?.rating === 'number') item.contentScore = data.rating
    if (data?.groups) item.contentGroups = data as OnlineItem['contentGroups']
    toast(`已刷新内容评级：${item.contentScore != null ? Number(item.contentScore).toFixed(1) : '-'}`, 'success')
    if (ratingItem.value?.id === item.id) ratingItem.value = { ...item }
  } catch (e: any) {
    toast(e?.message || '刷新内容评级失败', 'error')
  } finally {
    refreshingId.value = null
  }
}

// ===== 悬停查看完整评级面板，与点击明细复用同一个组件 =====
const hoverItem = ref<OnlineItem | null>(null)
const hoverPos = reactive({ top: 12, left: 12 })
let hoverCloseTimer: ReturnType<typeof setTimeout> | undefined

function keepRatingHover() {
  clearTimeout(hoverCloseTimer)
  hoverCloseTimer = undefined
}
function closeRatingHover() {
  keepRatingHover()
  hoverItem.value = null
}
function hideRatingHover() {
  keepRatingHover()
  hoverCloseTimer = setTimeout(() => {
    hoverCloseTimer = undefined
    if (document.querySelector('.rating-popover:hover')) return
    hoverItem.value = null
  }, 200)
}
function showRatingHover(item: OnlineItem, ev: MouseEvent | FocusEvent) {
  if (ratingItem.value || showOptimize.value) return
  const el = ev.currentTarget as HTMLElement | null
  if (!el) return
  keepRatingHover()
  const rect = el.getBoundingClientRect()
  const width = Math.min(760, window.innerWidth - 24)
  // 优先放在评分右侧；空间不足时靠左，并让完整面板在视口内滚动。
  const preferredLeft = rect.right + 8 + width <= window.innerWidth - 12
    ? rect.right + 8 : rect.left - width - 8
  hoverPos.left = Math.max(12, Math.min(preferredLeft, window.innerWidth - width - 12))
  hoverPos.top = Math.max(12, Math.min(rect.top, window.innerHeight - 700))
  hoverItem.value = item
}
function updateContentRating(id: number, data: { rating: number; groups: unknown[]; syncedAt: string }) {
  const item = rows.value.find(row => row.id === id)
  if (item) {
    item.contentScore = data.rating
    item.contentGroups = data
  }
}
onBeforeUnmount(keepRatingHover)

function openContentRating(item: OnlineItem) {
  closeRatingHover()
  ratingItem.value = item
}
function openPriceDetail(item: OnlineItem) {
  priceItem.value = item
}
/** 弹窗里点「立即优化」→ 关掉弹窗，选中该商品并打开批量优化（单条） */
function optimizeFromRating(id: number) {
  closeRatingHover()
  ratingItem.value = null
  selected.value = new Set([id])
  showOptimize.value = true
}
/** 弹窗里点「修改价格」→ 关掉弹窗并打开改价弹窗 */
function editPriceFromDetail(id: number) {
  const target = rows.value.find((r) => r.id === id)
  priceItem.value = null
  if (target) openPriceStock(target)
}

// ===== 批量优化评分（bcserp 同款）=====
const showOptimize = ref(false)
const retryOptimizeItem = ref<OnlineItem | null>(null)
const optimizeIds = computed(() => retryOptimizeItem.value ? [retryOptimizeItem.value.id] : [...selected.value])
const optimizeItems = computed(() => (retryOptimizeItem.value ? [retryOptimizeItem.value] : rows.value.filter(row => selected.value.has(row.id)))
  .map(row => ({ id: row.id, sku: row.sku, title: row.title, image: row.image, offerId: row.ozonOfferId })))
const hasOptimizeTask = ref(false)
function refreshOptimizeTask() {
  try { hasOptimizeTask.value = Boolean(sessionStorage.getItem('geekozon.content-optimizer.active')) } catch { hasOptimizeTask.value = false }
}
refreshOptimizeTask()
function closeOptimize() {
  showOptimize.value = false
  retryOptimizeItem.value = null
  refreshOptimizeTask()
  if (hasOptimizeTask.value) void load(true)
}
function onOptimizeFinished() {
  refreshOptimizeTask()
  void load(true)
}
function retryOptimization(row: OnlineItem) {
  closeRatingHover()
  retryOptimizeItem.value = row
  selected.value = new Set([row.id])
  refreshOptimizeTask()
  showOptimize.value = true
}
/** 批量优化评分：先弹选框让人勾要优化的项目与执行策略，再按勾选提交。 */
function openOptimize() {
  refreshOptimizeTask()
  if (!selected.value.size) {
    if (hasOptimizeTask.value) { retryOptimizeItem.value = null; showOptimize.value = true; return }
    toast('请先选择商品', 'info'); return
  }
  retryOptimizeItem.value = null
  showOptimize.value = true
}

/** 批次进度全部在 BatchOptimizeDialog 里展示，列表页只标记「有任务在跑」。 */
const optimizing = computed(() => hasOptimizeTask.value)

// ===== 同步内容评分 / 全量同步 =====
async function syncContentScores() {
  syncing.value = true
  toast('正在同步内容评级，请稍候…', 'info')
  try {
    const response = await http.post<{ updated: number; unrated: number; failed: number }>('/api/online-products/sync-content-scores')
    const d = response.data || {}
    toast(`内容评分同步完成：更新 ${d.updated || 0}，未评分 ${d.unrated || 0}，失败 ${d.failed || 0}`, 'success')
    await load()
  } catch (e) { toast('内容评分同步失败：' + (e as Error).message, 'error') }
  finally { syncing.value = false }
}
async function syncAll() {
  syncing.value = true
  // 全量同步要遍历 Ozon 所有商品，可能持续数十秒；先给即时反馈，避免用户以为没反应。
  toast('正在从 Ozon 全量同步商品，请稍候…', 'info')
  try {
    const response = await http.post<{ total: number; inserted: number; updated: number; failed: number }>('/api/online-products/sync', {})
    const d = response.data || {}
    toast(`同步完成：共 ${d.total || 0}，新增 ${d.inserted || 0}，更新 ${d.updated || 0}，失败 ${d.failed || 0}`, 'success')
    await load()
  } catch (e) { toast('同步失败：' + (e as Error).message, 'error') }
  finally { syncing.value = false }
}

// ===== 导出 CSV =====
// 分页后 rows 只有当前页，导出必须按当前筛选条件重新拉全量，否则只能导出 50 条。
async function exportCsv() {
  if (exporting.value) return
  exporting.value = true
  try {
    const params: Record<string, string | number> = { page: 1, pageSize: 5000 }
    if (activeStatus.value) params.status = activeStatus.value
    if (filters.group) params.group = filters.group
    if (filters.store) params.store = filters.store
    if (filters.keyword) params.keyword = filters.keyword
    const response = await http.get<{ list: OnlineItem[]; total: number }>('/api/online-products', { params })
    const all = response.data.list || []
    if (!all.length) { toast('当前筛选条件下没有可导出的商品', 'info'); return }
    const esc = (v: unknown) => {
      const s = v == null ? '' : String(v)
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
    }
    const header = ['ID', 'SKU', '标题', '分组', '内容评分', '状态', '销售价格', '划线价格', '促销价格', '对手价格', '最低价格', '最低价有效期', '价格指数', '销量', '库存', '分仓明细', '店铺', '人员', '时间']
    const lines = [header.join(',')]
    for (const p of all) {
      lines.push([p.id, p.sku, p.title, p.group, p.contentScore, p.status,
        saleOf(p), oldOf(p), promoOf(p), competitorOf(p) ?? '', minOf(p) ?? '', minValidOf(p), priceIndexTag(p)?.text || '', p.sales, p.stock, stocksText(p), p.store, p.publisher, p.time].map(esc).join(','))
    }
    const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = `在线商品_${new Date().toISOString().slice(0, 10)}.csv`
    link.click()
    URL.revokeObjectURL(link.href)
    toast(`导出成功：${all.length} 条数据`, 'success')
  } catch (e) { toast('导出失败：' + (e as Error).message, 'error') }
  finally { exporting.value = false }
}

// 「更多」菜单：表格容器与 .page-container 都是 overflow:hidden，绝对定位会被裁切，
// 因此用 Teleport 挂到 body + position:fixed，并按按钮位置实时计算坐标（含上下翻转）。
const showMoreMenu = ref<number | null>(null)
const moreMenuPos = reactive({ x: 0, y: 0 })
const moreMenuRow = computed<OnlineItem | null>(
  () => rows.value.find(row => row.id === showMoreMenu.value) || null,
)
function toggleMore(row: OnlineItem, ev: MouseEvent) {
  if (showMoreMenu.value === row.id) { showMoreMenu.value = null; return }
  const el = ev.currentTarget as HTMLElement | null
  const rect = el?.getBoundingClientRect()
  const width = 128
  const height = 118
  let x = rect ? rect.right - width : 0
  let y = rect ? rect.bottom + 4 : 0
  if (x < 8) x = 8
  if (x + width > window.innerWidth - 8) x = window.innerWidth - width - 8
  if (y + height > window.innerHeight - 8) {
    y = rect ? Math.max(8, rect.top - height - 4) : Math.max(8, window.innerHeight - height - 8)
  }
  moreMenuPos.x = x
  moreMenuPos.y = y
  showMoreMenu.value = row.id
}
function closeMoreMenu() { showMoreMenu.value = null }
function onDocClickForMore(ev: MouseEvent) {
  if (!showMoreMenu.value) return
  const target = ev.target as HTMLElement | null
  if (target && target.closest('.more-menu, .more-btn')) return
  showMoreMenu.value = null
}

// 点击放大（旧版是悬浮就地放大，点击再看大图）。
const zoom = ref<{ src: string; label: string } | null>(null)
function openZoom(item: OnlineItem) {
  if (!item.image) return
  zoom.value = { src: item.image, label: item.title || item.sku }
}

function onLegacyProductsRefresh() {
  void load()
}
onMounted(() => {
  tableResizeObserver = new ResizeObserver(measureHorizontalRail)
  for (const node of [tableViewport.value, productTable.value, horizontalRail.value]) {
    if (node) tableResizeObserver.observe(node)
  }
  measureHorizontalRail()
  void load()
  void loadOptions()
  document.addEventListener('click', onDocClickForMore, true)
  window.addEventListener('online-products:refresh', onLegacyProductsRefresh)
  preloadLegacyEditor()
})
onBeforeUnmount(() => {
  tableResizeObserver?.disconnect()
  document.removeEventListener('click', onDocClickForMore, true)
  window.removeEventListener('online-products:refresh', onLegacyProductsRefresh)
  keepRatingHover()
})
</script>

<template>
  <section class="online-page">
    <header class="page-heading">
      <div><h1>在线商品</h1><p>管理所有已发布的在线商品，支持状态跟踪、同步、监控等操作</p></div>
    </header>

    <div class="toolbar">
      <div class="toolbar-left">
        <button class="btn" :disabled="busy" @click="openBatch">批量编辑</button>
        <button class="btn" :disabled="busy || !selected.size" @click="attributeEditIds = [...selected]">调整特征属性</button>
        <button class="btn" :disabled="busy" @click="attributeEditIds = []">属性修改记录</button>
        <button class="btn optimize" :disabled="busy || (!selected.size && !hasOptimizeTask)" @click="openOptimize">
          <Loader2 v-if="optimizing" :size="13" class="spin" />
          {{ optimizing ? '查看优化进度' : 'AI 批量优化评分' }}
          <span v-if="optimizing" class="new-tag">进行中</span>
          <span v-else class="new-tag">New</span>
        </button>
        <button class="btn" :disabled="busy || selected.size !== 1" @click="openAutofill">
          <Wand2 :size="13" /> 资料自动填写
        </button>
        <button class="btn" :disabled="busy || !selected.size" @click="batchDelete"><Trash2 :size="13" /> 批量删除</button>
        <button class="btn" :disabled="syncing" @click="syncContentScores">
          <Loader2 v-if="syncing" :size="13" class="spin" /> 同步内容评级
        </button>
        <button class="btn" :disabled="exporting" @click="exportCsv"><Loader2 v-if="exporting" :size="13" class="spin" /><Download v-else :size="13" /> 导出</button>
        <button class="btn primary" :disabled="syncing" @click="syncAll">
          <Loader2 v-if="syncing" :size="13" class="spin" /> 同步产品
        </button>
      </div>
      <div class="toolbar-right">
        <label class="search"><Search :size="14" /><input v-model="filters.keyword" placeholder="搜索标题 / SKU / 备注" @keydown.enter="apply" /></label>
        <select v-model="filters.group" @change="apply"><option value="">全部分组</option><option v-for="g in groups" :key="g" :value="g">{{ g }}</option></select>
        <select v-model="filters.store" @change="apply"><option value="">全部店铺</option><option v-for="s in stores" :key="s" :value="s">{{ s }}</option></select>
        <button class="btn" @click="apply">搜索</button>
        <button class="btn" @click="reset">重置</button>
      </div>
    </div>

    <div class="tabs">
      <button v-for="tab in STATUS_TABS" :key="tab.value" class="tab" :class="{ active: activeStatus === tab.value }" @click="applyStatus(tab.value)">
        {{ tab.label }}<span class="tab-count">({{ tabCounts[tab.value] ?? 0 }})</span>
      </button>
    </div>

    <div v-if="error" class="error" role="alert">{{ error }} <button @click="load()">重试</button></div>

    <div id="online-products-table" ref="tableViewport" class="table-scroll" role="region" aria-label="在线商品表格" :aria-busy="loading" tabindex="0" @scroll.passive="onTableScroll">
      <table ref="productTable">
                <colgroup>
          <col style="width:38px" /><col style="width:251px" /><col style="width:84px" /><col style="width:80px" />
          <col style="width:104px" /><col style="width:88px" /><col style="width:140px" /><col style="width:64px" /><col style="width:170px" />
          <col style="width:102px" /><col style="width:88px" /><col style="width:80px" /><col style="width:96px" /><col style="width:96px" /><col style="width:145px" />
        </colgroup>        <thead>
          <tr>
            <th><input type="checkbox" :checked="allSelected" aria-label="选择本页" @change="toggleAll" /></th>
            <th>产品信息</th><th>分组</th><th>内容评分</th><th scope="col" class="optimization-col">优化状态</th><th>产品状态</th>
            <th class="price-col">价格</th>
            <th class="numeric">销量</th><th class="stock-col">库存</th><th>类目</th>
            <th>所属店铺</th><th>发布人员</th><th>时间</th><th>备注</th><th class="actions-col">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td><input type="checkbox" :checked="selected.has(row.id)" :aria-label="`选择 ${row.sku}`" @change="toggle(row.id)" /></td>
            <td>
              <div class="product-cell">
                <button class="thumb" type="button" :disabled="!row.image" :aria-label="`放大 ${row.sku} 的图片`" @click="openZoom(row)">
                  <img :src="row.image" alt="" loading="lazy" referrerpolicy="no-referrer" @error="($event.target as HTMLImageElement).style.visibility='hidden'" />
                </button>
                <div class="product-meta">
                  <div class="product-name" :title="row.title">{{ row.title }}</div>
                  <div class="product-sub">产品ID：<span>{{ row.productId || '-' }}</span></div>
                  <div class="product-sub">合并编号：<span>{{ row.mergeNo || '-' }}</span></div>
                  <div class="product-sub">SKUID：<span>{{ row.skuId || row.sku || '-' }}</span></div>
                  <div class="product-sub">平台SKU：<span>{{ row.platformSku || '-' }}</span></div>
                  <div class="product-sub">
                    货源：<span>{{ row.sourceName || '非妙手采集' }}</span>
                    <a
                      v-if="row.sourceLink"
                      class="source-link"
                      :href="row.sourceLink"
                      target="_blank"
                      rel="noopener noreferrer"
                      title="打开货源链接"
                    >+</a>
                  </div>
                </div>
              </div>
            </td>
            <td><span class="badge">{{ row.group || '-' }}</span></td>
            <td>
              <div class="rating-wrap">
              <div class="rating-cell" @mouseenter="showRatingHover(row, $event)" @mouseleave="hideRatingHover" @focusin="showRatingHover(row, $event)" @focusout="hideRatingHover">
                <button
                  class="ring-btn"
                  :title="ringScore(row) != null ? '查看内容评级明细（三模块分数拆分）' : '点击查看内容评级'"
                  @click="openContentRating(row)"
                >
                  <svg class="rating-gauge-svg" viewBox="0 0 44 44" aria-hidden="true">
                    <circle class="ring-track" cx="22" cy="22" r="18" />
                    <circle
                      v-if="ringScore(row) != null"
                      class="ring-value"
                      cx="22"
                      cy="22"
                      r="18"
                      :style="{
                        stroke: scoreColor(Number(ringScore(row))),
                        strokeDasharray: RING_LENGTH,
                        strokeDashoffset: RING_LENGTH * (1 - Math.max(0, Math.min(100, Number(ringScore(row)))) / 100),
                      }"
                    />
                  </svg>
                  <span
                    class="ring-num"
                    :style="ringScore(row) != null ? { color: scoreColor(Number(ringScore(row))) } : undefined"
                  >{{ ringScore(row) != null ? Number(ringScore(row)).toFixed(Number(ringScore(row)) % 1 ? 1 : 0) : '—' }}</span>
                </button>
                <button
                  class="ring-refresh"
                  :class="{ busy: refreshingId === row.id }"
                  title="重新从 Ozon 拉取内容评级"
                  @click.stop="refreshRating(row)"
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M20 11a8 8 0 1 0-2.3 5.7" />
                    <path d="M20 4v7h-7" />
                  </svg>
                </button>
              </div>
              <span v-if="projectedScore(row) != null" class="ring-expect"
                :title="`Ozon 当前 ${scoreText(row.contentScore)}，ERP 预计优化后 ${scoreText(projectedScore(row))}；约 5 分钟后同步官方内容评级`">
                预计
              </span>
              </div>
            </td>
            <td class="optimization-col">
              <ProductOptimizationStatus :result="row.optimizationStatus" :retry-disabled="busy"
                @retry="retryOptimization(row)" />
            </td>
            <td><span class="status-badge" :class="`s-${row.status}`">{{ STATUS_LABELS[row.status] || row.status }}</span></td>
            <td class="price-col bcs-price">
              <div class="bcs-price-lines">
                <div class="bcs-price-row"><span class="bcs-price-label">销售价格</span><span class="bcs-price-value">{{ money(saleOf(row)) }} {{ currencyOf(row) }}</span></div>
                <div class="bcs-price-row"><span class="bcs-price-label">划线价格</span><span class="bcs-old-value">{{ money(oldOf(row)) }} {{ currencyOf(row) }}</span></div>
                <div class="bcs-price-row"><span class="bcs-price-label">促销价格</span><span class="bcs-price-value">{{ money(promoOf(row)) }} {{ currencyOf(row) }}</span></div>
                <div class="bcs-price-row"><span class="bcs-price-label">对手价格</span><span class="bcs-price-value">{{ optionalMoney(competitorOf(row)) }}</span></div>
                <div class="bcs-price-row"><span class="bcs-price-label">最低价格</span><span class="bcs-price-value">{{ optionalMoney(minOf(row)) }}</span></div>
                <div class="bcs-price-row"><span class="bcs-price-label">最低价有效期</span><span class="bcs-price-value bcs-ellipsis" :title="minValidOf(row)">{{ minValidOf(row) }}</span></div>
              </div>
              <div class="bcs-price-foot">
                <button class="cell-btn detail-entry" title="查看售价明细（划线价 / 促销价 / 对手价 / 佣金）" @click="openPriceDetail(row)">明细</button>
                <span v-if="priceIndexTag(row)" class="bcs-index" :class="priceIndexTag(row)?.kind" :title="priceIndexTag(row)?.text">
                  <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M8 1.8 L14.8 13.5 H1.2 Z" fill="currentColor"/><rect x="7.35" y="6.2" width="1.3" height="3.6" fill="#fff"/><rect x="7.35" y="10.6" width="1.3" height="1.3" fill="#fff"/></svg>
                  {{ priceIndexTag(row)?.text }}
                </span>
                <span v-else class="bcs-no-index">无价格指数</span>
              </div>
            </td>
            <td class="numeric">{{ row.sales > 0 ? row.sales : '-' }}</td>
            <td class="stock-col bcs-stock" :class="{ warn: row.stock > 0 && row.stock <= 10 }">
              <div class="bcs-stock-inner">
                <div class="bcs-stock-total">
                  <span>{{ row.stock }}</span>
                  <button class="bcs-stock-edit" title="修改库存（按仓库）" @click="openStockEdit(row)"><Pencil :size="12" /></button>
                </div>
                <div v-for="w in stockPreview(row)" :key="w.warehouseId" class="bcs-stock-warehouse">
                  <span class="bcs-wh-name" :title="w.name">{{ w.name }}</span>
                  <span class="bcs-wh-num">{{ w.stock }}</span>
                </div>
                <button v-if="hasMoreStocks(row)" class="bcs-stock-more" @click="openStockDetail(row)">查看更多</button>
              </div>
            </td>
            <td><span class="cat" :title="categoryPath(row.category)">{{ categoryPath(row.category) || '-' }}</span></td>
            <td><span class="badge">{{ row.store || '-' }}</span></td>
            <td>{{ row.publisher || '-' }}</td>
            <td class="time">{{ row.time || '-' }}</td>
            <td class="note" :title="row.note">{{ row.note || '-' }}</td>
            <td class="actions-col">
              <div class="actions">
                <div class="arow">
                  <button class="link" @click="editProduct(row)">编辑</button>
                  <button class="link" @click="attributeEditIds = [row.id]">改属性</button>
                  <button class="link" :disabled="archivingId === row.id" @click="archiveOne(row)">
                    {{ isArchived(row) ? '取消归档' : '归档' }}
                  </button>
                </div>
                <div class="arow">
                  <button class="link" @click="syncOne(row)">同步</button>
                  <span class="vsep" aria-hidden="true"></span>
                  <button class="link" :disabled="duplicatingId === row.id" @click="duplicateOne(row)">复制</button>
                </div>
                <div class="arow">
                  <button class="link" :disabled="monitoringId === row.id" @click="monitorOne(row)">监控</button>
                  <span class="vsep" aria-hidden="true"></span>
                  <div class="more">
                    <button class="link more-btn" @click="toggleMore(row, $event)">更多 <MoreHorizontal :size="12" /></button>
                  </div>
                </div>
              </div>
            </td>
          </tr>
          <tr v-if="!rows.length"><td colspan="15" class="empty">{{ loading ? '正在加载…' : '暂无在线商品。' }}</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 「更多」菜单：Teleport 到 body，规避表格/页面容器的 overflow:hidden 裁切 -->
    <Teleport to="body">
      <div
        v-if="showMoreMenu !== null && moreMenuRow"
        class="more-menu"
        :style="{ left: moreMenuPos.x + 'px', top: moreMenuPos.y + 'px' }"
      >
        <a href="#" @click.prevent="openPriceStock(moreMenuRow); closeMoreMenu()">改价格库存</a>
        <a href="#" @click.prevent="openPriceDetail(moreMenuRow); closeMoreMenu()">价格明细</a>
        <a href="#" @click.prevent="viewDetail(moreMenuRow); closeMoreMenu()">查看详情</a>
        <a href="#" class="danger" @click.prevent="deleteOne(moreMenuRow); closeMoreMenu()">删除商品</a>
      </div>
    </Teleport>

    <!-- 打开编辑器期间的即时反馈遮罩（legacy 编辑器首次约需 9 秒，不能没有任何回应） -->
    <Teleport to="body">
      <div v-if="editorOpening" class="editor-opening">
        <div class="editor-opening-box">
          <div class="editor-opening-spinner"></div>
          <div class="editor-opening-title">正在打开编辑器…</div>
          <div class="editor-opening-sub">{{ editorOpening.title }}</div>
          <div class="editor-opening-hint">首次加载约需数秒，之后会明显更快</div>
        </div>
      </div>
    </Teleport>

    <div
      ref="horizontalRail"
      class="table-hscroll"
      role="region"
      aria-label="在线商品横向滚动"
      aria-controls="online-products-table"
      :tabindex="canScrollHorizontally ? 0 : -1"
      @scroll.passive="onRailScroll"
    ><div aria-hidden="true" :style="{ width: `${railContentWidth}px` }"></div></div>

    <footer class="footer">
      <div class="footer-left">
        <span>已选 <strong>{{ selected.size }}</strong> 条</span>
        <button class="btn sm" :disabled="busy" @click="openBatch">批量编辑</button>
        <button class="btn sm danger" :disabled="busy || !selected.size" @click="batchDelete">批量删除</button>
      </div>
      <div class="footer-right-group">
        <span class="footer-right">共 <strong>{{ total }}</strong> 条数据</span>
        <nav class="pager" role="navigation" aria-label="分页">
          <button class="pg" :disabled="page <= 1 || loading" @click="goPage(1)" title="首页">«</button>
          <button class="pg" :disabled="page <= 1 || loading" @click="goPage(page - 1)" title="上一页">‹</button>
          <span class="pg-info">{{ page }} / {{ pageCount }}</span>
          <button class="pg" :disabled="page >= pageCount || loading" @click="goPage(page + 1)" title="下一页">›</button>
          <button class="pg" :disabled="page >= pageCount || loading" @click="goPage(pageCount)" title="末页">»</button>
        </nav>
        <select class="pg-size" :value="pageSize" :disabled="loading" aria-label="每页条数" @change="changePageSize">
          <option :value="50">50 条/页</option>
          <option :value="100">100 条/页</option>
          <option :value="200">200 条/页</option>
        </select>
      </div>
    </footer>

    <!-- 价格库存编辑 -->
    <div v-if="showPriceStock && editorItem" class="overlay" @click.self="showPriceStock = false">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>快速修改价格与库存 · {{ editorItem.sku }}</h2><button class="x" @click="showPriceStock = false">×</button></header>
        <div class="dialog-body">
          <div class="field full"><label>产品标题</label><textarea :value="editorItem.title" rows="2" disabled></textarea></div>
          <div class="grid2">
            <div class="field"><label>售价 (¥)</label><input type="number" step="0.01" v-model.number="editForm.price" /></div>
            <div class="field"><label>原价 (¥)</label><input type="number" step="0.01" v-model.number="editForm.originalPrice" /></div>
            <div class="field"><label>库存</label><input type="number" step="1" v-model.number="editForm.stock" /></div>
            <div class="field"><label>分组</label><select v-model="editForm.group"><option v-for="g in GROUP_OPTIONS" :key="g" :value="g">{{ g }}</option></select></div>
          </div>
          <div class="field full"><label>备注</label><textarea v-model="editForm.note" rows="2"></textarea></div>
          <p class="hint">价格与库存变更会推送到 Ozon 并回读确认；价格按人民币提交。</p>
        </div>
        <footer class="dialog-foot">
          <button class="btn" @click="showPriceStock = false">取消</button>
          <button class="btn primary" :disabled="busy" @click="savePriceStock"><Loader2 v-if="busy" :size="13" class="spin" /> 保存修改</button>
        </footer>
      </section>
    </div>

    <!-- 批量编辑 -->
    <div v-if="showBatch" class="overlay" @click.self="showBatch = false">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>批量编辑 · 已选 {{ selected.size }} 条</h2><button class="x" @click="showBatch = false">×</button></header>
        <div class="dialog-body">
          <div class="grid2">
            <div class="field"><label>统一售价调整</label>
              <select v-model="batchForm.priceMode">
                <option value="">不修改</option><option value="percent-10">降价 10%</option><option value="percent-20">降价 20%</option>
                <option value="percent+10">涨价 10%</option><option value="fixed">设置固定价格</option>
              </select>
            </div>
            <div class="field"><label>固定价格 (¥)</label><input type="number" step="0.01" v-model="batchForm.fixedPrice" placeholder="仅“设置固定价格”时生效" /></div>
            <div class="field"><label>设置分组</label><select v-model="batchForm.group"><option value="">不修改</option><option v-for="g in GROUP_OPTIONS" :key="g" :value="g">{{ g }}</option></select></div>
            <div class="field"><label>设置状态</label><select v-model="batchForm.status"><option value="">不修改</option><option value="onsale">在售中</option><option value="offline">已下架</option></select></div>
          </div>
          <div class="field full"><label>批量备注</label><textarea v-model="batchForm.note" rows="2" placeholder="追加备注内容…"></textarea></div>
        </div>
        <footer class="dialog-foot">
          <button class="btn" @click="showBatch = false">取消</button>
          <button class="btn primary" :disabled="busy" @click="applyBatch">应用修改</button>
        </footer>
      </section>
    </div>

    <!-- 修改库存（BCS 同款：按仓库编辑 + 总库存汇总） -->
    <div v-if="stockEditItem" class="overlay" @click.self="stockEditItem = null">
      <section class="dialog bcs-stock-dialog bcs-stock-edit-dialog" role="dialog" aria-modal="true">
        <header><h2>修改库存</h2><button class="x" @click="stockEditItem = null">×</button></header>
        <div class="bcs-stock-meta">
          <span>货号：{{ stockEditItem.ozonOfferId || stockEditItem.sku || '-' }}</span>
          <span>SKU：{{ stockEditItem.ozonSkuId || stockEditItem.skuId || stockEditItem.sku || '-' }}</span>
        </div>
        <div class="dialog-body">
          <table class="bcs-stock-table bcs-stock-edit-table">
            <colgroup><col style="width:24%" /><col style="width:30%" /><col style="width:25%" /><col style="width:21%" /></colgroup>
            <thead><tr><th>店铺</th><th>仓库-模式</th><th>库存</th><th>总库存</th></tr></thead>
            <tbody>
              <tr v-for="(w, i) in stockEditRows" :key="w.warehouseId">
                <td class="bcs-stock-store">{{ stockEditItem.store || '-' }}</td>
                <td class="bcs-stock-wh">{{ w.name }}<template v-if="stockModeLabel(w.mode)"> - {{ stockModeLabel(w.mode) }}</template></td>
                <td><div class="bcs-stock-input-wrap"><input v-model="w.input" class="bcs-stock-input" inputmode="numeric" :placeholder="String(w.stock ?? 0)" :disabled="stockEditSaving" /><span class="bcs-stock-unit">件</span></div></td>
                <td v-if="i === 0" :rowspan="stockEditRows.length" class="bcs-stock-total-cell">{{ stockEditTotal }}</td>
              </tr>
              <tr v-if="!stockEditRows.length"><td colspan="4" class="empty">暂无仓库信息，保存将按原库存回读同步。</td></tr>
            </tbody>
          </table>
        </div>
        <footer class="dialog-foot">
          <button class="btn" :disabled="stockEditSaving" @click="stockEditItem = null">取消</button>
          <button class="btn primary" :disabled="stockEditSaving || !stockEditDirty" @click="saveStockEdit()">{{ stockEditSaving ? '保存中…' : '确定' }}</button>
        </footer>
      </section>
    </div>

    <!-- 库存明细（查看更多） -->
    <div v-if="detailStockItem" class="overlay" @click.self="detailStockItem = null">
      <section class="dialog bcs-stock-dialog" role="dialog" aria-modal="true">
        <header><h2>库存明细</h2><button class="x" @click="detailStockItem = null">×</button></header>
        <div class="bcs-stock-meta"><span>货号：{{ detailStockItem.ozonOfferId || detailStockItem.sku || '-' }}</span><span>SKU：{{ detailStockItem.ozonSkuId || detailStockItem.skuId || detailStockItem.sku || '-' }}</span></div>
        <div class="dialog-body">
          <table class="bcs-stock-table">
            <thead><tr><th>店铺 / 仓库-模式</th><th>库存</th></tr></thead>
            <tbody>
              <tr v-for="w in displayStocks(detailStockItem)" :key="w.warehouseId">
                <td>{{ detailStockItem.store || '-' }} {{ w.name }}{{ w.mode ? '-' + w.mode : '' }}</td>
                <td>{{ w.stock }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <footer class="dialog-foot"><button class="btn" @click="detailStockItem = null">关闭</button></footer>
      </section>
    </div>

    <!-- 查看详情 -->
    <div v-if="detailItem" class="overlay" @click.self="detailItem = null">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>商品详情 · {{ detailItem.sku }}</h2><button class="x" @click="detailItem = null">×</button></header>
        <div class="dialog-body detail-grid">
          <div><span>ID</span><b>{{ detailItem.id }}</b></div>
          <div><span>SKU</span><b>{{ detailItem.sku }}</b></div>
          <div class="full"><span>标题</span><b>{{ detailItem.title }}</b></div>
          <div><span>状态</span><b>{{ STATUS_LABELS[detailItem.status] || detailItem.status }}</b></div>
          <div><span>销售价格</span><b>{{ money(detailItem.price) }} {{ currencyOf(detailItem) }}</b></div>
          <div><span>促销价格</span><b>{{ money(promoOf(detailItem)) }} {{ currencyOf(detailItem) }}</b></div>
          <div><span>对手价格</span><b>{{ optionalMoney(competitorOf(detailItem)) }}</b></div>
          <div><span>最低价格</span><b>{{ optionalMoney(minOf(detailItem)) }}</b></div>
          <div><span>价格指数</span><b>{{ priceIndexTag(detailItem)?.text || '无价格指数' }}</b></div>
          <div><span>库存</span><b>{{ detailItem.stock }}</b></div>
          <div class="full"><span>分仓明细</span><b>{{ stocksText(detailItem) }}</b></div>
          <div><span>店铺</span><b>{{ detailItem.store }}</b></div>
          <div class="full"><span>Ozon 原始状态</span><b>{{ detailItem.ozonStatus || '-' }}</b></div>
          <div class="full"><span>备注</span><b>{{ detailItem.note || '-' }}</b></div>
        </div>
        <footer class="dialog-foot"><button class="btn" @click="detailItem = null">关闭</button></footer>
      </section>
    </div>

    <!-- 点击放大 -->
    <teleport to="body">
      <div v-if="zoom" class="zoom-mask" @click.self="zoom = null" @keydown.esc="zoom = null">
        <figure class="zoom-box">
          <figcaption>{{ zoom.label }}<button class="btn" aria-label="关闭放大图" @click="zoom = null">×</button></figcaption>
          <img :src="zoom.src" :alt="zoom.label" referrerpolicy="no-referrer" />
        </figure>
      </div>
    </teleport>

    <AttributeEditDialog v-if="attributeEditIds !== null" :ids="attributeEditIds" @close="attributeEditIds = null" />

    <!-- 资料自动填写：粘贴资料 → 校验 → 写入属性 -->
    <MaterialsAutofillDialog
      v-if="autofillItem"
      :id="autofillItem.id"
      :title="autofillItem.title"
      :sku="autofillItem.sku"
      :offer-id="autofillItem.ozonOfferId"
      @close="autofillItem = null"
      @finished="load()"
    />

    <!-- 批量优化评分（bcserp 同款） -->
    <BatchOptimizeDialog
      v-if="showOptimize"
      :ids="optimizeIds"
      :items="optimizeItems"
      :retry="retryOptimizeItem !== null"
      @close="closeOptimize"
      @finished="onOptimizeFinished"
    />

    <!-- 内容评级明细（BCS 同款：三模块分数 + 推荐补充属性） -->
    <ContentRatingDialog
      v-if="ratingItem"
      :item="ratingItem"
      @close="ratingItem = null"
      @optimize="optimizeFromRating"
      @updated="updateContentRating"
    />

    <!-- 售价明细（BCS / Ozon 卖家后台同款） -->
    <PriceDetailDialog
      v-if="priceItem"
      :item="priceItem"
      @close="priceItem = null"
      @edit="editPriceFromDetail"
    />

    <!-- 悬停和点击展示相同的完整内容评级，鼠标可进入面板操作 -->
    <teleport to="body">
      <ContentRatingDialog
        v-if="hoverItem && !ratingItem && !showOptimize"
        :key="hoverItem.id"
        :item="hoverItem"
        presentation="popover"
        :position="hoverPos"
        @enter="keepRatingHover"
        @leave="hideRatingHover"
        @close="closeRatingHover"
        @optimize="optimizeFromRating"
        @updated="updateContentRating"
      />
    </teleport>
  </section>
</template>

<style scoped>
.online-page{padding:12px;color:#1f2d3d;background:#f5f7fa;flex:1;min-width:0;min-height:0;overflow:hidden;display:flex;flex-direction:column}
.page-heading{margin-bottom:14px;flex-shrink:0}
h1{font-size:22px;font-weight:700}
.page-heading p{color:#8492a6;font-size:12px;margin-top:4px}
.toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;flex-shrink:0;margin-bottom:12px}
.toolbar-left,.toolbar-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:4px;padding:7px 12px;font-size:13px;color:#5a6a7d;cursor:pointer;white-space:nowrap}
.btn:hover:not(:disabled){color:#1a73e8;border-color:#b9d4f5}
.btn:disabled{opacity:.5;cursor:default}
.btn.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.btn.primary:hover:not(:disabled){background:#1667d1;color:white}
.btn.optimize{border-color:#1a73e8;color:#1a73e8}
.btn.optimize:hover:not(:disabled){background:#eaf2fe}
.new-tag{display:inline-block;font-size:10px;line-height:1;padding:2px 4px;border-radius:4px;background:#f56c6c;color:white;vertical-align:2px;margin-left:2px}
.btn.sm{padding:5px 10px;font-size:12px}
.btn.danger{color:#e64545;border-color:#f3b7b7}
.search{display:flex;align-items:center;gap:6px;background:white;border:1px solid #dcdfe6;border-radius:4px;padding:0 10px;color:#a3aebd}
.search input{border:0;width:190px;padding:7px 0;font-size:13px}
.toolbar select{border:1px solid #dcdfe6;border-radius:4px;padding:7px 8px;font-size:13px;color:#1f2d3d;background:white}
.tabs{display:flex;gap:8px;flex-wrap:wrap;flex-shrink:0;margin-bottom:12px}
.tab{border:1px solid #dcdfe6;background:white;border-radius:16px;padding:5px 14px;font-size:13px;color:#5a6a7d;cursor:pointer}
.tab.active{background:#1a73e8;border-color:#1a73e8;color:white}
.tab-count{font-size:12px;opacity:.8;margin-left:2px}
.error{padding:10px;background:#fef0f0;color:#e64545;margin-bottom:8px;border-radius:4px}
.error button{text-decoration:underline}
.table-scroll{overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;border:1px solid #e4e8ee;border-radius:4px;background:white;flex:1 1 0;min-height:100px;min-width:0}
.table-scroll::-webkit-scrollbar{width:12px;height:0}
.table-scroll::-webkit-scrollbar-track,.table-hscroll::-webkit-scrollbar-track{background:#eef1f6}
.table-scroll::-webkit-scrollbar-thumb,.table-hscroll::-webkit-scrollbar-thumb{background:#b4bfce;border:2px solid #eef1f6;border-radius:8px}
.table-hscroll{flex:0 0 12px;min-width:0;margin-top:4px;background:#eef1f6;border-radius:6px;overflow-x:scroll;overflow-y:hidden;overscroll-behavior-x:contain}
.table-hscroll>div{height:1px}
.table-hscroll::-webkit-scrollbar{height:12px}
.table-hscroll::-webkit-scrollbar-thumb:hover{background:#8797ac}
.table-scroll:focus-visible,.table-hscroll:focus-visible{outline:2px solid #74a9ee;outline-offset:-2px}
table{border-collapse:separate;border-spacing:0;width:100%;min-width:1540px;font-size:13px;table-layout:fixed}
th,td{padding:10px 12px;border-bottom:1px solid #ebeef5;vertical-align:middle;text-align:left}
th{font-weight:600;background:#fafbfc;color:#606266;position:sticky;top:0;z-index:2}
td{overflow:hidden;text-overflow:ellipsis}
.optimization-col{text-align:center;padding-inline:4px}
.product-cell{display:flex;gap:10px;align-items:flex-start;overflow:visible}
/* 图片就地放大（对齐旧版 pages.css：hover 时 scale(4)，从左上角展开，带过渡与阴影）。 */
.thumb{position:relative;border:1px solid #ebeef5;padding:0;background:#f5f7fa;border-radius:4px;width:56px;height:56px;flex-shrink:0;cursor:zoom-in;overflow:hidden}
.thumb:disabled{cursor:default}
.thumb img{width:100%;height:100%;object-fit:contain;display:block}
/* hover 时图片就地放大 4 倍：从左上角展开、提升层级、加阴影（对齐旧版 .product-thumb:hover）。 */
.thumb:hover{transform:scale(4);z-index:9999;box-shadow:0 12px 32px rgba(0,0,0,.25)}
.thumb{transition:transform .25s cubic-bezier(.22,1,.36,1),box-shadow .25s ease;transform-origin:top left}
td{overflow:visible}
tbody tr, tbody td:nth-child(2){overflow:visible}
/* ===== 操作列右固定：滚动横向时始终贴右，用左侧阴影与内容分隔 ===== */
th.actions-col,td.actions-col{position:sticky;right:0;background:white;box-shadow:-6px 0 8px -6px #1f2d3d2e;z-index:1}
th.actions-col{background:#fafbfc;z-index:3}
.zoom-mask{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.zoom-box{margin:0;background:white;border-radius:8px;padding:14px;max-width:min(90vw,900px);max-height:92vh;display:flex;flex-direction:column}
.zoom-box figcaption{display:flex;align-items:center;justify-content:space-between;gap:16px;font-size:14px;font-weight:600;color:#1f2d3d;margin-bottom:10px}
.zoom-box img{max-width:100%;max-height:80vh;object-fit:contain;background:#f5f7fa;border-radius:4px}
.product-meta{min-width:0;flex:1}
.product-name{font-weight:500;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.product-sub{font-size:12px;color:#8492a6;margin-top:3px;line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.product-sub span{color:#5a6a7d}
.source-link{display:inline-flex;align-items:center;justify-content:center;width:14px;height:14px;margin-left:4px;border-radius:3px;background:#eef4fe;color:#1a73e8;font-size:12px;font-weight:700;line-height:1;text-decoration:none;vertical-align:-1px}
.source-link:hover{background:#1a73e8;color:white}
.badge{display:inline-block;background:#f4f4f5;color:#909399;border:1px solid #ececf0;border-radius:3px;padding:2px 8px;font-size:12px}
.score{min-width:76px}
/* 可点击单元格（内容评分 / 售价明细入口） */
.cell-btn{display:inline-block;border:0;background:transparent;padding:2px 4px;margin:0;border-radius:4px;font:inherit;color:inherit;cursor:pointer;text-align:left;transition:background .15s}
.cell-btn:hover{background:#eef4fe}
.cell-btn:focus-visible{outline:2px solid #1a73e8;outline-offset:1px}
.price-btn{display:inline-flex;align-items:center;justify-content:flex-end;gap:3px;width:100%;font-weight:600}
.price-btn .caret{font-style:normal;font-size:15px;color:#9aa7b8;line-height:1}
.price-btn:hover .caret{color:#1a73e8}
/* ===== 售价四行（售 / 原 / 低 / 促）===== */
.price-col{padding-top:8px;padding-bottom:8px}
.price-lines{display:flex;flex-direction:column;gap:2px}
.price-line{display:flex;align-items:baseline;gap:6px;font-size:12px;line-height:1.5;font-variant-numeric:tabular-nums}
.price-line .price-tag{flex-shrink:0;font-style:normal;width:18px;height:18px;line-height:18px;text-align:center;font-size:11px;border-radius:3px;background:#e6f7f7;color:#24bdbc;border:1px solid #b8e8e8;font-weight:400}
.price-line .price-val{color:#1f2d3d;font-weight:600;display:inline-flex;align-items:baseline;gap:3px}
.price-cur{font-style:normal;font-weight:400;font-size:11px;color:#9aa7b8;letter-spacing:.2px}
.price-line.is-empty .price-val{color:#c3ccd8;font-weight:400}
.price-foot{display:flex;align-items:center;justify-content:space-between;gap:6px;margin-top:4px}
.detail-entry{font-size:12px;color:#1a73e8;padding:0}
.price-index{font-size:12px;line-height:1.4}
.price-index.good{color:#4caf50}
.price-index.mid{color:#e6a23c}
.price-index.bad{color:#e64545}
/* ===== 库存行内编辑 ===== */
.stock-col{white-space:nowrap}
.stock-value{display:inline-flex;align-items:center;gap:4px;border:1px solid transparent;background:transparent;border-radius:4px;padding:2px 4px;font:inherit;color:#1f2d3d;font-variant-numeric:tabular-nums;cursor:pointer}
.stock-value:hover{border-color:#c9dcf8;background:#f5f9ff}
.stock-value:disabled{opacity:.6;cursor:default}
.stock-value .stock-pen{color:#a3aebd}
.stock-value:hover .stock-pen{color:#1a73e8}
.stock-editor{display:inline-flex;align-items:center;gap:4px}
.stock-input{width:78px;border:1px solid #1a73e8;border-radius:4px;padding:3px 6px;font-size:13px;font-variant-numeric:tabular-nums;color:#1f2d3d;background:white}
.stock-input::-webkit-outer-spin-button,.stock-input::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}
.stock-input{-moz-appearance:textfield;appearance:textfield}
/* 环形内容评分 + 旁侧刷新 */
.rating-wrap{display:flex;flex-direction:column;align-items:center;gap:2px}
.rating-cell{display:flex;align-items:center;gap:2px}
.ring-expect{color:#d98200;font-size:12px;line-height:1.25;font-variant-numeric:tabular-nums;cursor:default}
.ring-btn{position:relative;display:inline-flex;align-items:center;justify-content:center;width:42px;height:42px;padding:0;border:0;background:transparent;cursor:pointer;border-radius:50%;transition:background .15s}
.ring-btn:hover{background:#f2f7ff}
.ring-btn:focus-visible{outline:2px solid #1a73e8;outline-offset:1px}
.rating-gauge-svg{width:42px;height:42px;transform:rotate(-90deg);display:block}
.ring-track{fill:none;stroke:#e8edf5;stroke-width:3.5}
.ring-value{fill:none;stroke-width:3.5;stroke-linecap:round;transition:stroke-dashoffset .35s ease}
.ring-num{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;font-variant-numeric:tabular-nums;color:#a3aebd;pointer-events:none}
.ring-refresh{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;padding:0;border:0;border-radius:50%;background:transparent;color:#b6c0cf;cursor:pointer;transition:background .15s,color .15s}
.ring-refresh:hover{background:#eef4fe;color:#1a73e8}
.ring-refresh svg{width:13px;height:13px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.ring-refresh.busy{color:#1a73e8}
.ring-refresh.busy svg{animation:ring-spin .9s linear infinite}
@keyframes ring-spin{to{transform:rotate(360deg)}}
.status-badge{display:inline-block;border-radius:3px;padding:2px 8px;font-size:12px;border:1px solid transparent}
.status-badge.s-onsale{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.status-badge.s-ready{background:#ecf5ff;color:#1a73e8;border-color:#d9ecff}
.status-badge.s-reviewing{background:#fdf6ec;color:#e6a23c;border-color:#faecd8}
.status-badge.s-rejected{background:#fef0f0;color:#e64545;border-color:#fde2e2}
.status-badge.s-offline,.status-badge.s-archived{background:#f4f4f5;color:#909399;border-color:#ececf0}
.numeric{text-align:right;font-variant-numeric:tabular-nums}
.numeric.warn{color:#e6a23c}
.out{color:#e64545}
.muted{color:#a3aebd}
.cat{color:#5a6a7d;font-size:12px;line-height:1.45;display:block;word-break:break-word}
.time{color:#8492a6;font-size:12px}
.note{color:#8492a6;font-size:12px}
.actions{display:flex;flex-direction:column;gap:5px;align-items:flex-start;white-space:nowrap}
.arow{display:flex;align-items:center;gap:10px;line-height:1.15}
.vsep{width:1px;height:11px;background:#dcdfe6;flex:0 0 auto}
.link{border:0;background:none;color:#24bdbc;cursor:pointer;font-size:13px;padding:0;display:inline-flex;align-items:center;gap:2px}
.link:disabled{opacity:.4;cursor:not-allowed}
.link:hover:not(:disabled){text-decoration:underline}
.more{position:relative}
.more-menu{position:fixed;background:#fff;border:1px solid #e4e8ee;border-radius:6px;box-shadow:0 8px 24px #1f2d3d26;z-index:3000;min-width:128px;padding:4px}
.more-menu a{display:block;padding:6px 10px;font-size:13px;color:#1f2d3d;border-radius:4px;text-decoration:none;white-space:nowrap}
.more-menu a:hover{background:#ecf5ff}
.more-menu a.danger{color:#e64545}
.editor-opening{position:fixed;inset:0;z-index:2500;background:#0f172a66;backdrop-filter:blur(2px);display:grid;place-items:center}
.editor-opening-box{background:#fff;border-radius:10px;padding:26px 34px;min-width:320px;box-shadow:0 16px 40px #0f172a33;display:flex;flex-direction:column;align-items:center;gap:8px}
.editor-opening-spinner{width:30px;height:30px;border:3px solid #dbe7f3;border-top-color:#1a73e8;border-radius:50%;animation:eospin .8s linear infinite;margin-bottom:4px}
@keyframes eospin{to{transform:rotate(360deg)}}
.editor-opening-title{font-size:14px;font-weight:600;color:#1f2d3d}
.editor-opening-sub{font-size:12px;color:#5a6a7d;max-width:320px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.editor-opening-hint{font-size:11px;color:#909399}
.empty{text-align:center;padding:55px 20px;color:#909399}
.footer{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 2px 0;flex-shrink:0}
.footer-left{display:flex;align-items:center;gap:10px}
.footer-left span,.footer-right{font-size:13px;color:#5a6a7d}
.footer-right-group{display:flex;align-items:center;gap:14px}
.pager{display:flex;align-items:center;gap:4px}
.pg{min-width:26px;height:26px;padding:0 6px;border:1px solid #dcdfe6;background:#fff;border-radius:4px;color:#1f2d3d;font-size:13px;line-height:1;cursor:pointer;transition:border-color .15s,color .15s}
.pg:hover:not(:disabled){border-color:#24bdbc;color:#24bdbc}
.pg:disabled{opacity:.4;cursor:not-allowed}
.pg-info{font-size:13px;color:#5a6a7d;padding:0 4px;white-space:nowrap}
.pg-size{height:26px;border:1px solid #dcdfe6;border-radius:4px;background:#fff;color:#1f2d3d;font-size:13px;padding:0 4px;cursor:pointer}
.overlay{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.dialog{width:min(680px,94vw);max-height:90vh;overflow:auto;background:white;border-radius:8px;display:flex;flex-direction:column}
.dialog>header{display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #ebeef5}
.dialog h2{font-size:16px;font-weight:700}
.x{border:0;background:none;font-size:22px;line-height:1;color:#8492a6;cursor:pointer}
.dialog-body{padding:18px 20px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.field.full{grid-column:1 / -1;margin-top:12px}
.field input,.field select,.field textarea{border:1px solid #dcdfe6;border-radius:4px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white}
.field textarea:disabled{background:#f5f7fa;color:#8492a6}
.hint{font-size:12px;color:#8492a6;margin-top:12px}
.dialog-foot{display:flex;justify-content:flex-end;gap:10px;padding:14px 20px;border-top:1px solid #ebeef5}
.detail-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;font-size:13px}
.detail-grid .full{grid-column:1 / -1}
.detail-grid>div{display:flex;flex-direction:column;gap:4px}
.detail-grid span{color:#8492a6;font-size:12px}
.spin{animation:spin .9s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
input:focus,select:focus,textarea:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
.bcs-price{display:flex;flex-direction:column;gap:3px;white-space:nowrap}
.bcs-price-lines{display:flex;flex-direction:column;gap:3px}
.bcs-price-row{display:flex;gap:8px;align-items:baseline;font-size:12px}
.bcs-price-label{color:#666;min-width:56px}
.bcs-price-value{color:#222;font-weight:600}
.bcs-old-value{color:#909399;text-decoration:line-through}
.bcs-ellipsis{display:inline-block;max-width:88px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:bottom}
.bcs-price-foot{display:flex;align-items:center;gap:8px;margin-top:2px}
.bcs-index{display:inline-flex;align-items:center;gap:3px;font-size:12px}
.bcs-index.good{color:#00b42a}
.bcs-index.mid{color:#ff7d00}
.bcs-index.bad{color:#f53c14}
.bcs-no-index{font-size:12px;color:#c9cdd4}
/* td 保持 table-cell，vertical-align:middle 才能在整行高度内上下居中；列内排版交给内层 flex。 */
.bcs-stock{position:relative;vertical-align:middle;white-space:nowrap;font-size:12px;padding:10px;text-align:center}
.bcs-stock-inner{display:flex;flex-direction:column;align-items:center;gap:3px}
th.stock-col{padding-left:10px;padding-right:10px;text-align:center}
.bcs-stock-total{display:flex;align-items:center;justify-content:center;gap:4px;padding-right:0;font-size:13px;font-weight:600;color:#222}
.bcs-stock-total .out{color:#f53c14}
.bcs-stock-edit{position:static;display:inline-flex;align-items:center;justify-content:center;color:#86909c;background:none;border:0;cursor:pointer;padding:2px;margin-left:0;flex:0 0 auto}
.bcs-stock-edit:hover{color:#1a73e8}
.bcs-stock-warehouse{display:flex;gap:6px;align-items:baseline;justify-content:center;padding-right:0}
.bcs-wh-name{flex:0 1 auto;min-width:0;color:#666;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bcs-wh-num{flex:0 0 auto;color:#222;font-weight:600;margin-left:0}
.bcs-stock-more{align-self:center;color:#1a73e8;background:none;border:0;cursor:pointer;font-size:12px;padding:0}
.bcs-stock-dialog{width:min(760px,94vw)}
.bcs-stock-dialog .dialog-body{padding:10px 24px 8px}
.bcs-stock-input-wrap{display:flex;align-items:center;width:calc(100% - 20px);height:36px;margin:0 auto;padding:0;gap:0;border:1px solid #c9cdd4;border-radius:4px;background:#fff;box-sizing:border-box}
.bcs-stock-input{flex:1 1 auto;width:100%;min-width:0;height:34px;padding:0 12px;border:0;border-radius:0;text-align:left;background:transparent;font-size:13px;color:#333;box-sizing:border-box}
.bcs-stock-input::placeholder{color:#c9cdd4}
.bcs-stock-input:disabled{background:transparent}
.bcs-stock-unit{flex:0 0 55px;text-align:center;color:#333;font-size:13px}
.bcs-stock-meta{display:flex;gap:18px;flex-wrap:wrap;padding:10px 24px 0;font-size:13px;color:#333}
.bcs-stock-table{width:100%;min-width:0;border-collapse:collapse;table-layout:fixed;font-size:13px}
.bcs-stock-table th{text-align:center;color:#666;font-weight:600;font-size:14px;line-height:22px;padding:16px 0;border-bottom:1px solid #e5e6eb}
.bcs-stock-table td{padding:16px 0;border-bottom:1px solid #f2f3f5;vertical-align:middle}
.bcs-stock-table td.bcs-stock-store,.bcs-stock-table td.bcs-stock-wh{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding-left:16px;padding-right:16px}
.bcs-stock-wh{color:#333}
.bcs-stock-total-cell{text-align:center;vertical-align:middle;font-weight:700}
.bcs-stock-table .empty{text-align:center;color:#86909c;padding:18px 8px}
/* 修改库存弹窗（参照 BCS 目标图）：约 680px、带完整边框的四列表格，文字全部居中；仅作用于编辑弹窗，不影响「库存明细」。 */
.bcs-stock-edit-dialog{width:min(680px,94vw)}
.bcs-stock-edit-dialog .dialog-body{padding:12px 24px 14px}
.bcs-stock-edit-dialog .dialog-foot{padding:12px 20px 16px;gap:8px}
.bcs-stock-edit-dialog .dialog-foot .btn{padding:6px 18px;font-size:13px;border-radius:4px}
.bcs-stock-edit-dialog .dialog-foot .btn:not(.primary){border-color:#1a73e8;color:#1a73e8;background:#fff}
.bcs-stock-edit-dialog .dialog-foot .btn:not(.primary):hover:not(:disabled){background:#eaf2fe}
.bcs-stock-edit-dialog .bcs-stock-meta{padding:10px 24px 0;font-size:12px;color:#86909c}
.bcs-stock-edit-table{border:1px solid #d9dee6;border-radius:2px}
.bcs-stock-edit-table th{background:#f2f4f7;color:#333;font-weight:600;font-size:13px;line-height:20px;padding:10px 8px;border:1px solid #d9dee6;text-align:center}
.bcs-stock-edit-table td{padding:12px 8px;border:1px solid #d9dee6;text-align:center;vertical-align:middle}
.bcs-stock-edit-table td.bcs-stock-store,.bcs-stock-edit-table td.bcs-stock-wh{padding-left:8px;padding-right:8px;text-align:center}
.bcs-stock-edit-table .bcs-stock-input-wrap{width:min(150px,86%);height:32px;border-color:#c9cdd4}
.bcs-stock-edit-table .bcs-stock-input{height:30px;padding:0 10px;text-align:left}
.bcs-stock-edit-table .bcs-stock-unit{flex:0 0 34px;font-size:13px;color:#333}
.bcs-stock-edit-table .bcs-stock-total-cell{text-align:center;font-weight:700}
.bcs-stock-edit-table .empty{text-align:center;color:#86909c}
</style>
