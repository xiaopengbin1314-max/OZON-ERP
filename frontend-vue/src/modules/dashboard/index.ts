import type { AppModule } from '@/app/contracts'
import DashboardView from './views/DashboardView.vue'

export const dashboardModule: AppModule = {
  key: 'dashboard',
  label: '工作台',
  description: '采集、刊登、在线商品与服务状态总览',
  group: '工作区',
  groupOrder: 0,
  order: 0,
  routes: [{ path: '/home', name: 'dashboard', component: DashboardView }],
  navigation: [{ label: '首页', path: '/home', icon: 'home', order: 0 }],
}
