<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Download, List, Search, X } from 'lucide-vue-next'
import { http } from '@/shared/api/http'

interface CatalogModel { id: string; owned_by: string; already_imported: boolean }
interface Catalog { base_url: string; models: CatalogModel[]; import_limit: number }
export interface CatalogImportResult { added: number; skipped: number }

const emit = defineEmits<{
  close: []
  manual: [baseUrl: string, apiKey: string]
  imported: [result: CatalogImportResult]
}>()

const PAGE_SIZE = 80
const baseUrl = ref('')
const apiKey = ref('')
const catalog = ref<Catalog | null>(null)
const selected = ref(new Set<string>())
const query = ref('')
const hideImported = ref(false)
const visibleLimit = ref(PAGE_SIZE)
const operation = ref<'discover' | 'import' | ''>('')
const error = ref('')
const baseInput = ref<HTMLInputElement | null>(null)
const scrollList = ref<HTMLDivElement | null>(null)
const isBusy = computed(() => Boolean(operation.value))
const filterText = computed(() => query.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
const filtered = computed(() => (catalog.value?.models ?? []).filter((model) => {
  if (hideImported.value && model.already_imported) return false
  const text = `${model.id} ${model.owned_by}`.toLowerCase()
  return filterText.value.every((term) => text.includes(term))
}))
const visible = computed(() => filtered.value.slice(0, visibleLimit.value))
const matchingNew = computed(() => filtered.value.filter((model) => !model.already_imported))
const allMatchingSelected = computed(() => matchingNew.value.length > 0 && matchingNew.value.every((model) => selected.value.has(model.id)))
const canSelectMatching = computed(() => {
  if (!catalog.value || !matchingNew.value.length) return false
  const additions = matchingNew.value.filter((model) => !selected.value.has(model.id)).length
  return allMatchingSelected.value || additions + selected.value.size <= catalog.value.import_limit
})

onMounted(() => baseInput.value?.focus())
watch([baseUrl, apiKey], () => {
  catalog.value = null
  selected.value = new Set()
  error.value = ''
})
watch([query, hideImported], () => {
  visibleLimit.value = PAGE_SIZE
  if (scrollList.value) scrollList.value.scrollTop = 0
})

async function discover() {
  if (isBusy.value || !baseUrl.value.trim() || !apiKey.value.trim()) return
  operation.value = 'discover'
  error.value = ''
  catalog.value = null
  selected.value = new Set()
  query.value = ''
  visibleLimit.value = PAGE_SIZE
  try {
    const response = await http.post<Catalog>('/api/ai/models/catalog/discover', { base_url: baseUrl.value.trim(), api_key: apiKey.value.trim() })
    catalog.value = response.data
  } catch (e) { error.value = (e as Error).message }
  finally { operation.value = '' }
}

function toggle(id: string) {
  if (isBusy.value || !catalog.value) return
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else if (next.size < catalog.value.import_limit) next.add(id)
  selected.value = next
}

function toggleMatching() {
  if (isBusy.value || !canSelectMatching.value) return
  const next = new Set(selected.value)
  const removing = allMatchingSelected.value
  for (const model of matchingNew.value) {
    if (removing) next.delete(model.id)
    else next.add(model.id)
  }
  selected.value = next
}

async function submitImport() {
  if (isBusy.value || !catalog.value || !selected.value.size) return
  operation.value = 'import'
  error.value = ''
  try {
    const response = await http.post<CatalogImportResult>('/api/ai/models/catalog/import', {
      base_url: catalog.value.base_url,
      api_key: apiKey.value.trim(),
      model_ids: Array.from(selected.value),
    })
    emit('imported', response.data)
  } catch (e) { error.value = (e as Error).message }
  finally { operation.value = '' }
}

function close() { if (!isBusy.value) emit('close') }
function openManual() { if (!isBusy.value) emit('manual', catalog.value?.base_url ?? baseUrl.value.trim(), apiKey.value.trim()) }
</script>

<template>
  <Teleport to="body">
    <div class="modal-overlay catalog-overlay" @click.self="close">
      <section class="modal-dialog catalog-dialog" role="dialog" aria-modal="true" aria-labelledby="model-catalog-title" @keydown.esc.stop="close">
        <header class="modal-header">
          <div>
            <h2 id="model-catalog-title">从 API 端点添加模型</h2>
            <p class="catalog-intro">地址和 API Key 只填一次，再勾选要添加的模型。</p>
          </div>
          <button type="button" class="modal-close" aria-label="关闭添加模型" :disabled="isBusy" @click="close"><X :size="18" /></button>
        </header>

        <div class="modal-body catalog-body">
          <form class="catalog-connection" @submit.prevent="discover">
            <div class="form-group">
              <label class="form-label" for="catalog-base-url">API 地址（Base URL）</label>
              <input id="catalog-base-url" ref="baseInput" v-model="baseUrl" class="form-input" placeholder="http://192.168.1.10:8000/v1" :disabled="isBusy" required autocomplete="off" spellcheck="false" />
            </div>
            <div class="form-group">
              <label class="form-label" for="catalog-api-key">API Key</label>
              <input id="catalog-api-key" v-model="apiKey" class="form-input" type="password" placeholder="输入端点的 API Key" :disabled="isBusy" required autocomplete="off" />
            </div>
            <button class="btn btn-primary catalog-fetch" type="submit" :disabled="isBusy || !baseUrl.trim() || !apiKey.trim()"><List :size="15" />{{ operation === 'discover' ? '获取中…' : '获取模型列表' }}</button>
          </form>
          <p v-if="error" class="catalog-error" role="alert">{{ error }}</p>
          <p v-if="operation === 'discover'" class="catalog-hint" role="status">正在请求端点的模型目录…</p>
          <template v-if="catalog">
            <div class="catalog-toolbar">
              <label class="catalog-search"><Search :size="15" aria-hidden="true"/><input v-model="query" class="form-input" type="search" aria-label="筛选模型" placeholder="搜索模型 ID 或提供方" :disabled="isBusy" /></label>
              <label class="catalog-check"><input v-model="hideImported" type="checkbox" :disabled="isBusy" />隐藏已添加</label>
            </div>
            <div class="catalog-summary"><span role="status">共 {{ catalog.models.length }} 个 · 匹配 {{ filtered.length }} 个 · 已选 {{ selected.size }} 个</span><span :title="!canSelectMatching && matchingNew.length ? `一批最多 ${catalog.import_limit} 个，请缩小范围` : undefined"><button type="button" class="btn btn-ghost btn-sm" :disabled="isBusy || !canSelectMatching" @click="toggleMatching">{{ allMatchingSelected ? '取消当前筛选的勾选' : '全选当前筛选' }}</button></span></div>
            <div v-if="filtered.length" ref="scrollList" class="catalog-model-list" aria-label="端点模型列表">
              <label v-for="model in visible" :key="model.id" class="catalog-model" :class="{ 'is-selected': selected.has(model.id), 'is-imported': model.already_imported }">
                <input type="checkbox" :checked="selected.has(model.id)" :disabled="model.already_imported || isBusy || (selected.size >= catalog.import_limit && !selected.has(model.id))" @change="toggle(model.id)" />
                <span class="catalog-model-name"><b>{{ model.id }}</b><small v-if="model.owned_by">{{ model.owned_by }}</small></span>
                <span v-if="model.already_imported" class="catalog-tag">已添加</span>
              </label>
            </div>
            <p v-else class="catalog-empty">{{ catalog.models.length ? '没有匹配的模型，试试清除筛选。' : '该端点返回了空模型列表。' }}</p>
            <div v-if="visible.length < filtered.length" class="catalog-more"><span>已显示 {{ visible.length }} / {{ filtered.length }}</span><button type="button" class="btn btn-ghost btn-sm" :disabled="isBusy" @click="visibleLimit += PAGE_SIZE">显示更多</button></div>
            <p v-if="selected.size" class="catalog-hint">导入后不会切换现有默认模型或用途。<template v-if="selected.size >= catalog.import_limit"> 已达本次导入上限。</template></p>
          </template>
          <p v-else-if="!operation && !error" class="catalog-hint">支持 OpenAI 兼容的模型列表接口；只取目录，不发起模型推理。</p>
        </div>

        <footer class="modal-footer catalog-footer">
          <button type="button" class="btn btn-ghost manual-button" :disabled="isBusy" @click="openManual">手动添加</button>
          <button type="button" class="btn btn-ghost" :disabled="isBusy" @click="close">取消</button>
          <button type="button" class="btn btn-primary" :disabled="isBusy || !selected.size" @click="submitImport"><Download :size="15" />{{ operation === 'import' ? '正在导入…' : `导入${selected.size ? ` ${selected.size} 个模型` : '所选模型'}` }}</button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.catalog-dialog { width: min(760px, calc(100vw - 28px)); max-width: 760px; max-height: calc(100dvh - 28px); display: flex; flex-direction: column; }
.catalog-dialog .modal-header, .catalog-dialog .modal-footer { flex: 0 0 auto; }
.catalog-body { overflow: auto; min-height: 0; }
.catalog-intro { margin: 5px 0 0; color: var(--text-secondary); font-size: 13px; }
.catalog-connection { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr) auto; gap: 12px; align-items: end; }
.catalog-connection .form-group { margin: 0; min-width: 0; }
.catalog-fetch { min-height: 36px; white-space: nowrap; }
.catalog-toolbar { margin-top: 18px; display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.catalog-search { position: relative; flex: 1; min-width: 185px; color: var(--text-secondary); }
.catalog-search svg { position: absolute; top: 50%; left: 10px; transform: translateY(-50%); pointer-events: none; }
.catalog-search input { width: 100%; padding-left: 32px; }
.catalog-check { display: inline-flex; align-items: center; gap: 5px; color: var(--text-secondary); font-size: 13px; }
.catalog-summary, .catalog-more { display: flex; justify-content: space-between; gap: 8px; align-items: center; flex-wrap: wrap; color: var(--text-secondary); font-size: 12px; margin: 8px 0; }
.catalog-model-list { max-height: min(340px, 40dvh); overflow: auto; border: 1px solid var(--border-color-light); border-radius: 8px; }
.catalog-model { min-height: 46px; display: flex; gap: 10px; align-items: center; padding: 8px 12px; cursor: pointer; }
.catalog-model + .catalog-model { border-top: 1px solid var(--border-color-light); }
.catalog-model:hover, .catalog-model.is-selected { background: var(--bg-input); }
.catalog-model.is-imported { color: var(--text-tertiary); cursor: default; }
.catalog-model input, .catalog-check input { accent-color: var(--color-primary); flex-shrink: 0; }
.catalog-model-name { min-width: 0; flex: 1; display: grid; gap: 2px; overflow-wrap: anywhere; font-size: 13px; }
.catalog-model-name small { color: var(--text-secondary); font-size: 11px; }
.catalog-tag { flex: 0 0 auto; font-size: 11px; padding: 3px 7px; border-radius: 4px; background: var(--bg-input); }
.catalog-hint, .catalog-empty { margin: 12px 0 0; color: var(--text-secondary); font-size: 13px; }
.catalog-error { margin: 12px 0 0; padding: 8px 10px; border: 1px solid #fecaca; border-radius: 6px; color: #b91c1c; background: #fef2f2; font-size: 13px; }
.catalog-footer .manual-button { margin-right: auto; }
@media (max-width: 620px) { .catalog-connection { grid-template-columns: 1fr; } .catalog-fetch { justify-self: start; } }
</style>
