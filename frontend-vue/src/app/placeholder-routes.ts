/**
 * 旧侧栏里「尚未实现」的入口。
 *
 * 旧版 index.html 的侧栏比已实现页面多出一批入口（选品分析 / 跟卖监控 /
 * 促销活动 / 账户明细 等），点进去是 router.js 的「正在开发中」占位页。
 * 为了和新旧界面完全一致，这里同样保留这些入口，路由指向占位页。
 */
import type { RouteRecordRaw } from 'vue-router'

import ComingSoonView from './views/ComingSoonView.vue'

export interface PlaceholderNavItem {
  label: string
  path: string
  icon: string
  title: string
}

export const placeholderRoutes: RouteRecordRaw[] = [
  '/keywords',
  '/hijack-remove',
  '/ad-monitor',
  '/promo-remove',
  '/account-detail',
].map((path) => ({
  path,
  name: `coming-soon${path.replace(/\//g, '-')}`,
  component: ComingSoonView,
}))
