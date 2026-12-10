/**
 * 评分展示用的纯函数与常量（无副作用、无依赖）。
 *
 * 颜色口径与官方一致：达成率 ≥80% 绿、≥50% 橙、其余红；
 * 提分徽章：≥10 分绿、5–9 分蓝、<5 分灰。
 */
import type { ScoreLevel, ScoreModuleKey } from '../types'

export const MODULE_ORDER: ScoreModuleKey[] = ['media', 'text', 'other_attributes']

/** 官方模块名与满分（08-云端AI模块.md 第 7 节）。 */
export const MODULE_META: Record<ScoreModuleKey, { name: string; short: string; maxPoints: number; weight: number }> = {
  media: { name: '图片和视频', short: '图片视频', maxPoints: 45, weight: 45 },
  text: { name: '描述和富文本描述', short: '描述富文本', maxPoints: 25, weight: 25 },
  other_attributes: { name: '其他属性', short: '其他属性', maxPoints: 30, weight: 30 },
}

export function moduleName(key: ScoreModuleKey): string {
  return MODULE_META[key]?.name ?? key
}

export function moduleShort(key: ScoreModuleKey): string {
  return MODULE_META[key]?.short ?? key
}

/** 数值化（后端可能给字符串分数字段）。 */
export function num(value: unknown, fallback = 0): number {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : fallback
}

/** 分值显示：整数不带小数点，半分为 1 位小数。 */
export function formatPoints(value: unknown): string {
  const n = num(value)
  return Number.isInteger(n) ? String(n) : n.toFixed(1)
}

/** 达成率 0~1。 */
export function rate(points: unknown, maxPoints: unknown): number {
  const max = num(maxPoints)
  if (max <= 0) return 0
  return Math.min(1, Math.max(0, num(points) / max))
}

/** 进度条颜色：按达成率。 */
export function rateColor(points: unknown, maxPoints: unknown): string {
  const r = rate(points, maxPoints)
  if (r >= 0.8) return '#67c23a'
  if (r >= 0.5) return '#e6a23c'
  return '#f56c6c'
}

/** 等级 → Element Plus tag type（颜色另由后端 grade.color 决定，这里只做兜底的语义映射）。 */
export function levelTagType(level: ScoreLevel | undefined): 'success' | 'warning' | 'danger' {
  if (level === 'high') return 'success'
  if (level === 'basic') return 'warning'
  return 'danger'
}

export type DeltaTone = 'strong' | 'normal' | 'weak'

/** 提分徽章档位：≥10 绿 / 5–9 蓝 / <5 灰。 */
export function deltaTone(delta: unknown): DeltaTone {
  const n = num(delta)
  if (n >= 10) return 'strong'
  if (n >= 5) return 'normal'
  return 'weak'
}

export function deltaClass(delta: unknown): string {
  return `delta-badge delta-${deltaTone(delta)}`
}

/** 当前值 → 目标值 的可读写法。 */
export function currentToTarget(current: unknown, target: unknown): string {
  const text = (v: unknown) => (v === null || v === undefined || v === '' ? '—' : String(v))
  return `${text(current)} → ${text(target)}`
}

/** "未评级" 判定：未同步官方评级，或后端明确标记 ready=false。 */
export function isUnrated(score: { ready?: boolean; source?: string } | undefined | null): boolean {
  if (!score) return true
  return score.ready === false || score.source === 'unrated'
}
