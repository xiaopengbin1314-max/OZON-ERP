<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { CircleAlert, Database, Blocks } from 'lucide-vue-next'

import { http } from '@/shared/api/http'

interface SystemInfo {
  app: string
  version: string
  database: { ok: boolean; error: string | null }
}

interface ModuleInfo {
  key: string
  label: string
  description: string
  worker_count: number
}

const info = ref<SystemInfo | null>(null)
const modules = ref<ModuleInfo[]>([])
const error = ref('')

onMounted(async () => {
  try {
    const [infoResponse, moduleResponse] = await Promise.all([
      http.get<SystemInfo>('/api/system/info'),
      http.get<{ modules: ModuleInfo[] }>('/api/modules'),
    ])
    info.value = infoResponse.data
    modules.value = moduleResponse.data.modules
  } catch (exc) {
    error.value = (exc as Error).message
  }
})
</script>

<template>
  <!-- 页头与旧版 media-page-head 同构，卡片/表格复用旧版组件样式 -->
  <div class="media-page">
    <div class="media-page-head">
      <div>
        <h2>系统状态</h2>
        <p>新底盘运行状态、数据库连接与已注册模块</p>
      </div>
    </div>

    <div v-if="error" class="error-banner"><CircleAlert :size="15" /> {{ error }}</div>

    <div class="system-cards" v-if="info">
      <div class="feature-card">
        <span class="card-badge blue"><Blocks :size="13" /> 应用</span>
        <div class="card-title">{{ info.app }}</div>
        <div class="card-subtitle">新底盘版本 {{ info.version }}，FastAPI + Vue3 + PostgreSQL</div>
      </div>
      <div class="feature-card">
        <span class="card-badge" :class="info.database.ok ? 'blue' : 'red'">
          <Database :size="13" /> 数据库 · geekozon schema
        </span>
        <div class="card-title">
          <span class="status-badge" :class="info.database.ok ? 'status-published' : 'status-failed'">
            {{ info.database.ok ? '已连接' : '连接失败' }}
          </span>
        </div>
        <div class="card-subtitle">{{ info.database.error || 'PostgreSQL 连接正常，迁移已应用' }}</div>
      </div>
      <div class="feature-card">
        <span class="card-badge purple"><Blocks :size="13" /> 模块</span>
        <div class="card-title">{{ modules.length }} 个已注册</div>
        <div class="card-subtitle">modules/ 目录自动发现（manifest.py），新模块放入即生效</div>
      </div>
    </div>

    <table class="data-table system-table" v-if="modules.length">
      <thead>
        <tr>
          <th>模块 Key</th>
          <th>名称</th>
          <th>说明</th>
          <th>任务并发</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="module in modules" :key="module.key">
          <td class="mono">{{ module.key }}</td>
          <td>{{ module.label }}</td>
          <td>{{ module.description }}</td>
          <td>{{ module.worker_count }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.system-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
  margin-bottom: 20px;
}

.system-table {
  margin-top: 4px;
}

.system-table .mono {
  font-family: var(--font-mono);
}

.error-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  margin-bottom: 16px;
  border: 1px solid rgba(239, 68, 68, 0.25);
  border-radius: var(--radius-md);
  background: rgba(239, 68, 68, 0.06);
  color: #b91c1c;
  font-size: 13px;
}
</style>
