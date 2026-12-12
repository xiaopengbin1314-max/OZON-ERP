import type { AppModule } from '@/app/contracts'
import AIImageView from './views/AIImageView.vue'
import GalleryView from './views/GalleryView.vue'
import WatermarkTemplateView from './views/WatermarkTemplateView.vue'

export const mediaModule: AppModule = {
  key: 'media',
  label: '素材库',
  description: '图库素材管理与水印模板',
  group: '运营工具',
  groupOrder: 20,
  order: 1,
  routes: [
    { path: '/media', name: 'media-gallery', component: GalleryView },
    // 水印模板（唯一入口：批量优化「优化图片」直接套用这里的模板）
    { path: '/watermark-templates', name: 'media-watermark-templates', component: WatermarkTemplateView },
    // AI 生图与老版路径一致（老侧栏「图片管理 → AI图片生成」直达）
    { path: '/ai-image', name: 'media-ai-image', component: AIImageView },
  ],
  navigation: [
    { label: '我的图库', path: '/media', icon: 'images', order: 1 },
    { label: '水印模板', path: '/watermark-templates', icon: 'stamp', order: 2 },
  ],
}
