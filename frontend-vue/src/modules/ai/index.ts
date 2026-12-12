import type { AppModule } from '@/app/contracts'
import AiWriteView from './views/AiWriteView.vue'
import ModelView from './views/ModelView.vue'

export const aiModule: AppModule = {
  key: 'ai',
  label: 'AI工具',
  description: 'AI 提供商配置与商品文案生成',
  group: '系统设置',
  groupOrder: 30,
  order: 2,
  routes: [
    { path: '/models', name: 'ai-models', component: ModelView },
    // AI 撰写页与老版路径一致（老侧栏/顶栏「AI 创作引擎」直达）
    { path: '/ai-write', name: 'ai-write', component: AiWriteView },
  ],
  navigation: [{ label: '模型管理', path: '/models', icon: 'brain', order: 2 }],
}
