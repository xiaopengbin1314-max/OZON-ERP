import type { AppModule } from '@/app/contracts'
import CollectView from './views/CollectView.vue'

export const catalogModule: AppModule = {
  key: 'catalog',
  label: '商品采集',
  description: '采集商品池、去重合并、分组、收藏与选品规则',
  group: '刊登管理',
  groupOrder: 15,
  order: 0,
  routes: [{ path: '/collect', name: 'product-collect', component: CollectView }],
  navigation: [{ label: '采集箱', path: '/collect', icon: 'box', order: 0 }],
}
