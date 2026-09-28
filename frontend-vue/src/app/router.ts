import { createRouter, createWebHistory } from 'vue-router'

import AppShell from '@/app/shell/AppShell.vue'
import { appModules } from '@/app/module-registry'
import { placeholderRoutes } from '@/app/placeholder-routes'

export default createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      component: AppShell,
      children: [
        { path: '', redirect: '/home' },
        ...appModules.flatMap((module) => module.routes),
        // 旧侧栏里指向「正在开发中」的入口（与旧版保持一致）
        ...placeholderRoutes,
      ],
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/media',
    },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
