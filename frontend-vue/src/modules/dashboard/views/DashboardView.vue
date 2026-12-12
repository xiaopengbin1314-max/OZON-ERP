<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, BadgeCheck, Box, Calculator, CircleAlert, Clock3, PackagePlus, ScanLine, Send, Store } from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import { http } from '@/shared/api/http'

const router = useRouter()
interface Metric { key: string; label: string; value: number; hint: string; icon: string; tone: string }
interface Activity { name: string; type: string; status: string; statusText: string; time: string; icon: string }
interface Status { key: string; label: string; status: string; text: string }
interface Notice { id: number; title: string; content: string; type: string; isNew: boolean; createdAt: string }

const metrics = ref<Metric[]>([])
const activities = ref<Activity[]>([])
const statuses = ref<Status[]>([])
const notices = ref<Notice[]>([])
const loading = ref(true)
const error = ref('')

// 后端返回的 icon 名（见 erp/modules/dashboard/router.py）到 lucide 组件的映射
const ICONS: Record<string, any> = {
  'package-plus': PackagePlus,
  package: PackagePlus,
  'clock-3': Clock3,
  clock: Clock3,
  'badge-check': BadgeCheck,
  'check-circle': BadgeCheck,
  'circle-alert': CircleAlert,
}
const STATUS_ICONS: Record<string, any> = {
  server: ScanLine,
  ai: PackagePlus,
  database: Box,
  collector: ScanLine,
}
// 指标卡配色：与老版 home.js 的四色语义一致
const METRIC_TONES: Record<string, string> = {
  todayCollected: 'blue',
  pendingPublish: 'amber',
  published: 'green',
  failedPublish: 'red',
}

const health = computed(() => {
  const list = statuses.value
  if (list.some((s) => s.status === 'error')) return { cls: 'is-error', text: '存在异常' }
  if (list.some((s) => s.status === 'warning')) return { cls: 'is-warning', text: '部分受限' }
  return { cls: 'is-ok', text: '运行正常' }
})

function metricHint(metric: Metric, index: number): string {
  if (metric.hint) return metric.hint
  return ['新进入采集箱', '等待完善与发布', 'Ozon 店铺在售', '需要立即处理'][index] || ''
}

function metricTarget(key: string): string {
  if (key === 'published') return '/online-products'
  if (key === 'failedPublish') return '/publish'
  return '/collect'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [stats, noticeList] = await Promise.all([
      http.get('/api/dashboard/stats'),
      http.get('/api/notices', { params: { page: 1, pageSize: 5 } }).catch(() => null),
    ])
    metrics.value = stats.data.metrics || []
    activities.value = stats.data.activities || []
    statuses.value = stats.data.systemStatus || []
    notices.value = (noticeList?.data?.list || []).slice(0, 5)
  } catch (e) {
    // 老版失败时指标显示 -- 并给出明确提示（home.js:_renderDashboardError）
    error.value = (e as Error).message || '请检查 ERP 后端服务'
    statuses.value = []
  } finally {
    loading.value = false
  }
}

function go(path: string) { router.push(path) }
function formatNumber(value: number) { return Number(value || 0).toLocaleString('zh-CN') }
function noticeTime(value: string) { return value ? value.slice(5, 16) : '' }

onMounted(load)
</script>

<template>
 <div class="workbench-shell">
  <header class="workbench-heading">
    <div><div class="workbench-eyebrow"><span class="workbench-live-dot"></span>Ozon 运营中心</div><h1>工作台</h1><p>集中查看采集、刊登和店铺运行情况</p></div>
    <div class="workbench-heading-actions"><button class="workbench-btn workbench-btn-secondary" @click="go('/pricing')"><Calculator :size="15"/>定价计算</button><button class="workbench-btn workbench-btn-primary" @click="go('/collect')"><PackagePlus :size="15"/>采集商品</button></div>
  </header>

  <div v-if="error" class="workbench-error-banner"><CircleAlert :size="16"/><span>数据加载失败：{{ error }}</span><button class="workbench-text-btn" @click="load">重试</button></div>

  <section class="workbench-metrics">
    <button v-for="(m, i) in metrics" :key="m.key" class="workbench-metric" :class="`workbench-metric-${METRIC_TONES[m.key] || 'blue'}`" @click="go(metricTarget(m.key))">
      <span class="workbench-metric-icon"><component :is="ICONS[m.icon] || Box" :size="18"/></span>
      <span class="workbench-metric-copy"><span class="workbench-metric-label">{{ m.label }}</span><strong>{{ formatNumber(m.value) }}</strong><small>{{ metricHint(m, i) }}</small></span>
      <ArrowRight class="workbench-metric-arrow" :size="16"/>
    </button>
    <template v-if="!metrics.length && !loading">
      <button v-for="i in 4" :key="`sk-${i}`" class="workbench-metric workbench-metric-blue workbench-skeleton" @click="go('/collect')">
        <span class="workbench-metric-icon"><Box :size="18"/></span>
        <span class="workbench-metric-copy"><span class="workbench-metric-label">--</span><strong>--</strong><small>{{ error ? '数据加载失败' : '加载中...' }}</small></span>
      </button>
    </template>
  </section>

  <div class="workbench-grid">
    <div class="workbench-main-column">
      <section class="workbench-panel workbench-flow-panel">
        <div class="workbench-panel-header"><div><h2>刊登流程</h2><p>从采集到 Ozon 在线商品的完整路径</p></div><button class="workbench-text-btn" @click="go('/publish')">查看记录 <ArrowRight :size="14"/></button></div>
        <div class="workbench-flow">
          <button class="workbench-flow-step" @click="go('/collect')"><span class="workbench-flow-index">01</span><span class="workbench-flow-icon flow-blue"><ScanLine/></span><span><strong>商品采集</strong><small>扩展插件与手动录入</small></span></button>
          <span class="workbench-flow-connector"><ArrowRight/></span>
          <button class="workbench-flow-step" @click="go('/collect')"><span class="workbench-flow-index">02</span><span class="workbench-flow-icon flow-amber"><Box/></span><span><strong>信息校验</strong><small>类目、属性、SKU 与定价</small></span></button>
          <span class="workbench-flow-connector"><ArrowRight/></span>
          <button class="workbench-flow-step" @click="go('/publish')"><span class="workbench-flow-index">03</span><span class="workbench-flow-icon flow-violet"><Send/></span><span><strong>提交 Ozon</strong><small>追踪 API 任务与异常</small></span></button>
          <span class="workbench-flow-connector"><ArrowRight/></span>
          <button class="workbench-flow-step" @click="go('/online-products')"><span class="workbench-flow-index">04</span><span class="workbench-flow-icon flow-green"><Store/></span><span><strong>在线商品</strong><small>价格、库存与状态同步</small></span></button>
        </div>
      </section>

      <section class="workbench-panel">
        <div class="workbench-panel-header"><div><h2>最近任务</h2><p>最新采集与上架状态</p></div><button class="workbench-text-btn" @click="go('/collect')">全部商品 <ArrowRight :size="14"/></button></div>
        <div class="workbench-activity-list">
          <div v-if="loading" class="workbench-empty">加载中...</div>
          <div v-else-if="error" class="workbench-empty"><CircleAlert/><strong>数据加载失败</strong><span>请检查 ERP 后端服务</span></div>
          <div v-else-if="!activities.length" class="workbench-empty"><Box/><strong>暂无任务</strong><span>新采集或发布的商品会出现在这里</span></div>
          <template v-else>
            <button v-for="a in activities" :key="a.name + a.time" class="workbench-activity" @click="go(a.type === 'publish' ? '/publish' : '/collect')">
              <span class="workbench-activity-icon" :class="`is-${a.status}`"><component :is="ICONS[a.icon] || Box" :size="16"/></span>
              <span class="workbench-activity-main"><strong>{{ a.name }}</strong><small>{{ a.type === 'publish' ? '刊登任务' : '商品采集' }} · {{ a.time }}</small></span>
              <span class="workbench-activity-status" :class="`is-${a.status}`">{{ a.statusText }}</span>
              <ArrowRight :size="14"/>
            </button>
          </template>
        </div>
      </section>
    </div>

    <aside class="workbench-side-column">
      <section class="workbench-panel">
        <div class="workbench-panel-header workbench-panel-header-compact"><div><h2>系统状态</h2><p>服务连接健康度</p></div><span class="workbench-health" :class="health.cls"><span></span>{{ health.text }}</span></div>
        <div class="workbench-status-list">
          <div v-if="error" class="workbench-status-row"><span>服务状态</span><strong class="is-error"><span></span>无法获取服务状态</strong></div>
          <div v-for="s in statuses" v-else :key="s.key" class="workbench-status-row">
            <span class="workbench-status-label"><component :is="STATUS_ICONS[s.key] || ScanLine" :size="15"/>{{ s.label }}</span>
            <strong :class="`is-${s.status}`"><span></span>{{ s.text }}</strong>
          </div>
        </div>
      </section>

      <section class="workbench-panel">
        <div class="workbench-panel-header workbench-panel-header-compact"><div><h2>快捷操作</h2><p>常用运营入口</p></div></div>
        <div class="workbench-quick-grid">
          <button @click="go('/collect')"><Box/><span>采集箱</span></button>
          <button @click="go('/publish')"><Send/><span>上架记录</span></button>
          <button @click="go('/online-products')"><BadgeCheck/><span>在线商品</span></button>
          <button @click="go('/stores')"><Store/><span>店铺管理</span></button>
        </div>
      </section>

      <section class="workbench-panel workbench-notice-panel">
        <div class="notice-panel">
          <div class="notice-header">
            <h3>通知公告</h3>
            <span class="notice-count">{{ notices.length }} 条</span>
          </div>
          <div class="notice-list">
            <div v-if="!notices.length" class="notice-empty">暂无公告</div>
            <template v-else>
              <div v-for="n in notices" :key="n.id" class="notice-item">
                <span v-if="n.isNew" class="notice-tag">新</span>
                <span class="notice-title">{{ n.title }}</span>
                <span class="notice-time">{{ noticeTime(n.createdAt) }}</span>
              </div>
            </template>
          </div>
          <button class="notice-view-all" @click="go('/system')">查看全部 →</button>
        </div>
      </section>
    </aside>
  </div>
 </div>
</template>
