<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, ChevronDown, Database, Eye, Film, ImagePlus, ListTree, Pencil, Plus, RefreshCw, Search, TextCursorInput, Trash2, Zap } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'
import ModelCatalogDialog, { type CatalogImportResult } from '../components/ModelCatalogDialog.vue'

const PURPOSE_META = {
  text: { label: '文本', icon: TextCursorInput, hint: '标题、文案、属性补全' },
  vision: { label: '读图', icon: Eye, hint: '视觉模型 · 分析商品图片' },
  image: { label: '生图', icon: ImagePlus, hint: '生成图片、补图' },
  video: { label: '视频', icon: Film, hint: '模型配置 · 商品幻灯片用本地合成' },
} as const

const API_PROTOCOLS = { auto: '自动', chat_completions: 'Chat Completions', responses: 'OpenAI Responses API' } as const
type ApiProtocol = keyof typeof API_PROTOCOLS

type Purpose = keyof typeof PURPOSE_META
type Binding = 'assigned' | 'inherited' | 'none'
const PURPOSES = Object.keys(PURPOSE_META) as Purpose[]

interface Provider { name: string; base_url: string; model: string; enabled: boolean; description: string; has_key: boolean; capabilities?: Purpose[]; api_protocol?: ApiProtocol }
interface PurposeInfo { provider: string; resolved_provider: string; name: string; model: string; has_key: boolean; enabled: boolean; configured?: boolean }
interface Config { active_provider: string; purposes?: Partial<Record<Purpose, PurposeInfo>>; providers: Record<string, Provider> }
interface ConfigWrite { config?: Config }
interface CategorySync {
  is_syncing: boolean; needs_sync: boolean; reason: string
  last_success: string | null; last_sync: string | null
  category_count: number; l1_count: number; l2_count: number; l3_count: number
  sync_interval_days: number
}
interface AttrSync {
  is_syncing: boolean; attr_count: number; synced_type_count: number
  dict_value_count: number; progress: { done: number; total: number } | null
}

const BUILTIN = ['deepseek', 'qwen', 'openai', 'custom']
// 老版 model.js:12-17 的提供商图标
const PROVIDER_ICONS: Record<string, string> = { deepseek: '🔍', qwen: '🧠', openai: '⚡', custom: '⚙️' }

const config = ref<Config | null>(null)
const loading = ref(true)
const error = ref('')
const testing = ref('')
const busy = ref(false)
const query = ref('')
const filter = ref<'all' | 'used' | 'unused' | Purpose>('all')
let configRead = 0

// ===== 编辑弹窗（老版 showEditProviderDialog）=====
const showCatalog = ref(false)
const showEditor = ref(false)
const editorKey = ref('')
const isNewProvider = ref(false)
const saving = ref(false)
const showApiKey = ref(false)
const form = reactive({ key: '', name: '', api_key: '', base_url: '', model: '', description: '', enabled: true, api_protocol: 'auto' as ApiProtocol, capabilities: [] as Purpose[] })

// ===== 类目库 / 属性库同步状态 =====
const catSync = ref<CategorySync | null>(null)
const attrSync = ref<AttrSync | null>(null)
const catSyncing = ref(false)
const attrSyncing = ref(false)

function isActive(key: string) { return config.value?.active_provider === key }
function providerIcon(key: string) { return PROVIDER_ICONS[key] || '🤖' }
function isBuiltin(key: string) { return BUILTIN.includes(key) }
function activeName() {
  if (!config.value) return ''
  return config.value.providers[config.value.active_provider]?.name || config.value.active_provider
}
const purposes = computed(() => config.value?.purposes || {})

function binding(key: string, purpose: Purpose): Binding {
  const current = purposes.value[purpose]
  if (!current || current.provider === 'off') return 'none'
  if (current.provider === 'default') return current.resolved_provider === key ? 'inherited' : 'none'
  return current.provider === key ? 'assigned' : 'none'
}

function configured(provider?: Provider) {
  return Boolean(provider?.enabled && provider.has_key && provider.base_url && provider.model)
}

function purposeIssue(purpose: Purpose) {
  const current = purposes.value[purpose]
  if (!current || current.provider === 'off') return ''
  if (!current.enabled) return '模型已禁用'
  if (!current.has_key) return '缺少 API Key'
  if (current.configured === false || !current.model) return '配置未填完整'
  return ''
}

const models = computed(() => Object.entries(config.value?.providers || {}).map(([key, provider]) => ({
  key, provider, used: isActive(key) || PURPOSES.some((slot) => binding(key, slot) !== 'none'),
})).sort((a, b) => Number(b.used) - Number(a.used) || Number(configured(b.provider)) - Number(configured(a.provider))))
const visibleModels = computed(() => {
  const words = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const type = filter.value
  return models.value.filter(({ key, provider: p, used }) => {
    if (type === 'used' && !used || type === 'unused' && used) return false
    if (type !== 'all' && type !== 'used' && type !== 'unused' && !p.capabilities?.includes(type)) return false
    const haystack = [key, p.name, p.model, p.base_url, p.description].join(' ').toLowerCase()
    return words.every((word) => haystack.includes(word))
  })
})

async function acceptWrite(data: ConfigWrite) {
  if (!data.config) { await load(); return }
  configRead++ // Ignore any older GET still in flight.
  config.value = data.config
  loading.value = false
  error.value = ''
}

async function activateForPurpose(key: string, purpose: Purpose) {
  if (busy.value || saving.value || binding(key, purpose) === 'assigned') return
  const provider = config.value?.providers[key]
  if (key !== 'off' && key !== 'default' && !configured(provider)) { toast('请先启用模型并补全连接配置', 'error'); return }
  busy.value = true
  try {
    const { data } = await http.put<ConfigWrite>('/api/ai/models/active', { provider: key, purpose })
    await acceptWrite(data)
    const label = PURPOSE_META[purpose].label
    toast(key === 'off' ? '已关闭读图' : key === 'default' ? `${label}已改为跟随全局默认` : `${label}已指定为「${provider?.name || key}」`, 'success')
  } catch (e) { toast((e as Error).message, 'error') }
  finally { busy.value = false }
}

async function load() {
  const request = ++configRead
  loading.value = true
  error.value = ''
  try {
    const { data } = await http.get<Config>('/api/ai/models', { headers: { 'Cache-Control': 'no-cache' } })
    if (request === configRead) config.value = data
  } catch (e) {
    if (request === configRead) error.value = (e as Error).message
  } finally {
    if (request === configRead) loading.value = false
  }
}

async function loadCatSync() {
  try { catSync.value = await http.get<CategorySync>('/api/categories/sync/status').then((r) => r.data) }
  catch { catSync.value = null }
}

async function loadAttrSync() {
  try { attrSync.value = await http.get<AttrSync>('/api/categories/attributes/sync/status').then((r) => r.data) }
  catch { attrSync.value = null }
}

function openEditor(key = '') {
  if (key && config.value) {
    const p = config.value.providers[key]
    isNewProvider.value = false
    editorKey.value = key
    Object.assign(form, {
      key,
      name: p?.name || key,
      api_key: '',
      base_url: p?.base_url || '',
      model: p?.model || '',
      description: p?.description || '',
      enabled: p?.enabled ?? true,
      api_protocol: p?.api_protocol || 'auto',
      capabilities: [...(p?.capabilities || [])],
    })
  } else {
    isNewProvider.value = true
    editorKey.value = ''
    Object.assign(form, { key: '', name: '', api_key: '', base_url: '', model: '', description: '', enabled: true, api_protocol: 'auto', capabilities: [] })
  }
  showApiKey.value = false
  showEditor.value = true
}

function openManualEditor(baseUrl: string, apiKey: string) {
  showCatalog.value = false
  openEditor()
  form.base_url = baseUrl
  form.api_key = apiKey
}

async function finishCatalogImport(result: CatalogImportResult) {
  showCatalog.value = false
  query.value = ''
  filter.value = 'all'
  toast(`已添加 ${result.added} 个模型${result.skipped ? `，跳过 ${result.skipped} 个已添加模型` : ''}`, result.added ? 'success' : 'info')
  await load()
}

async function saveProvider(): Promise<boolean> {
  if (busy.value || saving.value) return false
  const key = isNewProvider.value ? form.key.trim() : editorKey.value
  if (!key) { toast('请填写提供商标识', 'error'); return false }
  if (isNewProvider.value && !/^[a-z0-9_-]+$/.test(key)) {
    toast('标识只能包含小写字母、数字、下划线和短横线', 'error')
    return false
  }
  if (!form.base_url.trim()) { toast('请填写 Base URL', 'error'); return false }
  if (!form.model.trim()) { toast('请填写模型名称', 'error'); return false }
  if (isNewProvider.value && !form.api_key.trim()) { toast('请填写 API Key', 'error'); return false }

  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      name: form.name.trim() || key,
      base_url: form.base_url.trim(),
      model: form.model.trim(),
      description: form.description.trim(),
      enabled: form.enabled,
      api_protocol: form.api_protocol,
      capabilities: form.capabilities,
    }
    // 留空表示不修改已存密钥（与老版语义一致）
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    const { data } = await http.put<ConfigWrite>(`/api/ai/models/${encodeURIComponent(key)}`, payload)
    await acceptWrite(data)
    toast('模型配置已保存', 'success')
    showEditor.value = false
    form.api_key = ''
    return true
  } catch (e) { toast((e as Error).message, 'error'); return false }
  finally { saving.value = false }
}

async function saveAndTest() {
  const key = isNewProvider.value ? form.key.trim() : editorKey.value
  const ok = await saveProvider()
  if (ok && key) await test(key)
}

async function test(key: string) {
  const provider = config.value?.providers[key]
  if (!provider?.has_key) {
    toast('请先配置 API Key', 'error')
    openEditor(key)
    return
  }
  testing.value = key
  try {
    const r = await http.post('/api/ai/models/test', { provider: key })
    toast(r.data.message || '连接成功', 'success')
  } catch (e) { toast((e as Error).message, 'error') }
  finally { testing.value = '' }
}

async function activate(key: string) {
  if (busy.value || saving.value) return
  const provider = config.value?.providers[key]
  if (!configured(provider)) { toast('请先启用模型并补全连接配置', 'error'); return }
  busy.value = true
  try {
    const { data } = await http.put<ConfigWrite>('/api/ai/models/active', { provider: key })
    await acceptWrite(data)
    toast(`已将「${provider?.name || key}」设为全局默认`, 'success')
  } catch (e) { toast((e as Error).message, 'error') }
  finally { busy.value = false }
}

async function removeProvider(key: string) {
  if (busy.value || saving.value || !window.confirm(`确定删除模型「${config.value?.providers[key]?.name || key}」？如果它已指定用途，对应用途会恢复为跟随默认，读图会关闭。`)) return
  busy.value = true
  try {
    const { data } = await http.delete<ConfigWrite>(`/api/ai/models/${encodeURIComponent(key)}`)
    await acceptWrite(data)
    toast('模型已删除', 'success')
  } catch (e) { toast((e as Error).message, 'error') }
  finally { busy.value = false }
}

async function syncCategory(force: boolean) {
  catSyncing.value = true
  try {
    const r = await http.post<{ started: boolean; message?: string }>('/api/categories/sync', { force })
    toast(r.data.message || (r.data.started ? '类目同步已启动' : '无需同步'), r.data.started ? 'success' : 'info')
    await loadCatSync()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { catSyncing.value = false }
}

async function syncAttributes() {
  attrSyncing.value = true
  try {
    const r = await http.post<{ started: boolean; message?: string }>('/api/categories/attributes/sync')
    toast(r.data.message || (r.data.started ? '属性同步已启动' : '无需同步'), r.data.started ? 'success' : 'info')
    await loadAttrSync()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { attrSyncing.value = false }
}

onMounted(async () => {
  await load()
  await Promise.all([loadCatSync(), loadAttrSync()])
})
</script>

<template>
 <div class="model-management">
  <header class="model-page-header">
    <div>
      <h2 class="model-page-title">模型管理</h2>
      <p class="model-page-desc">为不同业务指定模型，集中管理端点、模型和能力标签。</p>
    </div>
    <div class="model-header-actions">
      <button class="btn btn-primary btn-sm" :disabled="busy || saving" @click="showCatalog = true"><Plus :size="14" /> 添加模型</button>
      <button class="btn btn-sm btn-ghost" :disabled="loading || busy || saving" data-action="refresh-models" @click="load"><RefreshCw :size="14" /> {{ loading ? '读取配置中…' : '刷新配置' }}</button>
    </div>
  </header>

  <div v-if="error" class="model-load-error" role="alert">
    <span>{{ config ? '刷新失败，仍显示上一次读取的配置。' : '模型配置读取失败。' }} {{ error }}</span>
    <button class="btn btn-sm btn-ghost" :disabled="loading || busy" @click="load">重试</button>
  </div>
  <div v-if="!config && loading" class="model-loading-placeholder" role="status">正在加载模型配置…</div>

  <template v-if="config">
    <section class="model-routing" aria-labelledby="model-routing-title">
      <div class="model-section-head">
        <div>
          <h3 id="model-routing-title">当前用途</h3>
          <p>每项用途指定一个模型；同一个模型可以承担多项用途。</p>
        </div>
        <span class="model-default" :title="activeName()">全局默认 <b>{{ activeName() || '未配置' }}</b></span>
      </div>
      <div class="model-routing-grid">
        <article v-for="slot in PURPOSES" :key="slot" class="model-route" :data-slot="slot" :data-mode="purposes[slot]?.provider === 'off' ? 'off' : purposes[slot]?.provider === 'default' ? 'inherited' : purposes[slot] ? 'assigned' : 'unknown'">
          <div class="model-route-head">
            <span class="model-route-title"><component :is="PURPOSE_META[slot].icon" :size="15" /> {{ PURPOSE_META[slot].label }}模型</span>
            <span class="model-route-mode">{{ !purposes[slot] ? '未读取' : purposes[slot]?.provider === 'off' ? '未启用' : purposes[slot]?.provider === 'default' ? '跟随默认' : '已指定' }}</span>
          </div>
          <strong class="model-route-name" :title="purposes[slot]?.name || ''">{{ purposes[slot]?.name || '未指定模型' }}</strong>
          <span v-if="purposes[slot]?.model && purposes[slot]?.name !== purposes[slot]?.model" class="model-route-id" :title="purposes[slot]?.model">{{ purposes[slot]?.model }}</span>
          <p class="model-route-hint">{{ PURPOSE_META[slot].hint }}</p>
          <div v-if="purposeIssue(slot) || (purposes[slot] && !['off', 'default'].includes(purposes[slot]!.provider))" class="model-route-footer">
            <span v-if="purposeIssue(slot)" class="model-route-warning">{{ purposeIssue(slot) }}</span>
            <button v-if="purposes[slot] && !['off', 'default'].includes(purposes[slot]!.provider)" type="button" class="model-route-reset" :disabled="busy || saving" @click="activateForPurpose(slot === 'vision' ? 'off' : 'default', slot)">{{ slot === 'vision' ? '关闭读图' : '改为跟随默认' }}</button>
          </div>
        </article>
      </div>
    </section>

    <section class="model-cards-grid" aria-labelledby="model-list-title">
      <div class="model-section-head model-list-tools">
        <div>
          <h3 id="model-list-title">模型列表 <small>{{ visibleModels.length }} / {{ models.length }}</small></h3>
          <p>点「分配为」切换实际用途；点「编辑」可独立标记模型能力。</p>
        </div>
        <div class="model-filters">
          <label class="model-search"><Search :size="16" /><input v-model="query" type="search" aria-label="搜索已添加模型" placeholder="搜名称、模型 ID 或端点" /></label>
          <select v-model="filter" class="form-input" aria-label="筛选已添加模型">
            <option value="all">全部模型</option><option value="used">已绑定用途或默认</option><option value="unused">未绑定用途</option>
            <option v-for="slot in PURPOSES" :key="slot" :value="slot">能力标签：{{ PURPOSE_META[slot].label }}</option>
          </select>
        </div>
      </div>
      <div v-if="!visibleModels.length" class="model-empty">
        没有匹配的模型。<button class="btn btn-sm btn-ghost" @click="query = ''; filter = 'all'">清空筛选</button>
      </div>
      <div v-else class="model-cards-inner">
        <article v-for="{ provider: p, key, used } in visibleModels" :key="key" class="model-card" :data-model-key="key"
          :class="{ 'model-card-active': used, 'model-card-disabled': !p.enabled }">
          <div class="model-card-header">
            <div class="model-card-icon" aria-hidden="true">{{ providerIcon(key) }}</div>
            <div class="model-card-title-wrap">
              <h4 class="model-card-title" :title="p.name || key">{{ p.name || key }}</h4>
              <div class="model-card-subtitle model-id" :title="p.model">{{ p.model || '未填写模型 ID' }}</div>
            </div>
            <span v-if="isActive(key)" class="model-active-badge">全局默认</span>
          </div>
          <div class="model-card-body">
            <div class="model-card-row"><span class="model-row-label">API 地址</span><span class="model-endpoint" :title="p.base_url">{{ p.base_url || '未配置' }}</span></div>
            <div class="model-card-row"><span class="model-row-label">文本 / 读图协议</span><span>{{ API_PROTOCOLS[p.api_protocol || 'auto'] }}</span></div>
            <div class="model-card-row"><span class="model-row-label">配置</span><span class="model-status-pill" :class="configured(p) ? 'model-status-on' : 'model-status-off'">{{ !p.enabled ? '已禁用' : !p.has_key ? '缺少 API Key' : !configured(p) ? '未填完整' : '已配置 API Key' }}</span></div>
          </div>
          <div class="model-card-line">
            <span class="model-line-label">能力标签</span>
            <div class="model-capabilities">
              <span v-for="slot in p.capabilities || []" :key="slot" class="model-capability" title="手动标记，未作接口验证">{{ PURPOSE_META[slot].label }}</span>
              <span v-if="!p.capabilities?.length" class="model-unmarked">未标记</span>
            </div>
          </div>
          <div class="model-card-line">
            <span class="model-line-label">分配为</span>
            <div class="model-purpose-actions">
              <button v-for="slot in PURPOSES" :key="slot" type="button" class="model-purpose-btn" :data-purpose="slot" :data-assignment="binding(key, slot)"
                :aria-pressed="binding(key, slot) !== 'none'" :disabled="busy || saving || !configured(p)"
                :title="binding(key, slot) === 'assigned' ? '已指定' : binding(key, slot) === 'inherited' ? '正跟随默认，点击可单独指定' : '指定为' + PURPOSE_META[slot].label + '模型'"
                @click="activateForPurpose(key, slot)">
                <Check v-if="binding(key, slot) === 'assigned'" :size="12" />{{ PURPOSE_META[slot].label }}<small v-if="binding(key, slot) === 'inherited'">默认</small>
              </button>
            </div>
          </div>
          <div class="model-footer-btns">
            <button class="btn btn-sm btn-ghost" :disabled="!!testing || busy || saving" title="只验证文本对话接口，不验证读图、生图或视频" @click="test(key)"><Zap :size="13" /> {{ testing === key ? '测试中…' : '测试文本接口' }}</button>
            <button class="btn btn-sm btn-ghost" :disabled="busy || saving" @click="openEditor(key)"><Pencil :size="13" /> 编辑</button>
            <button v-if="!isActive(key)" class="btn btn-sm btn-ghost" :disabled="busy || saving || !configured(p)" @click="activate(key)">设为默认</button>
            <button v-if="!isBuiltin(key)" class="btn btn-sm btn-ghost model-btn-danger" :disabled="busy || saving" :aria-label="'删除 ' + (p.name || key)" @click="removeProvider(key)"><Trash2 :size="13" /></button>
          </div>
        </article>
      </div>
    </section>
  </template>

  <details class="model-advanced">
    <summary><span><Database :size="15" /> Ozon 类目与属性库维护</span><ChevronDown :size="15" /></summary>
  <!-- Ozon 类目映射库 -->
  <div class="model-help-section" style="margin-top:20px">
    <h3 class="model-help-title">
      <span><Database :size="18" /> Ozon 类目映射库</span>
      <button class="btn btn-sm btn-ghost" @click="loadCatSync"><RefreshCw :size="13" /> 刷新</button>
    </h3>
    <div v-if="!catSync" class="model-sync-placeholder">加载同步状态...</div>
    <div v-else class="model-sync-box">
      <div class="model-sync-stats">
        <div class="model-sync-stat"><span>类目总数</span><strong>{{ catSync.category_count }}</strong></div>
        <div class="model-sync-stat"><span>一级</span><strong>{{ catSync.l1_count }}</strong></div>
        <div class="model-sync-stat"><span>二级</span><strong>{{ catSync.l2_count }}</strong></div>
        <div class="model-sync-stat"><span>三级</span><strong>{{ catSync.l3_count }}</strong></div>
      </div>
      <div class="model-sync-meta">
        <span class="status-badge" :class="catSync.is_syncing ? 'status-processing' : catSync.needs_sync ? 'status-pending' : 'status-published'">
          {{ catSync.is_syncing ? '同步中' : catSync.needs_sync ? '需要更新' : '已是最新' }}
        </span>
        <span v-if="catSync.reason" class="model-sync-reason">{{ catSync.reason }}</span>
        <span v-if="catSync.last_success" class="model-sync-time">上次同步：{{ catSync.last_success }}</span>
        <span v-if="catSync.sync_interval_days" class="model-sync-time">更新周期：{{ catSync.sync_interval_days }} 天</span>
      </div>
      <div class="model-sync-actions">
        <button class="btn btn-sm btn-ghost" :disabled="catSyncing" @click="syncCategory(false)"><RefreshCw :size="13" /> 检查更新</button>
        <button class="btn btn-sm btn-primary" :disabled="catSyncing" @click="syncCategory(true)">{{ catSyncing ? '同步中...' : '强制全量同步' }}</button>
      </div>
    </div>
  </div>

  <!-- Ozon 类目属性库 -->
  <div class="model-help-section" style="margin-top:20px">
    <h3 class="model-help-title">
      <span><ListTree :size="18" /> Ozon 类目属性库</span>
      <button class="btn btn-sm btn-ghost" @click="loadAttrSync"><RefreshCw :size="13" /> 刷新</button>
    </h3>
    <div v-if="!attrSync" class="model-sync-placeholder">加载属性同步状态...</div>
    <div v-else class="model-sync-box">
      <div class="model-sync-stats">
        <div class="model-sync-stat"><span>属性总数</span><strong>{{ attrSync.attr_count }}</strong></div>
        <div class="model-sync-stat"><span>已同步类目</span><strong>{{ attrSync.synced_type_count }}</strong></div>
        <div class="model-sync-stat"><span>字典值总数</span><strong>{{ attrSync.dict_value_count }}</strong></div>
      </div>
      <div class="model-sync-meta">
        <span class="status-badge" :class="attrSync.is_syncing ? 'status-processing' : 'status-published'">{{ attrSync.is_syncing ? '同步中' : '已就绪' }}</span>
      </div>
      <div v-if="attrSync.progress && attrSync.progress.total" class="model-sync-progress">
        <div class="model-sync-progress-bar" :style="{ width: `${Math.min(100, (attrSync.progress.done / attrSync.progress.total) * 100)}%` }"></div>
        <span>{{ attrSync.progress.done }} / {{ attrSync.progress.total }}</span>
      </div>
      <div class="model-sync-actions">
        <button class="btn btn-sm btn-primary" :disabled="attrSyncing" @click="syncAttributes">{{ attrSyncing ? '同步中...' : '全量同步属性' }}</button>
      </div>
      <p class="model-sync-hint">属性库用于采集商品时的属性预填与字典值选择。首次同步耗时较长（约数千个类目），可后台进行。</p>
    </div>
  </div>

  </details>

  <ModelCatalogDialog v-if="showCatalog" @close="showCatalog = false" @manual="openManualEditor" @imported="finishCatalogImport" />

  <!-- 编辑提供商弹窗（老版 showEditProviderDialog） -->
  <div v-if="showEditor" class="modal-overlay" @click.self="showEditor = false">
    <div class="modal-dialog">
      <div class="modal-header">
        <h2>{{ isNewProvider ? '添加自定义模型' : '编辑模型配置' }}</h2>
        <button class="modal-close" @click="showEditor = false">×</button>
      </div>
      <div class="modal-body">
        <div v-if="isNewProvider" class="form-group">
          <label class="form-label">提供商标识 *</label>
          <input v-model="form.key" class="form-input" placeholder="如 moonshot（小写字母/数字/下划线/短横线）" />
        </div>
        <div class="form-group">
          <label class="form-label">显示名称 *</label>
          <input v-model="form.name" class="form-input" placeholder="如 Moonshot" />
        </div>
        <div class="form-group">
          <label class="form-label">API Key {{ isNewProvider ? '*' : '' }}<span v-if="!isNewProvider" class="key-hint">留空则不修改</span></label>
          <div class="password-field">
            <input v-model="form.api_key" :type="showApiKey ? 'text' : 'password'" class="form-input" placeholder="sk-..." />
            <button type="button" class="password-toggle" @click="showApiKey = !showApiKey">{{ showApiKey ? '隐藏' : '显示' }}</button>
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Base URL *</label>
          <input v-model="form.base_url" class="form-input" placeholder="https://api.example.com/v1" />
          <div class="field-error-hint">填写 API 前缀，例如 https://api.example.com/v1；也可粘贴完整的 Chat Completions 或 Responses 端点。</div>
        </div>
        <div class="form-group">
          <label class="form-label">模型名称 *</label>
          <input v-model="form.model" class="form-input" placeholder="如 deepseek-chat" />
        </div>
        <div class="form-group">
          <label class="form-label">描述</label>
          <input v-model="form.description" class="form-input" placeholder="用途说明（可选）" />
        </div>
        <div class="form-group">
          <label class="form-label" for="model-api-protocol">文本 / 读图协议</label>
          <select id="model-api-protocol" v-model="form.api_protocol" class="form-input">
            <option v-for="(label, value) in API_PROTOCOLS" :key="value" :value="value">{{ label }}</option>
          </select>
          <div class="field-error-hint">端点要求 /responses 时选择 OpenAI Responses API。自动模式仅在网关明确要求切换时改走 Responses。生图、视频接口不受此项影响。</div>
        </div>
        <fieldset class="model-capability-editor">
          <legend>能力标签（可多选）</legend>
          <p>用于整理和筛选模型。保存标签不会切换实际用途，也不会发起接口测试。</p>
          <div class="model-edit-tags">
            <label v-for="slot in PURPOSES" :key="slot" class="model-edit-tag">
              <input v-model="form.capabilities" type="checkbox" :value="slot" /> {{ PURPOSE_META[slot].label }}
            </label>
          </div>
        </fieldset>
        <div class="form-group">
          <label class="form-label" style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input v-model="form.enabled" type="checkbox" style="accent-color:var(--color-primary)" />启用此提供商
          </label>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn btn-ghost" @click="showEditor = false">取消</button>
        <button class="btn btn-sm btn-ghost" :disabled="saving" @click="saveAndTest">保存并测试文本</button>
        <button class="btn btn-primary" :disabled="saving" @click="saveProvider">{{ saving ? '保存中...' : '保存' }}</button>
      </div>
    </div>
  </div>
 </div>
</template>

<style scoped>
.model-management { min-width: 0; animation: pageEnter .22s ease; }
.model-load-error { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 14px; margin-bottom: 14px; border: 1px solid #fed7aa; border-radius: 10px; background: #fff7ed; color: #9a3412; font-size: 13px; }
.model-routing { background: var(--bg-card); border: 1px solid var(--border-color-light); border-radius: var(--radius-lg); padding: 17px 18px 18px; margin-bottom: 20px; }
.model-section-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-bottom: 14px; }
.model-section-head h3 { margin: 0; font-size: 16px; font-weight: 700; }
.model-section-head h3 small { margin-left: 5px; font-size: 11px; font-weight: 600; color: var(--text-tertiary); }
.model-section-head p { margin: 3px 0 0; font-size: 12px; color: var(--text-secondary); }
.model-default { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; border-radius: 6px; padding: 5px 9px; border: 1px solid var(--border-color-light); color: var(--text-secondary); font-size: 12px; }
.model-default b { margin-left: 4px; color: var(--text-primary); }
.model-routing-grid { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 10px; }
.model-route { min-width: 0; padding: 10px 12px; border-radius: 9px; border: 1px solid var(--border-color-light); background: var(--bg-input); display: flex; flex-direction: column; }
.model-route[data-mode="assigned"] { background: #f5f5ff; border-color: #d9d9ff; }
.model-route[data-mode="inherited"] { border-style: dashed; }
.model-route-head { display: flex; align-items: center; justify-content: space-between; gap: 4px 8px; flex-wrap: wrap; }
.model-route-title { display: flex; align-items: center; gap: 5px; font-size: 13px; color: var(--text-primary); font-weight: 650; }
.model-route-mode { padding: 2px 5px; border-radius: 4px; white-space: nowrap; background: var(--bg-card); font-size: 10px; color: var(--text-secondary); }
.model-route[data-mode="assigned"] .model-route-mode { background: #e8e8ff; color: #4338a7; }
.model-route-name { margin-top: 8px; font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.model-route-id, .model-route-hint { font-size: 11px; color: var(--text-secondary); }
.model-route-id { font-family: var(--font-mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-route-hint { margin: 4px 0 0; }
.model-route-footer { display: flex; align-items: center; gap: 4px 8px; flex-wrap: wrap; padding-top: 5px; }
.model-route-warning { font-size: 11px; color: #9a3412; }
.model-route-reset { background: none; border: 0; padding: 0; color: #4841a9; cursor: pointer; font-size: 11px; }
.model-route-reset:hover:not(:disabled) { text-decoration: underline; }
.model-route-reset:disabled { opacity: .55; cursor: default; }
.model-list-tools { margin: 0 0 12px; }
.model-filters { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.model-filters select { width: auto; }
.model-search { display: flex; gap: 7px; align-items: center; padding: 0 10px; min-width: 0; background: var(--bg-card); color: var(--text-tertiary); border: 1px solid var(--border-color-light); border-radius: 7px; }
.model-search:focus-within { outline: 2px solid var(--color-primary); outline-offset: 1px; }
.model-search input { border: 0; background: transparent; outline: 0; min-height: 34px; width: 200px; min-width: 0; color: var(--text-primary); font: inherit; font-size: 12px; }
.model-cards-inner { grid-template-columns: repeat(auto-fit, minmax(min(335px, 100%), 1fr)); gap: 12px; }
.model-card { min-width: 0; gap: 10px; padding: 14px; }
.model-card-disabled { opacity: 1; background: var(--bg-input); }
.model-card-active { border-color: #9794e9; }
.model-card-title, .model-id, .model-endpoint { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.model-id, .model-endpoint { font-family: var(--font-mono); }
.model-endpoint { min-width: 0; font-size: 11px; color: var(--text-secondary); }
.model-card-line, .model-purpose-actions, .model-capabilities, .model-footer-btns, .model-edit-tags { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.model-line-label { flex: 0 0 58px; color: var(--text-secondary); font-size: 11px; }
.model-unmarked { font-size: 11px; color: var(--text-tertiary); }
.model-capability { padding: 2px 7px; font-size: 11px; border-radius: 999px; background: #e8f4f8; color: #285667; }
.model-purpose-btn { display: inline-flex; align-items: center; gap: 3px; min-height: 28px; border: 1px solid var(--border-color-light); background: var(--bg-card); color: var(--text-secondary); padding: 2px 7px; border-radius: 6px; font-size: 12px; cursor: pointer; }
.model-purpose-btn[data-assignment="assigned"] { border-color: #5148c9; background: #5148c9; color: #fff; font-weight: 650; }
.model-purpose-btn[data-assignment="inherited"] { border-style: dashed; border-color: #6e67c7; background: #f2f1ff; color: #3c368e; }
.model-purpose-btn:disabled[data-assignment="none"] { opacity: .62; }
.model-purpose-btn:disabled { cursor: default; }
.model-purpose-btn:hover:not(:disabled) { border-color: var(--color-primary); }
.model-purpose-btn:focus-visible { outline: 2px solid var(--color-primary); outline-offset: 2px; }
.model-purpose-btn small { font-size: 9px; }
.model-footer-btns { gap: 6px; margin-top: auto; padding-top: 6px; }
.model-capability-editor { border: 1px solid var(--border-color-light); border-radius: 8px; padding: 8px 10px 10px; margin: 0 0 14px; }
.model-capability-editor legend { padding: 0 4px; font-weight: 600; font-size: 13px; }
.model-capability-editor p { font-size: 12px; color: var(--text-secondary); margin: 0 0 7px; }
.model-edit-tag { display: inline-flex; align-items: center; gap: 5px; padding: 5px 8px; border: 1px solid var(--border-color-light); border-radius: 5px; cursor: pointer; }
.model-edit-tag:has(input:checked) { color: #4338a7; background: #eeedff; border-color: #a5a0e7; }
.model-edit-tag input { accent-color: var(--color-primary); }
.model-advanced { margin-top: 14px; }
.model-advanced summary { list-style: none; display: flex; justify-content: space-between; align-items: center; padding: 10px 14px; border: 1px solid var(--border-color-light); border-radius: 8px; color: var(--text-secondary); background: var(--bg-card); cursor: pointer; font-weight: 600; font-size: 13px; }
.model-advanced summary::-webkit-details-marker { display: none; }
.model-advanced summary span { display: flex; align-items: center; gap: 7px; }
.model-advanced[open] summary > svg { transform: rotate(180deg); }
@media (max-width: 1120px) { .model-routing-grid { grid-template-columns: repeat(2, minmax(0,1fr)); } }
@media (max-width: 480px) { .model-routing-grid { grid-template-columns: minmax(0,1fr); } .model-search input { width: 155px; } }
.model-sync-box { padding: 12px 0; display: flex; flex-direction: column; gap: 12px; }
.model-sync-placeholder { padding: 12px 0; color: var(--text-tertiary); font-size: 13px; }
.model-sync-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.model-sync-stat { display: flex; flex-direction: column; gap: 4px; padding: 12px; border: 1px solid var(--border-color-light); border-radius: 8px; background: var(--bg-card); }
.model-sync-stat span { color: var(--text-tertiary); font-size: 11px; }
.model-sync-stat strong { color: var(--text-primary); font-size: 18px; font-weight: 700; }
.model-sync-meta { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 12px; }
.model-sync-reason, .model-sync-time { color: var(--text-secondary); }
.model-sync-actions { display: flex; gap: 8px; }
.model-sync-progress { position: relative; height: 20px; border-radius: 10px; background: var(--bg-input); overflow: hidden; }
.model-sync-progress-bar { height: 100%; background: var(--color-primary); transition: width .3s; }
.model-sync-progress span { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; font-size: 11px; color: var(--text-primary); }
.model-sync-hint { margin: 0; color: var(--text-tertiary); font-size: 11px; line-height: 1.6; }
@media (max-width: 900px) { .model-sync-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
