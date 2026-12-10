/**
 * 内容评分（批量评分 / 批量优化）契约类型。
 *
 * 口径来源：docs/research/ozonAI上品助手/V2.5.9/08-云端AI模块.md 第 7 节
 *   - 三模块：媒体 45 分（"图片和视频"）、文本 25 分（"描述和富文本描述"）、属性 30 分（"其他属性"）
 *   - 等级：<40 低 #f56c6c / <80 基础 #e6a23c / ≥80 高 #67c23a
 *   - 未取得官方评级时显示 "--"（前端渲染为"未评级"，禁止用 0 分冒充）
 *
 * 字段名与后端 `POST /api/content-optimizer/{score|plan|recheck}` 契约一一对应，不要重命名。
 */

/** 官方等级档位。 */
export type ScoreLevel = 'low' | 'basic' | 'high'

/** 等级徽章：label 与 color 由后端按官方口径下发，前端直接用，避免两处取色。 */
export interface ScoreGrade {
  level: ScoreLevel
  label: '低' | '基础' | '高'
  color: string
}

/** 三模块 key。 */
export type ScoreModuleKey = 'media' | 'text' | 'other_attributes'

/** 模块内单条评分条件（如"8 张图片 + 1 个视频"）。 */
export interface ScoreCondition {
  key: string
  /** 官方文案，例如 "8 张图片 + 1 个视频"。 */
  label: string
  fulfilled: boolean
  /** 满足该条件可提高的分值。 */
  deltaPoints: number
}

/** 待补属性（属性模块的 improveAttributes 元素）。 */
export interface ImproveAttribute {
  id: number
  name: string
  filled: boolean
}

/** 单模块得分明细。 */
export interface ScoreModule {
  key: ScoreModuleKey
  /** 官方模块名：图片和视频 / 描述和富文本描述 / 其他属性。 */
  name: string
  /** 权重（百分比，三模块合计 100）。 */
  weight: number
  /** 当前评级（0~maxPoints，可含 0.5）。 */
  rating: number
  /** 满分：media 45 / text 25 / other_attributes 30。 */
  maxPoints: number
  /** 实际得分（rating 的等价数值，便于直接求和）。 */
  points: number
  /** 未满足的条件数。 */
  missingCount: number
  conditions: ScoreCondition[]
  improveAttributes: ImproveAttribute[]
}

/** 可执行动作类型。 */
export type GapActionType =
  | 'add_images'
  | 'add_video'
  | 'extend_description'
  | 'add_rich_content'
  | 'fill_attributes'
  | 'rewrite_title'
  | 'sync_rating'

/** 缺口引用的动作（不含分值，分值在 gap.deltaPoints / 计划行上）。 */
export interface GapActionRef {
  type: GapActionType
  /** 人类可读动作名，例如"补图至 8 张"。 */
  label: string
  params: Record<string, unknown>
}

/** 提拉计划里的一条动作（带分值）。 */
export interface ScoreAction extends GapActionRef {
  deltaPoints: number
}

/** 一条缺口：缺什么 → 当前/目标 → 能提多少分 → 怎么补。 */
export interface ScoreGap {
  id: string
  module: ScoreModuleKey
  code: string
  /** 缺什么，例如"8 张图片 + 1 个视频"。 */
  label: string
  current: string | number | null
  target: string | number | null
  deltaPoints: number
  attributes: ImproveAttribute[]
  action: GapActionRef
  /** 是否可由系统自动补齐；false 表示需人工确认。 */
  auto: boolean
  /** 被阻塞的原因（缺素材、缺模板、依赖未就绪等）。 */
  blocked?: string
}

/** 单个商品的评分结果。 */
export interface ScoreItem {
  id: number
  sku: string
  offerId: string
  title: string
  image: string
  score: {
    /** 总分（三模块之和，0.1 精度）。 */
    total: number
    grade: ScoreGrade
    /** 官方评级是否已取到；false 时界面必须显示"未评级"。 */
    ready: boolean
    /** official=已同步官方评级；unrated=尚未评级。 */
    source: 'official' | 'unrated'
    syncedAt: string
  }
  modules: ScoreModule[]
  gaps: ScoreGap[]
  /** 把所有缺口补完可提升的分数。 */
  potentialGain: number
}

/** 批量评分汇总。 */
export interface ScoreSummary {
  count: number
  avgScore: number
  gradeDist: Record<ScoreLevel, number>
  /** 全部可提分合计。 */
  totalGain: number
}

export interface ScoreResponse {
  items: ScoreItem[]
  summary: ScoreSummary
}

/** 提拉计划里单个商品的动作集合。 */
export interface ScorePlanItem {
  id: number
  actions: ScoreAction[]
  expectedGain: number
}

export interface ScorePlanResponse {
  items: ScorePlanItem[]
  expectedGainTotal: number
  byModule: Partial<Record<ScoreModuleKey, number>>
}

/** 复评结果（执行前后对比）。 */
export interface RecheckItem {
  id: number
  before: number
  after: number
  delta: number
  byModule: Partial<Record<ScoreModuleKey, number>>
}

export interface RecheckResponse {
  items: RecheckItem[]
}

/** 批量优化（既有 /api/content-optimizer/batch）勾选项，供计划执行阶段复用。 */
export interface BatchOptimizeFlags {
  optimizeTitle?: boolean
  optimizeDescription?: boolean
  optimizeAttributes?: boolean
  optimizeRichContent?: boolean
  optimizeImages?: boolean
  completeImageSet?: boolean
  generateVideo?: boolean
  skipOptimized?: boolean
}

/** 批量任务进度（既有 /api/content-optimizer/batch/progress/{groupId}）。 */
export interface BatchProgressItem {
  id: number
  sku?: string
  title?: string
  status: string
  note?: string
}

export interface BatchProgress {
  status: string
  total: number
  done: number
  running: number
  skipped: number
  failed: number
  percent?: number
  items: BatchProgressItem[]
}

/** 页面里"商品行"用的紧凑结构（商品列表接口 + 评分结果合并后）。 */
export interface ScoreRow extends ScoreItem {
  /** 评分请求尚未返回时为 true，界面显示"评分中"。 */
  pending?: boolean
}
