<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  BarChart3,
  Bell,
  Bot,
  Box,
  Brain,
  LayoutTemplate,
  Calculator,
  Check,
  ChevronDown,
  ChevronRight,
  Circle,
  ClipboardList,
  Home,
  Image as ImageIcon,
  Images,
  KeyRound,
  Link as LinkIcon,
  PanelLeftClose,
  PanelLeftOpen,
  Package,
  MessageSquare,
  Plus,
  Receipt,
  Search,
  Settings,
  ShieldAlert,
  ShieldOff,
  Sparkles,
  Stamp,
  Star,
  Store,
  Tag,
  UploadCloud,
  Wand2,
  XCircle,
} from 'lucide-vue-next'

import { navigationGroups } from '@/app/module-registry'
import { toastStore } from '@/shared/toast'

// 图标名 → 组件，覆盖旧版 index.html 侧栏用到的全部 data-lucide 名
const ICONS: Record<string, Component> = {
  home: Home,
  images: Images,
  image: ImageIcon,
  settings: Settings,
  box: Box,
  brain: Brain,
  'layout-template': LayoutTemplate,
  calculator: Calculator,
  package: Package,
  'upload-cloud': UploadCloud,
  'clipboard-list': ClipboardList,
  sparkles: Sparkles,
  store: Store,
  'bar-chart-3': BarChart3,
  star: Star,
  'key-round': KeyRound,
  'message-square': MessageSquare,
  'shield-alert': ShieldAlert,
  'shield-off': ShieldOff,
  tag: Tag,
  bot: Bot,
  'x-circle': XCircle,
  receipt: Receipt,
  link: LinkIcon,
  'wand-2': Wand2,
  stamp: Stamp,
}

const route = useRoute()
const router = useRouter()
const collapsed = ref(localStorage.getItem('geekozon_sidebarCollapsed') === 'true')
const mobileOpen = ref(false)
const searchInput = ref<HTMLInputElement | null>(null)
// 可展开父级：同一时刻只展开一个（旧 sidebar.js:38-51 的行为）
const expandedLabel = ref('')

/** 命中当前路由的父级默认展开（旧 sidebar.js:setActiveItem 会展开父级） */
function isParentActive(item: { children?: { path: string }[] }) {
  return Boolean(item.children?.some((child) => child.path === route.path))
}

function toggleParent(label: string) {
  expandedLabel.value = expandedLabel.value === label ? '' : label
}

function isExpanded(item: { label: string; children?: { path: string }[] }) {
  return expandedLabel.value === item.label || isParentActive(item)
}

function toggleSidebar() {
  collapsed.value = !collapsed.value
  localStorage.setItem('geekozon_sidebarCollapsed', String(collapsed.value))
}

// 顶栏快捷入口（老版 header.js:50-67 的三个 Tab）
function go(path: string) {
  router.push(path)
}

// 全局搜索（老版 header.js:handleSearch —— 回车跳到采集箱按关键词过滤）
function handleSearch() {
  const keyword = searchInput.value?.value?.trim()
  router.push({ path: '/collect', query: keyword ? { keyword } : {} })
}

// 全局快捷键（老版 app.js:81-99）：Ctrl+K 聚焦搜索、Ctrl+B 折叠侧栏
function handleKeydown(event: KeyboardEvent) {
  const meta = event.ctrlKey || event.metaKey
  if (meta && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    searchInput.value?.focus()
  } else if (meta && event.key.toLowerCase() === 'b') {
    event.preventDefault()
    toggleSidebar()
  }
}

onMounted(() => document.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="flex h-screen overflow-hidden">
    <!-- 侧栏（TailAdmin 真实结构） -->
    <aside
      id="sidebar"
      class="sidebar is-open w-[260px]! shrink-0 bg-white border-r border-gray-200 overflow-y-auto no-scrollbar"
      :class="{ collapsed, 'mobile-open': mobileOpen }"
    >
      <div class="sidebar-brand flex items-center gap-2 px-5 py-5 border-b border-gray-100">
        <a href="/" class="flex items-center gap-2.5">
          <span
            class="w-8 h-8 rounded-md bg-gray-900 flex items-center justify-center text-white font-bold text-sm"
            >G</span
          >
          <span class="logo-text"
            ><strong class="font-semibold text-gray-800 text-base">GeekOzon</strong
            ><small>ERP</small></span
          >
        </a>
      </div>

      <nav class="px-3 py-4 flex flex-col gap-1" id="sidebarNav">
        <template v-for="group in navigationGroups" :key="group.label">
          <div class="sidebar-section-label"><span>{{ group.label }}</span></div>

          <!-- 分组内的可展开父级（旧版 .nav-parent / .menu-dropdown） -->
          <template v-for="item in group.items" :key="item.path || item.label">
            <div v-if="item.children?.length" class="nav-parent" :class="{ expanded: isExpanded(item) }">
              <button class="nav-item menu-item menu-item-inactive w-full" :title="item.label" @click="toggleParent(item.label)">
                <span class="menu-item-icon menu-item-icon-inactive">
                  <component :is="ICONS[item.icon] ?? Circle" :size="20" />
                </span>
                <span class="menu-text">{{ item.label }}</span>
                <span class="menu-item-arrow">
                  <ChevronDown :size="16" />
                </span>
              </button>
              <div class="menu-dropdown pl-9">
                <router-link
                  v-for="child in item.children"
                  :key="child.path"
                  :to="child.path"
                  class="nav-item menu-dropdown-item"
                  :class="route.path === child.path ? 'menu-dropdown-item-active active' : 'menu-dropdown-item-inactive'"
                  :title="child.label"
                >
                  <component :is="ICONS[child.icon] ?? Circle" :size="18" />
                  <span class="menu-text">{{ child.label }}</span>
                </router-link>
              </div>
            </div>

            <router-link
              v-else
              :to="item.path"
              class="nav-item menu-item"
              :class="route.path === item.path ? 'menu-item-active active' : 'menu-item-inactive'"
              :title="item.label"
            >
              <span
                class="menu-item-icon"
                :class="route.path === item.path ? 'menu-item-icon-active' : 'menu-item-icon-inactive'"
              >
                <component :is="ICONS[item.icon] ?? Circle" :size="20" />
              </span>
              <span class="menu-text">{{ item.label }}</span>
            </router-link>
          </template>
        </template>
      </nav>

      <div class="sidebar-utility">
        <button class="sidebar-store-status" title="店铺连接状态" @click="go('/stores')">
          <span class="sidebar-store-icon">
            <Store :size="15" />
            <i class="sidebar-store-check"><Check :size="9" /></i>
          </span>
          <span class="sidebar-store-copy"
            ><strong>Ozon 店铺</strong><small><span></span>连接正常</small></span
          >
          <i class="sidebar-store-arrow"><ChevronRight :size="13" /></i>
        </button>
        <button class="sidebar-collapse-control" title="收起侧栏" @click="toggleSidebar">
          <PanelLeftClose v-if="!collapsed" :size="15" />
          <PanelLeftOpen v-else :size="15" />
          <span>收起侧栏</span>
        </button>
      </div>
    </aside>

    <!-- 移动端遮罩 -->
    <div
      class="mobile-overlay fixed inset-0 z-40 bg-gray-900/50 lg:hidden"
      id="mobileOverlay"
      @click="mobileOpen = false"
    ></div>

    <!-- 内容区 -->
    <div class="relative flex flex-col flex-1 overflow-x-hidden overflow-y-auto" :class="{ 'online-workspace': route.path === '/online-products' }">
      <header
        class="sticky top-0 z-30 flex w-full items-center justify-between gap-4 border-b border-gray-200 bg-white/90 backdrop-blur-xl px-4 py-3.5 lg:px-6"
        id="header"
      >
        <button
          class="sidebar-toggle flex items-center justify-center w-10 h-10 rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-700 transition"
          id="sidebarToggle"
          title="切换菜单"
          @click="toggleSidebar"
        >
          <PanelLeftClose v-if="!collapsed" :size="22" />
          <PanelLeftOpen v-else :size="22" />
        </button>

        <form class="relative hidden md:block flex-1 max-w-md" @submit.prevent="handleSearch">
          <span class="absolute left-4 top-1/2 -translate-y-1/2 text-gray-400">
            <Search :size="18" />
          </span>
          <input
            ref="searchInput"
            type="text"
            placeholder="搜索商品、SKU 或上架记录"
            id="globalSearch"
            class="h-10 w-full rounded-md border border-gray-200 bg-gray-50 pl-11 pr-20 text-sm text-gray-700 placeholder:text-gray-400 focus:border-brand-500 focus:bg-white focus:outline-none focus:ring-4 focus:ring-brand-500/10 transition"
          />
          <button
            type="submit"
            class="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-lg bg-white px-2 py-1 text-xs font-medium text-gray-500 border border-gray-200 shadow-theme-xs"
          >
            ⌘K
          </button>
        </form>

        <div class="flex items-center gap-2 sm:gap-3">
          <nav
            class="header-tabs hidden lg:flex items-center gap-1 bg-gray-50 rounded-lg p-1"
            id="headerTabs"
          >
            <button
              class="header-tab flex items-center justify-center w-9 h-8 rounded-md text-gray-400 hover:text-gray-700 hover:bg-white transition"
              title="AI 创作引擎"
              @click="go('/ai-write')"
            >
              <Sparkles :size="16" />
            </button>
            <button
              class="header-tab flex items-center justify-center w-9 h-8 rounded-md text-gray-400 hover:text-gray-700 hover:bg-white transition"
              title="采集箱"
              @click="go('/collect')"
            >
              <Images :size="16" />
            </button>
            <button
              class="header-tab flex items-center justify-center w-9 h-8 rounded-md text-gray-400 hover:text-gray-700 hover:bg-white transition"
              title="上架记录"
              @click="go('/publish')"
            >
              <UploadCloud :size="16" />
            </button>
          </nav>

          <span class="hidden lg:block w-px h-6 bg-gray-200"></span>

          <button
            class="header-icon-btn flex items-center justify-center w-10 h-10 rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-700 transition"
            id="newActionBtn"
            title="新增商品"
            @click="go('/collect')"
          >
            <Plus :size="20" />
          </button>

          <button
            class="relative flex items-center justify-center w-10 h-10 rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-700 transition"
            title="通知"
          >
            <Bell :size="20" />
            <span class="absolute top-1.5 right-1.5 flex h-2 w-2">
              <span class="absolute inline-flex h-full w-full animate-ping rounded-full bg-orange-400 opacity-75"></span>
              <span class="relative inline-flex h-2 w-2 rounded-full bg-orange-500"></span>
            </span>
          </button>

          <span class="hidden lg:block w-px h-6 bg-gray-200"></span>

          <button class="header-store-btn" title="店铺管理" @click="go('/stores')">
            <span class="header-store-dot"></span>
            <span class="hidden sm:inline">Ozon 店铺</span>
            <ChevronRight :size="14" />
          </button>

          <div
            class="user-menu flex items-center gap-3 pl-2 cursor-pointer"
            id="userAvatar"
            title="用户中心"
          >
            <div
              class="w-9 h-9 rounded-full bg-gradient-to-br from-brand-400 to-brand-600 flex items-center justify-center text-white text-sm font-semibold shadow-theme-sm"
            >
              U
            </div>
            <div class="hidden lg:flex flex-col leading-tight">
              <span class="text-sm font-medium text-gray-800">用户</span>
              <span class="text-xs text-gray-500">运营员</span>
            </div>
            <ChevronDown class="hidden lg:block text-gray-400" :size="16" />
          </div>
        </div>
      </header>

      <main class="main-content p-4 md:p-6 mx-auto w-full max-w-[1536px]" id="mainContent">
        <div class="page-container" id="pageContainer">
          <router-view />
        </div>
      </main>
    </div>
  </div>

  <div class="toast-container" id="toastContainer">
    <div v-for="item in toastStore.list" :key="item.id" class="toast" :class="item.type">
      {{ item.text }}
    </div>
  </div>
</template>

<style scoped>
/* 在线商品是有界表格工作区；其它页面沿用文档滚动。 */
.online-workspace { min-width: 0; overflow: hidden; }
.online-workspace > #header { flex-shrink: 0; }
.online-workspace > #mainContent { display: flex; flex: 1; min-height: 0; max-width: none; padding: 12px 16px !important; overflow: hidden; }
.online-workspace #pageContainer { display: flex; flex: 1; min-width: 0; min-height: 0; max-width: none; overflow: hidden; animation: none; }
/* lucide-vue-next 渲染的 svg 对齐旧 data-lucide 图标的盒模型 */
.menu-item-icon :deep(svg),
.sidebar-store-icon :deep(svg),
.sidebar-store-arrow :deep(svg),
.sidebar-collapse-control :deep(svg) {
  display: block;
}
</style>
