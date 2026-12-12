<script setup lang="ts">
/**
 * 订单页：店铺 + 拉取订单 + 列表/筛选/统计。
 *
 * 顶部：店铺下拉 + 关键词 + 状态 + 日期范围 + 「拉取新订单 / 同步订单」；
 * 中部：状态标签页（全部/等待备货/等待发货/运输中/已签收/已取消…）；
 * 列表：货件编号 / 所属店铺 / 状态 / 商品信息 / 金额 / 买家信息 / 操作。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { Loader2, PackageSearch, RefreshCw, Search } from 'lucide-vue-next'

import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface OrderItem {
  id: number
  storeId: number | null
  storeName: string
  clientId: string
  postingNumber: string
  orderNumber: string
  status: string
  statusLabel: string
  substatus: string
  productsCount: number
  itemsSummary: string
  items: Array<{ name: string; sku: string; quantity: number; price: number; currency: string }>
  totalPrice: number
  currency: string
  customerName: string
  trackingNumber: string
  deliveryMethod: string
  isExpress: boolean
  createdAtOzon: string | null
  deliveringDate: string | null
  lastSyncedAt: string | null
}

interface StoreOption { id: number; storeId: string; alias: string; currency: string }
interface OrderStats { total: number; byStatus: Record<string, number>; byLabel: Record<string, number> }

const STATUS_TABS = [
  { value: '', label: '所有订单' },
  { value: 'awaiting_packaging', label: '等待备货' },
  { value: 'awaiting_deliver', label: '等待发货' },
  { value: 'delivering', label: '运输中' },
  { value: 'delivered', label: '已签收' },
  { value: 'cancelled', label: '已取消' },
]

const stores = ref<StoreOption[]>([])
const orders = ref<OrderItem[]>([])
const stats = ref<OrderStats>({ total: 0, byStatus: {}, byLabel: {} })
const loading = ref(false)
const syncing = ref(false)
const total = ref(0)
const page = ref(1)
const pageSize = 20
const busyIds = ref<Set<number>>(new Set())

const filters = reactive({ storeId: '', status: '', keyword: '' })
const range = reactive({ days: 14 })

async function loadStores() {
  try {
    stores.value = (await http.get<{ list: StoreOption[] }>('/api/orders/stores')).data.list
  } catch {
    stores.value = []
  }
}

async function load() {
  loading.value = true
  try {
    const res = await http.get<{ list: OrderItem[]; total: number }>('/api/orders', {
      params: {
        storeId: filters.storeId, status: filters.status, keyword: filters.keyword,
        page: page.value, pageSize,
      },
    })
    orders.value = res.data.list
    total.value = res.data.total
    stats.value = (await http.get<OrderStats>('/api/orders/stats')).data
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

function chooseStatus(value: string) {
  filters.status = value
  page.value = 1
  load()
}

async function syncOrders() {
  syncing.value = true
  try {
    const res = await http.post<{ total: number; stores: Array<{ alias: string; ok: boolean; count?: number; error?: string }> }>(
      '/api/orders/sync',
      { storeId: filters.storeId || null, days: range.days },
      { timeout: 180_000 },
    )
    const failed = res.data.stores.filter((s) => !s.ok)
    toast(
      `已拉取 ${res.data.total} 条订单${failed.length ? `，${failed.length} 家店铺失败` : ''}`,
      failed.length ? 'info' : 'success',
    )
    await load()
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    syncing.value = false
  }
}

function markBusy(id: number, value: boolean) {
  if (value) busyIds.value.add(id)
  else busyIds.value.delete(id)
}

async function shipOrder(item: OrderItem) {
  markBusy(item.id, true)
  try {
    await http.post(`/api/orders/${item.postingNumber}/ship`, { storeId: item.clientId })
    toast('已提交发货', 'success')
    await load()
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    markBusy(item.id, false)
  }
}

async function cancelOrder(item: OrderItem) {
  if (!window.confirm(`确定取消订单 ${item.postingNumber}？`)) return
  markBusy(item.id, true)
  try {
    await http.post(`/api/orders/${item.postingNumber}/cancel`, { storeId: item.clientId })
    toast('已提交取消', 'success')
    await load()
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    markBusy(item.id, false)
  }
}

const statusCount = computed(() => (value: string) =>
  value ? (stats.value.byStatus[value] || 0) : (stats.value.total || 0))

onMounted(async () => {
  await loadStores()
  await load()
})
</script>

<template>
  <section class="orders-page">
    <header class="page-heading">
      <div>
        <h1>我的订单</h1>
        <p>按店铺拉取 Ozon 订单，本地镜像后筛选、查看与发货</p>
      </div>
    </header>

    <!-- 工具条 -->
    <div class="toolbar">
      <select v-model="filters.storeId" class="ctl" @change="load">
        <option value="">全部店铺</option>
        <option v-for="s in stores" :key="s.id" :value="String(s.id)">{{ s.alias || s.storeId }}</option>
      </select>
      <select v-model="filters.status" class="ctl">
        <option value="">全部状态</option>
        <option v-for="t in STATUS_TABS.slice(1)" :key="t.value" :value="t.value">{{ t.label }}</option>
      </select>
      <input v-model="filters.keyword" class="ctl grow" placeholder="搜索货件号/买家/商品…" @keydown.enter="load" />
      <select v-model.number="range.days" class="ctl">
        <option :value="7">近 7 天</option>
        <option :value="14">近 14 天</option>
        <option :value="30">近 30 天</option>
        <option :value="90">近 90 天</option>
      </select>
      <button class="btn" @click="load"><Search :size="14" /> 查询</button>
      <button class="btn primary" :disabled="syncing" @click="syncOrders">
        <Loader2 v-if="syncing" :size="14" class="spin" /><PackageSearch v-else :size="14" />
        {{ syncing ? '拉取中…' : '拉取新订单' }}
      </button>
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="14" /> 同步订单</button>
    </div>

    <!-- 状态标签页 -->
    <div class="status-tabs">
      <button
        v-for="t in STATUS_TABS"
        :key="t.value"
        class="status-tab"
        :class="{ active: filters.status === t.value }"
        @click="chooseStatus(t.value)"
      >
        {{ t.label }} <span class="badge">{{ statusCount(t.value) }}</span>
      </button>
    </div>

    <!-- 列表 -->
    <div class="table-wrap">
      <table v-if="orders.length" class="orders-table">
        <thead>
          <tr>
            <th>货件编号</th>
            <th>所属店铺</th>
            <th>状态</th>
            <th>商品信息</th>
            <th>订单金额</th>
            <th>买家信息</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="o in orders" :key="o.id">
            <td>
              <div class="posting">{{ o.postingNumber }}</div>
              <div class="muted">{{ o.createdAtOzon || '—' }}</div>
            </td>
            <td><span class="store-tag">{{ o.storeName || o.clientId }}</span></td>
            <td>
              <span class="status-badge">{{ o.statusLabel || o.status }}</span>
              <div v-if="o.substatus" class="muted">{{ o.substatus }}</div>
            </td>
            <td>
              <div class="items-summary">{{ o.itemsSummary || '—' }}</div>
              <div class="muted">{{ o.productsCount }} 件</div>
            </td>
            <td>
              <span class="amount">{{ o.totalPrice.toFixed(2) }} {{ o.currency }}</span>
            </td>
            <td>
              <div>{{ o.customerName || '—' }}</div>
              <div v-if="o.trackingNumber" class="muted">运单：{{ o.trackingNumber }}</div>
            </td>
            <td>
              <div class="action-btns">
                <button class="link" :disabled="busyIds.has(o.id)" @click="shipOrder(o)">发货</button>
                <button class="link danger" :disabled="busyIds.has(o.id)" @click="cancelOrder(o)">取消</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty">
        <PackageSearch :size="28" />
        <strong>{{ loading ? '加载中…' : '暂无订单' }}</strong>
        <span>{{ loading ? '' : '点击「拉取新订单」从店铺同步' }}</span>
      </div>
    </div>

    <!-- 分页 -->
    <div class="footer-bar">
      <span>共 <strong>{{ total }}</strong> 条</span>
      <div class="pager">
        <button class="btn sm" :disabled="page <= 1 || loading" @click="page > 1 && (page--, load())">上一页</button>
        <span>{{ page }} / {{ Math.max(1, Math.ceil(total / pageSize)) }}</span>
        <button class="btn sm" :disabled="page >= Math.ceil(total / pageSize) || loading" @click="(page++, load())">下一页</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.orders-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%}
.page-heading{margin-bottom:16px}
h1{font-size:22px;font-weight:700}
.page-heading p{color:#8492a6;font-size:12px;margin-top:4px}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:#fff;border:1px solid #e4e8ee;border-radius:8px;padding:12px;margin-bottom:12px}
.ctl{border:1px solid #dcdfe6;border-radius:6px;padding:7px 10px;font-size:13px;background:#fff;color:#1f2d3d}
.ctl.grow{flex:1;min-width:180px}
.btn{display:inline-flex;align-items:center;gap:6px;border:1px solid #dcdfe6;background:#fff;border-radius:6px;padding:7px 14px;font-size:13px;color:#5a6a7d;cursor:pointer}
.btn.primary{background:#1a73e8;border-color:#1a73e8;color:#fff}
.btn.primary:hover:not(:disabled){background:#1667d1}
.btn:disabled{opacity:.55;cursor:default}
.status-tabs{display:flex;flex-wrap:wrap;gap:4px;border-bottom:1px solid #e4e8ee;margin-bottom:12px}
.status-tab{border:none;background:transparent;padding:8px 14px;font-size:13px;color:#5a6a7d;cursor:pointer;border-bottom:2px solid transparent}
.status-tab.active{color:#1a73e8;border-bottom-color:#1a73e8;font-weight:600}
.badge{display:inline-block;min-width:18px;padding:0 6px;border-radius:9px;background:#eef1f5;color:#8492a6;font-size:11px;line-height:18px;text-align:center}
.status-tab.active .badge{background:#e3f0ff;color:#1a73e8}
.table-wrap{background:#fff;border:1px solid #e4e8ee;border-radius:8px;overflow:auto}
.orders-table{width:100%;border-collapse:collapse;font-size:13px}
.orders-table th{ text-align:left;padding:11px 12px;background:#f7f9fc;color:#5a6a7d;font-weight:600;white-space:nowrap;border-bottom:1px solid #e4e8ee}
.orders-table td{padding:11px 12px;border-bottom:1px solid #eef1f5;vertical-align:top}
.posting{font-family:ui-monospace,Consolas,monospace;font-size:12px}
.muted{color:#a3aebd;font-size:11px;margin-top:2px}
.store-tag{display:inline-block;padding:2px 8px;border-radius:4px;background:#f0f5ff;color:#3a6fd8;font-size:12px}
.status-badge{display:inline-block;padding:2px 9px;border-radius:10px;background:#fff4e6;color:#d97706;font-size:12px}
.items-summary{max-width:320px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.amount{font-variant-numeric:tabular-nums;font-weight:600}
.action-btns{display:flex;gap:10px}
.link{border:none;background:transparent;color:#1a73e8;cursor:pointer;font-size:12px;padding:0}
.link.danger{color:#dc2626}
.link:disabled{opacity:.5;cursor:default}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;color:#a3aebd;padding:70px 20px}
.empty strong{font-size:14px;color:#5a6a7d}
.empty span{font-size:12px}
.footer-bar{display:flex;justify-content:space-between;align-items:center;padding:12px 2px;font-size:13px;color:#5a6a7d}
.pager{display:flex;align-items:center;gap:10px}
.btn.sm{padding:5px 10px;font-size:12px}
.spin{animation:spin .9s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
input:focus,select:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
</style>
