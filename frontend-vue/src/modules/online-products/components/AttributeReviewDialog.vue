<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { http } from '@/shared/api/http'

const props = defineProps<{ recordId: number; fieldId: number }>()
const emit = defineEmits<{ close: []; result: [status: string] }>()
const endpoint = `/api/content-optimizer/history/${props.recordId}/attribute-review/${props.fieldId}`
type Value = { dictionary_value_id?: number; value?: string }
interface Edit {
  status: string; requestId: string; taskId?: string; message: string
  items: { actual?: Value[]; expected: Value[]; before: Value[] }[]
}
interface Review {
  title: string; name: string; offerId: string; sku: string; reason?: string; evidence?: string; source?: string
  currentImage?: string; options: { id: number; value: string }[]
  currentValues?: Value[]; revision?: string | null; result?: Edit
}
const dialog = ref<HTMLDialogElement>()
const preview = ref<Review | null>(null)
const edit = ref<Edit | null>(null)
const busy = ref(false)
const error = ref('')
const imageFailed = ref(false)
const labels: Record<string, string> = {
  submitting: '正在提交', pending: 'Ozon 已受理，正在处理', waiting_readback: '等待 Ozon 线上回读',
  unknown: '提交结果待确认', verified: 'Ozon 已回读确认', failed: '写入失败', partial: '部分成功', unchanged: '未修改',
}
const pending = computed(() => !!edit.value && ['submitting', 'pending', 'waiting_readback', 'unknown'].includes(edit.value.status))
const source = computed(() => {
  const key = preview.value?.source || ''
  return key.startsWith('image:') ? `任务当时的商品图 ${key.slice(6)}` :
    ({ title: '任务当时的线上标题', description: '任务当时的线上描述', sourceTitle: '采集原标题', sourceDescription: '采集原描述', sourceSpecs: '采集规格' } as Record<string, string>)[key] || '任务保留的线索'
})
function values(rows?: Value[]) {
  return rows?.map(v => v.value || preview.value?.options.find(o => o.id === v.dictionary_value_id)?.value ||
    (v.dictionary_value_id ? `#${v.dictionary_value_id}` : '')).filter(Boolean).join('、') || '未填写'
}
function setResult(result: Edit | undefined) {
  edit.value = result || null
  if (result) emit('result', result.status)
}
async function load() {
  if (busy.value) return
  busy.value = true; error.value = ''; preview.value = null; imageFailed.value = false
  try {
    const { data } = await http.get<Review>(endpoint, { timeout: 45_000 })
    preview.value = data
    setResult(data.result)
  } catch (err) { error.value = (err as Error).message }
  finally { busy.value = false }
}
async function submit() {
  const revision = preview.value?.revision
  if (busy.value || edit.value || !revision) return
  busy.value = true; error.value = ''
  try {
    const { data } = await http.post<Edit>(endpoint, { revision }, { timeout: 90_000 })
    setResult(data)
  } catch (err) { error.value = `${(err as Error).message} 请重新读取当前值或已提交的结果。`; if (preview.value) preview.value.revision = null }
  finally { busy.value = false }
}
async function refresh() {
  if (!edit.value || busy.value) return
  busy.value = true; error.value = ''
  try {
    const { data } = await http.post<Edit>(`/api/online-products/attribute-edits/${edit.value.requestId}/refresh`, undefined, { timeout: 70_000 })
    setResult(data)
  } catch (err) { error.value = (err as Error).message }
  finally { busy.value = false }
}
function close() { if (!busy.value) emit('close') }
onMounted(async () => {
  await nextTick()
  dialog.value?.showModal()
  await load()
})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="attribute-review" aria-label="核对属性候选" @cancel.prevent="close">
      <header><strong>核对属性候选 · 记录 #{{ recordId }}</strong>
        <button type="button" :disabled="busy" aria-label="关闭核对窗口" @click="close">×</button></header>
      <main>
        <p v-if="busy" role="status" class="muted">正在与服务器通信…</p>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <template v-if="preview">
          <div class="product"><b>{{ preview.title || preview.offerId }}</b>
            <span class="muted">货号 {{ preview.offerId }}<template v-if="preview.sku && preview.sku !== preview.offerId"> · SKU {{ preview.sku }}</template></span></div>
          <h3>{{ preview.name }} <small>#{{ fieldId }}</small></h3>
          <div class="comparison">
            <figure v-if="preview.currentImage && !imageFailed" class="photo">
              <a :href="preview.currentImage" target="_blank" rel="noopener noreferrer">
                <img :src="preview.currentImage" alt="ERP 最近同步的商品主图" referrerpolicy="no-referrer" @error="imageFailed = true" />
              </a><figcaption>最近同步的主图，可点开查看</figcaption>
            </figure>
            <div class="facts">
              <p><b>{{ edit ? '提交前线上值' : '当前 Ozon 线上值' }}：</b>{{ values(edit ? edit.items[0]?.before : preview.currentValues) }}</p>
              <p><b>建议补填：</b>{{ preview.options.map(o => o.value).join('、') }}</p>
              <p v-if="preview.evidence"><b>{{ source }}：</b>{{ preview.evidence }}</p>
              <p v-if="preview.reason" class="muted">{{ preview.reason }}</p>
              <p v-if="(!preview.currentImage || imageFailed) && !edit" class="muted">这里没有可显示的主图，请对照同款实物或商品资料。</p>
            </div>
          </div>
          <section v-if="edit" class="result" aria-live="polite">
            <b>{{ labels[edit.status] || edit.status }}</b>
            <p>{{ edit.message }}<span v-if="edit.taskId"> · 任务 {{ edit.taskId }}</span></p>
            <p v-if="edit.items[0]?.actual"><b>线上回读：</b>{{ values(edit.items[0]?.actual) }}</p>
            <p v-if="edit.status === 'verified'" class="muted">这里确认的是属性写入。在在线商品页点该商品评分旁的刷新，再看 Ozon 的「其他属性」分。</p>
          </section>
          <p v-else-if="preview.currentValues?.length" class="result">线上已有值，保留原值。</p>
          <p v-else-if="preview.revision" class="muted">核对无误再提交：只补这一项空白属性，不改其他字段，也不重跑 AI。</p>
        </template>
      </main>
      <footer>
        <button type="button" :disabled="busy" @click="close">{{ edit ? '关闭' : '先不提交' }}</button>
        <button v-if="!edit && !preview?.revision" type="button" :disabled="busy" @click="load">重新读取</button>
        <button v-if="pending" class="primary" type="button" :disabled="busy" @click="refresh">刷新 Ozon 写入结果</button>
        <button v-else-if="!edit && preview?.revision" class="primary" type="button" :disabled="busy" @click="submit">确认并提交到 Ozon</button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.attribute-review{width:min(680px,calc(100vw - 28px));max-height:90vh;padding:0;border:1px solid #d8e1ea;border-radius:12px;color:#1f2d3d;background:#fff;box-shadow:0 15px 55px #0f172a42;overflow:auto}
.attribute-review::backdrop{background:#16243675}
header,footer{display:flex;align-items:center;gap:8px;padding:12px 18px;background:#f8fafc;position:sticky;z-index:1}
header{justify-content:space-between;border-bottom:1px solid #e3eaf1;top:0} footer{justify-content:flex-end;border-top:1px solid #e3eaf1;bottom:0}
main{padding:14px 18px;font-size:14px;overflow-wrap:anywhere} h3{margin:12px 0 7px;font-weight:650} .product{display:grid;gap:4px}
button{padding:7px 11px;border:1px solid #ccd8e4;border-radius:6px;color:#26384c;background:#fff;cursor:pointer;font-size:13px}
button:disabled{opacity:.55;cursor:wait} .primary{color:#fff;background:#2461b8;border-color:#2461b8}
.comparison{display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap} .photo{margin:0;max-width:148px;text-align:center}
.photo img{width:140px;height:150px;object-fit:contain;border:1px solid #e3eaf1;border-radius:6px}
figcaption,.muted,small{font-size:12px;color:#526479} .facts{flex:1;min-width:min(230px,100%)} p{margin:7px 0}
.result{margin-top:12px;padding:8px 10px;background:#edf5fd;border-radius:6px} .error{color:#b42324}
</style>
