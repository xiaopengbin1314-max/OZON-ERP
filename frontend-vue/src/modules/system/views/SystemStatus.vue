<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  AlertCircle,
  ArrowRight,
  Blocks,
  Boxes,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  Database,
  FileCode,
  Info,
  Layers,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Terminal,
  Workflow,
  Zap,
} from 'lucide-vue-next'

import { http } from '@/shared/api/http'

interface MicrokernelStatus {
  status: 'healthy' | 'degraded'
  app: string
  version: string
  architecture: string
  database: { ok: boolean; error: string | null }
  registered_engines_count: number
  daemon_threads_count: number
  active_daemon_names: string[]
  worker_executors_count: number
}

interface EngineInputOutput {
  inputs: string[]
  outputs: string[]
  protocols: string[]
}

interface EngineLinkage {
  upstream: string[]
  downstream: string[]
}

interface CoreEngine {
  key: string
  name: string
  category: string
  /** 状态来自后端可验证证据，不是静态文案 */
  status: 'verified' | 'not_implemented' | 'running' | 'ready' | 'daemon'
  /** 状态判定依据，展示给用户以便自查 */
  evidence?: string
  description: string
  triggerChannels: string[]
  inputOutputSummary: EngineInputOutput
  linkageChain: EngineLinkage
  features: string[]
  metrics?: Record<string, string>
  active_thread?: boolean
}

interface TopologyStage {
  id: string
  name: string
  description: string
  engines: string[]
}

interface TopologyFlow {
  from: string
  to: string
  label: string
  type: string
}

interface SystemTopology {
  stages: TopologyStage[]
  flow: TopologyFlow[]
}

interface WorkflowStep {
  step: number
  title: string
  desc: string
}

interface ExtensionSpec {
  version: string
  architecture: string
  principles: string[]
  workflow_steps: WorkflowStep[]
}

interface CapabilitiesResponse {
  microkernel: MicrokernelStatus
  engines: CoreEngine[]
  capabilities?: CapabilityItem[]
  capability_summary?: CapabilitySummary
  topology: SystemTopology
  extension_spec: ExtensionSpec
}

interface CapabilityHealth {
  state: 'ready' | 'degraded' | 'unconfigured' | 'unavailable'
  detail: string
  latency_ms: number
  checked_at: string
}

interface CapabilityItem {
  key: string
  name: string
  category: string
  version: string
  description: string
  channels: string[]
  upstream: string[]
  downstream: string[]
  inputs: string[]
  outputs: string[]
  meta: Record<string, unknown>
  health: CapabilityHealth
}

interface CapabilitySummary {
  total: number
  counts: Record<string, number>
  ready: number
  degraded: number
  unconfigured: number
  unavailable: number
  checked_at: string
}

interface SellerSpriteConfig {
  enabled: boolean
  channel: 'api' | 'mcp' | 'csv'
  api: { base_url: string; api_key: string; has_key: boolean; timeout_seconds: number }
  mcp: { transport: string; url: string; command: string; args: string[]; timeout_seconds: number }
}

interface ModuleInfo {
  key: string
  label: string
  description: string
  worker_count: number
}

// 响应式状态
const loading = ref(false)
const error = ref('')
const microkernel = ref<MicrokernelStatus | null>(null)
const engines = ref<CoreEngine[]>([])
const topology = ref<SystemTopology | null>(null)
const extensionSpec = ref<ExtensionSpec | null>(null)
const modules = ref<ModuleInfo[]>([])
const selectedCategory = ref<string>('all')
const expandedEngines = ref<Record<string, boolean>>({})
const highlightedEngineKey = ref<string>('')
const showModulesTable = ref(false)

// 能力层（技能）状态
const capabilities = ref<CapabilityItem[]>([])
const capabilitySummary = ref<CapabilitySummary | null>(null)
const capabilityProbing = ref(false)
const spriteDialogVisible = ref(false)
const spriteSaving = ref(false)
const spriteConfig = ref<SellerSpriteConfig>({
  enabled: false,
  channel: 'api',
  api: { base_url: 'https://api.sellersprite.com', api_key: '', has_key: false, timeout_seconds: 30 },
  mcp: { transport: 'http', url: '', command: '', args: [], timeout_seconds: 30 },
})

const capabilityStateMeta: Record<string, { label: string; tone: string }> = {
  ready: { label: '可用', tone: 'ok' },
  degraded: { label: '降级', tone: 'warn' },
  unconfigured: { label: '未配置', tone: 'idle' },
  unavailable: { label: '不可用', tone: 'err' },
}

// 分类列表
const categories = computed(() => {
  const set = new Set<string>()
  engines.value.forEach((e) => set.add(e.category))
  return ['all', ...Array.from(set)]
})

// 过滤后的引擎列表
const filteredEngines = computed(() => {
  if (selectedCategory.value === 'all') return engines.value
  return engines.value.filter((e) => e.category === selectedCategory.value)
})

// 切换引擎折叠展开
function toggleEngineExpand(key: string) {
  expandedEngines.value[key] = !expandedEngines.value[key]
}

/**
 * 引擎状态文案。
 *
 * 后端只返回有证据支撑的状态（verified / not_implemented），
 * 保留 running/ready/daemon 仅为兼容旧数据。未实现的引擎如实显示，
 * 不再一律显示「运行中」——那正是架构规划要求消除的虚构运行指标。
 */
function engineStatusLabel(status: string): string {
  switch (status) {
    case 'verified':
      return '已验证'
    case 'not_implemented':
      return '未实现'
    case 'daemon':
      return '常驻守护中'
    case 'running':
    case 'ready':
      return '就绪'
    default:
      return '状态未知'
  }
}

// 展开全部 / 折叠全部
function toggleAllEngines(expand: boolean) {
  const next: Record<string, boolean> = {}
  engines.value.forEach((e) => {
    next[e.key] = expand
  })
  expandedEngines.value = next
}

// 拓扑节点点击联动定位
function focusEngine(engineKey: string) {
  highlightedEngineKey.value = engineKey
  expandedEngines.value[engineKey] = true
  const el = document.getElementById(`engine-card-${engineKey}`)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}

// 加载看板数据
async function loadCapabilities() {
  loading.value = true
  error.value = ''
  try {
    const [capRes, modRes] = await Promise.all([
      http.get<CapabilitiesResponse>('/api/system/capabilities'),
      http.get<{ modules: ModuleInfo[] }>('/api/modules'),
    ])

    microkernel.value = capRes.data.microkernel
    engines.value = capRes.data.engines
    capabilities.value = capRes.data.capabilities || []
    capabilitySummary.value = capRes.data.capability_summary || null
    topology.value = capRes.data.topology
    extensionSpec.value = capRes.data.extension_spec
    modules.value = modRes.data.modules

    // 默认展开前 3 个核心引擎的详情
    if (Object.keys(expandedEngines.value).length === 0) {
      engines.value.slice(0, 3).forEach((e) => {
        expandedEngines.value[e.key] = true
      })
    }
  } catch (exc) {
    error.value = (exc as Error).message || '获取系统能力与引擎状态失败'
  } finally {
    loading.value = false
  }
}

// 强制重新探测所有技能（真实调用，非静态状态）
async function reprobeCapabilities() {
  capabilityProbing.value = true
  try {
    const res = await http.post<{ capabilities: CapabilityItem[]; total: number }>(
      '/api/system/capabilities/probe',
    )
    capabilities.value = res.data.capabilities
    capabilitySummary.value = null
    await loadCapabilities()
  } catch (exc) {
    error.value = (exc as Error).message || '重新探测技能失败'
  } finally {
    capabilityProbing.value = false
  }
}

// 打开卖家精灵配置
async function openSpriteConfig() {
  spriteDialogVisible.value = true
  try {
    const res = await http.get<SellerSpriteConfig>('/api/system/skills/sellersprite/config')
    spriteConfig.value = res.data
  } catch (exc) {
    error.value = (exc as Error).message || '读取卖家精灵配置失败'
  }
}

// 保存卖家精灵配置（api_key 传掩码或空串表示不修改）
async function saveSpriteConfig() {
  spriteSaving.value = true
  try {
    await http.put('/api/system/skills/sellersprite/config', spriteConfig.value)
    await openSpriteConfig()
    await loadCapabilities()
  } catch (exc) {
    error.value = (exc as Error).message || '保存卖家精灵配置失败'
  } finally {
    spriteSaving.value = false
  }
}

onMounted(() => {
  loadCapabilities()
})
</script>

<template>
  <div class="media-page capabilities-dashboard">
    <!-- 页头 -->
    <div class="media-page-head header-flex">
      <div>
        <div class="title-with-badge">
          <h2>核心引擎与能力看板</h2>
          <span class="badge-kernel-pulse">
            <span class="pulse-dot"></span>
            微内核架构已就绪
          </span>
        </div>
        <p>工业级微内核中枢底盘 · 即插即用 8 大领域技能引擎 · 异步轮询守护与业务全景拓扑</p>
      </div>
      <div class="header-actions">
        <button class="btn btn-secondary btn-refresh" :disabled="loading" @click="loadCapabilities">
          <RefreshCw :size="14" :class="{ 'spin-anim': loading }" />
          <span>{{ loading ? '刷新中...' : '刷新状态' }}</span>
        </button>
      </div>
    </div>

    <!-- 异常提示条 -->
    <div v-if="error" class="error-banner">
      <AlertCircle :size="16" />
      <span>{{ error }}</span>
    </div>

    <!-- 顶部四大核心指标卡片 -->
    <div v-if="microkernel" class="top-metric-grid">
      <!-- 指标卡 1：微内核状态 -->
      <div class="metric-card">
        <div class="metric-head">
          <span class="metric-tag tag-indigo">
            <Cpu :size="13" /> 微内核状态
          </span>
          <span class="status-indicator-pill" :class="microkernel.status === 'healthy' ? 'pill-green' : 'pill-red'">
            <span class="dot"></span>
            {{ microkernel.status === 'healthy' ? 'Healthy · 稳健运转' : 'Degraded · 异常降级' }}
          </span>
        </div>
        <div class="metric-main-value">{{ microkernel.app }}</div>
        <div class="metric-sub-text">{{ microkernel.architecture }}</div>
        <div class="metric-footer-badges">
          <span class="tiny-chip" :class="microkernel.database.ok ? 'chip-ok' : 'chip-fail'">
            <Database :size="11" />
            {{ microkernel.database.ok ? 'PostgreSQL (geekozon schema)' : '数据库断开' }}
          </span>
        </div>
      </div>

      <!-- 指标卡 2：核心技能引擎 -->
      <div class="metric-card">
        <div class="metric-head">
          <span class="metric-tag tag-purple">
            <Workflow :size="13" /> 技能引擎集群
          </span>
          <span class="counter-badge">{{ microkernel.registered_engines_count }} / 8 就绪</span>
        </div>
        <div class="metric-main-value">{{ microkernel.registered_engines_count }} 个核心领域引擎</div>
        <div class="metric-sub-text">高内聚低耦合 · 模块即独立技能 (SaaS-in-Core)</div>
        <div class="metric-footer-badges">
          <span class="tiny-chip chip-neutral"><Zap :size="11" /> 支持无头调用</span>
          <span class="tiny-chip chip-neutral"><ShieldCheck :size="11" /> 原子自愈降级</span>
        </div>
      </div>

      <!-- 指标卡 3：后台守护与并发 Worker -->
      <div class="metric-card">
        <div class="metric-head">
          <span class="metric-tag tag-emerald">
            <Clock :size="13" /> 守护与并发池
          </span>
          <span class="status-indicator-pill pill-cyan">
            <span class="dot"></span>
            {{ microkernel.daemon_threads_count > 0 ? '守护中' : '常驻就绪' }}
          </span>
        </div>
        <div class="metric-main-value">{{ microkernel.daemon_threads_count }} 守护线程 · {{ microkernel.worker_executors_count }} 并发槽位</div>
        <div class="metric-sub-text">publish-poller 60s 轮询审核 · 建卡成功自动注入库存</div>
        <div class="metric-footer-badges">
          <span class="tiny-chip chip-emerald" v-if="microkernel.active_daemon_names.length">
            <Server :size="11" /> {{ microkernel.active_daemon_names[0] }}
          </span>
        </div>
      </div>

      <!-- 指标卡 4：系统版本与底层底盘 -->
      <div class="metric-card">
        <div class="metric-head">
          <span class="metric-tag tag-blue">
            <Layers :size="13" /> 底层底盘契约
          </span>
          <span class="version-tag">v{{ microkernel.version }}</span>
        </div>
        <div class="metric-main-value">FastAPI + Vue3</div>
        <div class="metric-sub-text">SQLAlchemy 2.0 ORM + 自动发现注册中心</div>
        <div class="metric-footer-badges">
          <span class="tiny-chip chip-neutral"><Terminal :size="11" /> API 端口 5001</span>
          <span class="tiny-chip chip-neutral"><Blocks :size="11" /> {{ modules.length }} 业务模块</span>
        </div>
      </div>
    </div>

    <!-- 业务全景联动拓扑流程卡片 -->
    <div v-if="topology" class="section-card topology-card">
      <div class="section-card-head">
        <div class="section-title-wrap">
          <div class="icon-avatar avatar-indigo">
            <Workflow :size="18" />
          </div>
          <div>
            <h3>业务全景联动拓扑流 (End-to-End Orchestration Flow)</h3>
            <p class="section-desc">从外部多源汇聚到 Ozon 官方自动上架与异步库存闭环的全链路技能编排</p>
          </div>
        </div>
        <div class="topology-hint">
          <span>点击阶段卡片可高亮定位对应核心引擎</span>
        </div>
      </div>

      <!-- 阶段流水线看板 -->
      <div class="topology-pipeline">
        <div
          v-for="(stage, idx) in topology.stages"
          :key="stage.id"
          class="stage-block"
        >
          <div class="stage-step-chip">0{{ idx + 1 }}</div>
          <div class="stage-card">
            <div class="stage-card-title">{{ stage.name }}</div>
            <div class="stage-card-desc">{{ stage.description }}</div>
            <div class="stage-engines-list">
              <span
                v-for="eKey in stage.engines"
                :key="eKey"
                class="stage-engine-badge"
                :class="{ 'highlighted-badge': highlightedEngineKey === eKey }"
                @click="focusEngine(eKey)"
              >
                {{ eKey }}
              </span>
            </div>
          </div>
          <div v-if="idx < topology.stages.length - 1" class="stage-arrow">
            <ArrowRight :size="16" />
          </div>
        </div>
      </div>

      <!-- 核心流动数据契约标注条 -->
      <div class="topology-dataflow-bar">
        <div class="dataflow-label">核心流动契约：</div>
        <div class="dataflow-tags">
          <span class="df-tag">智选资产 (SHA-256 幂等)</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">多模态大图池+长描述4191</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">L3 类目与规格字典</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">Pillow 1% 像素微扰 (≤30张)</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">30% 划线溢价合规 Payload</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">多店铺配额上满</span>
          <span class="df-arrow">➔</span>
          <span class="df-tag">/v2/products/stocks 库存闭环</span>
        </div>
      </div>
    </div>

    <!-- 可插拔能力层（技能）：卖家精灵 / 生图 / 文案，健康状态来自真实探测 -->
    <div class="section-card engines-card capability-card">
      <div class="section-card-head">
        <div class="section-title-wrap">
          <div class="icon-avatar avatar-emerald">
            <Sparkles :size="18" />
          </div>
          <div>
            <h3>可插拔能力层 (Capability Layer)</h3>
            <p class="section-desc">
              卖家精灵 / 生图 / 文案各自独立注册与健康探测；状态为四态，不写静态 running
            </p>
          </div>
        </div>
        <div class="engine-controls">
          <span v-if="capabilitySummary" class="tiny-chip chip-neutral">
            {{ capabilitySummary.ready }} 可用 / {{ capabilitySummary.total }} 已注册
          </span>
          <button class="ghost-btn" :disabled="capabilityProbing" @click="reprobeCapabilities">
            <RefreshCw :size="14" :class="{ spin: capabilityProbing }" />
            {{ capabilityProbing ? '探测中…' : '重新探测' }}
          </button>
        </div>
      </div>

      <div class="capability-grid">
        <div v-for="cap in capabilities" :key="cap.key" class="capability-item">
          <div class="cap-head">
            <span class="cap-name">{{ cap.name }}</span>
            <span class="cap-state" :class="'state-' + (capabilityStateMeta[cap.health.state]?.tone || 'idle')">
              {{ capabilityStateMeta[cap.health.state]?.label || cap.health.state }}
            </span>
          </div>
          <div class="cap-desc">{{ cap.description }}</div>
          <div class="cap-detail">{{ cap.health.detail || '—' }}</div>
          <div class="cap-foot">
            <span class="tiny-chip chip-neutral">{{ cap.category }} · v{{ cap.version }}</span>
            <span v-for="ch in cap.channels" :key="ch" class="tiny-chip chip-neutral">{{ ch }}</span>
            <button
              v-if="cap.key === 'sellersprite'"
              class="ghost-btn tiny"
              @click="openSpriteConfig"
            >
              配置
            </button>
          </div>
        </div>
        <div v-if="!capabilities.length" class="capability-empty">
          能力未注册或未加载；请检查后端 capabilities/bootstrap.py
        </div>
      </div>
    </div>

    <!-- 核心领域技能引擎矩阵 -->
    <div class="section-card engines-card">
      <div class="section-card-head">
        <div class="section-title-wrap">
          <div class="icon-avatar avatar-purple">
            <Boxes :size="18" />
          </div>
          <div>
            <h3>核心领域技能引擎矩阵 (8 大引擎全景)</h3>
            <p class="section-desc">已注册、独立测试、支持无头调用的自包含领域能力插件集合</p>
          </div>
        </div>
        <div class="engine-controls">
          <!-- 分类筛选 Tab -->
          <div class="category-tabs">
            <button
              v-for="cat in categories"
              :key="cat"
              class="cat-tab-btn"
              :class="{ active: selectedCategory === cat }"
              @click="selectedCategory = cat"
            >
              {{ cat === 'all' ? `全部引擎 (${engines.length})` : cat }}
            </button>
          </div>
          <div class="expand-all-btns">
            <button class="btn-text-action" @click="toggleAllEngines(true)">全部展开</button>
            <span class="sep">/</span>
            <button class="btn-text-action" @click="toggleAllEngines(false)">全部收起</button>
          </div>
        </div>
      </div>

      <!-- 8 大引擎网格卡片 -->
      <div class="engine-cards-grid">
        <div
          v-for="engine in filteredEngines"
          :key="engine.key"
          :id="`engine-card-${engine.key}`"
          class="engine-card"
          :class="{ 'card-highlight': highlightedEngineKey === engine.key }"
        >
          <!-- 卡片头部 -->
          <div class="engine-card-header">
            <div class="engine-meta-left">
              <span class="engine-key-badge mono">{{ engine.key }}</span>
              <span class="engine-category-tag">{{ engine.category }}</span>
            </div>
            <div class="engine-meta-right">
              <span
                class="engine-status-tag"
                :class="`status-${engine.status}`"
                :title="engine.evidence || ''"
              >
                <span class="status-pulse-dot"></span>
                {{ engineStatusLabel(engine.status) }}
              </span>
            </div>
          </div>

          <!-- 引擎名称与描述 -->
          <div class="engine-title-row">
            <div class="engine-name">{{ engine.name }}</div>
          </div>
          <p class="engine-desc">{{ engine.description }}</p>

          <!-- 状态判定依据：让用户能自查，而不是只能相信一个颜色 -->
          <p v-if="engine.evidence" class="engine-evidence">
            <Info :size="11" /> 判定依据：{{ engine.evidence }}
          </p>

          <!-- 核心特性标签条 -->
          <div class="engine-features-wrap">
            <span v-for="feat in engine.features" :key="feat" class="feature-pill">
              <Sparkles :size="10" /> {{ feat }}
            </span>
          </div>

          <!-- 触发通道与指标 -->
          <div class="engine-channels-row">
            <div class="channels-list">
              <span class="channels-title">触发渠道：</span>
              <span
                v-for="ch in engine.triggerChannels"
                :key="ch"
                class="channel-badge"
                :class="`channel-${ch.toLowerCase()}`"
              >
                {{ ch }}
              </span>
            </div>

            <!-- 运行指标预览 -->
            <div v-if="engine.metrics" class="engine-metrics-list">
              <span v-for="(val, k) in engine.metrics" :key="k" class="metric-pill">
                {{ val }}
              </span>
            </div>
          </div>

          <!-- 展开/收起按钮 -->
          <div class="engine-expand-toggle" @click="toggleEngineExpand(engine.key)">
            <span>{{ expandedEngines[engine.key] ? '收起输入输出契约与拓扑链路' : '查看输入输出契约与拓扑链路' }}</span>
            <ChevronUp v-if="expandedEngines[engine.key]" :size="14" />
            <ChevronDown v-else :size="14" />
          </div>

          <!-- 折叠详细信息面板 -->
          <div v-if="expandedEngines[engine.key]" class="engine-detail-panel">
            <div class="detail-grid">
              <!-- 输入参数规范 -->
              <div class="detail-box">
                <div class="detail-box-head">
                  <Terminal :size="12" /> 输入规范 (Input Schema)
                </div>
                <ul class="detail-list">
                  <li v-for="(item, i) in engine.inputOutputSummary.inputs" :key="i">{{ item }}</li>
                </ul>
              </div>

              <!-- 输出产物规范 -->
              <div class="detail-box">
                <div class="detail-box-head">
                  <FileCode :size="12" /> 输出交付物 (Output Artifacts)
                </div>
                <ul class="detail-list">
                  <li v-for="(item, i) in engine.inputOutputSummary.outputs" :key="i">{{ item }}</li>
                </ul>
              </div>
            </div>

            <!-- 协议规则与容灾 -->
            <div class="detail-protocol-box">
              <div class="detail-box-head">
                <ShieldCheck :size="12" /> 协议保障与容灾降级规则 (Protocols & Fallback)
              </div>
              <ul class="protocol-list">
                <li v-for="(proto, i) in engine.inputOutputSummary.protocols" :key="i">{{ proto }}</li>
              </ul>
            </div>

            <!-- 拓扑关联 -->
            <div class="detail-linkage-row">
              <div class="linkage-col">
                <span class="linkage-label">上游数据源 (Upstream):</span>
                <span v-for="up in engine.linkageChain.upstream" :key="up" class="linkage-node">
                  {{ up }}
                </span>
              </div>
              <div class="linkage-divider">➔</div>
              <div class="linkage-col">
                <span class="linkage-label">下游交付目标 (Downstream):</span>
                <span v-for="down in engine.linkageChain.downstream" :key="down" class="linkage-node">
                  {{ down }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 工业级微内核技能扩展规范说明卡片 -->
    <div v-if="extensionSpec" class="section-card spec-card">
      <div class="section-card-head">
        <div class="section-title-wrap">
          <div class="icon-avatar avatar-emerald">
            <FileCode :size="18" />
          </div>
          <div>
            <h3>工业级微内核技能接入与扩展规范 (Extension Protocol)</h3>
            <p class="section-desc">新平台接入（如 Wildberries/TikTok）、AI 智能体与算子接入的标准 6 步工程工作流</p>
          </div>
        </div>
        <div class="spec-version-badge">规范版本：{{ extensionSpec.version }}</div>
      </div>

      <!-- 四大核心原则 -->
      <div class="spec-principles-grid">
        <div v-for="(principle, i) in extensionSpec.principles" :key="i" class="principle-chip">
          <CheckCircle2 :size="13" class="check-icon" />
          <span>{{ principle }}</span>
        </div>
      </div>

      <!-- 6 步工作流卡片 -->
      <div class="workflow-steps-grid">
        <div
          v-for="ws in extensionSpec.workflow_steps"
          :key="ws.step"
          class="workflow-step-card"
        >
          <div class="ws-step-badge">STEP 0{{ ws.step }}</div>
          <div class="ws-title">{{ ws.title }}</div>
          <div class="ws-desc">{{ ws.desc }}</div>
        </div>
      </div>
    </div>

    <!-- 底盘底层模块清单 (可折叠展示) -->
    <div class="section-card legacy-modules-card">
      <div class="section-card-head clickable" @click="showModulesTable = !showModulesTable">
        <div class="section-title-wrap">
          <div class="icon-avatar avatar-neutral">
            <Blocks :size="18" />
          </div>
          <div>
            <h3>底层微内核注册业务模块清单 ({{ modules.length }} 个发现包)</h3>
            <p class="section-desc">modules/ 目录自动扫描（manifest.py），确定性字典序加载</p>
          </div>
        </div>
        <div class="fold-toggle">
          <span>{{ showModulesTable ? '收起清单' : '展开清单' }}</span>
          <ChevronUp v-if="showModulesTable" :size="14" />
          <ChevronDown v-else :size="14" />
        </div>
      </div>

      <div v-if="showModulesTable" class="table-responsive-wrap">
        <table class="data-table system-table">
          <thead>
            <tr>
              <th>模块 Key</th>
              <th>名称</th>
              <th>模块职责说明</th>
              <th>Worker 并发槽位</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="mod in modules" :key="mod.key">
              <td class="mono font-semibold">{{ mod.key }}</td>
              <td>{{ mod.label }}</td>
              <td>{{ mod.description }}</td>
              <td>
                <span class="worker-badge">{{ mod.worker_count }} 并发</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 卖家精灵技能配置弹窗 -->
    <div v-if="spriteDialogVisible" class="sprite-mask" @click.self="spriteDialogVisible = false">
      <div class="sprite-dialog">
        <div class="sprite-head">
          <div>
            <h3>卖家精灵技能配置</h3>
            <p class="section-desc">竞品 ASIN / 关键词 / 以图搜品；Key 加密存储，接口只返回掩码</p>
          </div>
          <button class="ghost-btn" @click="spriteDialogVisible = false">✕</button>
        </div>

        <div class="sprite-body">
          <label class="sprite-row">
            <span>启用技能</span>
            <input v-model="spriteConfig.enabled" type="checkbox" />
          </label>

          <label class="sprite-row">
            <span>接入通道</span>
            <select v-model="spriteConfig.channel">
              <option value="api">官方 API（REST）</option>
              <option value="mcp">MCP Server</option>
              <option value="csv">CSV 兜底（本地文件）</option>
            </select>
          </label>

          <template v-if="spriteConfig.channel === 'api'">
            <label class="sprite-row">
              <span>Base URL</span>
              <input v-model="spriteConfig.api.base_url" placeholder="https://api.sellersprite.com" />
            </label>
            <label class="sprite-row">
              <span>API Key</span>
              <input
                v-model="spriteConfig.api.api_key"
                type="text"
                :placeholder="spriteConfig.api.has_key ? '已配置（留空或保留掩码即不修改）' : '粘贴 API Key'"
              />
            </label>
          </template>

          <template v-else-if="spriteConfig.channel === 'mcp'">
            <label class="sprite-row">
              <span>传输方式</span>
              <select v-model="spriteConfig.mcp.transport">
                <option value="http">HTTP（远程 MCP Server）</option>
                <option value="stdio">stdio（本地进程）</option>
              </select>
            </label>
            <label v-if="spriteConfig.mcp.transport === 'http'" class="sprite-row">
              <span>服务地址</span>
              <input v-model="spriteConfig.mcp.url" placeholder="https://.../mcp" />
            </label>
            <label v-else class="sprite-row">
              <span>启动命令</span>
              <input v-model="spriteConfig.mcp.command" placeholder="npx" />
            </label>
          </template>

          <p v-else class="sprite-hint">
            CSV 通道：把竞品 CSV 放到 <code>backend/data/sellersprite/</code>，
            列名需含 <code>asin</code>；关键词 CSV 另含 <code>keyword / search_volume / competition / conversion</code>。
          </p>

          <p class="sprite-hint">
            提示：REST 的接口路径与 MCP 的工具名按官方文档在
            <code>capabilities/sellersprite/client.py</code> 内调整；Key 到位后改这一个文件即可。
          </p>
        </div>

        <div class="sprite-foot">
          <button class="ghost-btn" @click="spriteDialogVisible = false">取消</button>
          <button class="ghost-btn primary" :disabled="spriteSaving" @click="saveSpriteConfig">
            {{ spriteSaving ? '保存中…' : '保存并重新探测' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 容器 */
.capabilities-dashboard {
  padding-bottom: 40px;
}

.header-flex {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 24px;
}

.title-with-badge {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.title-with-badge h2 {
  font-size: 22px;
  font-weight: 700;
  color: var(--text-primary);
  margin: 0;
  letter-spacing: -0.02em;
}

.badge-kernel-pulse {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  background: rgba(16, 185, 129, 0.1);
  border: 1px solid rgba(16, 185, 129, 0.25);
  border-radius: var(--radius-full);
  color: #059669;
  font-size: 11px;
  font-weight: 600;
}

.pulse-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #10b981;
  box-shadow: 0 0 8px #10b981;
  animation: pulse-glow 2s infinite ease-in-out;
}

@keyframes pulse-glow {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.3); opacity: 0.6; }
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.btn-refresh {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 16px;
  font-size: 13px;
  font-weight: 500;
  border-radius: var(--radius-md);
  cursor: pointer;
  transition: all var(--transition-base);
}

.spin-anim {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* 异常提示条 */
.error-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  margin-bottom: 20px;
  border: 1px solid rgba(239, 68, 68, 0.25);
  border-radius: var(--radius-md);
  background: rgba(239, 68, 68, 0.06);
  color: #b91c1c;
  font-size: 13px;
}

/* 顶部四大指标卡片 */
.top-metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
  margin-bottom: 24px;
}

.metric-card {
  background: var(--bg-card);
  border-radius: var(--radius-lg);
  padding: 20px 22px;
  border: 1px solid var(--border-color-light);
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  position: relative;
  overflow: hidden;
  transition: all var(--transition-base);
}

.metric-card:hover {
  transform: translateY(-2px);
  border-color: rgba(var(--color-primary-rgb), 0.3);
  box-shadow: var(--shadow-md);
}

.metric-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.metric-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 3px 8px;
  border-radius: var(--radius-sm);
  letter-spacing: 0.02em;
}

.tag-indigo { background: rgba(99, 102, 241, 0.1); color: #4f46e5; }
.tag-purple { background: rgba(139, 92, 246, 0.1); color: #7c3aed; }
.tag-emerald { background: rgba(16, 185, 129, 0.1); color: #059669; }
.tag-blue { background: rgba(59, 130, 246, 0.1); color: #2563eb; }

.status-indicator-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-full);
}

.status-indicator-pill .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.pill-green { background: rgba(16, 185, 129, 0.12); color: #047857; }
.pill-green .dot { background: #10b981; }

.pill-red { background: rgba(239, 68, 68, 0.12); color: #b91c1c; }
.pill-red .dot { background: #ef4444; }

.pill-cyan { background: rgba(6, 182, 212, 0.12); color: #0e7490; }
.pill-cyan .dot { background: #06b6d4; }

.counter-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: var(--radius-full);
  background: rgba(139, 92, 246, 0.12);
  color: #6d28d9;
}

.version-tag {
  font-size: 11px;
  font-family: var(--font-mono);
  font-weight: 600;
  padding: 2px 8px;
  background: var(--bg-secondary);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
}

.metric-main-value {
  font-size: 18px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 4px;
}

.metric-sub-text {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
  margin-bottom: 12px;
}

.metric-footer-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: auto;
}

.tiny-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: var(--radius-sm);
}

.chip-ok { background: rgba(16, 185, 129, 0.08); color: #059669; }
.chip-fail { background: rgba(239, 68, 68, 0.08); color: #dc2626; }
.chip-neutral { background: var(--bg-secondary); color: var(--text-secondary); }
.chip-emerald { background: rgba(5, 150, 105, 0.08); color: #047857; }

/* 通用大区块卡片 */
.section-card {
  background: var(--bg-card);
  border-radius: var(--radius-lg);
  border: 1px solid var(--border-color-light);
  box-shadow: var(--shadow-sm);
  padding: 24px;
  margin-bottom: 24px;
}

.section-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 20px;
}

.section-card-head.clickable {
  cursor: pointer;
  user-select: none;
  margin-bottom: 0;
}

.section-title-wrap {
  display: flex;
  align-items: center;
  gap: 12px;
}

.icon-avatar {
  width: 36px;
  height: 36px;
  border-radius: var(--radius-md);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.avatar-indigo { background: rgba(99, 102, 241, 0.12); color: var(--color-primary); }
.avatar-purple { background: rgba(139, 92, 246, 0.12); color: #7c3aed; }
.avatar-emerald { background: rgba(16, 185, 129, 0.12); color: #059669; }
.avatar-neutral { background: var(--bg-secondary); color: var(--text-secondary); }

.section-title-wrap h3 {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-primary);
  margin: 0 0 2px 0;
}

.section-desc {
  font-size: 12px;
  color: var(--text-tertiary);
  margin: 0;
}

.topology-hint {
  font-size: 12px;
  color: var(--text-tertiary);
}

/* 拓扑流水线 */
.topology-pipeline {
  display: flex;
  align-items: stretch;
  gap: 12px;
  overflow-x: auto;
  padding-bottom: 12px;
  margin-bottom: 16px;
}

.stage-block {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1;
  min-width: 200px;
}

.stage-step-chip {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  font-size: 10px;
  font-family: var(--font-mono);
  font-weight: 700;
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.stage-card {
  flex: 1;
  background: var(--bg-secondary);
  border: 1px solid var(--border-color-light);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.stage-card-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.stage-card-desc {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.4;
}

.stage-engines-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}

.stage-engine-badge {
  font-size: 10px;
  font-family: var(--font-mono);
  font-weight: 600;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: var(--radius-sm);
  padding: 2px 6px;
  color: var(--color-primary-dark);
  cursor: pointer;
  transition: all var(--transition-base);
}

.stage-engine-badge:hover,
.stage-engine-badge.highlighted-badge {
  background: var(--color-primary);
  color: #fff;
  border-color: var(--color-primary);
  box-shadow: 0 0 10px rgba(99, 102, 241, 0.4);
}

.stage-arrow {
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
}

.topology-dataflow-bar {
  background: rgba(99, 102, 241, 0.04);
  border: 1px dashed rgba(99, 102, 241, 0.2);
  border-radius: var(--radius-md);
  padding: 10px 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.dataflow-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-primary-dark);
}

.dataflow-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.df-tag {
  font-size: 11px;
  padding: 2px 7px;
  background: #fff;
  border: 1px solid rgba(99, 102, 241, 0.2);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
  font-weight: 500;
}

.df-arrow {
  font-size: 11px;
  color: var(--color-primary-light);
}

/* 引擎筛选 Tab 与控制 */
.engine-controls {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.category-tabs {
  display: flex;
  gap: 6px;
  background: var(--bg-secondary);
  padding: 3px;
  border-radius: var(--radius-md);
  flex-wrap: wrap;
}

.cat-tab-btn {
  border: none;
  background: transparent;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  cursor: pointer;
  transition: all var(--transition-base);
}

.cat-tab-btn.active {
  background: #fff;
  color: var(--color-primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.expand-all-btns {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.btn-text-action {
  border: none;
  background: none;
  color: var(--color-primary);
  cursor: pointer;
  font-size: 12px;
  padding: 0;
}

.btn-text-action:hover {
  text-decoration: underline;
}

.sep {
  color: var(--border-color);
}

/* 引擎卡片网格 */
.engine-cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 18px;
}

.engine-card {
  background: #fff;
  border: 1px solid var(--border-color-light);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  box-shadow: var(--shadow-xs);
  transition: all var(--transition-base);
}

.engine-card:hover {
  border-color: rgba(99, 102, 241, 0.3);
  box-shadow: var(--shadow-md);
}

.engine-card.card-highlight {
  border-color: var(--color-primary);
  box-shadow: 0 0 16px rgba(99, 102, 241, 0.25);
}

.engine-card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.engine-meta-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.engine-key-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: var(--radius-sm);
  background: var(--bg-secondary);
  color: var(--text-primary);
  border: 1px solid var(--border-color);
}

.engine-category-tag {
  font-size: 11px;
  font-weight: 600;
  color: #4f46e5;
  background: rgba(99, 102, 241, 0.08);
  padding: 2px 6px;
  border-radius: var(--radius-sm);
}

.engine-status-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: var(--radius-full);
}

.status-pulse-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.status-running {
  background: rgba(16, 185, 129, 0.1);
  color: #059669;
}
.status-running .status-pulse-dot {
  background: #10b981;
  box-shadow: 0 0 6px #10b981;
}

/* 有可验证证据：绿色实心表示已确认 */
.status-verified {
  background: rgba(16, 185, 129, 0.1);
  color: #059669;
}
.status-verified .status-pulse-dot {
  background: #10b981;
  box-shadow: 0 0 6px #10b981;
}

/* 未实现：灰色且不发光，明确区别于「运行中」 */
.status-not_implemented {
  background: rgba(148, 163, 184, 0.16);
  color: #64748b;
}
.status-not_implemented .status-pulse-dot {
  background: #94a3b8;
}

.status-daemon {
  background: rgba(6, 182, 212, 0.1);
  color: #0891b2;
}
.status-daemon .status-pulse-dot {
  background: #06b6d4;
  box-shadow: 0 0 6px #06b6d4;
}

.status-ready {
  background: rgba(99, 102, 241, 0.1);
  color: #4f46e5;
}
.status-ready .status-pulse-dot {
  background: #6366f1;
}

.engine-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.engine-name {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
}

.engine-desc {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
  margin: 0;
}

/* 状态判定依据：低调但可读，让「已验证」这个结论可被用户核对 */
.engine-evidence {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--text-tertiary, #94a3b8);
  line-height: 1.4;
  margin: 6px 0 0;
}

.engine-features-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.feature-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 10px;
  font-weight: 600;
  padding: 2px 6px;
  background: var(--bg-secondary);
  border: 1px solid var(--border-color-light);
  border-radius: var(--radius-sm);
  color: var(--text-secondary);
}

.engine-channels-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid var(--border-color-lighter);
}

.channels-list {
  display: flex;
  align-items: center;
  gap: 5px;
}

.channels-title {
  font-size: 11px;
  color: var(--text-tertiary);
}

.channel-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: var(--radius-sm);
}

.channel-api { background: rgba(59, 130, 246, 0.1); color: #2563eb; }
.channel-web { background: rgba(16, 185, 129, 0.1); color: #059669; }
.channel-worker { background: rgba(139, 92, 246, 0.1); color: #7c3aed; }
.channel-background { background: rgba(245, 158, 11, 0.1); color: #d97706; }

.engine-metrics-list {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.metric-pill {
  font-size: 10px;
  font-family: var(--font-mono);
  background: rgba(99, 102, 241, 0.06);
  color: var(--color-primary-dark);
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  font-weight: 600;
}

.engine-expand-toggle {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-primary);
  background: var(--bg-secondary);
  padding: 6px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  user-select: none;
  transition: all var(--transition-base);
}

.engine-expand-toggle:hover {
  background: rgba(99, 102, 241, 0.1);
}

/* 详情折叠面板 */
.engine-detail-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px dashed var(--border-color);
}

.detail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.detail-box {
  background: var(--bg-secondary);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
}

.detail-box-head {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 700;
  color: var(--text-primary);
  margin-bottom: 6px;
}

.detail-list {
  margin: 0;
  padding-left: 16px;
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.detail-protocol-box {
  background: rgba(16, 185, 129, 0.04);
  border: 1px solid rgba(16, 185, 129, 0.15);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
}

.protocol-list {
  margin: 0;
  padding-left: 16px;
  font-size: 11px;
  color: #065f46;
  line-height: 1.5;
}

.detail-linkage-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  background: var(--bg-secondary);
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  flex-wrap: wrap;
}

.linkage-col {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.linkage-label {
  color: var(--text-tertiary);
  font-weight: 500;
}

.linkage-node {
  background: #fff;
  border: 1px solid var(--border-color);
  padding: 1px 5px;
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  color: var(--color-primary-dark);
}

.linkage-divider {
  color: var(--color-primary-light);
  font-weight: 700;
}

/* 规范说明卡片 */
.spec-version-badge {
  font-size: 11px;
  font-family: var(--font-mono);
  font-weight: 600;
  padding: 3px 8px;
  background: rgba(16, 185, 129, 0.1);
  color: #059669;
  border-radius: var(--radius-sm);
}

.spec-principles-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 10px;
  margin-bottom: 20px;
}

.principle-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
  background: var(--bg-secondary);
  padding: 8px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-color-light);
}

.check-icon {
  color: #10b981;
  flex-shrink: 0;
}

.workflow-steps-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 12px;
}

.workflow-step-card {
  background: var(--bg-secondary);
  border: 1px solid var(--border-color-light);
  border-radius: var(--radius-md);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ws-step-badge {
  font-size: 10px;
  font-family: var(--font-mono);
  font-weight: 800;
  color: var(--color-primary);
  letter-spacing: 0.05em;
}

.ws-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.ws-desc {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.5;
}

/* 底层模块表 */
.fold-toggle {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--color-primary);
  font-weight: 600;
}

.table-responsive-wrap {
  margin-top: 16px;
  overflow-x: auto;
}

.system-table {
  width: 100%;
}

.system-table .mono {
  font-family: var(--font-mono);
}

.worker-badge {
  display: inline-block;
  padding: 2px 8px;
  background: var(--bg-secondary);
  border: 1px solid var(--border-color);
  border-radius: var(--radius-sm);
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--text-secondary);
}

@media (max-width: 768px) {
  .engine-cards-grid {
    grid-template-columns: 1fr;
  }
  .detail-grid {
    grid-template-columns: 1fr;
  }
}

/* ---------- 能力层（技能）卡片 ---------- */
.capability-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 12px;
  padding: 14px 18px 18px;
}
.capability-item {
  border: 1px solid var(--border, #e6eaf0);
  border-radius: 10px;
  padding: 12px 14px;
  background: var(--surface, #fff);
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.cap-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.cap-name { font-weight: 600; font-size: 13.5px; }
.cap-state {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.state-ok { background: #e7f7ec; color: #12a150; }
.state-warn { background: #fff5e6; color: #d98300; }
.state-idle { background: #f1f3f7; color: #7b8494; }
.state-err { background: #fdecec; color: #e5484d; }
.cap-desc { font-size: 12px; color: #5b6472; line-height: 1.5; }
.cap-detail { font-size: 11.5px; color: #98a1b0; }
.cap-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px dashed var(--border, #e6eaf0);
}
.capability-empty { padding: 18px; color: #98a1b0; font-size: 12.5px; }
.ghost-btn.tiny { font-size: 11.5px; padding: 2px 8px; }

/* ---------- 卖家精灵配置弹窗 ---------- */
.sprite-mask {
  position: fixed;
  inset: 0;
  background: rgba(20, 30, 50, 0.35);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 60;
}
.sprite-dialog {
  width: 560px;
  max-width: 92vw;
  max-height: 86vh;
  overflow: auto;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 18px 50px rgba(20, 30, 50, 0.25);
}
.sprite-head,
.sprite-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
}
.sprite-head { border-bottom: 1px solid var(--border, #e6eaf0); }
.sprite-foot { border-top: 1px solid var(--border, #e6eaf0); justify-content: flex-end; }
.sprite-head h3 { font-size: 15px; margin: 0 0 2px; }
.sprite-body { padding: 14px 18px; display: flex; flex-direction: column; gap: 10px; }
.sprite-row {
  display: grid;
  grid-template-columns: 110px 1fr;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
}
.sprite-row > span { color: #5b6472; }
.sprite-row input[type='text'],
.sprite-row input:not([type]),
.sprite-row select {
  height: 32px;
  border: 1px solid var(--border, #e6eaf0);
  border-radius: 6px;
  padding: 0 10px;
  font-size: 12.5px;
  width: 100%;
}
.sprite-row input[type='checkbox'] { width: 16px; height: 16px; justify-self: start; }
.sprite-hint { font-size: 11.5px; color: #98a1b0; line-height: 1.6; margin: 0; }
.sprite-hint code {
  background: #f4f6f9;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 11px;
}
.ghost-btn.primary {
  background: var(--brand, #2f6bff);
  border-color: var(--brand, #2f6bff);
  color: #fff;
}
</style>
