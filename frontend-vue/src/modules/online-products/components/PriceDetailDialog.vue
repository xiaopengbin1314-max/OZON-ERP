<script setup lang="ts">
/**
 * 售价明细弹窗（对齐 BCS / Ozon 卖家后台「价格」列）：
 * 销售价、划线价、促销价、对手价、最低价 + 有效期、佣金比例与金额。
 *
 * 数据源：GET /api/online-products/{id}/price-detail
 * （后端走 Ozon /v5/product/info/prices，并把规整结果缓存进 price_detail）
 */
import { computed, onMounted, ref } from 'vue'
import { Loader2, RefreshCw } from 'lucide-vue-next'
import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

interface PriceDetail {
  offerId: string
  productId: number | string | null
  currency: string
  salePrice: number | null
  oldPrice: number | null
  promoPrice: number | null
  minPrice: number | null
  minPriceValidUntil: string | null
  commissionPercent: number | null
  commissionAmount: number | null
  saleSchema: string
  competitorPrice: number | null
  priceIndexColor: string | null
  ozonIndexPrice: number | null
  ozonIndexCurrency: string | null
  autoActionEnabled: boolean
  syncedAt: string
}

const props = defineProps<{
  item: { id: number; sku: string; title: string; price?: number; originalPrice?: number }
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'edit', id: number): void }>()

const loading = ref(false)
const refreshing = ref(false)
const data = ref<PriceDetail | null>(null)
const error = ref('')

const INDEX_TEXT: Record<string, string> = {
  RED: '价格偏高',
  YELLOW: '价格略高',
  GREEN: '价格有竞争力',
  WITHOUT_INDEX: '暂无指数',
}

function money(value: number | null | undefined, currency = 'CNY') {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  const num = Number(value)
  if (!num) return '—'
  return `${num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency === 'CNY' ? 'CNY' : currency}`
}
function percent(value: number | null | undefined) {
  if (value === null || value === undefined) return '—'
  return `${Number(value).toFixed(Number(value) % 1 === 0 ? 0 : 1)}%`
}
const indexText = computed(() => (data.value?.priceIndexColor ? INDEX_TEXT[data.value.priceIndexColor] || data.value.priceIndexColor : '—'))
const indexClass = computed(() => {
  const c = data.value?.priceIndexColor || ''
  return c === 'RED' ? 'red' : c === 'YELLOW' ? 'amber' : c === 'GREEN' ? 'green' : 'grey'
})
const minPriceHint = computed(() => {
  const d = data.value
  if (!d || !d.minPrice) return ''
  return d.minPriceValidUntil ? `有效期至 ${d.minPriceValidUntil}` : 'Ozon 未返回有效期（未开启自动促销）'
})

async function load(refresh = false) {
  if (refresh) refreshing.value = true
  else loading.value = true
  error.value = ''
  try {
    const resp = await http.get<PriceDetail>(`/api/online-products/${props.item.id}/price-detail`, {
      params: refresh ? { refresh: true } : {},
    })
    data.value = resp.data
  } catch (e) {
    const msg = (e as Error).message || '读取失败'
    error.value = msg
    if (refresh) toast('刷新失败：' + msg, 'error')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

onMounted(() => void load(false))
</script>

<template>
  <div class="overlay" @click.self="emit('close')">
    <section class="dialog price-dialog" role="dialog" aria-modal="true" aria-label="售价明细">
      <header>
        <div class="head-text">
          <h2>售价明细</h2>
          <p class="sub" :title="item.title">{{ item.title }}</p>
        </div>
        <div class="head-actions">
          <button class="icon-btn" :disabled="refreshing || loading" title="从 Ozon 重新拉取" @click="load(true)">
            <RefreshCw :size="15" :class="{ spin: refreshing }" />
          </button>
          <button class="x" aria-label="关闭" @click="emit('close')">×</button>
        </div>
      </header>

      <div v-if="loading" class="state"><Loader2 :size="18" class="spin" /> 正在读取 Ozon 价格…</div>
      <div v-else-if="error" class="state err">
        {{ error }}
        <button class="btn sm" @click="load(true)">重试</button>
      </div>

      <div v-else-if="data" class="dialog-body">
        <div class="hero">
          <div class="hero-main">
            <span class="hero-label">销售价格</span>
            <div class="sale">{{ money(data.salePrice, data.currency) }}</div>
            <div class="hero-sub">
              Offer ID：{{ data.offerId || '—' }} · 发货模式：{{ data.saleSchema || '—' }}
            </div>
          </div>
          <div class="index" :class="indexClass">
            <span class="index-label">价格指数</span>
            <strong>{{ indexText }}</strong>
            <span v-if="data.ozonIndexPrice" class="index-sub">
              Ozon 同款 {{ money(data.ozonIndexPrice, data.ozonIndexCurrency || 'RUB') }}
            </span>
          </div>
        </div>

        <div class="grid">
          <div class="row">
            <span class="k">划线价格</span>
            <span class="v strike">{{ money(data.oldPrice, data.currency) }}</span>
          </div>
          <div class="row">
            <span class="k">促销价格</span>
            <span class="v">{{ money(data.promoPrice, data.currency) }}</span>
          </div>
          <div class="row">
            <span class="k">对手价格</span>
            <span class="v">
              {{ money(data.competitorPrice, data.currency) }}
              <em v-if="!data.competitorPrice" class="note">Ozon 暂无对手报价</em>
            </span>
          </div>
          <div class="row">
            <span class="k">最低价格</span>
            <span class="v">
              {{ money(data.minPrice, data.currency) }}
              <em v-if="minPriceHint" class="note">{{ minPriceHint }}</em>
            </span>
          </div>
          <div class="row">
            <span class="k">佣金比例</span>
            <span class="v">{{ percent(data.commissionPercent) }}<em class="note">{{ data.saleSchema || '—' }} 费率</em></span>
          </div>
          <div class="row">
            <span class="k">佣金金额</span>
            <span class="v">{{ money(data.commissionAmount, data.currency) }}</span>
          </div>
        </div>

        <p class="tip">
          销售价与划线价以 Ozon 为准；此处修改会推送 Ozon 并回读确认。同步于 {{ data.syncedAt || '—' }}
        </p>
      </div>

      <footer class="dialog-foot">
        <button class="btn" @click="emit('close')">关闭</button>
        <button class="btn primary" @click="emit('edit', item.id)">修改价格</button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.overlay { position: fixed; inset: 0; background: #1f2d3d8c; z-index: 120; display: grid; place-items: center; padding: 24px; }
.dialog { width: min(560px, 96vw); max-height: 90vh; background: #fff; border-radius: 8px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 12px 40px #1f2d3d33; }
.dialog > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 16px 20px; border-bottom: 1px solid #ebeef5; }
h2 { font-size: 16px; font-weight: 700; margin: 0; color: #1f2d3d; }
.sub { margin: 4px 0 0; font-size: 12px; color: #8492a6; max-width: 380px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.head-actions { display: flex; align-items: center; gap: 6px; }
.icon-btn { display: grid; place-items: center; width: 26px; height: 26px; border: 1px solid #dcdfe6; background: #fff; border-radius: 4px; color: #5a6a7d; cursor: pointer; }
.icon-btn:hover { border-color: #1a73e8; color: #1a73e8; }
.x { border: 0; background: transparent; font-size: 22px; line-height: 1; color: #8492a6; cursor: pointer; padding: 0 2px; }
.dialog-body { padding: 18px 20px; overflow: auto; }
.state { display: flex; align-items: center; gap: 8px; padding: 40px 20px; color: #5a6a7d; font-size: 13px; }
.state.err { color: #c73535; justify-content: space-between; }
.hero { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding-bottom: 16px; border-bottom: 1px dashed #ebeef5; }
.hero-label { font-size: 12px; color: #8492a6; }
.sale { font-size: 28px; font-weight: 700; color: #1f2d3d; line-height: 1.2; }
.hero-sub { font-size: 12px; color: #a3aebd; }
.index { display: flex; flex-direction: column; align-items: flex-end; gap: 3px; font-size: 12px; padding: 8px 12px; border-radius: 6px; }
.index-label { font-size: 11px; color: #8492a6; }
.index strong { font-size: 14px; }
.index-sub { font-size: 11px; color: #8492a6; }
.index.red { background: #fdeceb; } .index.red strong { color: #c73535; }
.index.amber { background: #fdf3e3; } .index.amber strong { color: #b36b00; }
.index.green { background: #e8f5ec; } .index.green strong { color: #16803c; }
.index.grey { background: #f4f4f5; } .index.grey strong { color: #909399; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: #ebeef5; border: 1px solid #ebeef5; border-radius: 6px; overflow: hidden; margin-top: 16px; }
@media (max-width: 560px) { .grid { grid-template-columns: 1fr; } }
.row { display: flex; flex-direction: column; gap: 4px; background: #fff; padding: 10px 12px; }
.k { font-size: 12px; color: #8492a6; }
.v { font-size: 15px; color: #1f2d3d; font-weight: 600; display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.v.strike { text-decoration: line-through; color: #a3aebd; font-weight: 500; }
.note { font-style: normal; font-size: 11px; color: #a3aebd; font-weight: 400; }
.tip { margin: 14px 0 0; font-size: 11px; color: #a3aebd; line-height: 1.5; }
.dialog-foot { display: flex; align-items: center; justify-content: flex-end; gap: 10px; padding: 14px 20px; border-top: 1px solid #ebeef5; }
.btn { border: 1px solid #dcdfe6; background: #fff; color: #5a6a7d; border-radius: 4px; padding: 7px 12px; font-size: 13px; cursor: pointer; }
.btn:hover { border-color: #1a73e8; color: #1a73e8; }
.btn.primary { background: #1a73e8; border-color: #1a73e8; color: #fff; }
.btn.primary:hover { background: #1667cf; color: #fff; }
.btn.sm { padding: 4px 10px; font-size: 12px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
