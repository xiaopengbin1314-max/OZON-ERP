<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RefreshCw, RotateCcw, Search, Trash2, UploadCloud } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface RecordItem {
  id: number; productId: string | null; title: string; price: number; images: string[]; status: string
  platform: string; storeId: number | null; storeName: string; sourceUrl: string; sourceName: string
  sourceId: string; publisher: string; publishTaskId: string | null; ozonProductId: string | null; ozonTaskId: string | null
  error: string | null; errors: string[]; note: string; createdAt: string | null; updatedAt: string | null
  stock?: number | null; stockStatus?: string | null; warehouseId?: number | null
}
interface Stats { stats: Record<string, number>; total: number }

const records = ref<RecordItem[]>([])
const stats = ref<Stats>({ stats: {}, total: 0 })
const loading = ref(false)
const selected = ref<Set<number>>(new Set())
const filter = reactive({ status: '', keyword: '' })
const page = ref(1)
const pageSize = 20
const total = ref(0)
const busyIds = ref<Set<number>>(new Set())

const statusTabs = [['', '全部'], ['pending', '待发布'], ['processing', '处理中'], ['published', '已发布'], ['failed', '失败'], ['cancelled', '已取消']] as const
const labels: Record<string, string> = { pending: '待发布', processing: '处理中', published: '已发布', failed: '失败', cancelled: '已取消', published_with_errors: '部分异常', skipped: '已跳过' }
const classes: Record<string, string> = { pending: 'pending', processing: 'processing', published: 'published', failed: 'failed', cancelled: 'cancelled', published_with_errors: 'failed', skipped: 'cancelled' }
const selectedCount = computed(() => selected.value.size)
function statusLabel(s: string) { return labels[s] || s }
function statusClass(s: string) { return classes[s] || 'pending' }
function cover(item: RecordItem) { return item.images?.[0] || '' }

// ===== 编辑弹窗（老版 publish.js 每行「编辑」：标题/售价/状态/店铺/发布人员/货源/备注）=====
const showEdit = ref(false)
const editing = ref<RecordItem | null>(null)
const editForm = reactive({ title: '', price: 0, status: '', storeName: '', publisher: '', sourceUrl: '', note: '' })
const saving = ref(false)

function openEdit(item: RecordItem) {
  editing.value = item
  Object.assign(editForm, {
    title: item.title || '',
    price: Number(item.price || 0),
    status: item.status || 'pending',
    storeName: item.storeName || '',
    publisher: item.publisher || '',
    sourceUrl: item.sourceUrl || '',
    note: item.note || '',
  })
  showEdit.value = true
}

async function saveEdit() {
  if (!editing.value) return
  saving.value = true
  try {
    await http.put(`/api/publish-records/${editing.value.id}`, {
      title: editForm.title,
      price: Number(editForm.price) || 0,
      status: editForm.status,
      storeName: editForm.storeName,
      publisher: editForm.publisher,
      sourceUrl: editForm.sourceUrl,
      note: editForm.note,
    })
    toast('记录已更新', 'success')
    showEdit.value = false
    await load()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { saving.value = false }
}

async function load() {
  loading.value = true
  try {
    const response = await http.get<{ list: RecordItem[]; total: number }>('/api/publish-records', { params: { page: page.value, pageSize, status: filter.status, keyword: filter.keyword } })
    records.value = response.data.list; total.value = response.data.total; selected.value = new Set()
    stats.value = await http.get<Stats>('/api/publish-records/stats').then((r) => r.data)
  } catch (error) { toast((error as Error).message, 'error') }
  finally { loading.value = false }
}
function chooseStatus(s: string) { filter.status = s; page.value = 1; load() }
function toggleAll(event: Event) { selected.value = (event.target as HTMLInputElement).checked ? new Set(records.value.map((r) => r.id)) : new Set() }
function toggleOne(id: number, event: Event) { if ((event.target as HTMLInputElement).checked) selected.value.add(id); else selected.value.delete(id) }
function markBusy(id: number, value: boolean) { if (value) busyIds.value.add(id); else busyIds.value.delete(id) }
async function submitOne(item: RecordItem) { markBusy(item.id, true); try { await http.post(`/api/publish-records/${item.id}/submit`); toast('发布任务已提交', 'success'); await load() } catch (e) { toast((e as Error).message, 'error') } finally { markBusy(item.id, false) } }
async function refreshOne(item: RecordItem) { markBusy(item.id, true); try { await http.post(`/api/publish-records/${item.id}/refresh`); toast('状态已刷新', 'success'); await load() } catch (e) { toast((e as Error).message, 'error') } finally { markBusy(item.id, false) } }
async function syncStockOne(item: RecordItem) {
  markBusy(item.id, true)
  try {
    const res = await http.post<{ stockStatus?: string; error?: string }>(`/api/publish-records/${item.id}/sync-stock`)
    if (res.data?.stockStatus === 'done') {
      toast(`已成功设置库存为 ${item.stock}`, 'success')
    } else {
      toast(res.data?.error || '库存设置未全部成功，请查看提示', 'error')
    }
    await load()
  } catch (e) {
    toast((e as Error).message, 'error')
  } finally {
    markBusy(item.id, false)
  }
}
async function retryOne(item: RecordItem) { markBusy(item.id, true); try { await http.post(`/api/publish/${item.publishTaskId}/retry`); toast('已重新排队', 'success'); await load() } catch (e) { toast((e as Error).message, 'error') } finally { markBusy(item.id, false) } }
async function deleteOne(item: RecordItem) { if (!window.confirm(`确定删除发布记录「${item.title}」？`)) return; await http.delete(`/api/publish-records/${item.id}`); toast('记录已删除', 'success'); await load() }
async function batchSubmit() { if (!selectedCount.value) return toast('请先选择记录', 'error'); try { const r = await http.post('/api/publish-records/batch/submit', { ids: Array.from(selected.value) }); toast(`已提交 ${r.data.count} 条记录`, 'success'); await load() } catch (e) { toast((e as Error).message, 'error') } }
async function batchRefresh() { if (!selectedCount.value) return toast('请先选择记录', 'error'); for (const id of selected.value) { const item = records.value.find((r) => r.id === id); if (item) await refreshOne(item) } }
async function refreshAll() { try { const result = await http.post<{ total: number; updated: number; failed: number }>('/api/publish/refresh-processing'); toast(`已刷新 ${result.data.updated}/${result.data.total} 个处理中任务${result.data.failed ? `，失败 ${result.data.failed}` : ''}`, result.data.failed ? 'warning' : 'success'); await load() } catch (e) { toast((e as Error).message, 'error') } }
async function batchDelete() { if (!selectedCount.value) return toast('请先选择记录', 'error'); if (!window.confirm(`确定删除选中的 ${selectedCount.value} 条记录？`)) return; await http.post('/api/publish-records/batch/delete', { ids: Array.from(selected.value) }); toast('批量删除成功', 'success'); await load() }
function nextPage() { if (page.value * pageSize < total.value) { page.value++; load() } }
function prevPage() { if (page.value > 1) { page.value--; load() } }

onMounted(load)
</script>

<template>
  <div style="animation: pageEnter 0.35s ease">
    <div class="publish-page-header"><div><h2 class="publish-page-title">上架记录</h2><p class="publish-page-desc">管理 Ozon 商品发布任务、状态和失败重试</p></div><div class="publish-header-actions"><button class="btn btn-sm btn-ghost" @click="refreshAll"><RefreshCw :size="14" /> 刷新状态</button><button class="btn btn-primary btn-sm" @click="batchSubmit"><UploadCloud :size="14" /> 批量发布</button></div></div>
    <div class="publish-stats-grid"><div class="feature-card mini"><span class="card-badge blue">成功</span><div class="card-title">{{ stats.stats.published || 0 }}</div></div><div class="feature-card mini"><span class="card-badge red">失败</span><div class="card-title">{{ stats.stats.failed || 0 }}</div></div><div class="feature-card mini"><span class="card-badge purple">处理中</span><div class="card-title">{{ stats.stats.processing || 0 }}</div></div><div class="feature-card mini"><span class="card-badge blue">待发布</span><div class="card-title">{{ stats.stats.pending || 0 }}</div></div></div>
    <div class="publish-toolbar"><div class="publish-status-tabs"><button v-for="[value,label] in statusTabs" :key="value" :class="{active:filter.status===value}" @click="chooseStatus(value)">{{ label }}<span class="tab-count">{{ value ? (stats.stats[value] || 0) : stats.total }}</span></button></div><div class="publish-search"><Search :size="15" /><input v-model="filter.keyword" placeholder="搜索标题、货源、发布人员..." @keydown.enter="page=1;load()" /></div></div>
    <div class="publish-table-wrap">
      <table v-if="records.length" class="collect-table publish-table">
        <thead>
          <tr>
            <th><input type="checkbox" class="table-check-all" :checked="selectedCount===records.length&&records.length>0" @change="toggleAll" /></th>
            <th>商品信息</th>
            <th>货源</th>
            <th>售价 / 库存</th>
            <th>店铺</th>
            <th>状态</th>
            <th>发布人员</th>
            <th>时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in records" :key="item.id">
            <td><input type="checkbox" class="table-check-item" :checked="selected.has(item.id)" @change="toggleOne(item.id,$event)" /></td>
            <td>
              <div class="product-info-cell">
                <img v-if="cover(item)" class="product-thumb" :src="cover(item)" />
                <div class="product-text">
                  <div class="product-name">{{ item.title || "未命名商品" }}</div>
                  <div class="source-line">
                    <span>{{ item.productId || "无关联商品" }}</span>
                    <span v-if="item.ozonProductId" class="ozon-id-tag">Ozon ID: {{ item.ozonProductId }}</span>
                  </div>
                </div>
              </div>
            </td>
            <td>
              <a v-if="item.sourceUrl" class="source-link" :href="item.sourceUrl" target="_blank">{{ item.sourceName || item.sourceId || "查看货源" }}</a>
              <span v-else class="unassigned">—</span>
            </td>
            <td class="price-stock-cell">
              <div class="price-val">¥{{ Number(item.price || 0).toFixed(2) }}</div>
              <div class="stock-val-row" v-if="item.stock !== undefined && item.stock !== null">
                <span class="stock-label">库存 {{ item.stock }}</span>
                <span v-if="item.stockStatus === 'done'" class="stock-badge success" title="库存已成功设置到 Ozon 仓库">已设置</span>
                <span v-else-if="item.stockStatus === 'failed'" class="stock-badge failed" :title="item.error || '库存设置失败'">设置失败</span>
                <span v-else-if="item.stockStatus === 'no_warehouse'" class="stock-badge pending" title="未配置有效仓库">无仓库</span>
                <span v-else class="stock-badge pending" title="待向 Ozon 仓库设置库存">待设置</span>
              </div>
            </td>
            <td><span class="store-badge">{{ item.storeName || "未指定" }}</span></td>
            <td>
              <div class="status-cell-wrap">
                <span class="status-badge" :class="`status-${statusClass(item.status)}`">{{ statusLabel(item.status) }}</span>
                <div v-if="item.error" class="publish-error" :title="item.error">{{ item.error }}</div>
              </div>
            </td>
            <td>{{ item.publisher || "—" }}</td>
            <td class="time-cell">{{ item.createdAt || "—" }}</td>
            <td>
              <div class="action-btns">
                <button class="action-link" @click="openEdit(item)">编辑</button>
                <button v-if="item.status==='pending'" class="action-link" :disabled="busyIds.has(item.id)" @click="submitOne(item)">提交</button>
                <button v-if="item.ozonTaskId" class="action-link" :disabled="busyIds.has(item.id)" @click="refreshOne(item)">刷新</button>
                <button v-if="item.stock !== undefined && item.stock !== null && item.stockStatus !== 'done' && (item.ozonProductId || item.status === 'published' || item.status === 'published_with_errors')" class="action-link" :disabled="busyIds.has(item.id)" @click="syncStockOne(item)">设置库存</button>
                <button v-if="item.status==='failed' || item.status==='published_with_errors'" class="action-link" :disabled="busyIds.has(item.id)" @click="item.publishTaskId ? retryOne(item) : submitOne(item)">重试</button>
                <button class="action-link danger" @click="deleteOne(item)"><Trash2 :size="13" /></button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="publish-footer-bar"><div class="publish-footer-left"><span class="select-info">已选 <strong>{{ selectedCount }}</strong> 条 / 共 <strong>{{ total }}</strong> 条记录</span><button class="btn btn-sm btn-ghost" @click="batchSubmit">批量发布</button><button class="btn btn-sm btn-ghost" @click="batchRefresh"><RotateCcw :size="13" /> 批量刷新</button><button class="btn btn-sm btn-ghost danger" @click="batchDelete"><Trash2 :size="13" /> 批量删除</button></div><div class="publish-pagination"><button class="btn btn-sm btn-ghost" :disabled="page<=1" @click="prevPage">上一页</button><span>{{ page }} / {{ Math.max(1, Math.ceil(total/pageSize)) }}</span><button class="btn btn-sm btn-ghost" :disabled="page*pageSize>=total" @click="nextPage">下一页</button></div></div>
    <div v-if="showEdit" class="modal-overlay" @click.self="showEdit=false"><div class="modal-dialog"><div class="modal-header"><h2>编辑发布记录</h2><button class="modal-close" @click="showEdit=false">×</button></div><div class="modal-body"><div class="form-group"><label class="form-label">商品标题</label><input v-model="editForm.title" class="form-input" /></div><div class="form-group"><label class="form-label">售价 (CNY)</label><input v-model.number="editForm.price" type="number" class="form-input" /></div><div class="form-group"><label class="form-label">发布状态</label><select v-model="editForm.status" class="form-select"><option value="pending">待发布</option><option value="processing">处理中</option><option value="published">已发布</option><option value="failed">失败</option><option value="cancelled">已取消</option><option value="skipped">已跳过</option></select></div><div class="form-group"><label class="form-label">店铺名称</label><input v-model="editForm.storeName" class="form-input" /></div><div class="form-group"><label class="form-label">发布人员</label><input v-model="editForm.publisher" class="form-input" /></div><div class="form-group"><label class="form-label">货源链接</label><input v-model="editForm.sourceUrl" class="form-input" /></div><div class="form-group"><label class="form-label">备注</label><textarea v-model="editForm.note" class="form-textarea" /></div></div><div class="modal-footer"><button class="btn btn-ghost" @click="showEdit=false">取消</button><button class="btn btn-primary" :disabled="saving" @click="saveEdit">{{ saving ? '保存中...' : '保存' }}</button></div></div></div>
  </div>
</template>

<style scoped>
.publish-page-header{display:flex;align-items:flex-end;justify-content:space-between;margin-bottom:20px;padding-bottom:18px;border-bottom:1px solid var(--divider-color)}.publish-page-title{font-size:24px;font-weight:700;margin:0;color:var(--text-primary)}.publish-page-desc{margin:6px 0 0;color:var(--text-secondary);font-size:13px}.publish-header-actions{display:flex;gap:8px}.publish-stats-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:18px}.feature-card.mini{padding:16px}.feature-card.mini .card-badge{margin-bottom:8px}.feature-card.mini .card-title{margin:0}.publish-toolbar{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-bottom:16px}.publish-status-tabs{display:flex;gap:2px;background:var(--bg-input);border-radius:var(--radius-full);padding:4px}.publish-status-tabs button{padding:7px 15px;border:0;background:transparent;border-radius:var(--radius-full);color:var(--text-secondary);font-size:12px;cursor:pointer}.publish-status-tabs button.active{background:var(--bg-white);color:var(--color-primary);font-weight:600;box-shadow:var(--shadow-xs)}.publish-status-tabs .tab-count{margin-left:5px}.publish-search{height:36px;min-width:260px;display:flex;align-items:center;gap:8px;border:1px solid var(--border-color);background:var(--bg-card);padding:0 11px}.publish-search input{border:0;outline:0;background:transparent;width:100%;font-size:13px;color:var(--text-primary)}.publish-table-wrap{background:var(--bg-card);border:1px solid var(--border-color-light);border-radius:var(--radius-lg);overflow:auto}.publish-error{max-width:150px;margin-top:3px;overflow:hidden;color:var(--color-accent-red);font-size:11px;text-overflow:ellipsis;white-space:nowrap}.publish-footer-bar{display:flex;justify-content:space-between;align-items:center;margin-top:14px;padding:12px 16px;border:1px solid var(--border-color-light);border-radius:var(--radius-md);background:var(--bg-card)}.publish-footer-left,.publish-pagination{display:flex;align-items:center;gap:8px}.publish-pagination span{font-size:12px;color:var(--text-secondary)}@media(max-width:900px){.publish-stats-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.publish-toolbar{align-items:stretch;flex-direction:column}.publish-search{width:100%}.publish-footer-bar{align-items:flex-start;flex-direction:column;gap:10px}}@media(max-width:600px){.publish-page-header{align-items:flex-start;flex-direction:column;gap:12px}.publish-header-actions{width:100%}.publish-header-actions .btn{flex:1}.publish-status-tabs{overflow-x:auto;width:100%}.publish-status-tabs button{white-space:nowrap}}


/* 售价与库存单元格样式 - 完美对齐 BCS 样式 */
.price-stock-cell { display: flex; flex-direction: column; gap: 3px; }
.price-val { font-weight: 700; color: #0f172a; font-size: 13px; }
.stock-val-row { display: flex; align-items: center; gap: 6px; }
.stock-label { font-size: 11px; color: #64748b; }
.stock-badge { font-size: 10px; font-weight: 600; padding: 1px 5px; border-radius: 4px; line-height: 1.3; }
.stock-badge.success { background: #e6f4ea; color: #137333; border: 1px solid #ceead6; }
.stock-badge.failed { background: #fce8e6; color: #c5221f; border: 1px solid #fad2cf; }
.stock-badge.pending { background: #fef7e0; color: #b06000; border: 1px solid #feefc3; }
.ozon-id-tag { font-size: 11px; color: #2563eb; background: #eff6ff; padding: 1px 5px; border-radius: 3px; margin-left: 6px; border: 1px solid #dbeafe; }
.status-cell-wrap { display: flex; flex-direction: column; gap: 3px; }
</style>