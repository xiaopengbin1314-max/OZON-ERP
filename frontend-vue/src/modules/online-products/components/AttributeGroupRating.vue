<script lang="ts">
export interface AttributeScoreSnapshot {
  rating: number | null
  weight: number | null
  points: number | null
  improveAtLeast: number | null
  recommendedCount: number | null
}
export interface AttributeGroupResult {
  before?: AttributeScoreSnapshot | null
  after?: AttributeScoreSnapshot | null
  status: string
  message?: string
}
export interface AttributeWriteResult {
  status: string
  taskId?: string
  message?: string
  verifiedCount?: number
  preservedCount?: number
  verifiedIds?: number[]
  preservedIds?: number[]
}
</script>

<script setup lang="ts">
const props = defineProps<{ result: AttributeGroupResult; label?: string }>()
function scoreOf(value: AttributeScoreSnapshot | null | undefined) {
  if (value?.points != null && value.weight != null) return `${value.points} / ${value.weight}`
  return value?.rating != null ? `${value.rating} / 100` : '未取得'
}
</script>

<template>
  <div class="group-rating" :data-rating-state="props.result.status">
    <div><b>{{ label ?? '其他属性评分' }}</b>：{{ scoreOf(result.before) }}<template v-if="result.after"> → {{ scoreOf(result.after) }}</template></div>
    <small v-if="!label && (result.after ?? result.before)?.improveAtLeast && (result.after ?? result.before)?.rating !== 100">
      Ozon 提示：还需补 {{ (result.after ?? result.before)?.improveAtLeast }} 项可达该组满分
    </small>
    <small v-if="result.message">{{ result.message }}</small>
  </div>
</template>

<style scoped>
.group-rating{margin-top:6px;line-height:1.45;white-space:normal;color:#35435c;font-family:inherit}
.group-rating small{display:block;color:#596b85;font-size:11px;margin-top:2px}
.group-rating[data-rating-state="observed"] b{color:#17644a}
</style>
