import type { RouteRecordRaw } from 'vue-router'

export interface AppNavigationItem {
  label: string
  path: string
  /** lucide 图标名，见 AppShell 的 NAV_ICONS 映射 */
  icon: string
  order: number
  /** 子菜单：有值时渲染成可展开父级（对应旧版 .nav-parent / .menu-dropdown） */
  children?: AppNavigationItem[]
}

export interface AppModule {
  key: string
  label: string
  description: string
  /** 侧栏分组标题（对应旧版侧栏的 sidebar-section-label） */
  group: string
  groupOrder: number
  order: number
  routes: RouteRecordRaw[]
  navigation: AppNavigationItem[]
}
