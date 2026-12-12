import type { AppModule } from '@/app/contracts'
import TemplateView from './views/TemplateView.vue'

export const templateModule: AppModule = {
  key: 'template',
  label: '商品模板',
  description: '上架可复用的模板配置（AI 文案/图片、水印、库存、上架模式）',
  group: '系统设置',
  groupOrder: 30,
  order: 3,
  routes: [{ path: '/templates', name: 'product-templates', component: TemplateView }],
  navigation: [{ label: '商品模板', path: '/templates', icon: 'layout-template', order: 3 }],
}
