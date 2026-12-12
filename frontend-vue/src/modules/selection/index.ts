import type { AppModule } from '@/app/contracts'
import SelectionView from './views/SelectionView.vue'
import VerifyWorkbenchView from './views/VerifyWorkbenchView.vue'
import InquiryRecordsView from './views/InquiryRecordsView.vue'

export const selectionModule: AppModule = {
  key: 'selection', label: '智选资产库', description: '竞品、货源和采集快照',
  group: '运营工具', groupOrder: 20, order: 0,
  routes: [
    { path: '/selection', name: 'selection-assets', component: SelectionView },
    { path: '/selection/verify', name: 'selection-verify', component: VerifyWorkbenchView },
    { path: '/selection/inquiry', name: 'selection-inquiry', component: InquiryRecordsView },
  ],
  navigation: [
    { label: '智选资产库', path: '/selection', icon: 'star', order: 0 },
    { label: '询盘记录', path: '/selection/inquiry', icon: 'message-square', order: 1 },
  ],
}
