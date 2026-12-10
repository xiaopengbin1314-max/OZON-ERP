<script lang="ts">
export interface AttributeCompletionReport {
  status: string
  fields: { id: number; name: string; status: string; recommended: boolean; required?: boolean; reason: string; reviewable?: boolean; optionCount?: number; source?: string; evidence?: string; values?: string[] }[]
  readyCount?: number
  recommendedCount?: number
  readyRecommendedCount?: number
  improveAtLeast?: number | null
  imageCount?: number
  omittedCount?: number
  message?: string
}
</script>

<script setup lang="ts">
import { computed, ref } from 'vue'
import AttributeReviewDialog from './AttributeReviewDialog.vue'

const props = defineProps<{ historyId?: number | null; report: AttributeCompletionReport; preview?: boolean; verifiedIds?: number[]; preservedIds?: number[] }>()
const reviewing = ref<number | null>(null)
const results = ref<Record<number, string>>({})
const reviewCount = computed(() => props.historyId && !props.preview ? props.report.fields.filter(f => f.reviewable && !results.value[f.id]).length : 0)
function handleResult(status: string) {
  if (reviewing.value !== null) results.value[reviewing.value] = status
}
const sources: Record<string, string> = { title: '线上标题', description: '线上描述', sourceTitle: '采集原标题', sourceDescription: '采集原描述', sourceSpecs: '采集规格', onlineAttribute: '线上已填属性', ozonType: 'Ozon 商品类型与字典' }
const labels: Record<string, string> = { preserved: '线上已有值', platform_classified: '平台已有分类，不计新增', conflict: '资料冲突', no_evidence: '缺少可核对的规格', needs_review: '图片线索待核对', model_omitted: 'AI 漏答', unverified: '依据校验未过', dictionary_mismatch: '官方字典未匹配', no_dictionary_match: '官方字典未匹配', dictionary_unavailable: '字典暂未取得', unsupported: '当前流程不修改', invalid: '值不符合字段要求', limited: '超出本次处理上限' }
function sourceLabel(source: string) {
  return source.startsWith('image:') ? `商品图 ${source.slice(6)}` : sources[source] || source
}
function label(field: AttributeCompletionReport['fields'][number]) {
  if (results.value[field.id]) return results.value[field.id] === 'verified' ? '人工补填已回读' : '人工提交记录'
  if (field.status === 'ready') {
    if (props.verifiedIds?.includes(field.id)) return '已回读确认'
    if (props.preservedIds?.includes(field.id)) return '已保留线上值'
    return props.preview ? '可补' : '候选通过校验'
  }
  return labels[field.status] || '未补'
}
</script>

<template>
  <details class="attr-details" :open="preview">
    <summary>{{ preview ? '属性补全预览（只读，未调用 AI）' : '属性补全明细' }}
      <small v-if="report.status === 'planned'"> · {{ report.readyCount ?? 0 }} 项候选通过校验</small>
      <span v-if="reviewCount" class="review-count"> · 待核对 {{ reviewCount }} 项</span>
    </summary>
    <p v-if="report.message">{{ report.message }}</p>
    <p v-if="report.status === 'planned'">
      Ozon 推荐 {{ report.recommendedCount ?? 0 }} 项，其中 {{ report.readyRecommendedCount ?? 0 }} 项有可补值。
      <span v-if="report.improveAtLeast">优化前，Ozon 提示至少补 {{ report.improveAtLeast }} 项可达该组满分。</span>
    </p>
    <p v-if="!preview && report.imageCount !== undefined">实际传入模型的商品图：{{ report.imageCount }} 张。</p>
    <p v-if="reviewCount">只核对有候选值的属性。点击该行的「核对并补填」查看商品与当前线上值。</p>
    <ul v-if="report.fields.length" :class="{ reviewing: reviewCount > 0 }">
      <li v-for="field in report.fields" :key="field.id">
        <b>{{ field.name }}</b> <small>#{{ field.id }}{{ field.required || (!field.recommended && field.required === undefined) ? ' · 类目必填' : '' }}</small>
        <span :class="{ ready: field.status === 'ready' }"> · {{ label(field) }}</span>
        <small v-if="field.optionCount !== undefined"> · 本次提供 {{ field.optionCount }} 个官方候选</small>
        <div v-if="field.values?.length">候选值：{{ field.values.join('、') }}</div>
        <div v-if="field.source && field.evidence" class="evidence">{{ sourceLabel(field.source) }}：{{ field.evidence }}</div>
        <div v-if="field.status !== 'ready' && !results[field.id]" class="evidence">{{ field.reason }}</div>
        <button v-if="historyId && !preview && field.reviewable" class="review-button" type="button" :data-review-field="field.id" @click="reviewing = field.id">
          {{ results[field.id] ? '查看人工补填结果' : '核对并补填' }}
        </button>
      </li>
    </ul>
    <p v-else-if="report.status === 'planned'">本次没有列出待补属性。</p>
    <p v-if="report.omittedCount">另有 {{ report.omittedCount }} 项未在本次检查范围内。</p>
  </details>
  <AttributeReviewDialog v-if="historyId && reviewing !== null" :record-id="historyId" :field-id="reviewing"
    @result="handleResult" @close="reviewing = null" />
</template>

<style scoped>
.attr-details{margin-top:10px;padding:8px 10px;border:1px solid #ebeef5;border-radius:6px;color:#344054;font-size:12px;overflow-wrap:anywhere}
.attr-details summary{cursor:pointer;font-weight:600}
.attr-details p{margin:6px 0 0}
.attr-details ul{list-style:none;padding:0;margin:6px 0;max-height:330px;overflow:auto}
.attr-details li{padding:5px 0;border-bottom:1px solid #ebeef5}
.attr-details small,.evidence{color:#65758b}
.ready{color:#167854}
.review-count{color:#84420c}
.review-button{margin:5px 0 2px;padding:4px 9px;border-radius:5px;border:1px solid #c8daf1;background:#eff6ff;color:#174471;font-weight:600;cursor:pointer}
.reviewing{display:flex;flex-direction:column}.reviewing li:has(.review-button){order:-1}
</style>
