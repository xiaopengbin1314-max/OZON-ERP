<script lang="ts">
export interface ListingOptimizationStatus {
  status: string
  at: string | null
  recordId: number | null
  /** Official Ozon content total when this attempt started. */
  scoreBefore?: number | null
  /** Projected total shown as 预计 until Ozon resyncs the official rating (~5 min). */
  scoreExpected?: number | null
  /** True once the official readback has moved; the projection is then replaced by the real score. */
  scoreSynced?: boolean
}
</script>

<script setup lang="ts">
import { computed, ref } from 'vue'

const props = defineProps<{ result?: ListingOptimizationStatus; retryDisabled?: boolean }>()
const emit = defineEmits<{ retry: [] }>()
const states: Record<string, { label: string; tone: string; retry?: boolean; hint?: string }> = {
  not_run: { label: '未优化', tone: 'muted', hint: 'ERP 暂无此商品的优化记录' },
  queued: { label: '等待优化', tone: 'active' },
  running: { label: '优化中', tone: 'active' },
  cancelling: { label: '正在取消', tone: 'active' },
  done: { label: '已优化', tone: 'ok', retry: true, hint: 'ERP 已完成回写，Ozon 约 5 分钟后同步内容评级' },
  partial: { label: '部分完成', tone: 'pending', retry: true },
  pending_submission: { label: '待平台确认', tone: 'pending', hint: '等待 Ozon 确认，可在优化记录里刷新回读' },
  skipped: { label: '已跳过', tone: 'muted', retry: true },
  failed: { label: '优化失败', tone: 'error', retry: true },
  cancelled: { label: '已取消', tone: 'muted', retry: true },
  interrupted: { label: '已中断', tone: 'error', retry: true },
}
const state = computed(() => states[props.result?.status ?? ''] ?? { label: '—', tone: 'muted', hint: '暂无可关联的 ERP 优化状态' })
const time = computed(() => props.result?.at?.slice(5, 16) ?? '')
const fullTime = computed(() => props.result?.at ?? '')
function score(value?: number | null): string {
  if (value == null) return '—'
  return Number(value).toFixed(Number(value) % 1 ? 1 : 0)
}
const hasScores = computed(() => props.result?.scoreBefore != null || props.result?.scoreExpected != null)
// 老记录可能没存到评分（rating_before/report_after 为空），但只要有回写时间或可重提，仍应给出悬浮说明。
const hasPop = computed(() => hasScores.value || (state.value.retry === true && !!fullTime.value))
// 表格 td 有 overflow:hidden，卡片必须 Teleport 到 body 才能不被裁切。
const anchor = ref<{ x: number; y: number } | null>(null)
function openPop(event: Event) {
  if (!hasPop.value) return
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  anchor.value = { x: rect.left + rect.width / 2, y: rect.top }
}
function closePop() { anchor.value = null }
</script>

<template>
  <div class="optimization-status" :data-status="result?.status ?? 'unavailable'"
    @mouseenter="openPop" @mouseleave="closePop" @focusin="openPop" @focusout="closePop">
    <span class="opt-status-badge" :class="state.tone">{{ state.label }}</span>
    <time v-if="time" class="opt-status-time" :datetime="result?.at?.replace(' ', 'T')">{{ time }}</time>
    <button v-if="state.retry" class="opt-status-retry" type="button" :disabled="retryDisabled"
      :title="retryDisabled ? '请等待本页操作完成' : '打开本商品的优化选项，确认后提交'" @click.stop="emit('retry')">重新提交</button>

    <Teleport to="body">
      <div v-if="anchor" class="opt-status-pop" role="tooltip"
        :style="{ left: `${anchor.x}px`, top: `${anchor.y - 10}px` }">
        <div v-if="result?.scoreBefore != null">优化前评分：{{ score(result.scoreBefore) }}</div>
        <div v-if="result?.scoreExpected != null">{{ result.scoreSynced ? '优化后' : '预计优化后' }}：{{ score(result.scoreExpected) }}<template v-if="!result.scoreSynced">（约 5 分钟同步官方）</template></div>
        <div v-if="fullTime">时间：{{ fullTime }}</div>
        <div v-if="state.retry">可重新提交上次回写参数</div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.optimization-status{display:flex;flex-direction:column;align-items:center;gap:4px;line-height:1.2;white-space:nowrap}
.opt-status-badge{padding:2px 5px;border-radius:4px;border:1px solid var(--badge-border);background:var(--badge-bg);color:var(--badge-color);font-size:12px;line-height:1.15}
.opt-status-badge.ok{--badge-border:#a8d7b8;--badge-bg:#eef9f1;--badge-color:#257b46}
.opt-status-badge.active{--badge-border:#b9d4ff;--badge-bg:#eff6ff;--badge-color:#1559a5}
.opt-status-badge.pending{--badge-border:#edd29e;--badge-bg:#fff7e5;--badge-color:#8a5308}
.opt-status-badge.error{--badge-border:#efc0c0;--badge-bg:#fff1f1;--badge-color:#a82b2b}
.opt-status-badge.muted{--badge-border:#e2e6ec;--badge-bg:#f5f7fa;--badge-color:#626b78}
.opt-status-time{color:#525b66;font-size:12px;font-variant-numeric:tabular-nums}
.opt-status-retry{border:0;background:transparent;color:#1766c1;font:inherit;font-size:12px;cursor:pointer;padding:0 2px}
.opt-status-retry:hover:not(:disabled){text-decoration:underline}
.opt-status-retry:disabled{color:#858c97;cursor:not-allowed}
</style>

<style>
/* Teleport 到 body 的卡片不在组件作用域内，需要全局样式。 */
.opt-status-pop{position:fixed;transform:translate(-50%,-100%);z-index:3000;padding:7px 10px;border-radius:5px;background:#3d3d3d;color:#fff;box-shadow:0 6px 18px rgba(0,0,0,.24);text-align:left;white-space:nowrap;pointer-events:none;font-size:12px;line-height:20px}
.opt-status-pop::after{content:"";position:absolute;left:50%;top:100%;margin-left:-5px;border:5px solid transparent;border-top-color:#3d3d3d}
</style>
