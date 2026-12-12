import type { AppModule } from '@/app/contracts'
import SystemStatus from './views/SystemStatus.vue'

export const systemModule: AppModule = {
  key: 'system',
  label: '系统',
  description: '运行状态、健康检查与模块清单',
  group: '系统设置',
  groupOrder: 30,
  order: 1,
  routes: [{ path: '/system', name: 'system-status', component: SystemStatus }],
  navigation: [{ label: '系统状态', path: '/system', icon: 'settings', order: 1 }],
}
