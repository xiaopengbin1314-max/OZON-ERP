import type { AppModule } from '@/app/contracts'
import AIImageView from './views/AIImageView.vue'
import GalleryView from './views/GalleryView.vue'
import RetouchTemplateView from './views/RetouchTemplateView.vue'

export const mediaModule: AppModule = {
  key: 'media',
  label: '素材库',
  description: '图库素材管理与水印模板',
  group: '运营工具',
  groupOrder: 20,
  order: 1,
  routes: [
    { path: '/media', name: 'media-gallery', component: GalleryView },
    // AI 改图模板（对齐 BCS「上架模板 → AI改图模板」）
    { path: '/ai-retouch-templates', name: 'media-retouch-templates', component: RetouchTemplateView },
    // AI 生图与老版路径一致（老侧栏「图片管理 → AI图片生成」直达）
    { path: '/ai-image', name: 'media-ai-image', component: AIImageView },
  ],
  navigation: [
    { label: '我的图库', path: '/media', icon: 'images', order: 1 },
    { label: 'AI改图模板', path: '/ai-retouch-templates', icon: 'wand-sparkles', order: 2 },
  ],
}
