<!--
  GapActionList —— 缺口可执行清单。

  契约消费：ScoreItem.gaps（module / label / current / target / deltaPoints /
  attributes / action / auto / blocked）。
  组件内不发请求：行内「动作」按钮只 emit('action', gap)，由页面决定是走提拉计划、
  同步评级还是交给 AI 生成。
-->
<script setup lang="ts">
import type { ScoreGap } from '../types'
import { currentToTarget, deltaClass, formatPoints, moduleShort } from '../utils/scoreFormat'

withDefaults(
  defineProps<{
    gaps: ScoreGap[]
    loading?: boolean
    emptyText?: string
  }>(),
  { loading: false, emptyText: '没有缺口，该商品的评分条件已全部满足' },
)

const emit = defineEmits<{ action: [gap: ScoreGap] }>()

function rowClass({ row }: { row: ScoreGap }) {
  return row.blocked ? 'gap-row is-blocked' : 'gap-row'
}

function attributeNames(gap: ScoreGap): string {
  return (gap.attributes || []).map((item) => item.name).join('、')
}
</script>

<template>
  <div class="gap-list">
    <el-table
      :data="gaps"
      size="small"
      :loading="loading"
      :row-class-name="rowClass"
      :empty-text="emptyText"
      class="gap-table"
    >
      <el-table-column label="模块" width="104">
        <template #default="{ row }">
          <el-tag size="small" effect="plain" class="module-tag">{{ moduleShort(row.module) }}</el-tag>
        </template>
      </el-table-column>

      <el-table-column label="缺什么" min-width="220">
        <template #default="{ row }">
          <div class="gap-label">{{ row.label }}</div>
          <div v-if="attributeNames(row)" class="gap-attrs">待补：{{ attributeNames(row) }}</div>
          <div v-if="row.blocked" class="gap-blocked">阻塞：{{ row.blocked }}</div>
        </template>
      </el-table-column>

      <el-table-column label="当前 → 目标" width="150">
        <template #default="{ row }">
          <span class="gap-range">{{ currentToTarget(row.current, row.target) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="提分" width="86" align="right">
        <template #default="{ row }">
          <span :class="deltaClass(row.deltaPoints)">+{{ formatPoints(row.deltaPoints) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="动作" width="196" align="right">
        <template #default="{ row }">
          <div class="gap-action">
            <el-tag v-if="!row.auto" size="small" type="warning" effect="plain">需人工确认</el-tag>
            <el-button
              size="small"
              :type="row.auto ? 'primary' : 'default'"
              :disabled="Boolean(row.blocked)"
              @click="emit('action', row)"
            >
              {{ row.action?.label || '去处理' }}
            </el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <p class="gap-legend">
      提分徽章：<span class="delta-badge delta-strong">≥10 分</span>
      <span class="delta-badge delta-normal">5–9 分</span>
      <span class="delta-badge delta-weak">&lt;5 分</span>
      ；标有「需人工确认」的动作系统不会自动写入，需要你在 Ozon 后台核对后再执行。
    </p>
  </div>
</template>

<style scoped>
.gap-list { display: flex; flex-direction: column; gap: 8px; }
.gap-table :deep(.el-table__inner-wrapper::before) { display: none; }
.gap-table :deep(.is-blocked) { opacity: 0.6; }
.module-tag { font-weight: 500; }
.gap-label { font-size: 13px; color: var(--text-primary); line-height: 1.45; }
.gap-attrs { margin-top: 2px; font-size: 12px; color: var(--text-tertiary); }
.gap-blocked { margin-top: 2px; font-size: 12px; color: #f56c6c; }
.gap-range { font-size: 12px; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.gap-action { display: flex; align-items: center; justify-content: flex-end; gap: 6px; }
.gap-legend { margin: 2px 0 0; font-size: 12px; color: var(--text-tertiary); line-height: 1.6; }
.gap-legend .delta-badge { margin: 0 2px; }
</style>
