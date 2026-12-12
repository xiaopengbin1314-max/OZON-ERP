<script setup lang="ts">
/**
 * 商品模板页（纯 Vue）。
 *
 * 「设置类」页面：维护上架时可复用的模板（AI 文案/图片、水印、默认库存、上架模式等），
 * 供资产库 / 采集箱上架时选用。
 */
import { onMounted, reactive, ref } from 'vue'
import { Pencil, Plus, Trash2, X } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface Template {
  id: string; name: string; enabled: boolean; note: string
  publishMethod: string; listingMode: string; defaultStock: number
  aiTitleEnabled: boolean; titlePrompt: string
  aiImageEnabled: boolean; imagePrompt: string; imageInputSource: string
  watermarkEnabled: boolean; watermarkTemplateId: string | null
  settings: Record<string, unknown>; version: number
  createdAt: string | null; updatedAt: string | null
}

const LISTING_MODES = [
  { value: 'match_existing', label: '匹配已有商品' },
  { value: 'copy_as_new', label: '复制为新商品' },
  { value: 'create_new', label: '创建新商品' },
]
const IMAGE_SOURCES = [
  { value: 'current', label: '当前商品图' },
  { value: 'competitor', label: '竞品图' },
  { value: 'supplier', label: '货源图' },
]

interface WatermarkOption { id: number; name: string; isDefault: boolean }

const rows = ref<Template[]>([])
const watermarkOptions = ref<WatermarkOption[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const showEditor = ref(false)
const editingId = ref<string | null>(null)
const form = reactive({
  name: '', enabled: true, note: '', publishMethod: 'api', listingMode: 'match_existing',
  defaultStock: 0, aiTitleEnabled: false, titlePrompt: '', aiImageEnabled: false,
  imagePrompt: '', imageInputSource: 'current', watermarkEnabled: false, watermarkTemplateId: '',
})

async function loadWatermarks() {
  try {
    const response = await http.get<{ list: WatermarkOption[] }>('/api/media/watermark/templates', {
      params: { kind: 'watermark' },
    })
    watermarkOptions.value = response.data.list || []
  } catch { watermarkOptions.value = [] }
}
async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await http.get<{ list: Template[] }>('/api/templates')
    rows.value = response.data.list || []
  } catch (e) { error.value = (e as Error).message; rows.value = [] }
  finally { loading.value = false }
}
function openCreate() {
  editingId.value = null
  Object.assign(form, {
    name: '', enabled: true, note: '', publishMethod: 'api', listingMode: 'match_existing',
    defaultStock: 0, aiTitleEnabled: false, titlePrompt: '', aiImageEnabled: false,
    imagePrompt: '', imageInputSource: 'current', watermarkEnabled: false, watermarkTemplateId: '',
  })
  showEditor.value = true
}
function openEdit(row: Template) {
  editingId.value = row.id
  Object.assign(form, {
    name: row.name, enabled: row.enabled, note: row.note, publishMethod: row.publishMethod,
    listingMode: row.listingMode, defaultStock: row.defaultStock, aiTitleEnabled: row.aiTitleEnabled,
    titlePrompt: row.titlePrompt, aiImageEnabled: row.aiImageEnabled, imagePrompt: row.imagePrompt,
    imageInputSource: row.imageInputSource, watermarkEnabled: row.watermarkEnabled,
    watermarkTemplateId: row.watermarkTemplateId || '',
  })
  showEditor.value = true
}
async function save() {
  if (!form.name.trim()) { toast('模板名称不能为空', 'error'); return }
  busy.value = true
  const payload = { ...form, watermarkTemplateId: form.watermarkTemplateId || null }
  try {
    if (editingId.value) await http.put(`/api/templates/${editingId.value}`, payload)
    else await http.post('/api/templates', payload)
    toast('模板已保存', 'success')
    showEditor.value = false
    await load()
  } catch (e) { toast('保存失败：' + (e as Error).message, 'error') }
  finally { busy.value = false }
}
async function remove(row: Template) {
  if (!window.confirm(`确定删除模板「${row.name}」？`)) return
  try { await http.delete(`/api/templates/${row.id}`); toast('已删除', 'success'); await load() }
  catch (e) { toast('删除失败：' + (e as Error).message, 'error') }
}
async function toggleEnabled(row: Template) {
  try { await http.put(`/api/templates/${row.id}`, { enabled: !row.enabled }); await load() }
  catch (e) { toast((e as Error).message, 'error') }
}
function watermarkLabel(row: Template): string {
  if (!row.watermarkEnabled) return '关'
  const hit = watermarkOptions.value.find((t) => String(t.id) === String(row.watermarkTemplateId || ''))
  return hit ? hit.name : '开（未选模板）'
}
onMounted(() => { void load(); void loadWatermarks() })
</script>

<template>
  <section class="template-page">
    <header class="page-heading">
      <div><h1>商品模板</h1><p>上架时可复用的配置：AI 文案 / 图片、水印、默认库存、上架模式</p></div>
      <button class="btn primary" @click="openCreate"><Plus :size="15" />新建模板</button>
    </header>

    <div v-if="error" class="error" role="alert">{{ error }} <button @click="load">重试</button></div>

    <div class="table-scroll" :aria-busy="loading">
      <table>
        <thead>
          <tr><th>模板名称</th><th>状态</th><th>上架模式</th><th>默认库存</th><th>AI 文案</th><th>AI 图片</th><th>水印</th><th>更新时间</th><th class="actions-col">操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td><strong>{{ row.name }}</strong><small v-if="row.note">{{ row.note }}</small></td>
            <td><button class="tag" :class="row.enabled ? 'on' : 'off'" @click="toggleEnabled(row)">{{ row.enabled ? '启用' : '停用' }}</button></td>
            <td>{{ (LISTING_MODES.find(m => m.value === row.listingMode) || {}).label || row.listingMode }}</td>
            <td class="numeric">{{ row.defaultStock }}</td>
            <td>{{ row.aiTitleEnabled ? '开' : '关' }}</td>
            <td>{{ row.aiImageEnabled ? '开' : '关' }}</td>
            <td>{{ watermarkLabel(row) }}</td>
            <td class="time">{{ row.updatedAt || '-' }}</td>
            <td class="actions-col"><div class="actions">
              <button class="link" @click="openEdit(row)"><Pencil :size="12" /> 编辑</button>
              <button class="link danger" @click="remove(row)"><Trash2 :size="12" /> 删除</button>
            </div></td>
          </tr>
          <tr v-if="!rows.length"><td colspan="9" class="empty">{{ loading ? '正在加载…' : '暂无模板，点击「新建模板」创建。' }}</td></tr>
        </tbody>
      </table>
    </div>

    <div v-if="showEditor" class="overlay" @click.self="showEditor = false">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>{{ editingId ? '编辑模板' : '新建模板' }}</h2><button class="x" @click="showEditor = false"><X :size="18" /></button></header>
        <div class="dialog-body">
          <div class="field"><label>模板名称 *</label><input v-model="form.name" placeholder="如：无品牌标准上架" /></div>
          <div class="grid2">
            <div class="field"><label>上架模式</label><select v-model="form.listingMode"><option v-for="m in LISTING_MODES" :key="m.value" :value="m.value">{{ m.label }}</option></select></div>
            <div class="field"><label>默认库存</label><input type="number" min="0" v-model.number="form.defaultStock" /></div>
          </div>
          <label class="check"><input type="checkbox" v-model="form.aiTitleEnabled" /> 启用 AI 文案</label>
          <textarea v-if="form.aiTitleEnabled" v-model="form.titlePrompt" rows="3" placeholder="标题/文案生成提示词"></textarea>
          <label class="check"><input type="checkbox" v-model="form.aiImageEnabled" /> 启用 AI 图片</label>
          <template v-if="form.aiImageEnabled">
            <textarea v-model="form.imagePrompt" rows="3" placeholder="图片生成提示词"></textarea>
            <div class="field"><label>图片来源</label><select v-model="form.imageInputSource"><option v-for="s in IMAGE_SOURCES" :key="s.value" :value="s.value">{{ s.label }}</option></select></div>
          </template>
          <label class="check"><input type="checkbox" v-model="form.watermarkEnabled" /> 启用水印</label>
          <div v-if="form.watermarkEnabled" class="field">
            <label>水印模板</label>
            <select v-model="form.watermarkTemplateId">
              <option value="">不使用水印模板</option>
              <option v-for="t in watermarkOptions" :key="t.id" :value="String(t.id)">{{ t.name }}{{ t.isDefault ? '（默认）' : '' }}</option>
            </select>
            <small v-if="!watermarkOptions.length" class="hint">还没有水印模板，先到「模板管理 → 水印模板」创建一个。</small>
            <small v-else class="hint">水印样式在「模板管理 → 水印模板」里维护。</small>
          </div>
          <div class="field"><label>备注</label><textarea v-model="form.note" rows="2"></textarea></div>
        </div>
        <footer class="dialog-foot">
          <button class="btn" @click="showEditor = false">取消</button>
          <button class="btn primary" :disabled="busy" @click="save">{{ busy ? '保存中…' : '保存' }}</button>
        </footer>
      </section>
    </div>
  </section>
</template>

<style scoped>
.template-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%;display:flex;flex-direction:column}
.page-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;flex-shrink:0}
h1{font-size:22px;font-weight:700}
.page-heading p{color:#8492a6;font-size:12px;margin-top:4px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:4px;padding:7px 14px;font-size:13px;color:#5a6a7d;cursor:pointer}
.btn:hover:not(:disabled){color:#1a73e8;border-color:#b9d4f5}
.btn:disabled{opacity:.5;cursor:default}
.btn.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.error{padding:10px;background:#fef0f0;color:#e64545;margin-bottom:8px;border-radius:4px}
.error button{text-decoration:underline}
.table-scroll{overflow:auto;border:1px solid #e4e8ee;border-radius:4px;background:white;flex:1;min-height:0}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px}
th,td{padding:10px 12px;border-bottom:1px solid #ebeef5;vertical-align:middle;text-align:left}
th{font-weight:600;background:#fafbfc;color:#606266;position:sticky;top:0;z-index:2}
td small{display:block;color:#8492a6;font-size:12px;margin-top:2px}
.numeric{text-align:right;font-variant-numeric:tabular-nums}
.time{color:#8492a6;font-size:12px}
.tag{border:1px solid #ececf0;background:#f4f4f5;color:#909399;border-radius:3px;padding:2px 8px;font-size:12px;cursor:pointer}
.tag.on{background:#f0f9eb;color:#4caf50;border-color:#e1f3d8}
.actions-col{overflow:visible}
.actions{display:flex;align-items:center;gap:12px;white-space:nowrap}
.link{border:0;background:none;color:#1a73e8;cursor:pointer;font-size:13px;padding:0;display:inline-flex;align-items:center;gap:3px}
.link.danger{color:#e64545}
.empty{text-align:center;padding:55px 20px;color:#909399}
.overlay{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.dialog{width:min(620px,94vw);max-height:90vh;overflow:auto;background:white;border-radius:8px;display:flex;flex-direction:column}
.dialog>header{display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #ebeef5}
.dialog h2{font-size:16px;font-weight:700}
.x{border:0;background:none;font-size:20px;color:#8492a6;cursor:pointer;display:grid;place-items:center}
.dialog-body{padding:18px 20px;display:flex;flex-direction:column;gap:12px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.hint{color:#a0aec0;font-size:11px;line-height:1.5}
.hint a{color:#1a73e8}
.field input,.field select,.dialog-body textarea,.dialog-body>input{border:1px solid #dcdfe6;border-radius:6px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white;font-family:inherit;width:100%}
.dialog-body textarea{resize:vertical;line-height:1.6}
.check{display:flex;align-items:center;gap:8px;font-size:13px;color:#5a6a7d;cursor:pointer}
.dialog-foot{display:flex;justify-content:flex-end;gap:10px;padding:14px 20px;border-top:1px solid #ebeef5}
input:focus,select:focus,textarea:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
</style>
