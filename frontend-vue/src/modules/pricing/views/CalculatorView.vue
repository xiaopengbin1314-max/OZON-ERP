<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  AlertCircle,
  BarChart3,
  Calculator,
  CheckCircle,
  Copy,
  Download,
  Info,
  Loader2,
  RefreshCw,
  RotateCcw,
} from 'lucide-vue-next'

import { http } from '@/shared/api/http'
import { toast } from '@/shared/toast'

/** 与旧版 calculator.js 一致的字段映射与物流商清单 */
const LOGISTICS_PROVIDERS = [
  { value: 'fbo', label: 'Ozon FBO（俄罗斯海外仓）' },
  { value: 'fbs', label: 'Ozon FBS（卖家自发货）' },
  { value: 'realfbs', label: 'realFBS（真实自发货）' },
  { value: 'cainiao', label: '菜鸟跨境物流' },
  { value: 'yanwen', label: '燕文物流' },
  { value: '4px', label: '4PX 递四方' },
  { value: 'yunexpress', label: '云途物流' },
  { value: 'correos', label: 'Correos（西班牙邮政）' },
  { value: 'postnl', label: 'PostNL（荷兰邮政）' },
]

const LOGISTICS_MODE_MAP: Record<string, string> = {
  fbo: 'fbo',
  fbs: 'fbs',
  realfbs: 'realfbs',
  cainiao: 'fbo',
  yanwen: 'fbo',
  '4px': 'fbo',
  yunexpress: 'fbo',
  correos: 'fbo',
  postnl: 'fbo',
}

const CALC_STORAGE_KEY = 'geekozon_calc_state_v1'

interface CalcState {
  sellPrice: string
  costCny: string
  commissionRate: string
  weightG: string
  lengthCm: string
  widthCm: string
  heightCm: string
  logisticsProvider: string
  domesticShipping: string
  packingFee: string
  adFeeRate: string
  otherFeeRate: string
}

const EMPTY_STATE: CalcState = {
  sellPrice: '',
  costCny: '',
  commissionRate: '',
  weightG: '',
  lengthCm: '',
  widthCm: '',
  heightCm: '',
  logisticsProvider: 'fbo',
  domesticShipping: '',
  packingFee: '',
  adFeeRate: '',
  otherFeeRate: '',
}

interface ProfitResult {
  sell_price: number
  cost_cny: number
  exchange_rate: number
  cost_rub: number
  shipping_fee: number
  commission_fee: number
  commission_rate: number
  commission_source: string
  logistics_commission_fee: number
  logistics_commission_rate: number
  acquisition_fee: number
  acquisition_rate: number
  packaging_fee: number
  other_cost: number
  vat_fee: number
  vat_rate: number
  individual_tax_fee: number
  individual_tax_rate: number
  loss_cost: number
  loss_rate: number
  return_cost: number
  return_rate: number
  fbo_handling_fee: number
  fbs_handling_fee: number
  total_cost: number
  profit: number
  profit_rate: number
  profit_margin: number
  logistics_mode: string
  shipping_detail: { chargeable_kg: number } | null
}

const state = reactive<CalcState>({ ...EMPTY_STATE })
const config = ref<Record<string, any> | null>(null)
const configError = ref('')
const result = ref<ProfitResult | null>(null)
const submitting = ref(false)
const autoSaved = ref(false)

const bannerRate = computed(() => config.value?.exchange_rate_cny_to_rub || 12.5)
const bannerCurrency = computed(() => config.value?.storeCurrency || 'RUB')

function persistState() {
  try {
    localStorage.setItem(CALC_STORAGE_KEY, JSON.stringify(state))
    autoSaved.value = true
    setTimeout(() => (autoSaved.value = false), 1500)
  } catch {
    /* 暂存失败不影响计算 */
  }
}

function loadState() {
  try {
    const saved = localStorage.getItem(CALC_STORAGE_KEY)
    if (saved) Object.assign(state, JSON.parse(saved))
  } catch {
    /* ignore */
  }
}

async function loadConfig(showToast = false) {
  configError.value = ''
  try {
    config.value = await http.get<Record<string, any>>('/api/pricing/config').then((r) => r.data)
    if (showToast) toast('定价配置已刷新', 'success')
  } catch (error) {
    configError.value = (error as Error).message
  }
}

function resetForm() {
  if (!window.confirm('确定要清空所有输入吗？暂存数据也会被清除。')) return
  Object.assign(state, EMPTY_STATE)
  result.value = null
  localStorage.removeItem(CALC_STORAGE_KEY)
  toast('已重置', 'info')
}

function validate(): string[] {
  const errors: string[] = []
  if (!state.sellPrice || parseFloat(state.sellPrice) <= 0) errors.push('产品售价必须大于 0')
  if (state.costCny === '' || parseFloat(state.costCny) < 0) errors.push('采购成本不能为空')
  const percents: Array<[string, string]> = [
    ['commissionRate', '类目佣金率'],
    ['adFeeRate', '广告费占比'],
    ['otherFeeRate', '其他费用占比'],
  ]
  for (const [field, name] of percents) {
    const value = state[field as keyof CalcState]
    if (value !== '') {
      const num = parseFloat(value)
      if (isNaN(num) || num < 0 || num > 100) errors.push(`${name} 必须在 0-100% 之间`)
    }
  }
  return errors
}

function buildParams() {
  const rate = config.value?.exchange_rate_cny_to_rub || 12.5
  const sellPrice = parseFloat(state.sellPrice) || 0
  const domesticShippingRub = (parseFloat(state.domesticShipping) || 0) * rate
  const packingFeeRub = (parseFloat(state.packingFee) || 0) * rate
  const otherFeeAmountRub = sellPrice * ((parseFloat(state.otherFeeRate) || 0) / 100)

  const overrides: Record<string, number> = {
    other_cost: domesticShippingRub + otherFeeAmountRub,
    packaging_fee: packingFeeRub,
  }
  if (state.commissionRate !== '') overrides.commission_rate = (parseFloat(state.commissionRate) || 0) / 100
  if (state.adFeeRate !== '') overrides.acquisition_rate = (parseFloat(state.adFeeRate) || 0) / 100

  const logisticsMode = LOGISTICS_MODE_MAP[state.logisticsProvider] || 'fbo'
  const storeCurrency = config.value?.storeCurrency || 'RUB'
  const exchangeRate = storeCurrency === 'CNY' ? 1.0 : rate

  return {
    sellPriceRub: sellPrice,
    costCny: parseFloat(state.costCny) || 0,
    weightG: parseFloat(state.weightG) || 0,
    lengthMm: (parseFloat(state.lengthCm) || 0) * 10,
    widthMm: (parseFloat(state.widthCm) || 0) * 10,
    heightMm: (parseFloat(state.heightCm) || 0) * 10,
    logisticsMode,
    storeCurrency,
    exchangeRate,
    overrides,
  }
}

async function submit() {
  const errors = validate()
  if (errors.length) {
    toast(errors[0], 'error')
    return
  }
  if (submitting.value) return
  submitting.value = true
  try {
    result.value = await http.post<ProfitResult>('/api/pricing/profit', buildParams()).then((r) => r.data)
    toast('计算完成', 'success')
  } catch (error) {
    toast(`计算失败：${(error as Error).message}`, 'error')
  } finally {
    submitting.value = false
  }
}

const grossProfit = computed(() => {
  const r = result.value
  if (!r) return 0
  return r.sell_price - r.cost_rub - r.commission_fee - r.shipping_fee - r.logistics_commission_fee
})

function fmt(value: number, digits = 2) {
  return Number(value || 0).toFixed(digits)
}

function buildResultText(): string {
  const r = result.value
  if (!r) return ''
  return [
    '===== Ozon 利润计算结果 =====',
    `计算时间: ${new Date().toLocaleString('zh-CN')}`,
    '',
    '【输入参数】',
    `产品售价: ${fmt(r.sell_price)} RUB`,
    `采购成本: ${fmt(r.cost_cny)} CNY (汇率 ${r.exchange_rate})`,
    `物流模式: ${(r.logistics_mode || '').toUpperCase()}`,
    '',
    '【成本分解】(RUB)',
    `采购成本: ${fmt(r.cost_rub)}`,
    `跨境运费: ${fmt(r.shipping_fee)}`,
    `销售佣金: ${fmt(r.commission_fee)} (率 ${(r.commission_rate * 100).toFixed(2)}%)`,
    `物流佣金: ${fmt(r.logistics_commission_fee)}`,
    `广告/流量费: ${fmt(r.acquisition_fee)}`,
    `包装/代贴单: ${fmt(r.packaging_fee)}`,
    `其他费用: ${fmt(r.other_cost)}`,
    `VAT: ${fmt(r.vat_fee)}`,
    `个税: ${fmt(r.individual_tax_fee)}`,
    `损耗: ${fmt(r.loss_cost)}`,
    `退货损失: ${fmt(r.return_cost)}`,
    '',
    '【利润汇总】',
    `总成本: ${fmt(r.total_cost)} RUB`,
    `净利润: ${fmt(r.profit)} RUB`,
    `利润率: ${(r.profit_rate * 100).toFixed(2)}%`,
    `成本利润率: ${(r.profit_margin * 100).toFixed(2)}%`,
    '============================',
  ].join('\n')
}

async function copyResult() {
  const text = buildResultText()
  if (!text) return
  await navigator.clipboard.writeText(text)
  toast('结果已复制到剪贴板', 'success')
}

function exportResult() {
  const text = buildResultText()
  if (!text) return
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `ozon-profit-${new Date().toISOString().slice(0, 10)}.txt`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
  toast('已导出文本文件', 'success')
}

onMounted(() => {
  loadState()
  loadConfig()
})
</script>

<template>
  <!-- 结构与 class 对应旧版 js/pages/calculator.js -->
  <div class="calc-page">
    <div class="calc-page-header">
      <div>
        <h2 class="calc-page-title">利润计算器</h2>
        <p class="calc-page-desc">综合售价、采购成本、物流、佣金、广告等各项费用，精确计算 Ozon 跨境利润</p>
      </div>
      <div class="calc-header-actions">
        <button class="btn btn-sm btn-ghost" @click="resetForm">
          <RotateCcw :size="14" /> 重置
        </button>
        <button class="btn btn-sm btn-ghost" @click="loadConfig(true)">
          <RefreshCw :size="14" /> 刷新配置
        </button>
      </div>
    </div>

    <div class="calc-config-banner">
      <AlertCircle v-if="configError" :size="14" style="color: var(--color-accent-red)" />
      <Loader2 v-else-if="!config" :size="14" class="spin" />
      <Info v-else :size="14" style="color: var(--color-accent-blue)" />
      <span v-if="configError" style="color: var(--color-accent-red)">配置加载失败：{{ configError }}</span>
      <span v-else-if="!config">加载定价配置中...</span>
      <span v-else>
        当前汇率：<strong>1 CNY = {{ bannerRate }} {{ bannerCurrency }}</strong>
        ｜店铺币种：<strong>{{ bannerCurrency }}</strong>
        ｜体积重系数：<strong>{{ config.volumetric_divisor || 5000 }}</strong>
      </span>
    </div>

    <div class="calc-layout">
      <div class="calc-form-side">
        <div class="calc-section">
          <div class="calc-section-header">
            <span class="calc-section-icon" style="background: rgba(99, 102, 241, 0.1); color: var(--color-primary)">1</span>
            <h3>基础信息录入</h3>
          </div>
          <div class="calc-grid">
            <div class="form-group">
              <label class="form-label">产品售价 (RUB) <span class="calc-required">*</span></label>
              <input v-model="state.sellPrice" type="number" class="form-input" placeholder="如 1500.00" step="0.01" min="0" @input="persistState" />
              <span class="calc-hint">Ozon 售价，俄罗斯卢布</span>
            </div>
            <div class="form-group">
              <label class="form-label">采购成本 (CNY) <span class="calc-required">*</span></label>
              <input v-model="state.costCny" type="number" class="form-input" placeholder="如 100.00" step="0.01" min="0" @input="persistState" />
              <span class="calc-hint">人民币采购价</span>
            </div>
            <div class="form-group">
              <label class="form-label">类目佣金率 (%)</label>
              <input v-model="state.commissionRate" type="number" class="form-input" placeholder="如 15" step="0.1" min="0" max="100" @input="persistState" />
              <span class="calc-hint">范围 0-100%，留空使用系统默认</span>
            </div>
            <div class="form-group">
              <label class="form-label">包裹重量 (克)</label>
              <input v-model="state.weightG" type="number" class="form-input" placeholder="如 500" step="1" min="0" @input="persistState" />
              <span class="calc-hint">整数，单位克</span>
            </div>
            <div class="form-group">
              <label class="form-label">长 (cm)</label>
              <input v-model="state.lengthCm" type="number" class="form-input" placeholder="如 20.0" step="0.1" min="0" @input="persistState" />
            </div>
            <div class="form-group">
              <label class="form-label">宽 (cm)</label>
              <input v-model="state.widthCm" type="number" class="form-input" placeholder="如 10.0" step="0.1" min="0" @input="persistState" />
            </div>
            <div class="form-group">
              <label class="form-label">高 (cm)</label>
              <input v-model="state.heightCm" type="number" class="form-input" placeholder="如 5.0" step="0.1" min="0" @input="persistState" />
              <span class="calc-hint">体积用于计算体积重（计费重 = max(实重, 体积重)）</span>
            </div>
          </div>
        </div>

        <div class="calc-section">
          <div class="calc-section-header">
            <span class="calc-section-icon" style="background: rgba(74, 144, 217, 0.1); color: var(--color-accent-blue)">2</span>
            <h3>物流信息配置</h3>
          </div>
          <div class="calc-grid">
            <div class="form-group">
              <label class="form-label">跨境物流商</label>
              <select v-model="state.logisticsProvider" class="form-select" @change="persistState">
                <option v-for="provider in LOGISTICS_PROVIDERS" :key="provider.value" :value="provider.value">
                  {{ provider.label }}
                </option>
              </select>
              <span class="calc-hint">不同物流商对应不同运费单价</span>
            </div>
            <div class="form-group">
              <label class="form-label">国内运费 (CNY)</label>
              <input v-model="state.domesticShipping" type="number" class="form-input" placeholder="如 5.00" step="0.01" min="0" @input="persistState" />
              <span class="calc-hint">国内段运费，人民币</span>
            </div>
            <div class="form-group">
              <label class="form-label">代贴单费用 (CNY)</label>
              <input v-model="state.packingFee" type="number" class="form-input" placeholder="如 1.00" step="0.01" min="0" @input="persistState" />
              <span class="calc-hint">贴标/打包服务费，人民币</span>
            </div>
          </div>
        </div>

        <div class="calc-section">
          <div class="calc-section-header">
            <span class="calc-section-icon" style="background: rgba(139, 92, 246, 0.1); color: var(--color-accent-purple)">3</span>
            <h3>其他费用设置</h3>
          </div>
          <div class="calc-grid">
            <div class="form-group">
              <label class="form-label">广告费占比 (%)</label>
              <input v-model="state.adFeeRate" type="number" class="form-input" placeholder="如 5" step="0.1" min="0" max="100" @input="persistState" />
              <span class="calc-hint">范围 0-100%，按售价计提</span>
            </div>
            <div class="form-group">
              <label class="form-label">其他费用占比 (%)</label>
              <input v-model="state.otherFeeRate" type="number" class="form-input" placeholder="如 2" step="0.1" min="0" max="100" @input="persistState" />
              <span class="calc-hint">含提现手续费、货损等，按售价计提</span>
            </div>
          </div>
        </div>

        <div class="calc-action-bar">
          <button class="btn btn-primary calc-submit-btn" :disabled="submitting" @click="submit">
            <Loader2 v-if="submitting" :size="16" class="spin" />
            <Calculator v-else :size="16" />
            <span>{{ submitting ? '计算中...' : '开始计算' }}</span>
          </button>
          <span class="calc-auto-save-hint" :class="{ visible: autoSaved }">
            <CheckCircle :size="12" />
            <span>数据已自动暂存</span>
          </span>
        </div>
      </div>

      <div class="calc-result-side">
        <div v-if="!result" class="calc-result-empty">
          <BarChart3 :size="48" style="opacity: 0.3" />
          <p>填写左侧参数后点击"开始计算"</p>
          <p class="calc-result-empty-sub">系统将展示完整的利润分解</p>
        </div>
        <div v-else class="calc-result-content">
          <div class="calc-result-summary">
            <div class="calc-result-hero" :class="result.profit >= 0 ? 'positive' : 'negative'">
              <div class="calc-hero-label">净利润</div>
              <div class="calc-hero-value">
                {{ result.profit >= 0 ? '+' : '' }}{{ fmt(result.profit) }}
                <span class="calc-hero-unit">RUB</span>
              </div>
              <div class="calc-hero-rate">
                利润率 {{ (result.profit_rate * 100).toFixed(2) }}% ｜ 成本利润率
                {{ (result.profit_margin * 100).toFixed(2) }}%
              </div>
            </div>
            <div class="calc-result-mini-grid">
              <div class="calc-mini-card">
                <div class="calc-mini-label">售价</div>
                <div class="calc-mini-value">{{ fmt(result.sell_price) }} <span class="calc-mini-unit">RUB</span></div>
              </div>
              <div class="calc-mini-card">
                <div class="calc-mini-label">毛利润</div>
                <div class="calc-mini-value" :class="grossProfit >= 0 ? 'positive' : 'negative'">
                  {{ grossProfit >= 0 ? '+' : '' }}{{ fmt(grossProfit) }} <span class="calc-mini-unit">RUB</span>
                </div>
                <div class="calc-mini-sub">售价 - 采购 - 佣金 - 运费</div>
              </div>
              <div class="calc-mini-card">
                <div class="calc-mini-label">总成本</div>
                <div class="calc-mini-value">{{ fmt(result.total_cost) }} <span class="calc-mini-unit">RUB</span></div>
              </div>
            </div>
          </div>

          <div class="calc-result-detail">
            <h4 class="calc-detail-title">成本分解</h4>
            <table class="calc-detail-table">
              <thead>
                <tr><th>项目</th><th>金额 (RUB)</th><th>说明</th></tr>
              </thead>
              <tbody>
                <tr><td>采购成本</td><td>{{ fmt(result.cost_rub) }}</td><td class="desc">{{ fmt(result.cost_cny) }} CNY × {{ result.exchange_rate }}</td></tr>
                <tr><td>跨境运费</td><td>{{ fmt(result.shipping_fee) }}</td><td class="desc">{{ (result.logistics_mode || '').toUpperCase() }} 模式，计费重 {{ result.shipping_detail?.chargeable_kg || 0 }} kg</td></tr>
                <tr><td>销售佣金</td><td>{{ fmt(result.commission_fee) }}</td><td class="desc">率 {{ (result.commission_rate * 100).toFixed(2) }}% ({{ result.commission_source }})</td></tr>
                <tr v-if="result.logistics_commission_fee > 0"><td>物流佣金</td><td>{{ fmt(result.logistics_commission_fee) }}</td><td class="desc">率 {{ (result.logistics_commission_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.acquisition_fee > 0"><td>广告/流量费</td><td>{{ fmt(result.acquisition_fee) }}</td><td class="desc">率 {{ (result.acquisition_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.packaging_fee > 0"><td>包装/代贴单</td><td>{{ fmt(result.packaging_fee) }}</td><td class="desc">含代贴单费用</td></tr>
                <tr v-if="result.other_cost > 0"><td>其他费用</td><td>{{ fmt(result.other_cost) }}</td><td class="desc">含国内运费/提现/货损等</td></tr>
                <tr v-if="result.vat_fee > 0"><td>VAT 增值税</td><td>{{ fmt(result.vat_fee) }}</td><td class="desc">率 {{ (result.vat_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.individual_tax_fee > 0"><td>个税</td><td>{{ fmt(result.individual_tax_fee) }}</td><td class="desc">率 {{ (result.individual_tax_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.loss_cost > 0"><td>损耗成本</td><td>{{ fmt(result.loss_cost) }}</td><td class="desc">率 {{ (result.loss_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.return_cost > 0"><td>退货损失</td><td>{{ fmt(result.return_cost) }}</td><td class="desc">率 {{ (result.return_rate * 100).toFixed(2) }}%</td></tr>
                <tr v-if="result.fbo_handling_fee > 0"><td>FBO Handling</td><td>{{ fmt(result.fbo_handling_fee) }}</td><td class="desc">FBO 处理费</td></tr>
                <tr v-if="result.fbs_handling_fee > 0"><td>FBS Handling</td><td>{{ fmt(result.fbs_handling_fee) }}</td><td class="desc">FBS 处理费</td></tr>
              </tbody>
              <tfoot>
                <tr><td><strong>总成本</strong></td><td><strong>{{ fmt(result.total_cost) }}</strong></td><td></td></tr>
                <tr class="calc-profit-row" :class="result.profit >= 0 ? 'positive' : 'negative'">
                  <td><strong>净利润</strong></td>
                  <td><strong>{{ result.profit >= 0 ? '+' : '' }}{{ fmt(result.profit) }}</strong></td>
                  <td>利润率 {{ (result.profit_rate * 100).toFixed(2) }}%</td>
                </tr>
              </tfoot>
            </table>
          </div>

          <div class="calc-result-actions">
            <button class="btn btn-sm btn-secondary" @click="copyResult"><Copy :size="13" /> 复制结果</button>
            <button class="btn btn-sm btn-ghost" @click="exportResult"><Download :size="13" /> 导出文本</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.spin {
  animation: calcSpin 1s linear infinite;
}

@keyframes calcSpin {
  to {
    transform: rotate(360deg);
  }
}

.desc {
  color: var(--text-tertiary);
  font-size: 12px;
}
</style>
