<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RefreshCw, Search } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

type Amount = string | null
interface InquiryRecord {
  offerId: string; inquiryStatus: string; failReason: string | null
  lengthMm: Amount; widthMm: Amount; heightMm: Amount; weight: Amount
  sizeUnit: string; weightUnit: string; taskId: string | null
  offerTitle: string; offerLink: string; offerImageUrl: string; offerPrice: Amount
  merchantName: string; memberId: string; shopLink: string; inquiryRound: number
  messages: { role?: string; text?: string; time?: string }[]
  summaries: unknown[]; createdAt: string | null; updatedAt: string | null
}
const rows = ref<InquiryRecord[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)
const filters = reactive({ inquiry_status: '', offer_id: '', keyword: '' })
const detail = ref<InquiryRecord | null>(null)
const draft = reactive({ lengthMm: '', widthMm: '', heightMm: '', weight: '' })
const saving = ref(false)
const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const statusOptions = ['询盘成功', '询盘失败', '未询盘', '询盘中', '待解析', '解析中']

function num(value: Amount) { return value == null ? '—' : String(Number(value)) }
function time(value: string | null) { return value ? new Date(value).toLocaleString('zh-CN') : '—' }
function statusClass(status: string) {
  if (status === '询盘成功') return 'green'
  if (status === '询盘失败') return 'red'
  if (['询盘中', '解析中', '待解析'].includes(status)) return 'blue'
  return 'default'
}
function dims(row: InquiryRecord) {
  const parts = [row.lengthMm, row.widthMm, row.heightMm].map(Number)
  return parts.every(v => Number.isFinite(v) && v > 0) ? `${parts.join(' × ')} ${row.sizeUnit}` : '—'
}
function wt(row: InquiryRecord) { return row.weight == null ? '—' : `${Number(row.weight)} ${row.weightUnit}` }

async function load() {
  loading.value = true
  try {
    const params = Object.fromEntries(Object.entries({ ...filters, page: page.value, pageSize: pageSize.value })
      .filter(([, value]) => value !== ''))
    const response = await http.get<{ list: InquiryRecord[]; total: number }>('/api/selection/inquiry-records', { params })
    rows.value = response.data.list
    total.value = response.data.total
  } catch (e) { toast((e as Error).message, 'error'); rows.value = [] }
  finally { loading.value = false }
}
function apply() { page.value = 1; void load() }
function reset() { filters.inquiry_status = ''; filters.offer_id = ''; filters.keyword = ''; apply() }
function openDetail(row: InquiryRecord) {
  detail.value = row
  draft.lengthMm = row.lengthMm ?? ''
  draft.widthMm = row.widthMm ?? ''
  draft.heightMm = row.heightMm ?? ''
  draft.weight = row.weight ?? ''
}
async function saveDimensions() {
  if (!detail.value) return
  saving.value = true
  try {
    const response = await http.post<InquiryRecord>(`/api/selection/inquiry-records/${detail.value.offerId}/dimensions`, {
      length_mm: draft.lengthMm === '' ? null : draft.lengthMm,
      width_mm: draft.widthMm === '' ? null : draft.widthMm,
      height_mm: draft.heightMm === '' ? null : draft.heightMm,
      weight: draft.weight === '' ? null : draft.weight,
    })
    detail.value = response.data
    toast('已保存尺寸重量', 'success')
    await load()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { saving.value = false }
}
async function removeRecord(row: InquiryRecord) {
  if (!window.confirm(`确定删除货源 ${row.offerId} 的询盘记录？`)) return
  try {
    await http.post('/api/selection/inquiry-records/delete', { offer_ids: [row.offerId] })
    toast('已删除', 'success')
    if (detail.value?.offerId === row.offerId) detail.value = null
    await load()
  } catch (e) { toast((e as Error).message, 'error') }
}
function previous() { if (page.value > 1) { page.value--; void load() } }
function next() { if (page.value < pages.value) { page.value++; void load() } }
onMounted(load)
</script>

<template>
  <section class="inquiry-page">
    <header class="page-heading">
      <div><h1>询盘记录</h1><p>1688 货源询价与回盘尺寸，同货源只问一次</p></div>
      <button class="button" :disabled="loading" @click="load"><RefreshCw :size="15" />刷新</button>
    </header>
    <form class="filters" @submit.prevent="apply">
      <label class="search"><Search :size="15" /><input v-model="filters.keyword" placeholder="搜索货源标题 / 商家" aria-label="搜索" /></label>
      <input v-model="filters.offer_id" placeholder="货源 ID" aria-label="货源ID" />
      <select v-model="filters.inquiry_status" aria-label="询盘状态"><option value="">全部询盘状态</option><option v-for="item in statusOptions" :key="item" :value="item">{{ item }}</option></select>
      <button class="button primary" type="submit">搜索</button>
      <button class="button" type="button" @click="reset">重置</button>
      <span class="result-total">共 {{ total }} 条</span>
    </form>

    <div class="table-scroll" :aria-busy="loading">
      <table>
        <colgroup>
          <col style="width:280px" /><col style="width:110px" /><col style="width:110px" />
          <col style="width:96px" /><col style="width:96px" /><col style="width:96px" /><col style="width:96px" />
          <col style="width:160px" /><col style="width:120px" />
        </colgroup>
        <thead>
          <tr><th>货源</th><th class="center">询盘状态</th><th class="center">回盘尺寸</th><th class="center">长</th><th class="center">宽</th><th class="center">高</th><th class="center">重</th><th>创建时间</th><th class="center">操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.offerId">
            <td><div class="source-cell"><img v-if="row.offerImageUrl" :src="row.offerImageUrl" alt="" loading="lazy" referrerpolicy="no-referrer" /><div class="source-meta"><a :href="row.offerLink || `https://detail.1688.com/offer/${row.offerId}.html`" target="_blank" rel="noopener noreferrer" class="cell-link" :title="row.offerTitle">{{ row.offerTitle || row.offerId }}</a><small>{{ row.offerId }}<template v-if="row.merchantName"> · {{ row.merchantName }}</template></small></div></div></td>
            <td class="center"><span class="tag" :class="statusClass(row.inquiryStatus)" :title="row.failReason || ''">{{ row.inquiryStatus }}</span></td>
            <td class="center muted">{{ dims(row) }}</td>
            <td class="center">{{ num(row.lengthMm) }}</td><td class="center">{{ num(row.widthMm) }}</td>
            <td class="center">{{ num(row.heightMm) }}</td><td class="center">{{ wt(row) }}</td>
            <td class="muted">{{ time(row.createdAt) }}</td>
            <td class="center"><button class="link" @click="openDetail(row)">详情</button><button class="link danger" @click="removeRecord(row)">删除</button></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="9" class="empty">{{ loading ? '正在加载…' : '暂无询盘记录。' }}</td></tr>
        </tbody>
      </table>
    </div>
    <footer>
      <span class="total">共 {{ total }} 条</span>
      <div class="pagination">
        <button class="page-btn" :disabled="page <= 1 || loading" aria-label="上一页" @click="previous">‹</button>
        <span class="page-info">{{ page }} / {{ pages }}</span>
        <button class="page-btn" :disabled="page >= pages || loading" aria-label="下一页" @click="next">›</button>
      </div>
      <select class="page-size" :value="pageSize" aria-label="每页条数" @change="pageSize = Number(($event.target as HTMLSelectElement).value); apply()">
        <option :value="20">20 条/页</option><option :value="50">50 条/页</option><option :value="100">100 条/页</option>
      </select>
    </footer>

    <div v-if="detail" class="overlay" @click.self="detail = null">
      <section class="drawer" role="dialog" aria-modal="true">
        <header><h2>询盘详情</h2><button class="button" aria-label="关闭" @click="detail = null">×</button></header>
        <div class="detail-head">
          <img v-if="detail.offerImageUrl" :src="detail.offerImageUrl" alt="货源" referrerpolicy="no-referrer" />
          <div>
            <a :href="detail.offerLink || `https://detail.1688.com/offer/${detail.offerId}.html`" target="_blank" rel="noopener noreferrer" class="title">{{ detail.offerTitle || detail.offerId }}</a>
            <p>货源 ID {{ detail.offerId }}</p>
            <p v-if="detail.merchantName">商家 {{ detail.merchantName }}</p>
            <p v-if="detail.failReason" class="fail">失败原因：{{ detail.failReason }}</p>
          </div>
        </div>
        <h3>回盘尺寸重量（可改）</h3>
        <div class="dim-form">
          <label>长 mm<input type="number" step="1" v-model="draft.lengthMm" /></label>
          <label>宽 mm<input type="number" step="1" v-model="draft.widthMm" /></label>
          <label>高 mm<input type="number" step="1" v-model="draft.heightMm" /></label>
          <label>重 g<input type="number" step="1" v-model="draft.weight" /></label>
          <button class="button primary" :disabled="saving" @click="saveDimensions">保存</button>
        </div>
        <h3>对话记录</h3>
        <div v-if="detail.messages.length" class="talk-list">
          <div v-for="(message, index) in detail.messages" :key="index" class="talk" :class="message.role">
            <span class="talk-time">{{ message.time || '' }}</span>
            <p>{{ message.text }}</p>
          </div>
        </div>
        <p v-else class="empty small">暂无对话记录</p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.inquiry-page{padding:0;color:#1f2d3d;background:#f5f7fa;height:100%;display:flex;flex-direction:column}
.page-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;flex-shrink:0}
h1{font-size:22px;font-weight:700}
.page-heading p,.muted,small{color:#8492a6;font-size:12px}
.button{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:4px;padding:7px 14px;font-size:13px;color:#5a6a7d;cursor:pointer;white-space:nowrap}
.button:hover:not(:disabled){color:#1a5fb4;border-color:#b9d4f5}
.button:disabled{opacity:.45;cursor:default}
.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.filters{display:flex;align-items:center;flex-wrap:wrap;gap:10px;padding:0 0 12px;flex-shrink:0}
.filters input,.filters select{background:white;border:1px solid #dcdfe6;border-radius:4px;padding:7px 10px;font-size:13px;color:#1f2d3d;width:180px}
.search{display:flex;align-items:center;gap:6px;background:white;border:1px solid #dcdfe6;border-radius:4px;padding:0 10px;color:#a3aebd}
.search input{border:0;width:230px;padding:7px 0}
.result-total{margin-left:auto;color:#8492a6;font-size:13px}
.table-scroll{overflow:auto;border:1px solid #e4e8ee;border-radius:4px;background:white;flex:1;min-height:0}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px;table-layout:fixed}
th,td{padding:10px 12px;border-bottom:1px solid #ebeef5;vertical-align:middle}
th{font-weight:600;background:#fafbfc;color:#606266;position:sticky;top:0;z-index:2;text-align:left}
th,.center{text-align:center}
.source-cell{display:flex;gap:10px;align-items:center}
.source-cell img{width:44px;height:44px;object-fit:contain;border-radius:4px;background:#f5f7fa;flex-shrink:0}
.source-meta{min-width:0}
.cell-link{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#1a73e8}
.tag{display:inline-block;border-radius:3px;padding:3px 8px;font-size:12px;background:#f4f4f5;color:#909399;border:1px solid #ececf0}
.tag.green{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.tag.red{background:#fef0f0;color:#e64545;border-color:#fde2e2}
.tag.blue{background:#ecf5ff;color:#1a73e8;border-color:#d9ecff}
.link{border:0;background:none;color:#1a73e8;cursor:pointer;font-size:13px;padding:0;margin:0 6px}
.link.danger{color:#e64545}
.empty{text-align:center;padding:55px 20px;color:#909399}
.empty.small{padding:24px}
footer{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 2px 0;flex-shrink:0}
.total{font-size:13px;color:#5a6a7d}
.pagination{display:flex;align-items:center;gap:6px}
.page-btn{min-width:30px;height:30px;padding:0 8px;border:1px solid #dcdfe6;background:white;border-radius:4px;color:#5a6a7d;cursor:pointer}
.page-btn:disabled{opacity:.45;cursor:default}
.page-info{font-size:13px;color:#5a6a7d}
.page-size{height:30px;border:1px solid #dcdfe6;border-radius:4px;background:white;color:#5a6a7d;font-size:13px;padding:0 6px}
.overlay{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:flex;justify-content:flex-end}
.drawer{width:min(720px,94vw);height:100%;overflow:auto;background:white;padding:22px}
.drawer>header{display:flex;align-items:center;justify-content:space-between;margin-bottom:16px}
.drawer h2{font-size:18px;font-weight:700}
.drawer h3{font-size:14px;font-weight:600;margin:18px 0 10px;color:#1f2d3d}
.detail-head{display:flex;gap:16px;padding:16px;background:#f7f8fa;border-radius:6px}
.detail-head img{width:120px;height:120px;object-fit:contain;border-radius:6px;background:white}
.detail-head .title{font-weight:600;color:#1f2d3d;line-height:1.5}
.detail-head p{font-size:13px;color:#5a6a7d;margin:5px 0}
.detail-head .fail{color:#e64545}
.dim-form{display:grid;grid-template-columns:repeat(4,1fr) auto;gap:12px;align-items:end}
.dim-form label{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.dim-form input{border:1px solid #dcdfe6;border-radius:4px;padding:7px 10px;font-size:13px;color:#1f2d3d}
.talk-list{display:flex;flex-direction:column;gap:10px}
.talk{background:#f7f8fa;border-radius:6px;padding:10px 12px}
.talk-time{font-size:12px;color:#a3aebd}
.talk p{font-size:13px;color:#1f2d3d;margin:4px 0 0;line-height:1.6;white-space:pre-wrap}
input:focus,select:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
</style>
