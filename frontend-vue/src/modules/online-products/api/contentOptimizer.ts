/**
 * 内容评分 API 薄封装。
 *
 * 所有请求复用 `@/shared/api/http`（统一 baseURL / 超时 / 错误消息提取），
 * 不新建 axios 实例。
 *
 * 契约：POST /api/content-optimizer/score、GET /api/content-optimizer/score/{id}、
 *       POST /api/content-optimizer/plan、POST /api/content-optimizer/recheck。
 * 执行阶段没有独立端点，复用既有 POST /api/content-optimizer/batch（持久化后台编排）
 * 与 GET /api/content-optimizer/batch/progress/{groupId}，见 actionTypesToFlags()。
 */
import { http } from '@/shared/api/http'

import type {
  BatchOptimizeFlags,
  BatchProgress,
  GapActionType,
  RecheckResponse,
  ScoreItem,
  ScoreModuleKey,
  ScorePlanResponse,
  ScoreResponse,
} from '../types'

export interface ScoreRequest {
  ids?: number[]
  skus?: string[]
  /** true 时忽略缓存、重新计算。 */
  refresh?: boolean
}

export interface PlanRequest {
  ids: number[]
  modules?: ScoreModuleKey[]
  maxActions?: number
}

export interface PreflightCheck {
  key: string
  label: string
  ok: boolean
  detail?: string
}

/** 批量评分（零 AI 成本）。 */
export async function fetchScores(payload: ScoreRequest = {}): Promise<ScoreResponse> {
  const { data } = await http.post<ScoreResponse>('/api/content-optimizer/score', payload)
  return data
}

/** 单商品评分。 */
export async function fetchScore(id: number, refresh = false): Promise<ScoreItem> {
  const { data } = await http.get<ScoreItem>(`/api/content-optimizer/score/${id}`, { params: { refresh } })
  return data
}

/** 生成提拉计划（按边际收益排序的动作清单）。 */
export async function fetchPlan(payload: PlanRequest): Promise<ScorePlanResponse> {
  const { data } = await http.post<ScorePlanResponse>('/api/content-optimizer/plan', payload)
  return data
}

/** 执行后复评：返回 before / after / delta。 */
export async function recheckScores(ids: number[]): Promise<RecheckResponse> {
  const { data } = await http.post<RecheckResponse>('/api/content-optimizer/recheck', { ids })
  return data
}

/**
 * 动作类型 → 既有批量优化的勾选项。
 * 计划里的 Action 没有独立执行端点，只能映射到 batch 的 flags 上：
 *   - sync_rating 不发批处理，只触发 recheck（见 ScorePlanDrawer 的 execute()）。
 */
export const ACTION_TO_FLAGS: Record<GapActionType, BatchOptimizeFlags> = {
  add_images: { optimizeImages: true, completeImageSet: true },
  add_video: { generateVideo: true },
  extend_description: { optimizeDescription: true },
  add_rich_content: { optimizeRichContent: true },
  fill_attributes: { optimizeAttributes: true },
  rewrite_title: { optimizeTitle: true },
  sync_rating: {},
}

/** 合并多个动作类型为一份 flags（同键取 true）。 */
export function actionTypesToFlags(types: GapActionType[]): BatchOptimizeFlags {
  const merged: BatchOptimizeFlags = {}
  for (const type of types) {
    const flags = ACTION_TO_FLAGS[type] ?? {}
    for (const [key, value] of Object.entries(flags) as [keyof BatchOptimizeFlags, boolean | undefined][]) {
      if (value) merged[key] = true
    }
  }
  return merged
}

export interface BatchStartResponse {
  groupId: string
  total: number
}

/** 启动前检查（不消耗 AI）。 */
export async function preflightBatch(payload: { ids: number[]; flags: BatchOptimizeFlags }) {
  const { data } = await http.post<{ ready: boolean; checks: PreflightCheck[] }>(
    '/api/content-optimizer/preflight',
    payload,
  )
  return data
}

/** 启动批量优化（后台编排，进度用 groupId 轮询）。 */
export async function startBatch(payload: { ids: number[]; flags: BatchOptimizeFlags }) {
  const { data } = await http.post<BatchStartResponse>('/api/content-optimizer/batch', payload)
  return data
}

export async function fetchBatchProgress(groupId: string) {
  const { data } = await http.get<BatchProgress>(`/api/content-optimizer/batch/progress/${groupId}`)
  return data
}

export async function cancelBatch(groupId: string) {
  await http.post(`/api/content-optimizer/batch/cancel/${groupId}`)
}

/** 既有接口：全量同步 Ozon 内容评分（未评级商品走这里或 recheck）。 */
export async function syncContentScores() {
  const { data } = await http.post<{ updated: number; unrated: number; failed: number }>(
    '/api/online-products/sync-content-scores',
  )
  return data
}

/* ── 一键优化：AI 直接生成并提交，不需要人工勾选 ─────────────────── */

export interface AutoOptimizeItem {
  id: number
  sku: string
  offerId: string
  title: string
  before: number | null
  scoreSource: 'official' | 'unrated'
  plannedGain: number
  actions: string[]
  blocked: { code: string; reason: string }[]
}

export interface AutoOptimizeResponse {
  started: boolean
  total: number
  groupId?: string
  flags: BatchOptimizeFlags
  expectedGain: number
  items: AutoOptimizeItem[]
  reason?: string
  recheck?: { endpoint: string; ids: number[] }
}

export interface AutoOptimizeRequest {
  ids?: number[]
  skus?: string[]
  modules?: ScoreModuleKey[]
  dryRun?: boolean
}

/**
 * 一键优化：后端按官方评分卡自动挑出可自动执行的缺口，映射成既有批量流水线的
 * flags 并直接启动，AI 生成后写入 Ozon。`dryRun=true` 只预览不落库。
 */
export async function autoOptimize(payload: AutoOptimizeRequest) {
  const { data } = await http.post<AutoOptimizeResponse>(
    '/api/content-optimizer/auto-optimize',
    payload,
  )
  return data
}

/* ── 资料自动填写：卖家给资料，系统按类目字典校验后直接写入 ───────── */

export interface MaterialAttributeInput {
  name: string
  values: string[]
}

/** 资料包：文案与「属性名: 值」事实。description/notes 里逐行写 "属性名: 值" 即可。 */
export interface MaterialsPayload {
  title?: string
  description?: string
  notes?: string
  attributes?: MaterialAttributeInput[]
}

export interface AutofillFieldReport {
  id: number
  name: string
  recommended?: boolean
  required?: boolean
  status: string
  reason?: string
  values?: { value: string; dictionary_value_id?: number }[]
  source?: string
  evidence?: string
}

export interface AutofillReport {
  status: string
  message?: string
  readyCount?: number
  readyRecommendedCount?: number
  fields?: AutofillFieldReport[]
  [key: string]: unknown
}

export interface AutofillPreview {
  sku: string
  offerId: string
  readyCount: number
  report: AutofillReport
  fields: { id: number; complex_id: number; values: { value: string }[]; kind: string }[]
  problems: string[]
  sourceLines: number
}

export interface AutofillApplyResult {
  recordId: number
  status: string
  submitted?: number
  attributes?: { status?: string; message?: string }
  report?: AutofillReport
  problems?: string[]
  error?: string
}

export async function previewAutofill(payload: { id: number; materials: MaterialsPayload }) {
  const { data } = await http.post<AutofillPreview>(
    '/api/content-optimizer/autofill/preview',
    payload,
  )
  return data
}

/** dryRun=true 只落一条预览记录，不写 Ozon。 */
export async function applyAutofill(payload: {
  id: number
  materials: MaterialsPayload
  dryRun?: boolean
}) {
  const { data } = await http.post<AutofillApplyResult>(
    '/api/content-optimizer/autofill/apply',
    payload,
  )
  return data
}

export async function applyAutofillBatch(payload: {
  items: { id: number; materials: MaterialsPayload; dryRun?: boolean }[]
}) {
  const { data } = await http.post<{ items: AutofillApplyResult[] }>(
    '/api/content-optimizer/autofill/batch',
    payload,
  )
  return data
}
