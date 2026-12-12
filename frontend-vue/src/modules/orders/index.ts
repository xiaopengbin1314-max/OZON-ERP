import type { AppModule } from '@/app/contracts'
import OrdersView from './views/OrdersView.vue'

export const ordersModule: AppModule = {
  key: 'orders',
  label: '订单',
  description: 'Ozon 店铺订单拉取、本地镜像与发货管理',
  group: '运营工具',
  groupOrder: 20,
  order: 4,
  routes: [{ path: '/orders', name: 'orders', component: OrdersView }],
  navigation: [{ label: '我的订单', path: '/orders', icon: 'clipboard-list', order: 4 }],
}
