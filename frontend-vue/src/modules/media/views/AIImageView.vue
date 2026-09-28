<script setup lang="ts">
/**
 * AI 图片生成页（纯 Vue 版，替代原 legacy media.js 挂载）。
 *
 * 功能对齐老版：读图片模型配置状态、输入提示词 + 画面比例 + 数量 + 模型，
 * 调 `/api/media/ai/images/generate` 生成（结果自动进图库），并展示历史 AI 生成结果。
 */
import { computed, onMounted, ref } from 'vue'
import { ImagePlus, Loader2, WandSparkles } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface Asset { id: number | string; url: string; title: string; source?: string; prompt?: string; created_at?: string; file_size?: number }
interface ModelStatus { provider?: string; name?: string; model?: string; has_key?: boolean }

const prompt = ref('')
const size = ref('1024x1024')
const count = ref(1)
const model = ref('gpt-image-1')
const generating = ref(false)
const assets = ref<Asset[]>([])
const loadingHistory = ref(false)
const modelStatus = ref<ModelStatus>({})

const modelReady = computed(() => Boolean(modelStatus.value.has_key))
const modelLabel = computed(() => {
  if (modelReady.value) return `${modelStatus.value.name || modelStatus.value.provider || '模型'} 已配置`
  return '未配置图片 API，请前往模型管理'
})

async function loadHistory() {
  loadingHistory.value = true
  try {
    const response = await http.get<{ list: Asset[] }>('/api/media/gallery', { params: { source: 'ai' } })
    assets.value = response.data.list || []
  } catch (e) { toast((e as Error).message, 'error') }
  finally { loadingHistory.value = false }
}
async function loadModelStatus() {
  try { modelStatus.value = (await http.get<ModelStatus>('/api/ai/models/status')).data } catch { /* 忽略 */ }
}
async function generate() {
  const text = prompt.value.trim()
  if (!text) { toast('请输入图片描述', 'error'); return }
  generating.value = true
  try {
    const response = await http.post<{ assets: Asset[]; message: string }>('/api/media/ai/images/generate', {
      prompt: text, size: size.value, count: Number(count.value), model: model.value.trim(),
    }, { timeout: 240_000 })
    toast(response.data.message || '生成完成', 'success')
    await loadHistory()
  } catch (e) { toast('生成失败：' + (e as Error).message, 'error') }
  finally { generating.value = false }
}
function formatSize(bytes?: number) {
  const n = Number(bytes || 0)
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}
onMounted(() => { void loadModelStatus(); void loadHistory() })
</script>

<template>
  <section class="ai-image-page">
    <header class="page-heading">
      <div><h1>AI 图片生成</h1><p>生成结果自动进入我的图库</p></div>
    </header>
    <div class="workspace">
      <aside class="controls">
        <div class="model-state" :class="{ ready: modelReady }"><span class="dot"></span><span>{{ modelLabel }}</span></div>
        <label class="field-label">图片描述</label>
        <textarea v-model="prompt" rows="8" maxlength="2000" placeholder="例如：白色背景中的黑色全自动防风雨伞，商品摄影，完整展示伞面与手柄，柔和棚拍光线，无文字"></textarea>
        <div class="row2">
          <div><label class="field-label">画面比例</label>
            <select v-model="size"><option value="1024x1024">1:1 方图</option><option value="1024x1536">2:3 竖图</option><option value="1536x1024">3:2 横图</option></select>
          </div>
          <div><label class="field-label">生成数量</label>
            <select v-model.number="count"><option :value="1">1 张</option><option :value="2">2 张</option><option :value="4">4 张</option></select>
          </div>
        </div>
        <label class="field-label">图片模型</label>
        <input v-model="model" class="text-input" placeholder="如 gpt-image-1" />
        <button class="btn primary generate-btn" :disabled="generating" @click="generate">
          <Loader2 v-if="generating" :size="15" class="spin" /><WandSparkles v-else :size="15" />{{ generating ? '正在生成…' : '开始生成' }}
        </button>
      </aside>

      <section class="results">
        <div class="results-head"><h3>生成结果</h3><span>点击图片查看详情</span></div>
        <div v-if="assets.length" class="grid">
          <figure v-for="asset in assets" :key="asset.id" class="card">
            <img :src="asset.url" :alt="asset.title" loading="lazy" referrerpolicy="no-referrer" />
            <figcaption><strong :title="asset.title">{{ asset.title }}</strong><small>{{ formatSize(asset.file_size) }}</small></figcaption>
          </figure>
        </div>
        <div v-else class="empty">
          <ImagePlus :size="26" />
          <strong>{{ loadingHistory ? '正在读取…' : '等待创作' }}</strong>
          <span>{{ loadingHistory ? '' : '输入商品与场景描述开始生成' }}</span>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.ai-image-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%}
.page-heading{margin-bottom:16px}
h1{font-size:22px;font-weight:700}
.page-heading p{color:#8492a6;font-size:12px;margin-top:4px}
.workspace{display:grid;grid-template-columns:380px 1fr;gap:16px;align-items:start}
.controls{background:white;border:1px solid #e4e8ee;border-radius:8px;padding:16px;display:flex;flex-direction:column;gap:10px}
.model-state{display:flex;align-items:center;gap:8px;font-size:12px;color:#a27419;background:#fff7e7;border:1px solid #f5e2b8;border-radius:6px;padding:8px 10px}
.model-state.ready{color:#24834d;background:#f0f9eb;border-color:#d6efc7}
.model-state .dot{width:8px;height:8px;border-radius:50%;background:currentColor}
.field-label{font-size:12px;color:#8492a6}
.controls textarea,.controls select,.controls .text-input{border:1px solid #dcdfe6;border-radius:6px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white;font-family:inherit;width:100%}
.controls textarea{resize:vertical;line-height:1.6}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.row2>div{display:flex;flex-direction:column;gap:6px}
.generate-btn{margin-top:6px;justify-content:center}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:6px;padding:9px 16px;font-size:13px;color:#5a6a7d;cursor:pointer}
.btn.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.btn.primary:hover:not(:disabled){background:#1667d1}
.btn:disabled{opacity:.6;cursor:default}
.results{background:white;border:1px solid #e4e8ee;border-radius:8px;padding:16px;min-height:300px}
.results-head{display:flex;align-items:baseline;gap:10px;margin-bottom:12px}
.results-head h3{font-size:15px;font-weight:600}
.results-head span{font-size:12px;color:#8492a6}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px}
.card{margin:0;border:1px solid #eef1f5;border-radius:8px;overflow:hidden;background:#fafbfc}
.card img{width:100%;height:160px;object-fit:contain;background:#f5f7fa;display:block}
.card figcaption{padding:8px 10px;display:flex;flex-direction:column;gap:2px}
.card strong{font-size:12px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card small{font-size:11px;color:#8492a6}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;color:#a3aebd;padding:60px 20px}
.empty strong{font-size:14px;color:#5a6a7d}
.empty span{font-size:12px}
.spin{animation:spin .9s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
input:focus,select:focus,textarea:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
@media(max-width:1000px){.workspace{grid-template-columns:1fr}}
</style>
