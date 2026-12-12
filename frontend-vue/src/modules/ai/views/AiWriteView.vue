<script setup lang="ts">
/**
 * AI 撰写页（纯 Vue 版，替代原 legacy ai-write.js 挂载）。
 *
 * 功能对齐老版：标题优化 / 描述生成 / 关键词推荐 / 多语言翻译，
 * 选目标平台与语言，输入原文 → 调 `/api/ai/generate` → 展示结果，
 * 支持复制、清空、重新生成。
 */
import { computed, ref } from 'vue'
import { Check, Copy, FileText, Loader2, RefreshCw, Sparkles } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

const TYPES = [
  { value: 'title', label: '标题优化' },
  { value: 'description', label: '描述生成' },
  { value: 'keywords', label: '关键词推荐' },
  { value: 'translate', label: '多语言翻译' },
]
const PLATFORMS = [
  { value: 'ozon', label: 'Ozon (俄罗斯)' },
  { value: 'wildberries', label: 'Wildberries (俄罗斯)' },
  { value: 'aliexpress', label: 'AliExpress (全球)' },
]
const LANGS = [
  { value: 'ru', label: '俄语 (Русский)' },
  { value: 'en', label: '英语 (English)' },
  { value: 'de', label: '德语 (Deutsch)' },
  { value: 'zh', label: '中文 (简体)' },
]

const activeType = ref('title')
const platform = ref('ozon')
const language = ref('ru')
const input = ref('')
const result = ref('')
const generating = ref(false)
const canApply = computed(() => result.value.trim().length > 0)

async function generate() {
  const content = input.value.trim()
  if (!content) { toast('请输入需要处理的内容', 'error'); return }
  generating.value = true
  result.value = ''
  try {
    const response = await http.post<{ result: string }>('/api/ai/generate', {
      type: activeType.value,
      content,
      params: { platform: platform.value, language: language.value },
    }, { timeout: 120_000 })
    result.value = response.data.result || ''
    toast('AI 生成完成', 'success')
  } catch (e) {
    result.value = '生成失败：' + (e as Error).message
    toast((e as Error).message, 'error')
  } finally { generating.value = false }
}
function clearAll() { input.value = ''; result.value = '' }
async function copyResult() {
  if (!canApply.value) { toast('没有可复制的内容', 'info'); return }
  try { await navigator.clipboard.writeText(result.value); toast('已复制到剪贴板', 'success') }
  catch { toast('复制失败', 'error') }
}
function applyToProduct() {
  if (!canApply.value) return
  toast('请到商品编辑器中粘贴使用（编辑器接入后可一键应用）', 'info')
}
</script>

<template>
  <section class="ai-write-page">
    <header class="page-heading">
      <h1>AI 撰写</h1>
      <p>标题优化、描述生成、关键词推荐与多语言翻译</p>
    </header>
    <div class="ai-layout">
      <div class="panel">
        <div class="panel-head"><Sparkles :size="16" class="accent-purple" /><h3>输入源内容</h3></div>
        <div class="type-selector">
          <button v-for="item in TYPES" :key="item.value" class="type-btn" :class="{ active: activeType === item.value }" @click="activeType = item.value">{{ item.label }}</button>
        </div>
        <div class="field"><label>目标平台</label>
          <select v-model="platform"><option v-for="item in PLATFORMS" :key="item.value" :value="item.value">{{ item.label }}</option></select>
        </div>
        <div class="field"><label>目标语言</label>
          <select v-model="language"><option v-for="item in LANGS" :key="item.value" :value="item.value">{{ item.label }}</option></select>
        </div>
        <div class="field"><label>输入原文 / 关键词</label>
          <textarea v-model="input" rows="9" placeholder="请输入需要优化的商品标题、描述原文或关键词…&#10;&#10;例如：无线蓝牙耳机 降噪 长续航 运动 IPX7防水"></textarea>
        </div>
        <div class="actions">
          <button class="btn primary" :disabled="generating" @click="generate">
            <Loader2 v-if="generating" :size="15" class="spin" /><Sparkles v-else :size="15" />{{ generating ? '生成中…' : 'AI 生成' }}
          </button>
          <button class="btn" @click="clearAll">清空</button>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head"><FileText :size="16" class="accent-blue" /><h3>AI 生成结果</h3>
          <button class="btn sm" :disabled="!canApply" @click="copyResult"><Copy :size="13" /> 复制</button>
        </div>
        <div class="output" :class="{ empty: !result }">
          <span v-if="!result" class="placeholder">{{ generating ? 'AI 正在思考中，请稍候…' : 'AI 生成的内容将在此处展示…' }}</span>
          <pre v-else>{{ result }}</pre>
        </div>
        <div class="actions">
          <button class="btn success" :disabled="!canApply" @click="applyToProduct"><Check :size="14" /> 应用到商品</button>
          <button class="btn" :disabled="!canApply || generating" @click="generate"><RefreshCw :size="14" /> 重新生成</button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ai-write-page{padding:20px 24px;color:#1f2d3d;background:#f5f7fa;min-height:100%}
.page-heading{margin-bottom:16px}
h1{font-size:22px;font-weight:700}
.page-heading p{color:#8492a6;font-size:12px;margin-top:4px}
.ai-layout{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.panel{background:white;border:1px solid #e4e8ee;border-radius:8px;padding:16px;display:flex;flex-direction:column;gap:12px}
.panel-head{display:flex;align-items:center;gap:8px}
.panel-head h3{font-size:15px;font-weight:600;flex:1}
.accent-purple{color:#8b5cf6}.accent-blue{color:#4a90d9}
.type-selector{display:flex;gap:6px;flex-wrap:wrap}
.type-btn{border:1px solid #dcdfe6;background:white;border-radius:6px;padding:6px 12px;font-size:13px;color:#5a6a7d;cursor:pointer}
.type-btn.active{background:#1a73e8;border-color:#1a73e8;color:white}
.field{display:flex;flex-direction:column;gap:6px;font-size:12px;color:#8492a6}
.field select,.field textarea{border:1px solid #dcdfe6;border-radius:6px;padding:8px 10px;font-size:13px;color:#1f2d3d;background:white;font-family:inherit}
.field textarea{resize:vertical;line-height:1.6}
.actions{display:flex;gap:10px;margin-top:auto}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid #dcdfe6;background:white;border-radius:6px;padding:8px 16px;font-size:13px;color:#5a6a7d;cursor:pointer}
.btn:hover:not(:disabled){color:#1a73e8;border-color:#b9d4f5}
.btn:disabled{opacity:.5;cursor:default}
.btn.sm{padding:5px 10px;font-size:12px}
.btn.primary{background:#1a73e8;border-color:#1a73e8;color:white}
.btn.primary:hover:not(:disabled){background:#1667d1;color:white}
.btn.success{color:#24834d;border-color:#a8dfbe}
.output{border:1px solid #e4e8ee;border-radius:8px;background:#fafbfc;padding:14px;min-height:260px;max-height:52vh;overflow:auto;font-size:13px;line-height:1.7}
.output.empty{display:grid;place-items:center}
.output .placeholder{color:#a3aebd;font-style:italic}
.output pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font-family:inherit}
.spin{animation:spin .9s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
input:focus,select:focus,textarea:focus{outline:none;border-color:#1a73e8;box-shadow:0 0 0 2px #1a73e81f}
@media(max-width:1000px){.ai-layout{grid-template-columns:1fr}}
</style>
