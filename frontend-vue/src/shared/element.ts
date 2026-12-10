import type { App, Component } from 'vue'
import {
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCollapse,
  ElCollapseItem,
  ElConfigProvider,
  ElDrawer,
  ElEmpty,
  ElLoading,
  ElOption,
  ElProgress,
  ElSelect,
  ElSkeleton,
  ElTable,
  ElTableColumn,
  ElTag,
} from 'element-plus'

// 只注册项目实际用到的 Element Plus 组件。
// 不走 `app.use(ElementPlus)`：整包插件会把全部组件注册进 app，Vite 无法 tree-shake，
// 主包会凭空多出 ~800 kB（本应用路由是静态聚合的单 chunk，所有页面共用同一个包）。
const COMPONENTS: Component[] = [
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCollapse,
  ElCollapseItem,
  ElConfigProvider,
  ElDrawer,
  ElEmpty,
  ElOption,
  ElProgress,
  ElSelect,
  ElSkeleton,
  ElTable,
  ElTableColumn,
  ElTag,
]

export function installElementPlus(app: App): void {
  for (const component of COMPONENTS) {
    const name = (component as { name?: string }).name
    if (name) app.component(name, component)
  }
  // v-loading 指令 + $loading 服务
  app.use(ElLoading)
}
