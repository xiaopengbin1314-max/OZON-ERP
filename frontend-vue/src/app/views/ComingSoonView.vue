<script setup lang="ts">
/**
 * 旧版占位页（对应旧 router.js:120-129 的「正在开发中」）。
 *
 * 旧侧栏里「选品分析 / 跟卖监控 / 促销活动 / 账户明细」等入口在旧版本身就是
 * 未注册路由的占位页，为了和旧版长相一致，这里保留同样的空状态与返回首页按钮。
 */
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
</script>

<template>
  <div class="empty-state">
    <div class="empty-icon">📄</div>
    <p>页面「{{ route.path }}」正在开发中...</p>
    <button class="btn btn-primary btn-sm" @click="router.push('/home')">返回首页</button>
  </div>
</template>
