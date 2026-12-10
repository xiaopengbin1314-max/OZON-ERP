import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import router from './app/router'
import { installElementPlus } from './shared/element'

import 'element-plus/dist/index.css'
import './styles/main.css'

// Element Plus 按需注册（见 shared/element.ts）：只注册 el-table / el-progress /
// el-drawer / el-tag / el-select 等实际用到的组件，避免整包插件把主包撑大。
const app = createApp(App).use(createPinia()).use(router)
installElementPlus(app)
app.mount('#app')
