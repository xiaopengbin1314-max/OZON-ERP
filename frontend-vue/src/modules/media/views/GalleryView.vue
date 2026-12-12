<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Images, Link, Search, Sparkles, Star, Trash2, Upload, Download } from 'lucide-vue-next'

import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface GalleryAsset {
  id: number
  filename: string
  title: string
  url: string
  source: string
  prompt: string
  tags: string[]
  favorite: boolean
  file_size: number
  created_at: string | null
}

/** 与旧版 media-segments 一致的四个筛选段 */
const SEGMENTS = [
  { key: 'all', label: '全部', source: '', favorite: false },
  { key: 'upload', label: '上传', source: 'upload', favorite: false },
  { key: 'ai', label: 'AI 生成', source: 'ai', favorite: false },
  { key: 'favorite', label: '收藏', source: '', favorite: true },
] as const

const assets = ref<GalleryAsset[]>([])
const keyword = ref('')
const segment = ref<string>('all')
const loading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const activeSegment = computed(() => SEGMENTS.find((item) => item.key === segment.value)!)

async function load() {
  loading.value = true
  try {
    const response = await http.get<{ list: GalleryAsset[] }>('/api/media/gallery', {
      params: {
        keyword: keyword.value.trim() || undefined,
        source: activeSegment.value.source || undefined,
        favorite: activeSegment.value.favorite ? true : undefined,
      },
    })
    assets.value = response.data.list
  } catch (error) {
    toast((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

let searchTimer: ReturnType<typeof setTimeout> | undefined
function onSearchInput() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(load, 300)
}

function pickFiles() {
  fileInput.value?.click()
}

async function onFilesChosen(event: Event) {
  const input = event.target as HTMLInputElement
  if (!input.files?.length) return
  toast(`正在上传 ${input.files.length} 张图片...`, 'info')
  const form = new FormData()
  for (const file of Array.from(input.files)) form.append('files', file)
  try {
    const response = await http.post<{ total: number }>('/api/media/gallery/upload', form)
    toast(`已上传 ${response.data.total} 张图片`, 'success')
    input.value = ''
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  }
}

async function toggleFavorite(asset: GalleryAsset) {
  try {
    await http.put(`/api/media/gallery/${asset.id}`, { favorite: !asset.favorite })
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  }
}

async function copyUrl(asset: GalleryAsset) {
  await navigator.clipboard.writeText(new URL(asset.url, window.location.origin).href)
  toast('图片链接已复制', 'success')
}

async function removeAsset(asset: GalleryAsset) {
  if (!window.confirm('确定删除这张图片吗？')) return
  try {
    await http.delete(`/api/media/gallery/${asset.id}`)
    toast('图片已删除', 'success')
    await load()
  } catch (error) {
    toast((error as Error).message, 'error')
  }
}

// 图片详情弹窗（老版 media.js:showGalleryAsset：大图 + 来源/大小/时间/提示词 + 复制链接）
const detail = ref<GalleryAsset | null>(null)
const showDetail = ref(false)

function preview(asset: GalleryAsset) {
  detail.value = asset
  showDetail.value = true
}

async function copyDetailLink() {
  if (!detail.value) return
  const url = new URL(detail.value.url, window.location.origin).href
  try {
    await navigator.clipboard.writeText(url)
    toast('链接已复制', 'success')
  } catch {
    // 非安全上下文时降级
    const area = document.createElement('textarea')
    area.value = url
    document.body.appendChild(area)
    area.select()
    document.execCommand('copy')
    area.remove()
    toast('链接已复制', 'success')
  }
}

function formatFileSize(bytes: number) {
  const size = Number(bytes || 0)
  return size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(size / 1024))} KB`
}

onMounted(load)
</script>

<template>
  <!-- 结构与 class 完全对应旧版 js/pages/media.js 的 renderGalleryPage/galleryCard -->
  <div class="media-page">
    <div class="media-page-head">
      <div>
        <h2>我的图库</h2>
        <p>集中管理商品图片与 AI 创作素材</p>
      </div>
      <div class="media-head-actions">
        <input
          ref="fileInput"
          type="file"
          accept="image/png,image/jpeg,image/webp"
          multiple
          hidden
          @change="onFilesChosen"
        />
        <button class="btn btn-sm btn-ghost" @click="pickFiles"><Upload :size="15" /> 上传图片</button>
        <button class="btn btn-sm btn-primary" title="AI 生成功能迁移中" disabled>
          <Sparkles :size="15" /> AI 生成
        </button>
      </div>
    </div>

    <div class="media-toolbar">
      <div class="media-search">
        <Search :size="15" />
        <input v-model="keyword" placeholder="搜索名称、标签或提示词" @input="onSearchInput" />
      </div>
      <div class="media-segments">
        <button
          v-for="item in SEGMENTS"
          :key="item.key"
          :class="{ active: segment === item.key }"
          @click="segment = item.key; load()"
        >
          <Star v-if="item.key === 'favorite'" :size="13" />
          {{ item.label }}
        </button>
      </div>
      <span class="media-count">{{ assets.length }} 张</span>
    </div>

    <div class="gallery-grid">
      <div v-if="loading" class="media-loading">正在读取图库...</div>
      <div v-else-if="assets.length === 0" class="media-empty">
        <Images :size="38" />
        <strong>暂无图片</strong>
        <span>上传图片或使用 AI 生成后会显示在这里</span>
      </div>
      <article v-else v-for="asset in assets" :key="asset.id" class="gallery-item">
        <button class="gallery-preview" @click="preview(asset)">
          <img :src="asset.url" :alt="asset.title" loading="lazy" />
        </button>
        <div class="gallery-meta">
          <div>
            <strong :title="asset.title">{{ asset.title }}</strong>
            <small>{{ asset.source === 'ai' ? 'AI 生成' : '本地上传' }} · {{ formatFileSize(asset.file_size) }}</small>
          </div>
          <button
            class="gallery-star"
            :class="{ active: asset.favorite }"
            title="收藏"
            @click="toggleFavorite(asset)"
          >
            <Star :size="15" />
          </button>
        </div>
        <div v-if="asset.tags.length" class="gallery-tags">
          <span v-for="tag in asset.tags.slice(0, 2)" :key="tag">{{ tag }}</span>
        </div>
        <div class="gallery-actions">
          <button title="复制链接" @click="copyUrl(asset)"><Link :size="14" /></button>
          <a :href="asset.url" download title="下载"><Download :size="14" /></a>
          <button class="danger" title="删除" @click="removeAsset(asset)"><Trash2 :size="14" /></button>
        </div>
      </article>
    </div>

    <!-- 图片详情（老版 media.js:showGalleryAsset） -->
    <div v-if="showDetail && detail" class="modal-overlay" @click.self="showDetail = false">
      <div class="modal-dialog">
        <div class="modal-header"><h2>图片详情</h2><button class="modal-close" @click="showDetail = false">×</button></div>
        <div class="modal-body">
          <div class="gallery-detail-image"><img :src="detail.url" :alt="detail.title" /></div>
          <div class="detail-grid">
            <div class="detail-row"><span>标题</span><strong>{{ detail.title || '未命名' }}</strong></div>
            <div class="detail-row"><span>来源</span><strong>{{ detail.source === 'ai' ? 'AI 生成' : '手动上传' }}</strong></div>
            <div class="detail-row"><span>文件大小</span><strong>{{ formatFileSize(detail.file_size) }}</strong></div>
            <div class="detail-row"><span>创建时间</span><strong>{{ detail.created_at || '—' }}</strong></div>
            <div v-if="detail.tags?.length" class="detail-row detail-row-full"><span>标签</span><strong>{{ detail.tags.join('、') }}</strong></div>
            <div v-if="detail.prompt" class="detail-row detail-row-full"><span>提示词</span><strong class="detail-prompt">{{ detail.prompt }}</strong></div>
          </div>
        </div>
        <div class="modal-footer"><button class="btn btn-ghost" @click="showDetail = false">关闭</button><button class="btn btn-primary" @click="copyDetailLink">复制链接</button></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.gallery-detail-image {
  display: flex; align-items: center; justify-content: center;
  margin-bottom: 16px; padding: 12px;
  border: 1px solid var(--border-color-light); border-radius: 8px; background: var(--bg-input);
}
.gallery-detail-image img { max-width: 100%; max-height: 320px; object-fit: contain; border-radius: 4px; }
.detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 18px; }
.detail-row { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--border-color-light); }
.detail-row span { color: var(--text-tertiary); font-size: 11px; }
.detail-row strong { color: var(--text-primary); font-size: 13px; font-weight: 600; word-break: break-all; }
.detail-row-full { grid-column: 1 / -1; }
.detail-prompt { font-weight: 400; line-height: 1.6; }
</style>
