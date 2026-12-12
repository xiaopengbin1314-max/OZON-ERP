import type { AppModule, AppNavigationItem } from '@/app/contracts'
import { aiModule } from '@/modules/ai'
import { catalogModule } from '@/modules/catalog'
import { dashboardModule } from '@/modules/dashboard'
import { mediaModule } from '@/modules/media'
import { pricingModule } from '@/modules/pricing'
import { onlineProductsModule } from '@/modules/online-products'
import { ordersModule } from '@/modules/orders'
import { publishModule } from '@/modules/publish'
import { storeModule } from '@/modules/store'
import { systemModule } from '@/modules/system'
import { selectionModule } from '@/modules/selection'
import { templateModule } from '@/modules/template'

export const appModules: AppModule[] = [dashboardModule, catalogModule, selectionModule, mediaModule, pricingModule, onlineProductsModule, ordersModule, publishModule, storeModule, aiModule, templateModule, systemModule]

/**
 * 侧栏导航结构与旧版 frontend/index.html:448-608 完全一致。
 *
 * 旧版侧栏是写死在 index.html 里的（4 个分组 + 可展开父级），其中一批入口
 * （选品分析/跟卖监控/促销活动/账户明细等）在旧版就指向「正在开发中」占位页。
 * 这里按旧版原样复刻分组、顺序、层级与图标，不改旧版任何内容。
 * 唯一新增项是「系统状态」——新架构的模块健康页，旧版没有对应入口。
 */
export const navigationGroups: Array<{
  label: string
  order: number
  items: AppNavigationItem[]
}> = [
  {
    label: '工作区',
    order: 0,
    items: [{ label: '首页', path: '/home', icon: 'home', order: 0 }],
  },
  {
    label: '刊登管理',
    order: 15,
    items: [
      {
        label: '刊登管理',
        path: '',
        icon: 'upload-cloud',
        order: 0,
        children: [
          { label: '采集箱', path: '/collect', icon: 'box', order: 0 },
          { label: '上架记录', path: '/publish', icon: 'clipboard-list', order: 1 },
          { label: '定价计算器', path: '/pricing', icon: 'calculator', order: 2 },
          { label: '在线商品', path: '/online-products', icon: 'package', order: 3 },
        ],
      },
    ],
  },
  {
    label: '订单',
    order: 18,
    items: [
      {
        label: '订单',
        path: '',
        icon: 'clipboard-list',
        order: 0,
        children: [{ label: '我的订单', path: '/orders', icon: 'clipboard-list', order: 0 }],
      },
    ],
  },
  {
    label: '运营工具',
    order: 20,
    items: [
      {
        label: '选品分析',
        path: '',
        icon: 'bar-chart-3',
        order: 0,
        children: [
          { label: '智选资产库', path: '/selection', icon: 'star', order: 0 },
          { label: '询盘记录', path: '/selection/inquiry', icon: 'message-square', order: 1 },
          { label: '关键词', path: '/keywords', icon: 'key-round', order: 2 },
        ],
      },
      {
        label: '跟卖监控',
        path: '',
        icon: 'shield-alert',
        order: 1,
        children: [{ label: '跟卖下架', path: '/hijack-remove', icon: 'shield-off', order: 0 }],
      },
      {
        label: '促销活动',
        path: '',
        icon: 'tag',
        order: 2,
        children: [
          { label: 'AI广告监控', path: '/ad-monitor', icon: 'bot', order: 0 },
          { label: '自动移除促销', path: '/promo-remove', icon: 'x-circle', order: 1 },
        ],
      },
      {
        label: '图片管理',
        path: '',
        icon: 'image',
        order: 3,
        children: [
          { label: 'AI图片生成', path: '/ai-image', icon: 'sparkles', order: 0 },
          { label: '我的图库', path: '/media', icon: 'images', order: 1 },
        ],
      },
    ],
  },
  {
    label: '模板管理',
    order: 25,
    items: [
      {
        label: '模板中心',
        path: '',
        icon: 'layout-template',
        order: 0,
        children: [
          { label: '商品模板', path: '/templates', icon: 'layout-template', order: 0 },
          { label: '水印模板', path: '/watermark-templates', icon: 'stamp', order: 1 },
        ],
      },
    ],
  },
  {
    label: '系统设置',
    order: 30,
    items: [
      {
        label: '店铺管理',
        path: '',
        icon: 'store',
        order: 0,
        children: [
          { label: '账户明细', path: '/account-detail', icon: 'receipt', order: 0 },
          { label: '绑定店铺', path: '/stores', icon: 'link', order: 1 },
          { label: '模型管理', path: '/models', icon: 'brain', order: 2 },
        ],
      },
      // 新架构新增：旧版没有模块健康页，保留入口便于排查连接状态
      { label: '系统状态', path: '/system', icon: 'settings', order: 1 },
    ],
  },
]
