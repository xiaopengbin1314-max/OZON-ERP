<script lang="ts">
import type { AttributeGroupResult } from './AttributeGroupRating.vue'

interface MediaState {
  status: string
  message?: string
  mode?: 'retouch' | 'ai_set'
  beforeCount?: number
  afterCount?: number
  generatedCount?: number
  submittedCount?: number
  verifiedCount?: number
  template?: string
  model?: string
}
export type MediaResults = Partial<Record<'images' | 'video' | 'richContent', MediaState>>
export type ScoreGroups = Partial<Record<'media' | 'text', AttributeGroupResult>>
</script>

<script setup lang="ts">
import { computed } from 'vue'
import AttributeGroupRating from './AttributeGroupRating.vue'
const props = defineProps<{ media?: MediaResults | null; scores?: ScoreGroups | null }>()
const names = { images: '图片', video: '视频', richContent: '富内容' } as const
const rows = computed(() => (Object.keys(names) as Array<keyof MediaResults>).flatMap(key => {
  const entry = props.media?.[key]
  return entry ? [{ key, label: names[key], ...entry }] : []
}))
const statusLabels: Record<string, string> = {
  planned: '待处理', generated: '已生成', submitted: '已提交', pending_readback: '待回读',
  count_observed: '已回读张数', verified: '回读已确认', skipped: '跳过', failed: '未完成', not_submitted: '未回写',
}
</script>

<template>
  <div v-if="rows.length || scores" class="optimization-details">
    <div v-for="row in rows" :key="row.key" class="mode-result" :data-mode="row.key" :data-stage="row.status">
      <span class="mode-title">{{ row.label }}</span>
      <span class="tag" :class="row.status">{{ statusLabels[row.status] ?? row.status }}</span>
      <span v-if="row.key === 'images' && row.beforeCount != null" class="counts">{{ row.beforeCount }} 张<template v-if="row.afterCount != null"> → {{ row.afterCount }} 张</template></span>
      <small v-if="row.message">{{ row.message }}</small>
      <small v-if="row.template || row.model">{{ row.template || row.model }}</small>
    </div>
    <AttributeGroupRating v-if="scores?.media" :result="scores.media" label="媒体评分" />
    <AttributeGroupRating v-if="scores?.text" :result="scores.text" label="文案与富内容评分" />
  </div>
</template>

<style scoped>
.optimization-details { display: grid; gap: 4px; margin: 6px 0; min-width: 0; white-space: normal; }
.mode-result { font-size: 12px; line-height: 1.45; color: #42526b; }
.mode-title { font-weight: 650; margin-right: 5px; }
.tag { display: inline-block; border-radius: 4px; padding: 1px 5px; color: #516079; background: #eaf0f7; }
.tag.verified { background: #e8f6ee; color: #176641; }
.tag.pending_readback, .tag.count_observed, .tag.submitted { background: #fff3d8; color: #83520b; }
.tag.failed, .tag.not_submitted { background: #fff0ec; color: #914329; }
.counts { display: inline-block; margin-left: 6px; }
small { display: block; color: #5f6f87; overflow-wrap: anywhere; }
</style>
