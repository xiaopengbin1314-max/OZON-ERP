import type { AppModule } from '@/app/contracts'
import StoreView from './views/StoreView.vue'

export const storeModule: AppModule = {
  key: 'store',
  label: '店铺',
  description: 'Ozon 店铺授权管理（API/Cookie）、分组与凭据供给',
  group: '系统设置',
  groupOrder: 30,
  order: 1,
  routes: [{ path: '/stores', name: 'store-manage', component: StoreView }],
  navigation: [{ label: '店铺管理', path: '/stores', icon: 'store', order: 1 }],
}
