<script setup lang="ts">
/**
 * 在线商品页（纯 Vue 版，替代原 legacy online-products.js 挂载）。
 *
 * 功能对齐老版：状态 Tab 筛选、关键词/分组/店铺筛选、内容评分、批量编辑/分组/删除、
 * 单项「编辑商品」（反向读取 Ozon 完整信息后进共享编辑器）/「价格库存」快速改价改库存并推送、
 * 「同步」单条回读、导出 CSV、查看详情、删除。
 * 价格统一人民币；库存/价格变更推送 Ozon。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Download, Loader2, MoreHorizontal, Search, Trash2,
} from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface OnlineItem {
  id: number
  sku: string
  title: string
  image: string
  group: string
  rating: string
  contentScore: number | null
  status: string
  price: number
  originalPrice: number
  sales: number
  stock: number
  category: string
  store: string
  publisher: string
  time: string
  note: string
  sourceId: string
  productId: string
  mergeNo: string
  skuId: string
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
const loading = ref(false)
const busy = ref(false)
const syncing = ref(false)
const error = ref('')
const selected = ref<Set<number>>(new Set())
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
function scoreColor(score: number) { return score >= 80 ? '#16803c' : score >= 50 ? '#b36b00' : '#c73535' }

async function load() {
  const id = ++requestId
  loading.value = true
  error.value = ''
  try {
    const params: Record<string, string | number> = { page: 1, pageSize: 1000 }
    if (activeStatus.value) params.status = activeStatus.value
    if (filters.group) params.group = filters.group
    if (filters.store) params.store = filters.store
    if (filters.keyword) params.keyword = filters.keyword
    const response = await http.get<{ list: OnlineItem[]; total: number }>('/api/online-products', { params })
    if (id !== requestId) return
    rows.value = response.data.list
    total.value = response.data.total
    selected.value = new Set()
    const statResponse = await http.get<{ stats: Record<string, number>; total: number }>('/api/online-products/stats')
    if (id === requestId) stats.value = statResponse.data.stats || {}
  } catch (e) {
    if (id === requestId) { error.value = (e as Error).message; rows.value = [] }
  } finally { if (id === requestId) loading.value = false }
}
async function loadOptions() {
  try {
    const response = await http.get<{ list: OnlineItem[] }>('/api/online-products', { params: { page: 1, pageSize: 1000 } })
    const list = response.data.list || []
    groups.value = [...new Set(list.map(item => item.group).filter(Boolean))] as string[]
    stores.value = [...new Set(list.map(item => item.store).filter(Boolean))] as string[]
  } catch { /* 忽略：筛选下拉缺失不阻断页面 */ }
}
function applyStatus(value: string) { activeStatus.value = value; void load() }
function apply() { void load() }
function reset() {
  filters.keyword = ''; filters.group = ''; filters.store = ''
  activeStatus.value = ''
  void load()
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
async function editProduct(item: OnlineItem) {
  busy.value = true
  try {
    // 共享编辑器来自 legacy collect.js（含完整商品编辑器）。按需加载，避免整页 legacy 挂载。
    const [{ loadLegacyCollect }, { installLegacyApi }, response] = await Promise.all([
      import('@/legacy/collect/loader'),
      import('@/legacy/collect/adapter'),
      http.get(`/api/online-products/${item.id}/edit-data`),
    ])
    installLegacyApi()
    await loadLegacyCollect()
    const editProductFn = (window as unknown as { editProduct?: (id: string, opts: unknown) => void }).editProduct
    if (typeof editProductFn !== 'function') {
      toast('共享编辑器未就绪', 'error')
      return
    }
    editProductFn(String(item.id), { product: response.data, editorMode: 'online', skipFetch: true })
  } catch (e) {
    toast('读取失败：' + (e as Error).message, 'error')
  } finally { busy.value = false }
}

// ===== 单项：查看详情 =====
const detailItem = ref<OnlineItem | null>(null)
function viewDetail(item: OnlineItem) { detailItem.value = item }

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

// ===== 同步内容评分 / 全量同步 =====
async function syncContentScores() {
  syncing.value = true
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
  try {
    const response = await http.post<{ total: number; inserted: number; updated: number; failed: number }>('/api/online-products/sync', {})
    const d = response.data || {}
    toast(`同步完成：共 ${d.total || 0}，新增 ${d.inserted || 0}，更新 ${d.updated || 0}，失败 ${d.failed || 0}`, 'success')
    await load()
  } catch (e) { toast('同步失败：' + (e as Error).message, 'error') }
  finally { syncing.value = false }
}

// ===== 导出 CSV =====
function exportCsv() {
  const header = ['ID', 'SKU', '标题', '分组', '内容评分', '状态', '售价', '原价', '销量', '库存', '店铺', '人员', '时间']
  const lines = [header.join(',')]
  for (const p of rows.value) {
    lines.push([p.id, p.sku, (p.title || '').replace(/,/g, ' '), p.group, p.contentScore ?? '', p.status,
      p.price, p.originalPrice, p.sales, p.stock, p.store, p.publisher, p.time].join(','))
  }
  const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `在线商品_${new Date().toISOString().slice(0, 10)}.csv`
  link.click()
  URL.revokeObjectURL(link.href)
  toast(`导出成功：${rows.value.length} 条数据`, 'success')
}

const showMoreMenu = ref<number | null>(null)
function toggleMore(id: number) { showMoreMenu.value = showMoreMenu.value === id ? null : id }

// 点击放大（旧版是悬浮就地放大，点击再看大图）。
const zoom = ref<{ src: string; label: string } | null>(null)
function openZoom(item: OnlineItem) {
  if (!item.image) return
  zoom.value = { src: item.image, label: item.title || item.sku }
}

onMounted(() => { void load(); void loadOptions() })
</script>

<template>
  <section class="online-page">
    <header class="page-heading">
      <div><h1>在线商品</h1><p>管理所有已发布的在线商品，支持状态跟踪、同步、监控等操作</p></div>
    </header>

    <div class="toolbar">
      <div class="toolbar-left">
        <button class="btn" :disabled="busy" @click="openBatch">批量编辑</button>
        <button class="btn" :disabled="busy || !selected.size" @click="batchDelete"><Trash2 :size="13" /> 批量删除</button>
        <button class="btn" :disabled="syncing" @click="syncContentScores">
          <Loader2 v-if="syncing" :size="13" class="spin" /> 同步内容评级
        </button>
        <button class="btn" @click="exportCsv"><Download :size="13" /> 导出</button>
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

    <div class="table-scroll" :aria-busy="loading">
      <table>
        <colgroup>
          <col style="width:38px" /><col style="width:300px" /><col style="width:100px" /><col style="width:110px" />
          <col style="width:100px" /><col style="width:110px" /><col style="width:110px" /><col style="width:70px" />
          <col style="width:70px" /><col style="width:130px" /><col style="width:100px" /><col style="width:90px" />
          <col style="width:150px" /><col style="width:120px" /><col style="width:170px" />
        </colgroup>
        <thead>
          <tr>
            <th><input type="checkbox" :checked="allSelected" aria-label="选择本页" @change="toggleAll" /></th>
            <th>产品信息</th><th>分组</th><th>内容评分</th><th>产品状态</th>
            <th>售价(¥)</th><th>原价(¥)</th><th>销量</th><th>库存</th><th>类目</th>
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
                  <div class="product-sub">SKU：<span>{{ row.sku || '-' }}</span></div>
                </div>
              </div>
            </td>
            <td><span class="badge">{{ row.group || '-' }}</span></td>
            <td>
              <div v-if="row.contentScore != null" class="score" title="Ozon 内容评分">
                <strong :style="{ color: scoreColor(Number(row.contentScore)) }">{{ Number(row.contentScore).toFixed(Number(row.contentScore) % 1 ? 1 : 0) }}</strong>
                <span class="score-bar"><i :style="{ width: Math.max(0, Math.min(100, Number(row.contentScore))) + '%', background: scoreColor(Number(row.contentScore)) }"></i></span>
              </div>
              <span v-else class="muted">未评分</span>
            </td>
            <td><span class="status-badge" :class="`s-${row.status}`">{{ STATUS_LABELS[row.status] || row.status }}</span></td>
            <td class="numeric">{{ money(row.price) }}</td>
            <td class="numeric">{{ row.originalPrice ? money(row.originalPrice) : '-' }}</td>
            <td class="numeric">{{ row.sales > 0 ? row.sales : '-' }}</td>
            <td class="numeric" :class="{ warn: row.stock > 0 && row.stock <= 10 }">
              <span v-if="row.stock > 0">{{ row.stock }}</span><span v-else class="out">缺货</span>
            </td>
            <td><span class="cat">{{ (row.category || '').split('|')[1] || row.category || '-' }}</span></td>
            <td><span class="badge">{{ row.store || '-' }}</span></td>
            <td>{{ row.publisher || '-' }}</td>
            <td class="time">{{ row.time || '-' }}</td>
            <td class="note" :title="row.note">{{ row.note || '-' }}</td>
            <td class="actions-col">
              <div class="actions">
                <button class="link" @click="editProduct(row)">编辑商品</button>
                <button class="link" @click="openPriceStock(row)">价格库存</button>
                <button class="link" @click="syncOne(row)">同步</button>
                <div class="more">
                  <button class="link" @click="toggleMore(row.id)">更多 <MoreHorizontal :size="12" /></button>
                  <div v-if="showMoreMenu === row.id" class="more-menu">
                    <a href="#" @click.prevent="viewDetail(row); showMoreMenu = null">查看详情</a>
                    <a href="#" class="danger" @click.prevent="deleteOne(row); showMoreMenu = null">删除商品</a>
                  </div>
                </div>
              </div>
            </td>
          </tr>
          <tr v-if="!rows.length"><td colspan="15" class="empty">{{ loading ? '正在加载…' : '暂无在线商品。' }}</td></tr>
        </tbody>
      </table>
    </div>

    <footer class="footer">
      <div class="footer-left">
        <span>已选 <strong>{{ selected.size }}</strong> 条</span>
        <button class="btn sm" :disabled="busy" @click="openBatch">批量编辑</button>
        <button class="btn sm danger" :disabled="busy || !selected.size" @click="batchDelete">批量删除</button>
      </div>
      <span class="footer-right">共 <strong>{{ total }}</strong> 条数据</span>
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

    <!-- 查看详情 -->
    <div v-if="detailItem" class="overlay" @click.self="detailItem = null">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>商品详情 · {{ detailItem.sku }}</h2><button class="x" @click="detailItem = null">×</button></header>
        <div class="dialog-body detail-grid">
          <div><span>ID</span><b>{{ detailItem.id }}</b></div>
          <div><span>SKU</span><b>{{ detailItem.sku }}</b></div>
          <div class="full"><span>标题</span><b>{{ detailItem.title }}</b></div>
          <div><span>状态</span><b>{{ STATUS_LABELS[detailItem.status] || detailItem.status }}</b></div>
          <div><span>售价</span><b>¥{{ money(detailItem.price) }}</b></div>
          <div><span>库存</span><b>{{ detailItem.stock }}</b></div>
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
  </section>
</template>

<style scoped>
.online-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%;display:flex;flex-direction:column}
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
.table-scroll{overflow:auto;border:1px solid #e4e8ee;border-radius:4px;background:white;flex:1;min-height:0}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px;table-layout:fixed}
th,td{padding:10px 12px;border-bottom:1px solid #ebeef5;vertical-align:middle;text-align:left}
th{font-weight:600;background:#fafbfc;color:#606266;position:sticky;top:0;z-index:2}
td{overflow:hidden;text-overflow:ellipsis}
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
.zoom-mask{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.zoom-box{margin:0;background:white;border-radius:8px;padding:14px;max-width:min(90vw,900px);max-height:92vh;display:flex;flex-direction:column}
.zoom-box figcaption{display:flex;align-items:center;justify-content:space-between;gap:16px;font-size:14px;font-weight:600;color:#1f2d3d;margin-bottom:10px}
.zoom-box img{max-width:100%;max-height:80vh;object-fit:contain;background:#f5f7fa;border-radius:4px}
.product-meta{min-width:0}
.product-name{font-weight:500;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.product-sub{font-size:12px;color:#8492a6;margin-top:3px}
.badge{display:inline-block;background:#f4f4f5;color:#909399;border:1px solid #ececf0;border-radius:3px;padding:2px 8px;font-size:12px}
.score{min-width:76px}
.score strong{font-variant-numeric:tabular-nums}
.score-bar{display:block;height:4px;background:#ebeef5;margin-top:5px;border-radius:2px;overflow:hidden}
.score-bar i{display:block;height:100%}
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
.cat{color:#5a6a7d}
.time{color:#8492a6;font-size:12px}
.note{color:#8492a6;font-size:12px}
.actions-col{overflow:visible}
.actions{display:flex;align-items:center;gap:10px;white-space:nowrap}
.link{border:0;background:none;color:#1a73e8;cursor:pointer;font-size:13px;padding:0;display:inline-flex;align-items:center;gap:2px}
.link:hover{text-decoration:underline}
.more{position:relative}
.more-menu{position:absolute;right:0;top:100%;margin-top:4px;background:white;border:1px solid #e4e8ee;border-radius:6px;box-shadow:0 8px 24px #1f2d3d1f;z-index:20;min-width:120px;padding:4px}
.more-menu a{display:block;padding:6px 10px;font-size:13px;color:#1f2d3d;border-radius:4px}
.more-menu a:hover{background:#ecf5ff}
.more-menu a.danger{color:#e64545}
.empty{text-align:center;padding:55px 20px;color:#909399}
.footer{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 2px 0;flex-shrink:0}
.footer-left{display:flex;align-items:center;gap:10px}
.footer-left span,.footer-right{font-size:13px;color:#5a6a7d}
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
</style>
