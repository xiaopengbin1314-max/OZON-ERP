<script setup lang="ts">
/**
 * AI 改图模板（对齐 BCS「上架模板 → AI改图模板」）。
 *
 * 列表：原图放大 / 边框 / 水印 / 像素干扰 / 图片比例 五个开关 + 标识 + 备注。
 * 编辑弹窗：左侧参数、右侧实时预览（调后端 /api/media/image-engine/preview）。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { Copy, Image as ImageIcon, Plus, RefreshCw, Search, Trash2 } from 'lucide-vue-next'

import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface WatermarkOptions {
  fontFamily?: string
  fontSize?: number
  fontWeight?: number
  fontColor?: string
  opacity?: number
  angle?: number
  fill?: boolean
  position?: string
}

interface TemplateConfig {
  enableZoom?: boolean
  zoomScale?: number
  enableBorder?: boolean
  borderColor?: string
  enableWatermark?: boolean
  watermarkType?: 'text' | 'image'
  textWatermark?: string
  imageWatermarkUrl?: string
  watermarkOptions?: WatermarkOptions
  enablePixelPerturbation?: boolean
  enableAspectRatio?: boolean
  aspectRatioWidth?: number
  aspectRatioHeight?: number
  outputFormat?: string
  note?: string
}

interface TemplateItem {
  id: number
  name: string
  config: TemplateConfig
  isDefault: boolean
  createdAt: string | null
}

const POSITIONS = [
  'top-left', 'top-center', 'top-right',
  'middle-left', 'center', 'middle-right',
  'bottom-left', 'bottom-center', 'bottom-right',
]
const FONT_FAMILIES = ['Arial', 'Microsoft YaHei', 'SimHei', 'Georgia', 'Verdana']
const FONT_WEIGHTS = [
  { value: 400, label: '400 - 常规' },
  { value: 500, label: '500 - 中等' },
  { value: 700, label: '700 - 粗体' },
]
const COLORS = ['#000000', '#ffffff', '#e64545', '#f08a24', '#e6c23c', '#4caf50', '#1a73e8', '#e91e8c']

function defaultConfig(): TemplateConfig {
  return {
    enableZoom: false, zoomScale: 1.2,
    enableBorder: false, borderColor: 'black',
    enableWatermark: true, watermarkType: 'text', textWatermark: '',
    imageWatermarkUrl: '',
    watermarkOptions: {
      fontFamily: 'Arial', fontSize: 28, fontWeight: 400, fontColor: '#ffffff',
      opacity: 0.87, angle: 0, fill: false, position: 'bottom-right',
    },
    enablePixelPerturbation: true,
    enableAspectRatio: false, aspectRatioWidth: 1, aspectRatioHeight: 1,
    outputFormat: 'webp',
    note: '',
  }
}

const templates = ref<TemplateItem[]>([])
const loading = ref(false)
const keyword = ref('')
const selected = ref<Set<number>>(new Set())

const dialogOpen = ref(false)
const editingId = ref<number | null>(null)
const saving = ref(false)
const previewUrl = ref('')
const previewLoading = ref(false)
const hostingWarning = ref('')
const cleanupInfo = ref<{ deletable: number; protected: number } | null>(null)
const cleaningUp = ref(false)
let previewTimer: ReturnType<typeof setTimeout> | undefined

const form = reactive<{ name: string; isDefault: boolean; note: string; config: TemplateConfig }>({
  name: '', isDefault: false, note: '', config: defaultConfig(),
})

function watermark(): WatermarkOptions {
  if (!form.config.watermarkOptions) form.config.watermarkOptions = {}
  return form.config.watermarkOptions
}

function describe(config: TemplateConfig): string {
  if (config.note) return config.note
  const parts: string[] = []
  if (config.enableZoom) parts.push(`原图放大 ${config.zoomScale ?? 1.2}x`)
  if (config.enableBorder) parts.push(`边框（${config.borderColor || 'black'}）`)
  if (config.enableWatermark) {
    if (config.watermarkType === 'image') parts.push('图片水印')
    else if (config.textWatermark) parts.push(`文字水印「${config.textWatermark}」`)
    else parts.push('文字水印（待填文字）')
  }
  if (config.enablePixelPerturbation) parts.push('像素干扰')
  if (config.enableAspectRatio) parts.push(`图片比例 ${config.aspectRatioWidth}:${config.aspectRatioHeight}`)
  return parts.length ? parts.join('；') : '未启用任何处理'
}

function flagOn(value: unknown) { return value ? 'on' : '' }

async function load() {
  loading.value = true
  selected.value = new Set()
  try {
    const response = await http.get<{ list: TemplateItem[] }>('/api/media/watermark/templates', {
      params: { keyword: keyword.value.trim() || undefined },
    })
    templates.value = response.data.list
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
  try {
    const status = await http.get<{ hint: string }>('/api/media/image-engine/status')
    hostingWarning.value = status.data.hint || ''
  } catch { /* 状态查询失败不阻断 */ }
  try {
    const res = await http.get<{ deletable: number; protected: number }>('/api/media/image-cleanup/status')
    cleanupInfo.value = res.data
  } catch { cleanupInfo.value = null }
}

async function runCleanup(dryRun: boolean) {
  cleaningUp.value = true
  try {
    const res = await http.post<{ deleted: number; protected: number; dryRun: boolean }>(
      '/api/media/image-cleanup/run', null, { params: { dryRun } })
    const d = res.data
    if (dryRun) toast(`可清理 ${d.deleted} 张（已上架商品的图），受保护 ${d.protected} 张`, 'info')
    else { toast(`已清理 ${d.deleted} 张图片`, 'success'); await load() }
  } catch (e) { toast((e as Error).message, 'error') } finally { cleaningUp.value = false }
}

function openCreate() {
  editingId.value = null
  form.name = ''
  form.isDefault = templates.value.length === 0
  form.note = ''
  form.config = defaultConfig()
  dialogOpen.value = true
  schedulePreview()
}

function openEdit(item: TemplateItem) {
  editingId.value = item.id
  form.name = item.name
  form.isDefault = item.isDefault
  form.config = { ...defaultConfig(), ...(item.config || {}) }
  form.config.watermarkOptions = { ...defaultConfig().watermarkOptions, ...(item.config?.watermarkOptions || {}) }
  form.note = String(item.config?.note || '')
  dialogOpen.value = true
  schedulePreview()
}

function closeDialog() {
  dialogOpen.value = false
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
}

async function save() {
  if (!form.name.trim()) { toast('请填写模板名称', 'error'); return }
  saving.value = true
  try {
    form.config.note = form.note
    const body = { name: form.name.trim(), config: form.config, isDefault: form.isDefault }
    if (editingId.value) await http.put(`/api/media/watermark/templates/${editingId.value}`, body)
    else await http.post('/api/media/watermark/templates', body)
    toast('已保存', 'success')
    closeDialog()
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function removeOne(item: TemplateItem) {
  if (!window.confirm(`确定删除模板「${item.name}」？`)) return
  try { await http.delete(`/api/media/watermark/templates/${item.id}`); await load() }
  catch (error) { toast((error as Error).message, 'error') }
}

async function removeSelected() {
  const ids = [...selected.value]
  if (!ids.length) return
  if (!window.confirm(`确定删除选中的 ${ids.length} 个模板？`)) return
  try {
    for (const id of ids) await http.delete(`/api/media/watermark/templates/${id}`)
    await load()
  } catch (error) { toast((error as Error).message, 'error') }
}

async function copyOne(item: TemplateItem) {
  try {
    await http.post('/api/media/watermark/templates', {
      name: `${item.name} 副本`, config: item.config, isDefault: false,
    })
    await load()
  } catch (error) { toast((error as Error).message, 'error') }
}

function toggleSelect(id: number) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id); else next.add(id)
  selected.value = next
}

const allSelected = computed(() => templates.value.length > 0 && templates.value.every((t) => selected.value.has(t.id)))

function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(templates.value.map((t) => t.id))
}

/** 预览：把配置发给后端引擎渲染一张样图 */
function schedulePreview() {
  clearTimeout(previewTimer)
  previewTimer = setTimeout(runPreview, 400)
}

async function runPreview() {
  previewLoading.value = true
  try {
    const canvas = document.createElement('canvas')
    canvas.width = 900
    canvas.height = 900
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#e8e2d8'; ctx.fillRect(0, 0, 900, 900)
    ctx.fillStyle = '#b8a68f'; ctx.fillRect(180, 300, 540, 340)
    ctx.fillStyle = '#8a7358'; ctx.fillRect(240, 190, 420, 150)
    ctx.fillStyle = '#6b5a45'; ctx.font = '30px Arial'; ctx.fillText('SAMPLE', 380, 720)
    const blob: Blob = await new Promise((resolve) => canvas.toBlob((b) => resolve(b!), 'image/jpeg', 0.92))
    const fd = new FormData()
    fd.append('file', blob, 'preview.jpg')
    fd.append('config_json', JSON.stringify(form.config))
    const response = await http.post('/api/media/image-engine/preview', fd, { responseType: 'blob' })
    if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = URL.createObjectURL(response.data as Blob)
  } catch (error) {
    /* 预览失败不阻断编辑 */
  } finally {
    previewLoading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="retouch-page">
    <header class="page-head">
      <div>
        <h2>AI 改图模板</h2>
        <p class="desc">设置上架图片的处理方式：原图放大、边框、水印、像素干扰、图片比例。上架时自动套用默认模板。</p>
      </div>
      <button class="button" :disabled="loading" @click="load"><RefreshCw :size="15" />刷新</button>
    </header>

    <p v-if="cleanupInfo" class="cleanup-bar">
      托管图片：可清理（已上架商品）<strong>{{ cleanupInfo.deletable }}</strong> 张 · 受保护（未上架/在途）<strong>{{ cleanupInfo.protected }}</strong> 张
      <button class="button small" :disabled="cleaningUp" @click="runCleanup(true)">预检</button>
      <button class="button small danger" :disabled="cleaningUp || !cleanupInfo.deletable" @click="runCleanup(false)">清理已上架图片</button>
    </p>

    <div class="toolbar">
      <label class="search">
        <Search :size="15" />
        <input v-model="keyword" placeholder="请输入模板名称" @keyup.enter="load" />
      </label>
      <div class="actions">
        <button class="button primary" @click="openCreate"><Plus :size="15" />新增</button>
        <button class="button danger" :disabled="!selected.size" @click="removeSelected"><Trash2 :size="15" />删除</button>
      </div>
    </div>

    <p v-if="hostingWarning" class="warn-banner">⚠️ {{ hostingWarning }}</p>

    <div class="table-wrap">
      <table class="tpl-table">
        <thead>
          <tr>
            <th class="col-check"><input type="checkbox" :checked="allSelected" @change="toggleAll" /></th>
            <th>模板名称</th>
            <th>原图放大</th>
            <th>边框</th>
            <th>水印</th>
            <th>像素干扰</th>
            <th>图片比例</th>
            <th>标识</th>
            <th>备注</th>
            <th class="col-op">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in templates" :key="item.id">
            <td class="col-check"><input type="checkbox" :checked="selected.has(item.id)" @change="toggleSelect(item.id)" /></td>
            <td class="name">{{ item.name }}</td>
            <td><span class="sw" :class="flagOn(item.config.enableZoom)" /></td>
            <td><span class="sw" :class="flagOn(item.config.enableBorder)" /></td>
            <td><span class="sw" :class="flagOn(item.config.enableWatermark)" /></td>
            <td><span class="sw" :class="flagOn(item.config.enablePixelPerturbation)" /></td>
            <td><span class="sw" :class="flagOn(item.config.enableAspectRatio)" /></td>
            <td><span class="tag" :class="item.isDefault ? 'official' : ''">{{ item.isDefault ? '官方' : '自定义' }}</span></td>
            <td class="note">{{ describe(item.config) }}</td>
            <td class="col-op">
              <button class="button small primary" @click="openEdit(item)">修改</button>
              <button class="button small" @click="copyOne(item)"><Copy :size="13" />复制</button>
              <button class="button small danger" @click="removeOne(item)">删除</button>
            </td>
          </tr>
          <tr v-if="!loading && !templates.length">
            <td colspan="10" class="empty"><ImageIcon :size="20" /> 还没有模板，点「新增」创建第一个</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="dialogOpen" class="mask" @click.self="closeDialog">
      <section class="dialog" role="dialog" aria-modal="true">
        <header><h2>{{ editingId ? '修改模板' : '新增模板' }}</h2><button class="button" aria-label="关闭" @click="closeDialog">✕</button></header>
        <div class="dialog-body">
          <div class="form-col">
            <label class="field"><span>模板名称</span><input v-model="form.name" maxlength="120" placeholder="如 OZON-Official-Guarantee" /></label>

            <div class="flags">
              <label><input type="checkbox" v-model="form.config.enableZoom" @change="schedulePreview" />原图放大</label>
              <label><input type="checkbox" v-model="form.config.enableBorder" @change="schedulePreview" />边框</label>
              <label><input type="checkbox" v-model="form.config.enableWatermark" @change="schedulePreview" />水印</label>
              <label><input type="checkbox" v-model="form.config.enablePixelPerturbation" @change="schedulePreview" />像素干扰</label>
              <label><input type="checkbox" v-model="form.config.enableAspectRatio" @change="schedulePreview" />图片比例</label>
            </div>

            <div class="group">
              <div class="tabs">
                <button type="button" :class="{ active: form.config.watermarkType !== 'image' }" @click="form.config.watermarkType = 'text'; schedulePreview()">文字水印</button>
                <button type="button" :class="{ active: form.config.watermarkType === 'image' }" @click="form.config.watermarkType = 'image'; schedulePreview()">图片水印</button>
              </div>

              <template v-if="form.config.watermarkType !== 'image'">
                <label class="field"><span>水印文字</span><input v-model="form.config.textWatermark" maxlength="200" @input="schedulePreview" /></label>
                <div class="row-2">
                  <label class="field"><span>字体</span>
                    <select v-model="watermark().fontFamily" @change="schedulePreview"><option v-for="f in FONT_FAMILIES" :key="f" :value="f">{{ f }}</option></select>
                  </label>
                  <label class="field"><span>字号</span><input type="number" min="8" max="200" v-model.number="watermark().fontSize" @change="schedulePreview" /></label>
                </div>
                <div class="row-2">
                  <label class="field"><span>字重</span>
                    <select v-model.number="watermark().fontWeight" @change="schedulePreview"><option v-for="w in FONT_WEIGHTS" :key="w.value" :value="w.value">{{ w.label }}</option></select>
                  </label>
                  <div class="field"><span>颜色</span>
                    <div class="colors">
                      <button v-for="c in COLORS" :key="c" type="button" class="color" :class="{ on: watermark().fontColor === c }" :style="{ background: c }" @click="watermark().fontColor = c; schedulePreview()" />
                    </div>
                  </div>
                </div>
                <div class="row-2">
                  <label class="field"><span>透明度 {{ Math.round((watermark().opacity ?? 0) * 100) }}%</span><input type="range" min="0" max="1" step="0.01" v-model.number="watermark().opacity" @input="schedulePreview" /></label>
                  <label class="field"><span>旋转 {{ watermark().angle ?? 0 }}°</span><input type="range" min="-180" max="180" step="1" v-model.number="watermark().angle" @input="schedulePreview" /></label>
                </div>
                <div class="row-2">
                  <div class="field"><span>位置</span>
                    <div class="positions">
                      <button v-for="p in POSITIONS" :key="p" type="button" class="pos" :class="{ on: watermark().position === p }" :title="p" @click="watermark().position = p; schedulePreview()" />
                    </div>
                  </div>
                  <label class="check"><input type="checkbox" v-model="watermark().fill" @change="schedulePreview" />铺满</label>
                </div>
              </template>
              <template v-else>
                <label class="field"><span>水印图片 URL</span><input v-model="form.config.imageWatermarkUrl" placeholder="https://..." @input="schedulePreview" /></label>
              </template>
            </div>

            <div class="row-2">
              <label v-if="form.config.enableZoom" class="field"><span>放大倍数</span><input type="number" min="1" max="3" step="0.1" v-model.number="form.config.zoomScale" @change="schedulePreview" /></label>
              <label v-if="form.config.enableBorder" class="field"><span>边框颜色</span>
                <select v-model="form.config.borderColor" @change="schedulePreview">
                  <option value="black">黑色</option><option value="white">白色</option>
                  <option value="red">红色</option><option value="green">绿色</option>
                  <option value="blue">蓝色</option><option value="yellow">黄色</option>
                </select>
              </label>
            </div>
            <div v-if="form.config.enableAspectRatio" class="row-2">
              <label class="field"><span>比例 宽</span><input type="number" min="1" max="100" v-model.number="form.config.aspectRatioWidth" @change="schedulePreview" /></label>
              <label class="field"><span>比例 高</span><input type="number" min="1" max="100" v-model.number="form.config.aspectRatioHeight" @change="schedulePreview" /></label>
            </div>

            <label class="check"><input type="checkbox" v-model="form.isDefault" />设为默认模板（上架时自动套用）</label>
            <label class="field"><span>备注</span><textarea v-model="form.note" rows="2" placeholder="请输入内容" /></label>
          </div>

          <aside class="preview-col">
            <div class="preview-head">效果预览</div>
            <div class="preview-box">
              <img v-if="previewUrl" :src="previewUrl" alt="预览" />
              <span v-else class="preview-empty">{{ previewLoading ? '生成中…' : '暂无预览' }}</span>
            </div>
          </aside>
        </div>
        <footer class="dialog-actions">
          <button class="button" @click="closeDialog">取消</button>
          <button class="button primary" :disabled="saving" @click="save">确定</button>
        </footer>
      </section>
    </div>
  </section>
</template>

<style scoped>
.retouch-page{padding:20px 24px;color:var(--text-primary);height:100%;display:flex;flex-direction:column;gap:14px}
.page-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.page-head h2{font-size:20px;font-weight:700}
.page-head .desc{font-size:12px;color:var(--text-tertiary);margin-top:6px}
.toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px}
.search{display:flex;align-items:center;gap:8px;border:1px solid var(--border-color);border-radius:6px;padding:7px 10px;background:white;width:320px}
.search input{border:none;outline:none;flex:1;font-size:13px;background:transparent}
.actions{display:flex;gap:8px}
.warn-banner{background:#fdf6ec;border:1px solid #faecd8;color:#b88230;border-radius:6px;padding:10px 14px;font-size:12px;line-height:1.6;margin:0}
.cleanup-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:#f5f7fa;border:1px solid var(--border-color-light);border-radius:6px;padding:8px 14px;font-size:12px;color:#5a6a7d;margin:0}
.cleanup-bar strong{color:#1a73e8;margin:0 2px}
.button{display:inline-flex;align-items:center;gap:6px;padding:7px 14px;border:1px solid var(--border-color);background:white;border-radius:6px;cursor:pointer;font-size:13px}
.button.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.button.danger{color:#e64545;border-color:#fde2e2}
.button.small{padding:4px 8px;font-size:12px}
.button:disabled{opacity:.5;cursor:not-allowed}
.table-wrap{border:1px solid var(--border-color-light);border-radius:8px;background:white;overflow:auto}
.tpl-table{width:100%;border-collapse:collapse;font-size:13px}
.tpl-table th,.tpl-table td{padding:11px 12px;border-bottom:1px solid var(--border-color-light);text-align:left;vertical-align:middle}
.tpl-table thead th{background:#f5f7fa;color:#8492a6;font-size:12px;font-weight:600}
.col-check{width:44px}
.col-op{width:210px;white-space:nowrap}
.name{font-weight:600}
.note{color:var(--text-tertiary);font-size:12px;max-width:280px}
.sw{display:inline-block;width:34px;height:18px;border-radius:10px;background:#dcdfe6;position:relative}
.sw::after{content:'';position:absolute;width:14px;height:14px;border-radius:50%;background:white;top:2px;left:2px;transition:.15s}
.sw.on{background:#1a73e8}
.sw.on::after{left:18px}
.tag{display:inline-block;border-radius:3px;padding:2px 8px;font-size:12px;background:#f4f4f5;color:#909399}
.tag.official{background:#fdf6ec;color:#e6a23c}
.empty{text-align:center;padding:48px;color:var(--text-tertiary)}
.empty svg{vertical-align:-4px;margin-right:6px}
.mask{position:fixed;inset:0;background:#1f2d3d8c;z-index:100;display:grid;place-items:center;padding:24px}
.dialog{width:min(1080px,96vw);max-height:90vh;display:flex;flex-direction:column;background:white;border-radius:8px}
.dialog header{display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid var(--border-color-light)}
.dialog h2{font-size:17px;font-weight:700}
.dialog-body{display:grid;grid-template-columns:1fr 360px;gap:20px;padding:18px 20px;overflow:auto}
.form-col{display:flex;flex-direction:column;gap:14px;min-width:0}
.field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:var(--text-secondary)}
.field input[type=text],.field input:not([type]),.field input[type=number],.field select,.field textarea{border:1px solid var(--border-color);border-radius:6px;padding:8px 10px;font-size:13px;background:white;color:var(--text-primary)}
.row-2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.flags{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;padding:10px 12px;background:#f5f7fa;border-radius:6px}
.flags label{display:flex;align-items:center;gap:6px}
.group{border:1px solid var(--border-color-light);border-radius:8px;padding:14px;display:flex;flex-direction:column;gap:12px}
.tabs{display:grid;grid-template-columns:1fr 1fr;border-bottom:1px solid var(--border-color-light)}
.tabs button{padding:9px;background:none;border:none;cursor:pointer;font-size:13px;color:var(--text-tertiary)}
.tabs button.active{color:#1a73e8;font-weight:600;box-shadow:inset 0 -2px 0 #1a73e8}
.colors{display:flex;gap:6px;flex-wrap:wrap}
.color{width:26px;height:26px;border-radius:4px;border:2px solid transparent;cursor:pointer}
.color.on{border-color:#1a73e8}
.positions{display:grid;grid-template-columns:repeat(3,22px);gap:4px}
.pos{width:22px;height:22px;border:1px solid var(--border-color);border-radius:3px;background:white;cursor:pointer}
.pos.on{background:#1a73e8;border-color:#1a73e8}
.check{display:flex;align-items:center;gap:6px;font-size:13px}
.preview-col{border:1px solid var(--border-color-light);border-radius:8px;overflow:hidden;display:flex;flex-direction:column}
.preview-head{padding:10px 12px;background:#f5f7fa;font-size:12px;font-weight:600;color:#5a6a7d}
.preview-box{flex:1;display:grid;place-items:center;padding:12px;background:#fafbfc;min-height:320px}
.preview-box img{max-width:100%;max-height:420px;border-radius:4px}
.preview-empty{color:var(--text-tertiary);font-size:12px}
.dialog-actions{display:flex;justify-content:flex-end;gap:10px;padding:14px 20px;border-top:1px solid var(--border-color-light)}
</style>
