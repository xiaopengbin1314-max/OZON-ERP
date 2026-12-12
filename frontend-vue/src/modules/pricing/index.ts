import type { AppModule } from '@/app/contracts'
import CalculatorView from './views/CalculatorView.vue'

export const pricingModule: AppModule = {
  key: 'pricing',
  label: '定价',
  description: '利润计算引擎、定价配置、类目佣金与定价历史',
  group: '刊登管理',
  groupOrder: 15,
  order: 1,
  routes: [{ path: '/pricing', name: 'pricing-calculator', component: CalculatorView }],
  navigation: [{ label: '定价计算器', path: '/pricing', icon: 'calculator', order: 1 }],
}
