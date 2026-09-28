<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { Check, Database, HelpCircle, ListTree, Pencil, Plus, RefreshCw, Trash2, Zap } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface Provider { name: string; api_key: string; base_url: string; model: string; enabled: boolean; description: string; has_key: boolean }
interface Config { active_provider: string; providers: Record<string, Provider>; updated_at: string }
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

// ===== 编辑弹窗（老版 showEditProviderDialog）=====
const showEditor = ref(false)
const editorKey = ref('')
const isNewProvider = ref(false)
const saving = ref(false)
const showApiKey = ref(false)
const form = reactive({ key: '', name: '', api_key: '', base_url: '', model: '', description: '', enabled: true })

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
function activeHasKey() { return Boolean(config.value?.providers[config.value.active_provider]?.has_key) }

async function load() {
  loading.value = true
  error.value = ''
  try {
    config.value = await http.get<Config>('/api/ai/models').then((r) => r.data)
  } catch (e) {
    error.value = (e as Error).message
    config.value = null
  } finally {
    loading.value = false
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
    })
  } else {
    isNewProvider.value = true
    editorKey.value = ''
    Object.assign(form, { key: '', name: '', api_key: '', base_url: '', model: '', description: '', enabled: true })
  }
  showApiKey.value = false
  showEditor.value = true
}

async function saveProvider(): Promise<boolean> {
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
    }
    // 留空表示不修改已存密钥（与老版语义一致）
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    await http.put(`/api/ai/models/${key}`, payload)
    toast('模型配置已保存', 'success')
    showEditor.value = false
    await load()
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
  const draftKey = key === editorKey.value ? form.api_key : ''
  if (!provider?.has_key && !draftKey.trim()) {
    toast('请先配置 API Key', 'error')
    openEditor(key)
    return
  }
  testing.value = key
  try {
    const r = await http.post('/api/ai/models/test', { provider: key, api_key: draftKey })
    toast(r.data.message || '连接成功', 'success')
  } catch (e) { toast((e as Error).message, 'error') }
  finally { testing.value = '' }
}

async function activate(key: string) {
  const provider = config.value?.providers[key]
  if (!provider?.has_key) { toast('请先配置 API Key', 'error'); return }
  busy.value = true
  try {
    await http.put('/api/ai/models/active', { provider: key })
    toast(`已切换至「${provider.name || key}」`, 'success')
    await load()
  } catch (e) { toast((e as Error).message, 'error') }
  finally { busy.value = false }
}

async function removeProvider(key: string) {
  if (!window.confirm(`确定删除自定义模型「${config.value?.providers[key]?.name || key}」？`)) return
  try { await http.delete(`/api/ai/models/${key}`); toast('模型已删除', 'success'); await load() }
  catch (e) { toast((e as Error).message, 'error') }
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
 <div style="animation:pageEnter .35s ease">
  <div class="model-page-header">
    <div><h2 class="model-page-title">模型管理</h2><p class="model-page-desc">配置 AI 提供商，整个系统所有 AI 功能共用此配置（类目匹配、内容生成等）</p></div>
    <div class="model-header-actions">
      <button class="btn btn-primary btn-sm" @click="openEditor()"><Plus :size="14" /> 添加自定义模型</button>
      <button class="btn btn-sm btn-ghost" @click="load"><RefreshCw :size="14" /> 刷新</button>
    </div>
  </div>

  <!-- 当前激活状态 -->
  <div class="model-active-banner">
    <div v-if="loading" class="model-active-loading"><span>加载配置中...</span></div>
    <template v-else-if="config">
      <div class="model-active-copy">
        <strong>当前激活：{{ activeName() }}</strong>
        <small>{{ config.providers[config.active_provider]?.model || '未配置模型' }}</small>
      </div>
      <span class="model-active-health" :class="activeHasKey() ? 'is-ok' : 'is-warn'">
        {{ activeHasKey() ? '运行中' : '未配置 API Key' }}
      </span>
    </template>
    <div v-else class="model-active-loading"><span>{{ error || '暂无配置' }}</span></div>
  </div>

  <!-- 提供商卡片网格 -->
  <div class="model-cards-grid">
    <div v-if="loading" class="model-loading-placeholder">正在加载...</div>
    <div v-else-if="!config" class="model-loading-placeholder">
      <p style="color:#dc2626">{{ error || '暂无配置' }}</p>
      <button class="btn btn-sm btn-ghost" @click="load">重试</button>
    </div>
    <div v-else class="model-cards-inner">
      <div
        v-for="(p, key) in config.providers"
        :key="key"
        class="model-card"
        :class="{ 'model-card-active': isActive(key), 'model-card-disabled': !p.enabled }"
      >
        <div class="model-card-header">
          <div class="model-card-icon">{{ providerIcon(key) }}</div>
          <div class="model-card-title-wrap">
            <div class="model-card-title">{{ p.name || key }}</div>
            <div class="model-card-subtitle">{{ p.description || '' }}</div>
          </div>
          <span v-if="isActive(key)" class="model-active-badge">当前激活</span>
        </div>

        <div class="model-card-body">
          <div class="model-card-row">
            <span class="model-row-label">API Key</span>
            <span class="model-row-value" :class="p.has_key ? 'model-key-set' : 'model-key-unset'">{{ p.has_key ? (p.api_key || '****') : '未配置' }}</span>
          </div>
          <div class="model-card-row">
            <span class="model-row-label">Base URL</span>
            <span class="model-row-value model-row-url" :title="p.base_url || ''">{{ p.base_url || '-' }}</span>
          </div>
          <div class="model-card-row">
            <span class="model-row-label">模型名称</span>
            <span class="model-row-value">{{ p.model || '-' }}</span>
          </div>
          <div class="model-card-row">
            <span class="model-row-label">启用状态</span>
            <span class="model-row-value"><span class="model-status-pill" :class="p.enabled ? 'model-status-on' : 'model-status-off'">{{ p.enabled ? '已启用' : '已禁用' }}</span></span>
          </div>
        </div>

        <div class="model-card-footer">
          <button class="btn btn-sm btn-ghost" :disabled="testing === key" @click="test(key)"><Zap :size="13" /> {{ testing === key ? '测试中...' : '测试连接' }}</button>
          <button class="btn btn-sm btn-ghost" @click="openEditor(key)"><Pencil :size="13" /> 编辑</button>
          <button v-if="!isActive(key)" class="btn btn-sm btn-primary" :disabled="busy || !p.has_key" :title="p.has_key ? '' : '请先配置 API Key'" @click="activate(key)"><Check :size="13" /> 设为默认</button>
          <button v-if="!isBuiltin(key)" class="btn btn-sm btn-ghost model-btn-danger" @click="removeProvider(key)"><Trash2 :size="13" /></button>
        </div>
      </div>
    </div>
  </div>

  <!-- 使用说明 -->
  <div class="model-help-section">
    <h3 class="model-help-title"><HelpCircle :size="18" /> 使用说明</h3>
    <ul class="model-help-list">
      <li><strong>当前激活</strong>：系统所有 AI 功能调用时使用的默认模型，只能激活一个</li>
      <li><strong>DeepSeek</strong>：推荐，性价比高，中文理解强。申请：<a href="https://platform.deepseek.com" target="_blank" rel="noreferrer">platform.deepseek.com</a></li>
      <li><strong>通义千问</strong>：阿里云大模型，国内访问稳定。申请：<a href="https://dashscope.console.aliyun.com" target="_blank" rel="noreferrer">dashscope.console.aliyun.com</a></li>
      <li><strong>自定义</strong>：支持任何 OpenAI 兼容接口（如 Moonshot/智谱/火山引擎等）</li>
      <li><strong>安全提示</strong>：API Key 加密存储在服务器本地，前端展示为脱敏形式</li>
    </ul>
  </div>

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
          <div class="field-error-hint">需为 OpenAI 兼容接口地址，以 /v1 结尾</div>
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
          <label class="form-label" style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input v-model="form.enabled" type="checkbox" style="accent-color:var(--color-primary)" />启用此提供商
          </label>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn btn-ghost" @click="showEditor = false">取消</button>
        <button class="btn btn-sm btn-ghost" :disabled="saving" @click="saveAndTest">保存并测试连接</button>
        <button class="btn btn-primary" :disabled="saving" @click="saveProvider">{{ saving ? '保存中...' : '保存' }}</button>
      </div>
    </div>
  </div>
 </div>
</template>

<style scoped>
.model-active-loading { display: flex; align-items: center; gap: 8px; color: var(--text-tertiary); font-size: 13px; }
.model-active-health { padding: 3px 9px; border-radius: 4px; font-size: 11px; font-weight: 600; }
.model-active-health.is-ok { color: #027a48; background: #ecfdf3; }
.model-active-health.is-warn { color: #b54708; background: #fffaeb; }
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
