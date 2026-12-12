<script setup lang="ts">
/**
 * 资料自动填写：卖家粘贴资料 → 系统按 Ozon 类目字典校验 → 直接写属性。
 *
 * 资料里每行「属性名: 值」都会被 attributes._specs 解析成事实；
 * 也可用「属性名 | 值1 | 值2」给多值字段。评分不在这里算，写入后由 Ozon 回传。
 */
import { computed, ref } from 'vue'
import { Loader2, Wand2, X } from 'lucide-vue-next'
import { toast } from '@/shared/toast'
import {
  applyAutofill,
  previewAutofill,
  type AutofillFieldReport,
  type AutofillPreview,
} from '../api/contentOptimizer'

const props = defineProps<{ id: number; title: string; sku?: string; offerId?: string }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'finished'): void }>()

const materialText = ref('')
const titleOverride = ref('')
const busy = ref<'preview' | 'apply' | ''>('')
const preview = ref<AutofillPreview | null>(null)
const error = ref('')

const rows = computed<AutofillFieldReport[]>(() => preview.value?.report?.fields ?? [])
const readyCount = computed(() => preview.value?.readyCount ?? 0)
const canApply = computed(() => readyCount.value > 0 && busy.value === '')

function payload() {
  return {
    id: props.id,
    materials: {
      title: titleOverride.value.trim(),
      notes: materialText.value,
    },
  }
}

async function runPreview() {
  if (!materialText.value.trim() && !titleOverride.value.trim()) {
    error.value = '先粘贴资料：每行写「属性名: 值」，或只给标题。'
    return
  }
  busy.value = 'preview'
  error.value = ''
  try {
    preview.value = await previewAutofill(payload())
    if (!preview.value.readyCount) {
      error.value = preview.value.report?.message || '资料里没有可写入的空属性；可补更多「属性名: 值」。'
    }
  } catch (exc) {
    error.value = extract(exc)
  } finally {
    busy.value = ''
  }
}

async function runApply() {
  if (!canApply.value) return
  busy.value = 'apply'
  error.value = ''
  try {
    const result = await applyAutofill({ ...payload(), dryRun: false })
    const status = result.status
    if (status === 'done' || status === 'partial') {
      toast(result.attributes?.message || `已写入 ${result.submitted ?? 0} 项属性，等待 Ozon 回读。`, 'success')
    } else if (status === 'pending_submission') {
      toast('已提交，Ozon 尚未确认；到「优化历史」点刷新可回读。', 'info')
    } else if (status === 'failed') {
      toast(result.error || result.attributes?.message || '写入失败，请查看优化历史。', 'error')
    } else {
      toast(result.attributes?.message || '本次没有写入属性。', 'info')
    }
    emit('finished')
    emit('close')
  } catch (exc) {
    error.value = extract(exc)
  } finally {
    busy.value = ''
  }
}

function extract(exc: unknown): string {
  const detail = (exc as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((row) => (row as { msg?: string })?.msg ?? '').join('；')
  return (exc as Error)?.message || '请求失败'
}
</script>

<template>
  <div class="mask" @click.self="emit('close')">
    <div class="panel">
      <header>
        <div>
          <h3>资料自动填写</h3>
          <p class="sub">{{ title }}<span v-if="sku"> · SKU {{ sku }}</span></p>
        </div>
        <button class="icon" :disabled="busy !== ''" @click="emit('close')"><X :size="18" /></button>
      </header>

      <section class="body">
        <label class="field">
          <span>标题（可选，留空沿用线上标题）</span>
          <input v-model="titleOverride" :disabled="busy !== ''" placeholder="俄语标题，≤200 字符" />
        </label>

        <label class="field">
          <span>资料</span>
          <textarea
            v-model="materialText"
            :disabled="busy !== ''"
            rows="9"
            placeholder="每行一条事实，例如：&#10;Материал: хлопок&#10;Цвет: белый&#10;Комплектация | 2 подушки | чехол&#10;也可以直接粘贴整段俄语描述，系统会自动识别「名称: 值」。"
          />
        </label>

        <p class="hint">
          只写「线上仍为空」的字段；已有值不会被覆盖。写入后由 Ozon 回读确认，评分由 Ozon 后台回传，本地不重算。
        </p>

        <p v-if="error" class="error">{{ error }}</p>

        <div v-if="preview" class="result">
          <div class="summary">
            可提交 <strong>{{ readyCount }}</strong> 项
            <span v-if="preview.problems.length"> · 跳过 {{ preview.problems.length }} 条资料</span>
          </div>
          <ul v-if="preview.problems.length" class="problems">
            <li v-for="(problem, index) in preview.problems" :key="index">{{ problem }}</li>
          </ul>
          <table v-if="rows.length">
            <thead>
              <tr><th>字段</th><th>状态</th><th>值</th><th>依据</th></tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td>{{ row.name }}<small v-if="row.recommended"> · 评分缺项</small></td>
                <td><span :class="['tag', row.status]">{{ row.status }}</span></td>
                <td>{{ (row.values ?? []).map((v) => v.value).join(' | ') }}</td>
                <td class="reason">{{ row.reason || row.evidence || row.source || '' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <footer>
        <button class="ghost" :disabled="busy !== ''" @click="runPreview">
          <Loader2 v-if="busy === 'preview'" :size="14" class="spin" />
          <Wand2 v-else :size="14" />
          预览能填什么
        </button>
        <button class="primary" :disabled="!canApply" @click="runApply">
          <Loader2 v-if="busy === 'apply'" :size="14" class="spin" />
          写入 Ozon
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.mask { position: fixed; inset: 0; background: rgba(15, 23, 42, .5); display: flex; align-items: center; justify-content: center; z-index: 60; }
.panel { width: min(860px, 94vw); max-height: 88vh; background: #fff; border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; }
header { display: flex; justify-content: space-between; align-items: flex-start; padding: 18px 20px 10px; }
header h3 { margin: 0; font-size: 16px; }
.sub { margin: 4px 0 0; color: #64748b; font-size: 12px; }
.icon { border: 0; background: transparent; cursor: pointer; color: #64748b; }
.body { padding: 0 20px; overflow: auto; }
.field { display: block; margin-bottom: 14px; }
.field span { display: block; font-size: 12px; color: #475569; margin-bottom: 6px; }
.field input, .field textarea { width: 100%; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px 10px; font-size: 13px; font-family: inherit; }
.hint { font-size: 12px; color: #64748b; margin: 0 0 10px; }
.error { color: #b91c1c; font-size: 12px; margin: 8px 0; }
.result { border-top: 1px dashed #e2e8f0; padding-top: 12px; }
.summary { font-size: 13px; margin-bottom: 8px; }
.problems { margin: 0 0 8px; padding-left: 18px; color: #b45309; font-size: 12px; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #f1f5f9; vertical-align: top; }
th { color: #64748b; font-weight: 500; }
.reason { color: #64748b; max-width: 280px; }
.tag { padding: 1px 6px; border-radius: 999px; background: #f1f5f9; }
.tag.ready { background: #dcfce7; color: #166534; }
footer { display: flex; justify-content: flex-end; gap: 10px; padding: 14px 20px 18px; }
button.ghost, button.primary { display: inline-flex; align-items: center; gap: 6px; border-radius: 8px; padding: 8px 14px; font-size: 13px; cursor: pointer; }
button.ghost { border: 1px solid #cbd5e1; background: #fff; }
button.primary { border: 0; background: #2563eb; color: #fff; }
button:disabled { opacity: .55; cursor: not-allowed; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
