<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { Copy, Plus, RefreshCw, Trash2, X } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

/** 水印模板配置：同时兼容 BCS 字段名与本 ERP 改图引擎字段名。 */
interface WatermarkConfig {
  watermarkType?: 'text' | 'image'
  textContent?: string
  fontFamily?: string
  fontSize?: number
  fontColor?: string
  imageUrl?: string
  imageScale?: number
  opacity?: number
  position?: string
  enabled?: boolean
  // ↓ ERP image_engine 认识的字段，保存时一并写入，上架/改图链路可直接套用
  enableWatermark?: boolean
  textWatermark?: string
  imageWatermarkUrl?: string
  watermarkOptions?: Record<string, unknown>
}

interface TemplateItem {
  id: number
  name: string
  config: WatermarkConfig
  isDefault: boolean
  createdAt?: string | null
  updatedAt?: string | null
}

const POSITIONS: { key: string; label: string; short: string }[] = [
  { key: 'top-left', label: '左上', short: '↖' },
  { key: 'top-center', label: '中上', short: '↑' },
  { key: 'top-right', label: '右上', short: '↗' },
  { key: 'center-left', label: '左中', short: '←' },
  { key: 'center', label: '正中', short: '●' },
  { key: 'center-right', label: '右中', short: '→' },
  { key: 'bottom-left', label: '左下', short: '↙' },
  { key: 'bottom-center', label: '中下', short: '↓' },
  { key: 'bottom-right', label: '右下', short: '↘' },
]

/** BCS 用 center-left/center-right，ERP 引擎用 middle-left/middle-right。 */
const UI_TO_ENGINE: Record<string, string> = {
  'center-left': 'middle-left',
  'center-right': 'middle-right',
}
const ENGINE_TO_UI: Record<string, string> = {
  'middle-left': 'center-left',
  'middle-right': 'center-right',
}

const FONT_FAMILIES = ['Microsoft YaHei', 'SimHei', 'Arial', 'Georgia', 'Verdana', 'Tahoma']
const COLORS = ['#0F9F8F', '#E11D48', '#FFFFFF', '#000000', '#F08A24', '#1A73E8', '#7C3AED']

const rows = ref<TemplateItem[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const keyword = ref('')

const showEditor = ref(false)
const editingId = ref<number | null>(null)
const uploading = ref(false)

const form = reactive({
  name: '',
  watermarkType: 'text' as 'text' | 'image',
  textContent: 'ОРИГИНАЛ · 正品保障',
  fontFamily: 'Microsoft YaHei',
  fontSize: 32,
  fontColor: '#0F9F8F',
  imageUrl: '',
  imagePreviewUrl: '',
  imageScale: 30,
  opacity: 65,
  position: 'bottom-right',
  isDefault: false,
  enabled: true,
})

const canvasRef = ref<HTMLCanvasElement | null>(null)
let logoImage: HTMLImageElement | null = null
let logoSrcLoaded = ''

function resetForm() {
  form.name = ''
  form.watermarkType = 'text'
  form.textContent = 'ОРИГИНАЛ · 正品保障'
  form.fontFamily = 'Microsoft YaHei'
  form.fontSize = 32
  form.fontColor = '#0F9F8F'
  form.imageUrl = ''
  form.imagePreviewUrl = ''
  form.imageScale = 30
  form.opacity = 65
  form.position = 'bottom-right'
  form.isDefault = false
  form.enabled = true
  logoImage = null
  logoSrcLoaded = ''
}

/** 把库里的 config（可能是 BCS 风格，也可能是 AI改图模板的引擎风格）读成表单值。 */
function readConfig(config: WatermarkConfig) {
  const options = (config.watermarkOptions ?? {}) as Record<string, unknown>
  form.watermarkType = (config.watermarkType ?? (config.imageWatermarkUrl ? 'image' : 'text')) as 'text' | 'image'
  form.textContent = String(config.textContent ?? config.textWatermark ?? options.textWatermark ?? '')
  form.fontFamily = String(config.fontFamily ?? options.fontFamily ?? 'Microsoft YaHei')
  form.fontSize = Number(config.fontSize ?? options.fontSize ?? 32) || 32
  form.fontColor = String(config.fontColor ?? options.fontColor ?? '#0F9F8F').toUpperCase()
  form.imageUrl = String(config.imageUrl ?? config.imageWatermarkUrl ?? '')
  form.imagePreviewUrl = form.imageUrl
  form.imageScale = Math.round(Number(config.imageScale ?? Number(options.scale ?? 0.15) * 100) || 30)
  const rawOpacity = Number(config.opacity ?? (options.opacity != null ? Number(options.opacity) * 100 : 65))
  form.opacity = Math.max(1, Math.min(100, Math.round(rawOpacity)))
  const enginePos = String(config.position ?? options.position ?? 'bottom-right')
  form.position = ENGINE_TO_UI[enginePos] ?? enginePos
  form.enabled = config.enabled !== false
  logoImage = null
  logoSrcLoaded = ''
}

/** 表单值 → 落库 config：BCS 字段留作回读，引擎字段供上架链路直接使用。 */
function buildConfig(): WatermarkConfig {
  const enginePos = UI_TO_ENGINE[form.position] ?? form.position
  const isText = form.watermarkType === 'text'
  return {
    watermarkType: form.watermarkType,
    textContent: isText ? form.textContent.trim() : '',
    fontFamily: form.fontFamily,
    fontSize: form.fontSize,
    fontColor: form.fontColor.toUpperCase(),
    imageUrl: isText ? '' : form.imageUrl,
    imageScale: form.imageScale,
    opacity: form.opacity,
    position: form.position,
    enabled: form.enabled,
    enableWatermark: true,
    textWatermark: isText ? form.textContent.trim() : '',
    imageWatermarkUrl: isText ? '' : form.imageUrl,
    watermarkOptions: {
      fontFamily: form.fontFamily,
      fontSize: form.fontSize,
      fontWeight: 400,
      fontColor: form.fontColor.toUpperCase(),
      opacity: Math.max(0.01, Math.min(1, form.opacity / 100)),
      angle: 0,
      fill: false,
      position: enginePos,
      scale: Math.max(0.05, Math.min(1, form.imageScale / 100)),
    },
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const qs = keyword.value.trim() ? `?keyword=${encodeURIComponent(keyword.value.trim())}&kind=watermark` : '?kind=watermark'
    const response = await http.get<{ list: TemplateItem[]; total: number }>(`/api/media/watermark/templates${qs}`)
    rows.value = response.data.list || []
  } catch (exc) {
    error.value = (exc as Error).message || '加载水印模板失败'
  } finally {
    loading.value = false
  }
}

function openCreate() {
  resetForm()
  editingId.value = null
  showEditor.value = true
  void nextTick(drawPreview)
}

function openEdit(row: TemplateItem) {
  resetForm()
  readConfig(row.config ?? {})
  form.name = row.name
  form.isDefault = row.isDefault
  editingId.value = row.id
  showEditor.value = true
  void nextTick(drawPreview)
}

function closeEditor() {
  showEditor.value = false
}

async function save() {
  const name = form.name.trim()
  if (!name) {
    toast('模板名称不能为空', 'error')
    return
  }
  if (form.watermarkType === 'text' && !form.textContent.trim()) {
    toast('文字水印内容不能为空', 'error')
    return
  }
  if (form.watermarkType === 'image' && !form.imageUrl) {
    toast('图片水印请先上传底图', 'error')
    return
  }
  busy.value = true
  try {
    const payload = { name, config: buildConfig(), isDefault: form.isDefault }
    if (editingId.value) await http.put(`/api/media/watermark/templates/${editingId.value}`, payload)
    else await http.post('/api/media/watermark/templates', payload)
    toast(editingId.value ? '水印模板已更新' : '水印模板已创建', 'success')
    showEditor.value = false
    await load()
  } catch (exc) {
    toast((exc as Error).message || '保存失败', 'error')
  } finally {
    busy.value = false
  }
}

async function remove(row: TemplateItem) {
  if (!window.confirm(`确认删除水印模板「${row.name}」？`)) return
  try {
    await http.delete(`/api/media/watermark/templates/${row.id}`)
    toast('水印模板已删除', 'success')
    await load()
  } catch (exc) {
    toast((exc as Error).message || '删除失败', 'error')
  }
}

async function setDefault(row: TemplateItem) {
  try {
    await http.put(`/api/media/watermark/templates/${row.id}`, { isDefault: true })
    toast('已设为默认模板', 'success')
    await load()
  } catch (exc) {
    toast((exc as Error).message || '操作失败', 'error')
  }
}

async function toggleEnabled(row: TemplateItem) {
  const next = row.config?.enabled === false
  try {
    await http.put(`/api/media/watermark/templates/${row.id}`, { config: { ...(row.config ?? {}), enabled: next } })
    await load()
  } catch (exc) {
    toast((exc as Error).message || '操作失败', 'error')
  }
}

function copyOne(row: TemplateItem) {
  resetForm()
  readConfig(row.config ?? {})
  form.name = `${row.name} - 副本`
  form.isDefault = false
  editingId.value = null
  showEditor.value = true
  void nextTick(drawPreview)
}

async function onPickLogo(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (file.size > 5 * 1024 * 1024) {
    toast('水印底图大小不得超过 5MB', 'error')
    input.value = ''
    return
  }
  uploading.value = true
  try {
    const reader = new FileReader()
    const dataUrl = await new Promise<string>((resolve, reject) => {
      reader.onload = () => resolve(String(reader.result || ''))
      reader.onerror = () => reject(new Error('读取图片失败'))
      reader.readAsDataURL(file)
    })
    const body = new FormData()
    body.append('file', file)
    const response = await http.post<{ url: string; filename: string }>('/api/media/images/upload', body)
    form.imageUrl = response.data.url
    form.imagePreviewUrl = dataUrl
    logoImage = null
    logoSrcLoaded = ''
    drawPreview()
  } catch (exc) {
    toast((exc as Error).message || '上传失败', 'error')
  } finally {
    uploading.value = false
    input.value = ''
  }
}

function positionLabel(key: string): string {
  return POSITIONS.find((item) => item.key === key)?.label ?? key
}

function summaryOf(row: TemplateItem): string {
  const config = row.config ?? {}
  if ((config.watermarkType ?? 'text') === 'image') {
    const url = String(config.imageUrl ?? config.imageWatermarkUrl ?? '')
    if (!url) return '图片水印（未设置底图）'
    const filename = url.split('/').pop() || url
    return `图片：${filename}`
  }
  const text = String(config.textContent ?? config.textWatermark ?? '')
  return text ? text : '文字水印（内容为空）'
}

function opacityOf(row: TemplateItem): string {
  const config = row.config ?? {}
  const options = (config.watermarkOptions ?? {}) as Record<string, unknown>
  const raw = Number(config.opacity ?? (options.opacity != null ? Number(options.opacity) * 100 : 65))
  return `${Math.max(1, Math.min(100, Math.round(raw)))}%`
}

function positionOf(row: TemplateItem): string {
  const config = row.config ?? {}
  const options = (config.watermarkOptions ?? {}) as Record<string, unknown>
  const enginePos = String(config.position ?? options.position ?? 'bottom-right')
  return positionLabel(ENGINE_TO_UI[enginePos] ?? enginePos)
}

function ensureLogo(): HTMLImageElement | null {
  const src = form.imagePreviewUrl || form.imageUrl
  if (!src) return null
  if (logoImage && logoSrcLoaded === src) return logoImage
  const image = new Image()
  image.crossOrigin = 'anonymous'
  image.src = src
  logoImage = image
  logoSrcLoaded = src
  image.onload = () => drawPreview()
  return image
}

/** 画布预览：模拟一张 1000px 商品图，按引擎同一套比例公式渲染水印。 */
function drawPreview() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const w = canvas.width
  const h = canvas.height
  ctx.clearRect(0, 0, w, h)

  // 底图示意：渐变 + 两块色块 + 品名文字
  const gradient = ctx.createLinearGradient(0, 0, w, h)
  gradient.addColorStop(0, '#e8e2d8')
  gradient.addColorStop(1, '#cfc7b8')
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, w, h)
  ctx.fillStyle = 'rgba(255,255,255,0.55)'
  ctx.fillRect(w * 0.12, h * 0.14, w * 0.34, h * 0.3)
  ctx.fillStyle = 'rgba(15,159,143,0.25)'
  ctx.fillRect(w * 0.56, h * 0.5, w * 0.3, h * 0.32)
  ctx.fillStyle = 'rgba(31,45,61,0.35)'
  ctx.font = `${Math.round(w * 0.055)}px "Microsoft YaHei", Arial, sans-serif`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText('商品图预览', w / 2, h * 0.55)

  const margin = Math.max(6, Math.round(w * 0.02))
  const hx = form.position.includes('left') ? 'left' : form.position.includes('right') ? 'right' : 'center'
  const vy = form.position.startsWith('top') ? 'top' : form.position.startsWith('bottom') ? 'bottom' : 'middle'
  ctx.save()
  ctx.globalAlpha = Math.max(0.01, Math.min(1, form.opacity / 100))

  if (form.watermarkType === 'text') {
    const text = form.textContent.trim() || '水印文字'
    const size = Math.max(9, Math.round(form.fontSize * (w / 500)))
    ctx.font = `400 ${size}px "${form.fontFamily}", Arial, sans-serif`
    ctx.fillStyle = form.fontColor
    ctx.textAlign = hx === 'left' ? 'left' : hx === 'right' ? 'right' : 'center'
    ctx.textBaseline = vy === 'top' ? 'top' : vy === 'bottom' ? 'bottom' : 'middle'
    const x = hx === 'left' ? margin : hx === 'right' ? w - margin : w / 2
    const y = vy === 'top' ? margin : vy === 'bottom' ? h - margin : h / 2
    ctx.fillText(text, x, y)
  } else {
    const image = ensureLogo()
    if (image && image.complete && image.naturalWidth > 0) {
      const targetW = Math.max(8, Math.round(w * Math.max(0.05, Math.min(1, form.imageScale / 100))))
      const targetH = Math.round((image.naturalHeight / image.naturalWidth) * targetW)
      const x = hx === 'left' ? margin : hx === 'right' ? w - targetW - margin : (w - targetW) / 2
      const y = vy === 'top' ? margin : vy === 'bottom' ? h - targetH - margin : (h - targetH) / 2
      ctx.drawImage(image, x, y, targetW, targetH)
    } else {
      ctx.strokeStyle = '#909399'
      ctx.setLineDash([4, 4])
      ctx.strokeRect(w * 0.3, h * 0.4, w * 0.4, h * 0.2)
      ctx.fillStyle = '#909399'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.font = `${Math.round(w * 0.035)}px Arial`
      ctx.fillText('待上传水印底图', w / 2, h * 0.5)
    }
  }
  ctx.restore()
}

watch(
  () => [form.watermarkType, form.textContent, form.fontFamily, form.fontSize, form.fontColor, form.imageScale, form.opacity, form.position, form.imagePreviewUrl],
  () => drawPreview(),
)

const isEmpty = computed(() => !loading.value && rows.value.length === 0)

onMounted(load)
</script>

<template>
  <section class="wm-page">
    <header class="page-heading">
      <div>
        <h1>水印模板</h1>
        <p>上架与改图时可复用的水印配置：文字/图片、字体字号、九宫格位置、不透明度</p>
      </div>
      <div class="head-actions">
        <input v-model="keyword" class="search" placeholder="搜索模板名称" @keyup.enter="load" />
        <button class="btn" :disabled="loading" @click="load">
          <RefreshCw :size="15" /> 刷新
        </button>
        <button class="btn primary" @click="openCreate"><Plus :size="15" /> 新建水印</button>
      </div>
    </header>

    <div v-if="error" class="error" role="alert">{{ error }}</div>

    <div class="table-scroll" :aria-busy="loading">
      <table>
        <thead>
          <tr>
            <th style="width: 210px">模板名称</th>
            <th>内容摘要</th>
            <th style="width: 78px">类型</th>
            <th style="width: 82px">位置</th>
            <th style="width: 88px">不透明度</th>
            <th style="width: 78px">状态</th>
            <th style="width: 150px">更新时间</th>
            <th style="width: 210px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td>
              <strong>{{ row.name }}</strong>
              <span v-if="row.isDefault" class="default-badge">默认</span>
            </td>
            <td class="ellipsis" :title="summaryOf(row)">{{ summaryOf(row) }}</td>
            <td>
              <span class="wm-tag" :class="(row.config?.watermarkType ?? 'text') === 'text' ? 'txt' : 'img'">
                {{ (row.config?.watermarkType ?? 'text') === 'text' ? 'TXT' : 'IMG' }}
              </span>
            </td>
            <td>{{ positionOf(row) }}</td>
            <td>{{ opacityOf(row) }}</td>
            <td>
              <span class="tag" :class="{ on: row.config?.enabled !== false }" @click="toggleEnabled(row)">
                {{ row.config?.enabled !== false ? '启用' : '停用' }}
              </span>
            </td>
            <td class="muted">{{ row.updatedAt || row.createdAt || '-' }}</td>
            <td class="ops">
              <button class="link" @click="openEdit(row)">编辑</button>
              <button class="link" @click="copyOne(row)"><Copy :size="13" /> 复制</button>
              <button class="link" :disabled="row.isDefault" @click="setDefault(row)">设默认</button>
              <button class="link danger" @click="remove(row)"><Trash2 :size="13" /> 删除</button>
            </td>
          </tr>
          <tr v-if="isEmpty">
            <td colspan="8" class="empty">暂无水印模板，点击「新建水印」创建。</td>
          </tr>
          <tr v-else-if="loading">
            <td colspan="8" class="empty">加载中…</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="showEditor" class="overlay" @click.self="closeEditor">
      <section class="dialog" role="dialog" aria-modal="true">
        <header>
          <h2>{{ editingId ? '编辑水印模板' : '新建水印模板' }}</h2>
          <button class="x" @click="closeEditor"><X :size="18" /></button>
        </header>

        <div class="dialog-body split">
          <div class="form-col">
            <div class="grid2">
              <label class="field">
                <span>模板名称</span>
                <input v-model="form.name" placeholder="例如：正品保障右下角 / 防盗居中水印" />
              </label>
              <div class="field">
                <span>水印类型</span>
                <div class="tabs">
                  <button :class="{ on: form.watermarkType === 'text' }" @click="form.watermarkType = 'text'">文字水印</button>
                  <button :class="{ on: form.watermarkType === 'image' }" @click="form.watermarkType = 'image'">图片水印</button>
                </div>
              </div>
            </div>

            <template v-if="form.watermarkType === 'text'">
              <label class="field">
                <span>水印文字</span>
                <textarea v-model="form.textContent" rows="2" placeholder="例如：ОРИГИНАЛ · 正品保障"></textarea>
              </label>
              <div class="grid3">
                <label class="field">
                  <span>字体</span>
                  <select v-model="form.fontFamily">
                    <option v-for="font in FONT_FAMILIES" :key="font" :value="font">{{ font }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>字号 {{ form.fontSize }}px</span>
                  <input v-model.number="form.fontSize" type="range" min="8" max="120" step="1" />
                </label>
                <div class="field">
                  <span>颜色 {{ form.fontColor }}</span>
                  <div class="color-row">
                    <input v-model="form.fontColor" type="color" />
                    <button
                      v-for="color in COLORS"
                      :key="color"
                      class="color-dot"
                      :class="{ on: form.fontColor.toUpperCase() === color }"
                      :style="{ background: color }"
                      :title="color"
                      @click="form.fontColor = color"
                    />
                  </div>
                </div>
              </div>
            </template>

            <template v-else>
              <div class="grid2">
                <div class="field">
                  <span>水印底图（PNG 透明底最佳，≤5MB）</span>
                  <div class="upload-row">
                    <label class="btn upload">
                      {{ uploading ? '上传中…' : '选择图片' }}
                      <input type="file" accept="image/*" hidden :disabled="uploading" @change="onPickLogo" />
                    </label>
                    <img v-if="form.imagePreviewUrl" :src="form.imagePreviewUrl" class="logo-thumb" alt="水印底图" />
                    <span v-else class="muted">未上传</span>
                  </div>
                </div>
                <label class="field">
                  <span>图片缩放 {{ form.imageScale }}%</span>
                  <input v-model.number="form.imageScale" type="range" min="5" max="100" step="1" />
                </label>
              </div>
            </template>

            <div class="grid2">
              <div class="form-col-right">
                <label class="field">
                  <span>不透明度 {{ form.opacity }}%</span>
                  <input v-model.number="form.opacity" type="range" min="1" max="100" step="1" />
                </label>
                <div class="checks">
                  <label class="check"><input v-model="form.isDefault" type="checkbox" /> 设为默认</label>
                  <label class="check"><input v-model="form.enabled" type="checkbox" /> 启用该模板</label>
                </div>
              </div>
              <div class="field">
                <span>水印位置 · <b class="pos-now">{{ positionLabel(form.position) }}</b></span>
                <div class="grid-pos">
                  <button
                    v-for="pos in POSITIONS"
                    :key="pos.key"
                    class="pos"
                    :class="{ on: form.position === pos.key }"
                    :title="pos.label"
                    @click="form.position = pos.key"
                  >
                    {{ pos.short }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <aside class="preview-col">
            <div class="preview-head">实时预览</div>
            <canvas ref="canvasRef" width="460" height="460" class="preview-canvas" />
            <p class="muted hint">预览按 1000px 商品图等比缩放，实际效果随原图尺寸自适应。</p>
          </aside>
        </div>

        <footer class="dialog-foot">
          <button class="btn" @click="closeEditor">取消</button>
          <button class="btn primary" :disabled="busy" @click="save">{{ busy ? '保存中…' : '保存模板' }}</button>
        </footer>
      </section>
    </div>
  </section>
</template>

<style scoped>
.wm-page {
  padding: 20px 24px;
  color: #1f2d3d;
  background: #f5f7fa;
  min-height: 100%;
  display: flex;
  flex-direction: column;
}
.page-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  flex-shrink: 0;
}
.page-heading h1 {
  font-size: 22px;
  font-weight: 700;
}
.page-heading p {
  color: #8492a6;
  font-size: 12px;
  margin-top: 4px;
}
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.search {
  width: 180px;
  height: 32px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  padding: 0 10px;
  font-size: 13px;
  background: #fff;
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border: 1px solid #dcdfe6;
  background: #fff;
  border-radius: 4px;
  padding: 7px 14px;
  font-size: 13px;
  color: #5a6a7d;
  cursor: pointer;
}
.btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.btn.primary {
  background: #1a73e8;
  border-color: #1a73e8;
  color: #fff;
}
.error {
  background: #fef0f0;
  color: #e64545;
  border: 1px solid #fde2e2;
  border-radius: 4px;
  padding: 8px 12px;
  font-size: 13px;
  margin-bottom: 12px;
}
.table-scroll {
  overflow: auto;
  border: 1px solid #e4e8ee;
  border-radius: 4px;
  background: #fff;
  flex: 1;
  min-height: 0;
}
table {
  border-collapse: separate;
  border-spacing: 0;
  width: 100%;
  font-size: 13px;
}
th,
td {
  padding: 10px 12px;
  border-bottom: 1px solid #ebeef5;
  vertical-align: middle;
  text-align: left;
}
th {
  font-weight: 600;
  background: #fafbfc;
  color: #606266;
  position: sticky;
  top: 0;
  z-index: 2;
}
.ellipsis {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.muted {
  color: #8492a6;
  font-size: 12px;
}
.default-badge {
  background: #fef3c7;
  color: #b45309;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  margin-left: 6px;
}
.wm-tag {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
  line-height: 1.2;
}
.wm-tag.txt {
  background: #e0f2fe;
  color: #0369a1;
}
.wm-tag.img {
  background: #ecfdf5;
  color: #047857;
}
.tag {
  border: 1px solid #ececf0;
  background: #f4f4f5;
  color: #909399;
  border-radius: 3px;
  padding: 2px 8px;
  font-size: 12px;
  cursor: pointer;
}
.tag.on {
  background: #f0f9eb;
  color: #4caf50;
  border-color: #e1f3d8;
}
.ops {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.link {
  border: 0;
  background: none;
  color: #1a73e8;
  cursor: pointer;
  font-size: 13px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.link:disabled {
  color: #c0c4cc;
  cursor: not-allowed;
}
.link.danger {
  color: #e64545;
}
.empty {
  text-align: center;
  padding: 55px 20px;
  color: #909399;
}
.overlay {
  position: fixed;
  inset: 0;
  background: #1f2d3d8c;
  z-index: 100;
  display: grid;
  place-items: center;
  padding: 24px;
}
.dialog {
  width: min(960px, 96vw);
  max-height: 92vh;
  overflow: hidden;
  background: #fff;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
}
.dialog > header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 20px;
  border-bottom: 1px solid #ebeef5;
  flex-shrink: 0;
}
.dialog > header h2 {
  font-size: 16px;
  font-weight: 700;
}
.x {
  border: 0;
  background: none;
  cursor: pointer;
  color: #8492a6;
  display: inline-flex;
}
.dialog-body {
  padding: 16px 20px;
  overflow-y: auto;
  flex: 1;
  min-height: 0;
}
.split {
  display: flex;
  gap: 18px;
  align-items: flex-start;
}
.form-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.form-col-right {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.preview-col {
  width: 300px;
  flex: 0 0 300px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}
.preview-head {
  font-size: 12px;
  color: #8492a6;
  align-self: flex-start;
}
.preview-canvas {
  width: 280px;
  height: 280px;
  border: 1px solid #e4e8ee;
  border-radius: 6px;
  background: #fafbfc;
}
.hint {
  align-self: flex-start;
  line-height: 1.5;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: #8492a6;
}
.field input[type='text'],
.field input:not([type]),
.field input[type='number'],
.field select,
.field textarea {
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  padding: 7px 10px;
  font-size: 13px;
  color: #1f2d3d;
  background: #fff;
  font-family: inherit;
  resize: vertical;
}
.field input[type='range'] {
  accent-color: #1a73e8;
}
.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.grid3 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 14px;
}
.grid3 > :last-child {
  grid-column: 1 / -1;
}
.pos-now {
  color: #1a73e8;
  font-weight: 600;
}
.tabs {
  display: inline-flex;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  overflow: hidden;
  width: fit-content;
}
.tabs button {
  border: 0;
  background: #fff;
  padding: 6px 16px;
  font-size: 13px;
  color: #5a6a7d;
  cursor: pointer;
}
.tabs button.on {
  background: #1a73e8;
  color: #fff;
}
.color-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.color-row input[type='color'] {
  width: 34px;
  height: 26px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  padding: 0;
  background: #fff;
  cursor: pointer;
}
.color-dot {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 2px solid #fff;
  box-shadow: 0 0 0 1px #dcdfe6;
  cursor: pointer;
}
.color-dot.on {
  box-shadow: 0 0 0 2px #1a73e8;
}
.upload-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.btn.upload {
  padding: 6px 12px;
}
.logo-thumb {
  max-height: 48px;
  max-width: 90px;
  object-fit: contain;
  border: 1px solid #e4e8ee;
  border-radius: 4px;
  background: #fafbfc;
}
.grid-pos {
  display: grid;
  grid-template-columns: repeat(3, 40px);
  gap: 6px;
}
.pos {
  width: 40px;
  height: 32px;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  background: #fff;
  color: #5a6a7d;
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
}
.pos.on {
  background: #e8f0fe;
  border-color: #1a73e8;
  color: #1a73e8;
  font-weight: 700;
}
.checks {
  display: flex;
  gap: 20px;
}
.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #5a6a7d;
  cursor: pointer;
}
.dialog-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 20px;
  border-top: 1px solid #ebeef5;
  flex-shrink: 0;
  background: #fff;
}
input:focus,
select:focus,
textarea:focus {
  outline: none;
  border-color: #1a73e8;
  box-shadow: 0 0 0 2px #1a73e81f;
}
</style>
