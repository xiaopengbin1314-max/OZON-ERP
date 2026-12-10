<!--
  ScoreModuleCard —— 单商品单模块得分卡（图片和视频 45 / 描述和富文本描述 25 / 其他属性 30）。

  契约消费：ScoreItem.modules[i]（name / weight / points / maxPoints / missingCount /
  conditions / improveAttributes）。
  设计：组件内不发任何请求，属性补全与 AI 生成都通过事件上抛给页面，
  由页面统一走「提拉计划 → 执行 → 复评」链路。
-->
<script setup lang="ts">
import { computed } from 'vue'
import { Circle, CircleCheck, CircleHelp, Sparkles } from 'lucide-vue-next'

import type { ImproveAttribute, ScoreModule, ScoreModuleKey } from '../types'
import { formatPoints, rate, rateColor } from '../utils/scoreFormat'

interface FillAttributePayload {
  moduleKey: ScoreModuleKey
  attribute: ImproveAttribute
}

interface AiGeneratePayload {
  moduleKey: ScoreModuleKey
  attributes: ImproveAttribute[]
}

const props = defineProps<{
  module: ScoreModule
  /** 该商品官方评级是否就绪；未就绪时卡片整体降透明度，避免把 0 分当成真实成绩。 */
  rated?: boolean
}>()

const emit = defineEmits<{
  'fill-attribute': [payload: FillAttributePayload]
  'ai-generate': [payload: AiGeneratePayload]
}>()

const percentage = computed(() => Math.round(rate(props.module.points, props.module.maxPoints) * 1000) / 10)
const barColor = computed(() => rateColor(props.module.points, props.module.maxPoints))
const isRated = computed(() => props.rated !== false)
const pendingConditions = computed(() => (props.module.conditions || []).filter((item) => !item.fulfilled))
const pendingAttributes = computed(() => (props.module.improveAttributes || []).filter((item) => !item.filled))
const hasPending = computed(() => pendingConditions.value.length > 0 || pendingAttributes.value.length > 0)

function pickAttribute(attribute: ImproveAttribute) {
  emit('fill-attribute', { moduleKey: props.module.key, attribute })
}

function askAi() {
  emit('ai-generate', { moduleKey: props.module.key, attributes: pendingAttributes.value })
}
</script>

<template>
  <section class="module-card" :class="[`is-${module.key}`, { 'is-unrated': rated === false }]">
    <header class="module-head">
      <div class="module-title">
        <span class="module-name">{{ module.name }}</span>
        <span class="module-weight">权重 {{ formatPoints(module.weight) }}%</span>
      </div>
      <div class="module-score">
        <b>{{ formatPoints(module.points) }}</b>
        <span class="module-max">/{{ formatPoints(module.maxPoints) }}</span>
      </div>
    </header>

    <el-progress
      :percentage="percentage"
      :color="barColor"
      :stroke-width="9"
      :show-text="false"
      class="module-bar"
    />

    <div class="module-meta">
      <span>达成率 {{ percentage }}%</span>
      <span v-if="!isRated" class="meta-warn">未评级</span>
      <span v-else-if="module.missingCount > 0" class="meta-warn">未满足 {{ module.missingCount }} 项</span>
      <span v-else class="meta-ok">条件已满足</span>
    </div>

    <ul v-if="isRated && pendingConditions.length" class="condition-list">
      <li v-for="condition in pendingConditions" :key="condition.key">
        <Circle class="cond-icon" :size="12" />
        <span class="cond-label">{{ condition.label }}</span>
        <span v-if="condition.deltaPoints" class="cond-delta">+{{ formatPoints(condition.deltaPoints) }}分</span>
      </li>
    </ul>
    <p v-else-if="isRated" class="condition-empty">
      <CircleCheck :size="13" />
      该模块的全部评分条件均已满足
    </p>
    <p v-else class="condition-empty is-muted">
      <CircleHelp :size="13" />
      未评级：同步官方评分后给出条件明细
    </p>

    <div v-if="pendingAttributes.length" class="attr-block">
      <span class="attr-title">待补属性</span>
      <div class="attr-chips">
        <el-tag
          v-for="attribute in pendingAttributes"
          :key="attribute.id"
          size="small"
          effect="plain"
          class="attr-chip"
          @click="pickAttribute(attribute)"
        >
          {{ attribute.name }} +
        </el-tag>
      </div>
    </div>

    <footer v-if="hasPending" class="module-foot">
      <el-button size="small" type="primary" plain @click="askAi">
        <Sparkles :size="13" />
        AI 生成补齐项
      </el-button>
    </footer>
  </section>
</template>

<style scoped>
.module-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--border-color);
  border-radius: 12px;
  background: var(--bg-card);
  box-shadow: var(--shadow-sm);
  min-height: 220px;
}
.module-card.is-unrated { opacity: 0.72; }
.module-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.module-title { display: flex; flex-direction: column; gap: 2px; }
.module-name { font-size: 14px; font-weight: 600; color: var(--text-primary); }
.module-weight { font-size: 12px; color: var(--text-tertiary); }
.module-score { display: flex; align-items: baseline; gap: 2px; white-space: nowrap; }
.module-score b { font-size: 22px; line-height: 1; color: var(--text-primary); font-variant-numeric: tabular-nums; }
.module-max { font-size: 12px; color: var(--text-tertiary); }
.module-bar :deep(.el-progress-bar__outer) { background: var(--bg-secondary); border-radius: 6px; }
.module-meta { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--text-tertiary); }
.meta-warn { color: #e6a23c; }
.meta-ok { color: #67c23a; }
.condition-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.condition-list li { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--text-secondary); }
.cond-icon { color: #c0c4cc; flex: none; }
.cond-label { flex: 1; line-height: 1.4; }
.cond-delta { flex: none; font-weight: 600; color: #e6a23c; font-variant-numeric: tabular-nums; }
.condition-empty { display: flex; align-items: center; gap: 6px; margin: 0; font-size: 12px; color: #67c23a; }
.condition-empty.is-muted { color: var(--text-tertiary); }
.attr-block { display: flex; flex-direction: column; gap: 6px; }
.attr-title { font-size: 12px; color: var(--text-tertiary); }
.attr-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.attr-chip { cursor: pointer; }
.attr-chip:hover { border-color: var(--el-color-primary); color: var(--el-color-primary); }
.module-foot { margin-top: auto; display: flex; justify-content: flex-end; }
</style>
