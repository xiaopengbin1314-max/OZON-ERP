import type { AppModule } from '@/app/contracts'
import PublishView from './views/PublishView.vue'

export const publishModule: AppModule = {
  key: 'publish',
  label: '上架发布',
  description: '发布记录、任务状态、失败重试与批量提交',
  group: '刊登管理',
  groupOrder: 15,
  order: 3,
  routes: [{ path: '/publish', name: 'publish-records', component: PublishView }],
  navigation: [{ label: '上架记录', path: '/publish', icon: 'upload-cloud', order: 3 }],
}
