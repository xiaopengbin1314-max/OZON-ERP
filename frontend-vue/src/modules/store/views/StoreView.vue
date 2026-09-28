<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { FolderPlus, Loader2, Pencil, Plus, RotateCcw, Search, UploadCloud } from 'lucide-vue-next'

import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface StoreItem {
  id: number
  storeId: string
  alias: string
  currency: string
  storeGroup: string
  notifyOn: boolean
  authType: string
  authStatus: string
  authTime: string | null
  todayLimit: number
  clientId: string | null
  hasApiKey?: boolean
  apiKey?: string
  keyExpiresAt: string | null
  dailyListingRemain: number | null
  totalListingRemain: number | null
  warehouseCount: number | null
  balanceAmount: number | null
  balancePeriod: string | null
  metricsFetchedAt: string | null
  metricsError: string | null
}

const AUTH_STATUS_LABELS: Record<string, string> = {
  active: '已授权',
  expired: '已过期',
  pending: '待授权',
  disabled: '已禁用',
}

const stores = ref<StoreItem[]>([])
const groups = ref<string[]>([])
const selected = ref<Set<number>>(new Set())
const loading = ref(false)

const filters = reactive({ group: '', authStatus: '', notify: '', keyword: '' })

const showEditor = ref(false)
const editorTitle = ref('添加店铺')
const saving = ref(false)
const editor = reactive({
  id: 0,
  storeId: '',
  alias: '',
  currency: 'RUB',
  group: '默认',
  notifyOn: true,
  authType: 'api',
  clientId: '',
  apiKey: '',
  authStatus: 'pending',
})

// 新建分组（老版 store.js:showAddGroupDialog，纯前端分组标签 + 刷新分组列表）
const showGroupDialog = ref(false)
const newGroupName = ref('')

function openGroupDialog() {
  newGroupName.value = ''
  showGroupDialog.value = true
}

async function createGroup() {
  const name = newGroupName.value.trim()
  if (!name) { toast('请输入分组名称', 'error'); return }
  if (groups.value.includes(name)) { toast(`分组「${name}」已存在`, 'info'); return }
  groups.value = [...groups.value, name]
  showGroupDialog.value = false
  toast(`分组「${name}」已创建，可在添加/编辑店铺时选用`, 'success')
}

const showBatchDialog = ref(false)
const batchMode = ref<'group' | 'currency'>('group')
const batchValue = ref('')

// 字段级校验（老版 store.js:validateAuthField）：别名≥2 字符、API 模式下 Client-Id/Api-Key 必填
const fieldErrors = reactive<Record<string, string>>({})
const showApiKey = ref(false)
function clearErrors() { for (const key of Object.keys(fieldErrors)) delete fieldErrors[key] }

function validateEditor(): boolean {
  clearErrors()
  if (!editor.storeId.trim()) fieldErrors.storeId = '店铺 ID 不能为空'
  if (!editor.alias.trim()) fieldErrors.alias = '店铺别名不能为空'
  else if (editor.alias.trim().length < 2) fieldErrors.alias = '别名至少 2 个字符'
  if (!editor.currency) fieldErrors.currency = '请选择店铺币种'
  if (editor.authType === 'api') {
    if (!editor.clientId.trim()) fieldErrors.clientId = 'Client-Id 不能为空'
    if (!editor.id && !editor.apiKey.trim()) fieldErrors.apiKey = 'API Key 不能为空'
  }
  return Object.keys(fieldErrors).length === 0
}

const selectedIds = computed(() => Array.from(selected.value))

function toggleSelectAll(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  selected.value = checked ? new Set(stores.value.map((s) => s.id)) : new Set()
}

function toggleSelect(id: number, event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  if (checked) selected.value.add(id)
  else selected.value.delete(id)
}

async function load() {
  loading.value = true
  try {
    const response = await http.get<{ list: StoreItem[] }>('/api/stores', { params: { ...filters } })
    stores.value = response.data.list
    selected.value = new Set()
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
  try {
    groups.value = await http.get<string[]>('/api/stores/groups').then((r) => r.data)
  } catch {
    groups.value = ['默认']
  }
}

function resetFilters() {
  filters.group = ''
  filters.authStatus = ''
  filters.notify = ''
  filters.keyword = ''
  load()
}

function openCreate() {
  Object.assign(editor, {
    id: 0,
    storeId: '',
    alias: '',
    currency: 'RUB',
    group: '新店',
    notifyOn: true,
    authType: 'api',
    clientId: '',
    apiKey: '',
    authStatus: 'active',
  })
  editorTitle.value = '添加店铺'
  showEditor.value = true
}

function openEdit(store: StoreItem) {
  Object.assign(editor, {
    id: store.id,
    storeId: store.storeId,
    alias: store.alias,
    currency: store.currency,
    group: store.storeGroup,
    notifyOn: store.notifyOn,
    authType: store.authType === 'API授权' ? 'api' : 'cookie',
    clientId: store.clientId || '',
    apiKey: '',
    authStatus: store.authStatus,
  })
  editorTitle.value = '编辑店铺'
  showEditor.value = true
}

async function save() {
  if (!validateEditor()) {
    toast('请检查表单中的必填项', 'error')
    return
  }
  saving.value = true
  try {
    if (editor.id) {
      await http.put(`/api/stores/${editor.id}`, {
        alias: editor.alias,
        currency: editor.currency,
        group: editor.group,
        notifyOn: editor.notifyOn,
        authType: editor.authType,
        clientId: editor.clientId,
        apiKey: editor.apiKey || '',
        authStatus: editor.authStatus,
      })
      toast('更新成功', 'success')
    } else {
      await http.post('/api/stores', {
        storeId: editor.storeId,
        alias: editor.alias,
        currency: editor.currency,
        group: editor.group,
        notifyOn: editor.notifyOn,
        authType: editor.authType,
        clientId: editor.clientId,
        apiKey: editor.apiKey,
        authStatus: editor.authStatus,
      })
      toast('店铺添加成功', 'success')
    }
    showEditor.value = false
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    saving.value = false
  }
}

async function removeStore(store: StoreItem) {
  if (!window.confirm(`确定删除店铺「${store.alias}」？`)) return
  await http.delete(`/api/stores/${store.id}`)
  toast('删除成功', 'success')
  await load()
}

async function refreshAuth(store: StoreItem) {
  authRefreshingId.value = store.id
  try {
    await http.post(`/api/stores/${store.id}/refresh-auth`)
    toast('授权更新成功', 'success')
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    authRefreshingId.value = null
  }
}

// 店铺指标：用店铺自己的 api_key 直连 Ozon 官方接口（密钥过期/上品额度/仓库数/余额）。
const refreshingId = ref<number | null>(null)
const authRefreshingId = ref<number | null>(null)
async function refreshMetrics(store: StoreItem) {
  refreshingId.value = store.id
  try {
    const response = await http.post<StoreItem>(`/api/stores/${store.id}/metrics`)
    Object.assign(store, response.data)
    toast(response.data.metricsError ? `部分指标获取失败：${response.data.metricsError}` : '指标已刷新', response.data.metricsError ? 'error' : 'success')
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    refreshingId.value = null
  }
}
function isExpired(value: string) { return new Date(value).getTime() < Date.now() }
function expiresSoon(value: string) {
  const days = (new Date(value).getTime() - Date.now()) / 86400000
  return days >= 0 && days <= 30
}

// 批量添加店铺：上传 XLSX/CSV（店铺名称 / Client ID / API Key / 货币类型），逐行校验后入库。
interface ImportResult { added: number; updated: number; failed: { row: number; reason: string }[] }
const showImportDialog = ref(false)
const importing = ref(false)
const importFileInput = ref<HTMLInputElement | null>(null)
const importResult = ref<ImportResult | null>(null)

function openImport() {
  importResult.value = null
  showImportDialog.value = true
}
function pickImportFile() { importFileInput.value?.click() }
function downloadTemplate() {
  const csv = '\ufeff店铺名称,Client ID,API Key,货币类型\n示例店铺,1234567890,xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx,RUB\n'
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = '店铺导入模板.csv'
  link.click()
  URL.revokeObjectURL(url)
}
async function onImportFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  importing.value = true
  importResult.value = null
  try {
    const form = new FormData()
    form.append('file', file)
    const response = await http.post<ImportResult>('/api/stores/import', form)
    importResult.value = response.data
    const summary = `导入完成：新增 ${response.data.added}，更新 ${response.data.updated}，失败 ${response.data.failed.length}`
    toast(summary, response.data.failed.length ? 'info' : 'success')
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    importing.value = false
  }
}

function openBatch(mode: 'group' | 'currency') {
  if (!selectedIds.value.length) {
    toast('请先选择店铺', 'error')
    return
  }
  batchMode.value = mode
  batchValue.value = mode === 'group' ? '默认' : 'RUB'
  showBatchDialog.value = true
}

async function confirmBatch() {
  const ids = selectedIds.value
  try {
    if (batchMode.value === 'group') {
      const response = await http.put<{ message: string }>('/api/stores/batch/group', {
        ids,
        group: batchValue.value,
      })
      toast(response.data.message, 'success')
    } else {
      const response = await http.put<{ message: string }>('/api/stores/batch/currency', {
        ids,
        currency: batchValue.value,
      })
      toast(response.data.message, 'success')
    }
    showBatchDialog.value = false
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  }
}

async function batchDelete() {
  if (!selectedIds.value.length) {
    toast('请先选择店铺', 'error')
    return
  }
  if (!window.confirm(`确定删除选中的 ${selectedIds.value.length} 个店铺？`)) return
  await http.post('/api/stores/batch/delete', { ids: selectedIds.value })
  toast('批量删除成功', 'success')
  await load()
}

onMounted(load)
</script>

<template>
  <!-- 结构与 class 对应旧版 js/pages/store.js -->
  <div>
    <div class="store-page-header">
      <div>
        <h2 class="store-page-title">店铺管理</h2>
        <p class="store-page-desc">管理所有已绑定的店铺账号，支持授权、分组、币种配置</p>
      </div>
      <div class="store-header-actions">
        <button class="btn btn-sm btn-ghost" @click="openGroupDialog"><FolderPlus :size="14" /> 新建分组</button>
        <button class="btn btn-sm btn-ghost" :disabled="importing" @click="openImport"><UploadCloud :size="14" /> 批量添加店铺</button>
        <button class="btn btn-sm btn-primary" @click="openCreate"><Plus :size="14" /> 添加店铺</button>
      </div>
    </div>

    <div class="store-toolbar">
      <div class="store-toolbar-left">
        <select v-model="filters.group" class="form-select filter-select" @change="load">
          <option value="">全部分组</option>
          <option v-for="group in groups" :key="group" :value="group">{{ group }}</option>
        </select>
        <select v-model="filters.authStatus" class="form-select filter-select" @change="load">
          <option value="">全部状态</option>
          <option value="active">已授权</option>
          <option value="expired">已过期</option>
          <option value="pending">待授权</option>
          <option value="disabled">已禁用</option>
        </select>
        <select v-model="filters.notify" class="form-select filter-select" @change="load">
          <option value="">全部通知</option>
          <option value="on">已开启</option>
          <option value="off">未开启</option>
        </select>
        <div class="search-input-group">
          <input
            v-model="filters.keyword"
            type="text"
            class="form-input search-input"
            placeholder="搜索店铺ID/别名..."
            @keydown.enter="load"
          />
        </div>
      </div>
      <div class="store-toolbar-right">
        <button class="btn btn-sm btn-primary" @click="load"><Search :size="14" /> 搜索</button>
        <button class="btn btn-sm btn-ghost" @click="resetFilters"><RotateCcw :size="14" /> 重置</button>
      </div>
    </div>

    <div class="store-table-wrap">
      <table v-if="stores.length" class="collect-table">
        <thead>
          <tr>
            <th><input type="checkbox" class="table-check-all" :checked="selected.size === stores.length && stores.length > 0" @change="toggleSelectAll" /></th>
            <th>店铺ID</th>
            <th>店铺别名</th>
            <th>密钥过期</th>
            <th>上架额度（今日/总）</th>
            <th>仓库数</th>
            <th>余额</th>
            <th>币种</th>
            <th>分组</th>
            <th>授权状态</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="store in stores" :key="store.id">
            <td><input type="checkbox" class="table-check-item" :checked="selected.has(store.id)" @change="toggleSelect(store.id, $event)" /></td>
            <td>{{ store.storeId }}</td>
            <td><span class="alias-text">{{ store.alias }}</span></td>
            <td>
              <span v-if="store.keyExpiresAt" class="expire-badge" :class="{ soon: expiresSoon(store.keyExpiresAt), expired: isExpired(store.keyExpiresAt) }" :title="store.keyExpiresAt">
                {{ store.keyExpiresAt }}
              </span>
              <span v-else class="muted-cell">—</span>
            </td>
            <td>
              <template v-if="store.dailyListingRemain != null || store.totalListingRemain != null">
                <span class="quota-cell">{{ store.dailyListingRemain ?? '—' }} / {{ store.totalListingRemain ?? '—' }}</span>
              </template>
              <span v-else class="muted-cell">—</span>
            </td>
            <td><span class="quota-cell">{{ store.warehouseCount ?? '—' }}</span></td>
            <td>
              <span v-if="store.balanceAmount != null" class="quota-cell" :title="store.balancePeriod || ''">{{ store.balanceAmount.toFixed(2) }}</span>
              <span v-else class="muted-cell">—</span>
            </td>
            <td><span class="currency-badge">{{ store.currency }}</span></td>
            <td><span class="group-badge">{{ store.storeGroup }}</span></td>
            <td>
              <span class="status-badge" :class="`status-${store.authStatus === 'active' ? 'published' : store.authStatus === 'pending' ? 'pending' : 'failed'}`">
                {{ AUTH_STATUS_LABELS[store.authStatus] || store.authStatus }}
              </span>
            </td>
            <td>
              <div class="action-btns">
                <button class="action-link" :disabled="refreshingId === store.id" @click="refreshMetrics(store)">
                  <Loader2 v-if="refreshingId === store.id" :size="11" class="spin" />刷新指标
                </button>
                <button class="action-link" :disabled="authRefreshingId === store.id" @click="refreshAuth(store)">
                  <Loader2 v-if="authRefreshingId === store.id" :size="11" class="spin" />刷新授权
                </button>
                <button class="action-link" @click="openEdit(store)"><Pencil :size="11" /> 编辑</button>
                <button class="action-link danger" @click="removeStore(store)">删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>

      <div v-else class="empty-state">
        <div class="empty-icon">📋</div>
        <p>{{ loading ? '加载中...' : '暂无店铺数据' }}</p>
        <p style="font-size: 12px; margin-top: 4px">点击「添加店铺」开始绑定您的第一个店铺</p>
      </div>
    </div>

    <div class="store-footer-bar">
      <div class="store-footer-left">
        <span class="select-info">已选 <strong>{{ selected.size }}</strong> 条</span>
        <button class="btn btn-sm btn-ghost" @click="openBatch('group')">批量设分组</button>
        <button class="btn btn-sm btn-ghost" @click="openBatch('currency')">批量设币种</button>
        <button class="btn btn-sm btn-ghost danger" @click="batchDelete">批量删除</button>
      </div>
      <div class="store-footer-right">
        <span class="total-info">共 <strong>{{ stores.length }}</strong> 个店铺</span>
      </div>
    </div>

    <!-- 添加/编辑店铺弹窗（旧 modal 样式） -->
    <div v-if="showEditor" class="modal-overlay" @click.self="showEditor = false">
      <div class="modal-dialog modal-sm">
        <div class="modal-header">
          <h2>{{ editorTitle }}</h2>
          <button class="modal-close" @click="showEditor = false">×</button>
        </div>
        <div class="modal-body">
          <div class="auth-tip-banner">
            <span>OZON 除授权店铺外，还需要开启通知推送，否则无法接收商品审核结果。</span>
            <a href="https://docs.ozon.ru/global/zh-hans/ " target="_blank" rel="noreferrer">帮助中心</a>
          </div>
          <div class="form-group">
            <label class="form-label">店铺ID (Ozon) *</label>
            <input v-model="editor.storeId" type="text" class="form-input" :disabled="!!editor.id" placeholder="Ozon 店铺 ID" />
            <div v-if="fieldErrors.storeId" class="field-error">{{ fieldErrors.storeId }}</div>
          </div>
          <div class="form-group">
            <label class="form-label">店铺别名 *</label>
            <input v-model="editor.alias" type="text" class="form-input" placeholder="如：主店铺" />
            <div class="field-error-hint">注意：生成 API 密钥时请选择"管理员"权限</div>
            <div v-if="fieldErrors.alias" class="field-error">{{ fieldErrors.alias }}</div>
          </div>
          <div class="form-group">
            <label class="form-label">店铺币种</label>
            <select v-model="editor.currency" class="form-select">
              <option value="RUB">RUB（俄罗斯卢布）</option>
              <option value="USD">USD（美元）</option>
              <option value="EUR">EUR（欧元）</option>
              <option value="CNY">CNY（人民币，跨境）</option>
              <option value="KZT">KZT（哈萨克斯坦坚戈）</option>
              <option value="BYN">BYN（白俄罗斯卢布）</option>
            </select>
            <div class="field-error-hint">请选择与店铺后台相同的币种，否则会影响发布</div>
            <div v-if="fieldErrors.currency" class="field-error">{{ fieldErrors.currency }}</div>
          </div>
          <div class="form-group">
            <label class="form-label">分组</label>
            <input v-model="editor.group" type="text" class="form-input" list="store-groups-list" placeholder="默认" />
            <datalist id="store-groups-list">
              <option v-for="group in groups" :key="group" :value="group" />
            </datalist>
          </div>
          <div class="form-group">
            <label class="form-label">授权类型</label>
            <select v-model="editor.authType" class="form-select">
              <option value="api">API授权</option>
              <option value="cookie">Cookie授权</option>
            </select>
          </div>
          <template v-if="editor.authType === 'api'">
            <div class="form-group">
              <label class="form-label">Client-Id</label>
              <input v-model="editor.clientId" type="text" class="form-input" placeholder="Ozon API Client-Id" />
              <div v-if="fieldErrors.clientId" class="field-error">{{ fieldErrors.clientId }}</div>
            </div>
            <div class="form-group">
              <label class="form-label">Api-Key</label>
              <div class="password-field">
                <input
                  v-model="editor.apiKey"
                  :type="showApiKey ? 'text' : 'password'"
                  class="form-input"
                  :placeholder="editor.id ? '留空则不修改密钥' : 'Ozon API Key（加密存储）'"
                />
                <button type="button" class="password-toggle" :title="showApiKey ? '隐藏' : '显示'" @click="showApiKey = !showApiKey">
                  {{ showApiKey ? '隐藏' : '显示' }}
                </button>
              </div>
              <div v-if="fieldErrors.apiKey" class="field-error">{{ fieldErrors.apiKey }}</div>
            </div>
          </template>
          <div class="form-group">
            <label class="form-label">授权状态</label>
            <select v-model="editor.authStatus" class="form-select">
              <option value="pending">待授权</option>
              <option value="active">已授权</option>
              <option value="expired">已过期</option>
              <option value="disabled">已禁用</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label" style="display: flex; align-items: center; gap: 8px; cursor: pointer">
              <input v-model="editor.notifyOn" type="checkbox" style="accent-color: var(--color-primary)" />
              开启通知推送
            </label>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-ghost" @click="showEditor = false">取消</button>
          <button class="btn btn-primary" :disabled="saving" @click="save">
            {{ saving ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 新建分组弹窗（老版 store.js:showAddGroupDialog） -->
    <div v-if="showGroupDialog" class="modal-overlay" @click.self="showGroupDialog = false">
      <div class="modal-dialog modal-xs">
        <div class="modal-header">
          <h2>新建分组</h2>
          <button class="modal-close" @click="showGroupDialog = false">×</button>
        </div>
        <div class="modal-body">
          <div class="form-group">
            <label class="form-label">分组名称 *</label>
            <input v-model="newGroupName" class="form-input" placeholder="输入分组名称..." @keydown.enter="createGroup" />
          </div>
          <div class="existing-groups">
            <p class="existing-groups-title">已有分组：</p>
            <div class="group-tags">
              <span v-for="g in groups" :key="g" class="group-tag">{{ g }}</span>
              <span v-if="!groups.length" class="group-tag-empty">暂无分组</span>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-ghost" @click="showGroupDialog = false">取消</button>
          <button class="btn btn-primary" @click="createGroup">创建</button>
        </div>
      </div>
    </div>

    <!-- 批量设置弹窗 -->
    <div v-if="showBatchDialog" class="modal-overlay" @click.self="showBatchDialog = false">
      <div class="modal-dialog modal-xs">
        <div class="modal-header">
          <h2>{{ batchMode === 'group' ? '批量设置分组' : '批量设置币种' }}</h2>
          <button class="modal-close" @click="showBatchDialog = false">×</button>
        </div>
        <div class="modal-body">
          <div class="form-group">
            <label class="form-label">{{ batchMode === 'group' ? '分组名称' : '币种' }}</label>
            <select v-if="batchMode === 'group'" v-model="batchValue" class="form-select">
              <option v-for="group in groups" :key="group" :value="group">{{ group }}</option>
            </select>
            <select v-else v-model="batchValue" class="form-select">
              <option value="RUB">RUB</option>
              <option value="USD">USD</option>
              <option value="EUR">EUR</option>
              <option value="CNY">CNY</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-ghost" @click="showBatchDialog = false">取消</button>
          <button class="btn btn-primary" @click="confirmBatch"><FolderPlus :size="14" /> 确认</button>
        </div>
      </div>
    </div>

    <!-- 批量添加店铺（对齐 BCS：XLSX/CSV 模板导入，逐行校验） -->
    <div v-if="showImportDialog" class="modal-overlay" @click.self="!importing && (showImportDialog = false)">
      <div class="modal-dialog modal-xs">
        <div class="modal-header">
          <h2>批量添加店铺</h2>
          <button class="modal-close" :disabled="importing" @click="showImportDialog = false">×</button>
        </div>
        <div class="modal-body">
          <p class="import-hint">四列依次为「店铺名称 / Client ID / API Key / 货币类型」，货币列留空按 RUB 处理。支持 .csv，每行一家店铺。</p>
          <button class="btn btn-sm btn-ghost import-template" type="button" @click="downloadTemplate"><UploadCloud :size="14" /> 下载导入模板</button>
          <div class="import-dropzone" :class="{ dragging: false }" @click="!importing && pickImportFile()">
            <Loader2 v-if="importing" :size="22" class="spin" />
            <UploadCloud v-else :size="22" />
            <span>{{ importing ? '正在校验店铺授权并导入…' : '点击选择 CSV 文件' }}</span>
            <small>每行一家；Client ID 已存在的会用文件里的信息覆盖</small>
          </div>
          <input ref="importFileInput" type="file" accept=".csv,.xlsx,.txt" style="display:none" @change="onImportFile" />
          <div v-if="importResult" class="import-result">
            <p>新增 <strong>{{ importResult.added }}</strong>，更新 <strong>{{ importResult.updated }}</strong>，失败 <strong>{{ importResult.failed.length }}</strong></p>
            <ul v-if="importResult.failed.length" class="import-fail">
              <li v-for="item in importResult.failed.slice(0, 20)" :key="item.row">第 {{ item.row }} 行：{{ item.reason }}</li>
            </ul>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-ghost" :disabled="importing" @click="showImportDialog = false">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.existing-groups { margin-top: 8px; }
.existing-groups-title { margin: 0 0 8px; color: #9ca3af; font-size: 12px; }
.group-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.group-tag { padding: 3px 9px; border: 1px solid var(--border-color-light); border-radius: 999px; background: var(--bg-input); color: var(--text-secondary); font-size: 12px; }
.group-tag-empty { color: var(--text-tertiary); font-size: 12px; }
/* 店铺指标列（密钥过期 / 上架额度 / 仓库数 / 余额） */
.muted-cell { color: var(--text-tertiary); }
.quota-cell { font-variant-numeric: tabular-nums; color: var(--text-primary); }
.expire-badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 12px; background: #f0f9eb; color: #4caf50; border: 1px solid #e1f3d8; font-variant-numeric: tabular-nums; }
.expire-badge.soon { background: #fdf6ec; color: #e6a23c; border-color: #faecd8; }
.expire-badge.expired { background: #fef0f0; color: #e64545; border-color: #fde2e2; }
/* 批量导入弹窗 */
.import-hint { font-size: 12px; color: var(--text-secondary); line-height: 1.7; margin: 0 0 10px; }
.import-template { margin-bottom: 10px; }
.import-dropzone { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 22px; border: 1px dashed var(--border-color-light); border-radius: 8px; cursor: pointer; color: var(--text-secondary); background: var(--bg-input); }
.import-dropzone:hover { border-color: #91caff; color: #1677ff; }
.import-dropzone small { color: var(--text-tertiary); }
.import-result { margin-top: 12px; font-size: 13px; color: var(--text-primary); }
.import-fail { margin: 6px 0 0; padding-left: 18px; color: #e64545; font-size: 12px; max-height: 160px; overflow: auto; }
/* 刷新按钮转圈 */
.spin { animation: spin 0.9s linear infinite; }
@keyframes spin { from { transform: rotate(0); } to { transform: rotate(360deg); } }
</style>
