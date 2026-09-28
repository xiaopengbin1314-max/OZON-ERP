import type { AppModule } from '@/app/contracts'
import OnlineProductsView from './views/OnlineProductsView.vue'

export const onlineProductsModule: AppModule = {
  key: 'online-products',
  label: '在线商品',
  description: 'Ozon 店铺商品同步、价格库存更新与本地管理',
  group: '刊登管理',
  groupOrder: 15,
  order: 2,
  routes: [{ path: '/online-products', name: 'online-products', component: OnlineProductsView }],
  navigation: [{ label: '在线商品', path: '/online-products', icon: 'package', order: 2 }],
}
