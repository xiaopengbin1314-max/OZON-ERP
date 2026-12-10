<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElOption, ElSelect } from 'element-plus'
import { http } from '@/shared/api/http'

const props = defineProps<{ ids: number[] }>()
const emit = defineEmits<{ close: [] }>()
const root = '/api/online-products'
const endpoint = `${root}/attribute-edits`
type InputValue = string | number
interface Value { value?: string; dictionary_value_id?: number }
interface Field { id: number; name: string; kind: string; required: boolean; multiple: boolean; maxValues: number }
interface Product { id: number; sku: string; offerId: string; title: string; fields: Record<string, { values: Value[]; revision: string }> }
interface Preview { rows: Product[]; fields: Field[]; categoryId: number; typeId: number }
interface Option { id: number; value: string }
interface ItemResult { id: number; offerId: string; fieldName: string; before: Value[]; expected: Value[]; actual?: Value[]; status: string; message?: string }
interface Edit { requestId: string; taskId?: string; message: string; status: string; items: ItemResult[]; createdAt?: string }
interface Change { id: number; revision: string; values: InputValue[] }

const dialog = ref<HTMLDialogElement>()
const preview = ref<Preview | null>(null)
const fieldId = ref<number>(0)
const attrQuery = ref('')
const uniform = ref<InputValue[]>([])
const drafts = ref<Record<number, InputValue[]>>({})
const options = ref<Option[]>([])
const labels = ref(new Map<number, string>())
const queryById = new Map<number, string>()
const busy = ref(false)
const loadingOptions = ref(false)
const error = ref('')
const optionsError = ref('')
const historyMode = ref(!props.ids.length)
const edits = ref<Edit[]>([])
const result = ref<Edit | null>(null)
const attempt = ref<{ key: string; requestId: string }>()
let optionSequence = 0

const field = computed(() => preview.value?.fields.find(f => f.id === fieldId.value))
const canEdit = (row: Product) => row.fields[String(fieldId.value)]
const editableCount = computed(() => preview.value?.rows.filter(canEdit).length || 0)
const filtered = computed(() => (preview.value?.fields || []).filter(f =>
  f.id === fieldId.value || `${f.name} ${f.id}`.toLowerCase().includes(attrQuery.value.trim().toLowerCase())))
const choiceList = computed(() => {
  const ids = new Set<number>([...uniform.value, ...Object.values(drafts.value).flat()].filter((v): v is number => typeof v === 'number'))
  const known = new Map(options.value.map(o => [o.id, o]))
  for (const id of ids) if (!known.has(id)) known.set(id, { id, value: labels.value.get(id) || String(id) })
  return [...known.values()]
})
const normalize = (values: InputValue[]) => values.map(v => typeof v === 'string' ? v.trim() : v).filter(v => v !== '')
const changes = computed<Change[]>(() => (preview.value?.rows || []).flatMap(row => {
  const old = canEdit(row)
  const values = normalize(drafts.value[row.id] || [])
  if (!old || !values.length) return []
  const baseline = old.values.map(v => v.dictionary_value_id || v.value?.trim() || '')
  if (JSON.stringify([...values].sort()) === JSON.stringify([...baseline].sort())) return []
  return [{ id: row.id, revision: old.revision, values }]
}))
const statusLabel = (status: string) => ({ submitting: '正在提交', pending: 'Ozon 处理中', waiting_readback: '等待线上回读',
  unknown: '待核对', verified: '已回读确认', failed: '失败', partial: '部分成功', unchanged: '保持原值' } as Record<string, string>)[status] || status
const pending = (status: string) => ['submitting', 'pending', 'waiting_readback', 'unknown'].includes(status)
function showValue(values?: Value[]) {
  return values?.map(v => v.value || (v.dictionary_value_id ? labels.value.get(v.dictionary_value_id) || `#${v.dictionary_value_id}` : '')).join('、') || '未填写'
}
function setValues(id: number | null, value: unknown) {
  const values = Array.isArray(value) ? value : value === '' || value == null ? [] : [value]
  const valid = values.filter((v): v is InputValue => typeof v === 'string' || typeof v === 'number')
  if (id === null) uniform.value = valid
  else drafts.value[id] = valid
}
function showInput(values: InputValue[]) {
  const f = field.value
  if (!f) return ''
  if (f.kind === 'dictionary') return f.multiple ? values : values[0] ?? ''
  if (f.multiple && f.kind !== 'boolean') return values.join('\n')
  return values[0] ?? ''
}
function textChange(id: number | null, event: Event) {
  const value = (event.target as HTMLInputElement | HTMLTextAreaElement).value
  setValues(id, field.value?.multiple ? value.split('\n') : value)
}
function applyAll() {
  if (!normalize(uniform.value).length) return
  for (const row of preview.value?.rows || []) if (canEdit(row)) drafts.value[row.id] = [...uniform.value]
}
async function loadOptions(query = '') {
  const f = field.value
  const item = preview.value?.rows.find(canEdit)
  if (!item || f?.kind !== 'dictionary') return
  const seq = ++optionSequence
  loadingOptions.value = true
  optionsError.value = ''
  try {
    const { data } = await http.get<{ items: Option[] }>(`${root}/${item.id}/attribute-values/${f.id}`, { params: { q: query.trim() } })
    if (seq !== optionSequence) return
    options.value = data.items
    for (const option of data.items) {
      labels.value.set(option.id, option.value)
      if (!queryById.has(option.id) || !query) queryById.set(option.id, query.trim())
    }
  } catch (err) {
    if (seq === optionSequence) { options.value = []; optionsError.value = String((err as Error).message) }
  } finally {
    if (seq === optionSequence) loadingOptions.value = false
  }
}
watch(fieldId, () => {
  optionSequence++
  loadingOptions.value = false
  drafts.value = {}; uniform.value = []; options.value = []; optionsError.value = ''; queryById.clear()
  void loadOptions()
})
async function loadPreview() {
  if (props.ids.length > 20) { error.value = '每批最多 20 条商品，请缩小选择范围。'; return }
  busy.value = true; error.value = ''; result.value = null
  fieldId.value = 0; preview.value = null; attrQuery.value = ''
  try {
    preview.value = (await http.post<Preview>(`${endpoint}/preview`, { ids: props.ids })).data
  } catch (err) { error.value = (err as Error).message }
  finally { busy.value = false }
}
async function loadHistory() {
  busy.value = true; error.value = ''
  try { edits.value = (await http.get<{ items: Edit[] }>(endpoint)).data.items }
  catch (err) { error.value = (err as Error).message }
  finally { busy.value = false }
}
async function toggleHistory() {
  historyMode.value = !historyMode.value
  if (historyMode.value) { result.value = null; await loadHistory() }
  else if (!preview.value) await loadPreview()
}
function requestUuid() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6]! & 15) | 64
  bytes[8] = (bytes[8]! & 63) | 128
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`
}
async function submit() {
  const f = field.value
  if (busy.value || !f || !changes.value.length) return
  if (changes.value.some(c => c.values.length > f.maxValues)) { error.value = `每条最多 ${f.maxValues} 个值。`; return }
  const dictionaryQueries = [...new Set(changes.value.flatMap(c => c.values.flatMap(v => {
    const q = typeof v === 'number' ? queryById.get(v) : ''
    return q ? [q] : []
  })))]
  if (dictionaryQueries.length > 12) { error.value = '字典搜索条件过多，请分批提交。'; return }
  const key = JSON.stringify([f.id, changes.value])
  if (!window.confirm(`将对 ${changes.value.length} 条商品设置「${f.name}」。未填写新值的商品保持原值。提交至 Ozon？`)) return
  if (attempt.value?.key !== key) attempt.value = { key, requestId: requestUuid() }
  busy.value = true; error.value = ''
  try {
    const { data } = await http.post<Edit>(endpoint, { requestId: attempt.value.requestId, attributeId: f.id,
      changes: changes.value, dictionaryQueries }, { timeout: 90_000 })
    result.value = data
  } catch (err) { error.value = `${(err as Error).message}（如遇断线，请先查看修改记录；重复提交同一份修改会沿用原请求编号。）` }
  finally { busy.value = false }
}
async function refreshResult() {
  if (!result.value || busy.value) return
  busy.value = true; error.value = ''
  try {
    const { data } = await http.post<Edit>(`${endpoint}/${result.value.requestId}/refresh`, undefined, { timeout: 70_000 })
    result.value = data
    edits.value = edits.value.map(edit => edit.requestId === data.requestId ? data : edit)
  } catch (err) { error.value = (err as Error).message }
  finally { busy.value = false }
}
function close() { if (!busy.value) emit('close') }
onMounted(async () => {
  await nextTick()
  dialog.value?.showModal()
  if (historyMode.value) await loadHistory()
  else await loadPreview()
})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="attribute-dialog" aria-label="调整特征属性" @cancel.prevent="close">
      <header><h2>{{ historyMode ? '属性修改记录' : '调整特征属性' }}</h2>
        <button class="action" type="button" aria-label="关闭属性窗口" :disabled="busy" @click="close">×</button></header>
      <main>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <p v-if="busy" role="status" class="muted">正在与服务器通信…</p>
        <template v-if="result">
          <h3>{{ statusLabel(result.status) }} · {{ result.items[0]?.fieldName }}</h3>
          <p class="muted">{{ result.message }} <span v-if="result.taskId">任务 {{ result.taskId }}</span></p>
          <button v-if="pending(result.status)" class="action" :disabled="busy" @click="refreshResult">刷新 Ozon 结果</button>
          <table><thead><tr><th>货号</th><th>原值</th><th>目标值</th><th>线上回读</th><th>结果</th></tr></thead>
            <tbody><tr v-for="row in result.items" :key="row.id"><td>{{ row.offerId }}</td><td>{{ showValue(row.before) }}</td>
              <td>{{ showValue(row.expected) }}</td><td>{{ row.actual ? showValue(row.actual) : '—' }}</td>
              <td>{{ statusLabel(row.status) }}<small v-if="row.message">{{ row.message }}</small></td></tr></tbody>
          </table>
        </template>
        <template v-else-if="historyMode">
          <p v-if="!busy && !edits.length" class="muted">暂无属性修改记录。</p>
          <table v-else><thead><tr><th>时间</th><th>属性</th><th>商品数</th><th>状态</th></tr></thead>
            <tbody><tr v-for="edit in edits" :key="edit.requestId"><td>{{ edit.createdAt ? new Date(edit.createdAt).toLocaleString() : '—' }}</td><td>{{ edit.items[0]?.fieldName }}</td><td>{{ edit.items.length }}</td>
              <td><button class="action" @click="result = edit">{{ statusLabel(edit.status) }} · 查看</button></td></tr></tbody></table>
        </template>
        <template v-else-if="preview">
          <p class="muted">同店同类目 · {{ preview.rows.length }} 条商品（每批最多 20 条）。每次提交一个属性；留空表示保持原值。Ozon 的属性接口仅支持新增或替换，暂不支持删除已填属性。</p>
          <div class="bar">
            <input v-model="attrQuery" aria-label="筛选属性" placeholder="按属性名或 ID 筛选" />
            <select v-model="fieldId" aria-label="选择特征属性"><option :value="0">请选择属性</option>
              <option v-for="f in filtered" :key="f.id" :value="f.id">{{ f.name }} ({{ f.id }}){{ f.required ? ' · 必填' : '' }}</option>
            </select>
          </div>
          <p v-if="!preview.fields.length" class="muted">当前类目没有可单独修改的普通属性。</p>
          <template v-if="field">
            <p v-if="optionsError" class="error" role="alert">字典读取失败：{{ optionsError }} <button class="action" @click="loadOptions()">重试</button></p>
            <template v-for="entry in [null, ...preview.rows]" :key="entry?.id ?? 'all'">
              <div class="edit-row" :class="{ uniform: !entry }">
                <div v-if="!entry"><b>统一设置</b><small>{{ editableCount }} 条可修改</small></div>
                <div v-else><b>{{ entry.title || entry.offerId }}</b><small>{{ entry.offerId }} · 原值：{{ canEdit(entry) ? showValue(canEdit(entry)?.values) : '不适用，已跳过' }}</small></div>
                <div v-if="!entry || canEdit(entry)" class="inputs">
                  <ElSelect v-if="field.kind === 'dictionary'" :key="field.id" :model-value="showInput(entry ? drafts[entry.id] || [] : uniform)"
                    :aria-label="entry ? `设置 ${entry.offerId}` : '统一属性值'" :multiple="field.multiple" :multiple-limit="field.maxValues"
                    placeholder="选择或搜索 Ozon 字典" filterable remote clearable :teleported="false" :loading="loadingOptions" :remote-method="loadOptions"
                    @update:model-value="setValues(entry?.id ?? null, $event)">
                    <ElOption v-for="opt in choiceList" :key="opt.id" :value="opt.id" :label="opt.value || `#${opt.id}`" />
                  </ElSelect>
                  <select v-else-if="field.kind === 'boolean'" :aria-label="entry ? `设置 ${entry.offerId}` : '统一属性值'"
                    :value="String(showInput(entry ? drafts[entry.id] || [] : uniform))" @change="textChange(entry?.id ?? null, $event)">
                    <option value="">保持原值</option><option value="true">是</option><option value="false">否</option>
                  </select>
                  <textarea v-else-if="field.multiple || field.kind === 'text'" rows="2" :aria-label="entry ? `设置 ${entry.offerId}` : '统一属性值'"
                    :placeholder="field.multiple ? `每行一个值，最多 ${field.maxValues} 个` : '输入新值'" :value="String(showInput(entry ? drafts[entry.id] || [] : uniform))"
                    @input="textChange(entry?.id ?? null, $event)" />
                  <input v-else :aria-label="entry ? `设置 ${entry.offerId}` : '统一属性值'" maxlength="1000" placeholder="输入新值"
                    :inputmode="field.kind === 'decimal' || field.kind === 'integer' ? 'decimal' : 'text'"
                    :value="String(showInput(entry ? drafts[entry.id] || [] : uniform))" @input="textChange(entry?.id ?? null, $event)" />
                  <button v-if="!entry" class="action" :disabled="!normalize(uniform).length || !editableCount" @click="applyAll">应用到全部可修改项</button>
                  <button v-else class="action" :disabled="!drafts[entry.id]?.length" @click="setValues(entry.id, [])">保持原值</button>
                </div>
              </div>
            </template>
          </template>
        </template>
      </main>
      <footer>
        <button v-if="result && historyMode" class="action" :disabled="busy" @click="result = null">返回记录</button>
        <button v-else-if="!historyMode || ids.length" class="action" :disabled="busy" @click="toggleHistory">{{ historyMode ? '返回编辑' : '查看修改记录' }}</button>
        <button v-if="!historyMode" class="action" :disabled="busy" @click="loadPreview">重新读取</button>
        <span class="spacer" />
        <button v-if="!historyMode && !result" class="action primary" :disabled="busy || !changes.length" @click="submit">提交到 Ozon（{{ changes.length }} 条）</button>
        <button v-else class="action" :disabled="busy" @click="close">关闭</button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.attribute-dialog { width: min(900px, calc(100vw - 30px)); max-height: 88vh; padding: 0; border: 1px solid var(--border-color, #dce0e9); border-radius: 12px; background: var(--bg-card, #fff); color: var(--text-primary, #222); box-shadow: 0 14px 50px #0f172a38; }
.attribute-dialog::backdrop { background: #0f172a66; }
header, footer { display:flex; align-items:center; gap:10px; padding: 12px 18px; background: var(--bg-card, #fff); position: sticky; z-index: 2; }
header { top:0; justify-content:space-between; border-bottom:1px solid #dce0e9; }
footer { bottom:0; border-top:1px solid #dce0e9; }
h2 { margin:0; font-size:18px; }
main { padding: 12px 18px; }
.muted, small { color:var(--text-secondary, #526079); }
.error { color:#b42324; }
small { display:block; margin-top:4px; overflow-wrap:anywhere; }
.bar, .inputs { display:flex; gap:8px; align-items:center; }
.bar { margin-bottom:12px; flex-wrap:wrap; }
.edit-row { display:grid; grid-template-columns:minmax(110px, 1fr) minmax(240px, 1.4fr); gap:12px; align-items:center; padding:10px 6px; border-top:1px solid var(--border-color, #e6e9f0); }
.edit-row.uniform { background:var(--bg-secondary, #f5f7fb); padding:12px 6px; border-radius:6px; }
input, select, textarea, .action { border:1px solid var(--border-color, #cbd5e1); border-radius:6px; padding:6px 9px; color:inherit; background:var(--bg-card, #fff); font:inherit; }
.inputs > :first-child { flex:1; min-width:60px; }
.action { cursor:pointer; white-space:nowrap; }
.action:disabled { opacity:.55; cursor:default; }
.primary { background:#5b4ce1; border-color:#5b4ce1; color:white; }
.spacer { flex:1; }
table { width:100%; border-collapse: collapse; margin-top:10px; table-layout:fixed; }
th, td { text-align:left; padding:8px 5px; overflow-wrap:anywhere; border-bottom:1px solid var(--border-color, #e6e9f0); }
@media (max-width:600px) { .edit-row { grid-template-columns: 1fr; } footer { flex-wrap:wrap; } }
</style>
