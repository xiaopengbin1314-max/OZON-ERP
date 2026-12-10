/**
 * 老版采集页（含完整商品编辑器）加载器。
 *
 * 老版 frontend/js/pages/collect.js 有 8949 行、212 个函数，通过 onclick 内联
 * 绑定与全局对象（Api/Store/Toast/Modal/ProductMapping/lucide）协作。为了让
 * "手动添加 → 完整商品编辑器"与老版完全一致，这里按老版 script 顺序注入原始
 * 文件（零改动），只在注入前铺好这些全局。
 */
const LEGACY_BASE = '/legacy'
const LOADED_FLAG = '__geekozonLegacyCollectLoaded'

let loadPromise: Promise<void> | null = null

function injectScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[data-legacy="${src}"]`)
    if (existing) {
      if ((existing as any).dataset.loaded === '1') resolve()
      else {
        existing.addEventListener('load', () => resolve())
        existing.addEventListener('error', () => reject(new Error(`加载失败: ${src}`)))
      }
      return
    }
    const script = document.createElement('script')
    script.src = src
    script.dataset.legacy = src
    script.addEventListener('load', () => {
      script.dataset.loaded = '1'
      resolve()
    })
    script.addEventListener('error', () => reject(new Error(`加载失败: ${src}`)))
    document.head.appendChild(script)
  })
}

/**
 * 注入老脚本并做“人民币化”替换。
 *
 * 老页面把价格写死成卢布符号（₽ / RUB）。本项目后台统一用人民币，
 * 但 public/legacy 下的文件是逐字节拷贝、不允许修改，所以在这里取回源码后
 * 把卢布符号替换成人民币符号再注入（只影响展示，不改业务字段）。
 */
const cnyPatched = new Set<string>()
async function injectScriptCny(src: string): Promise<void> {
  if (cnyPatched.has(src) || document.querySelector(`script[data-legacy="${src}"]`)) {
    return injectScript(src)
  }
  let text: string
  try {
    // cache: 'no-store' 是必须的：/legacy/collect.js 会随构建更新，
    // 一旦命中浏览器缓存，页面就会继续跑旧逻辑（编辑弹窗的修复曾因此不生效）。
    const response = await fetch(src, { cache: 'no-store' })
    if (!response.ok) throw new Error(String(response.status))
    text = await response.text()
  } catch {
    return injectScript(src)
  }
  cnyPatched.add(src)
  const patched = text.split('₽').join('¥').split('(RUB)').join('(CNY)').split('（RUB）').join('（CNY）')
  const url = URL.createObjectURL(new Blob([patched], { type: 'application/javascript' }))
  return new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = url
    script.dataset.legacy = src
    script.addEventListener('load', () => { URL.revokeObjectURL(url); script.dataset.loaded = '1'; resolve() })
    script.addEventListener('error', () => { URL.revokeObjectURL(url); reject(new Error(`加载失败: ${src}`)) })
    document.head.appendChild(script)
  })
}

/** 老版页面的 Toast 与 Vue 版共用一套视觉，这里转接到同一个容器。 */function ensureToast(): void {
  const w = window as any
  if (w.Toast) return
  w.Toast = {
    show(message: string, type: string = 'info') {
      const container = document.getElementById('toastContainer')
      if (!container) return
      const toast = document.createElement('div')
      toast.className = `toast ${type === 'warning' ? 'info' : type}`
      toast.textContent = message
      container.appendChild(toast)
      setTimeout(() => {
        toast.classList.add('removing')
        setTimeout(() => toast.remove(), 250)
      }, 3000)
    },
  }
}

/** 老路由：本页由 Vue 接管，Router.register 只需可调用即可。 */
function ensureRouter(): void {
  const w = window as any
  if (w.Router) return
  w.Router = {
    register: () => undefined,
    navigate: (path: string) => {
      window.location.hash = ''
      window.history.pushState({}, '', `#${path}`)
    },
    currentRoute: { path: '/collect', params: {}, query: {} },
  }
}

/**
 * 老 collect.js:5026 会调用 Modal.alert，但老版 modal.js 只导出
 * {show, close, forceClose, confirm}——这是老代码遗留缺陷，调用即抛异常。
 * 在此补一个等价实现，不改老文件。
 */
function ensureModalAlert(): void {
  const w = window as any
  // 老 modal.js 用 `const Modal = (() => {...})()` 定义：经典 script 的顶层 const
  // 落在共享全局作用域，但不会成为 window 属性。因此必须用 eval 在同一作用域里
  // 给它补 alert 方法（老 collect.js:5026 会调用，老版本身就是缺失的）。
  if (w.__geekozonModalAlertPatched) return
  try {
    // eslint-disable-next-line no-eval
    ;(window as any).eval(`
      if (typeof Modal !== 'undefined' && typeof Modal.alert !== 'function') {
        Modal.alert = function (message, title) {
          return new Promise(function (resolve) {
            Modal.show({
              title: title || '提示',
              size: 'sm',
              body: '<p style="font-size:14px;color:#6B7280;line-height:1.7;">' + String(message == null ? '' : message) + '</p>',
              footer: [{ text: '知道了', class: 'btn-primary', onClick: function () { Modal.close(); resolve(true); } }],
            });
          });
        };
      }
    `)
    w.__geekozonModalAlertPatched = true
  } catch (error) {
    console.warn('[legacy] Modal.alert 补丁失败:', error)
  }
}

/** 适配层写入的 Api 需要在老脚本执行前就位。 */
function ensureApi(): void {
  const w = window as any
  if (!w.Api) {
    // 兜底：真正的 Api 由 adapter 注入；此处只保证老脚本不因缺全局而抛错
    w.Api = new Proxy({} as any, {
      get: () => () => Promise.resolve({ code: -1, msg: 'Api 适配层未初始化', data: null }),
    })
  }
}

/**
 * 加载定价配置到 window._pricingConfig。
 *
 * 老版 app.js:77-88 在启动时做这件事，product-mapping.js:196-198 读它算
 * 汇率/利润系数/划线价系数；新版没有这步会导致采集商品售价按默认值静默计算。
 */
async function loadPricingConfig(): Promise<void> {
  const w = window as any
  if (w._pricingConfig) return
  try {
    const response = await fetch('/api/pricing/config')
    const data = await response.json()
    // 新后端返回扁平 JSON；老前端期待 {code,data} 包装
    const config = data && data.code === 200 ? data.data : data
    if (config && typeof config === 'object') w._pricingConfig = config
  } catch {
    // 静默降级到默认值，与老版一致
  }
}

/**
 * 老 collect.js 用经典 script 的顶层 `function editProduct()` 定义编辑器入口，
 * 顶层函数声明会挂到全局作用域，但**不会**成为 window 的自有属性（严格模式下
 * 更是取不到）。Vue 侧 OnlineProductsView 通过 `window.editProduct(...)` 调用，
 * 若不做桥接就永远拿到 undefined，点「编辑」只会提示「共享编辑器未就绪」。
 *
 * 这里在老脚本注入完成后，用 eval 在同一全局作用域里把入口挂到 window 上。
 */
function exposeLegacyEditor(): void {
  const w = window as any
  if (typeof w.editProduct === 'function') return
  try {
    // eslint-disable-next-line no-eval
    ;(w as any).eval(`
      (function () {
        if (typeof editProduct === 'function' && typeof window.editProduct !== 'function') {
          window.editProduct = editProduct;
        }
        if (typeof renderCollectPage === 'function' && typeof window.renderCollectPage !== 'function') {
          window.renderCollectPage = renderCollectPage;
        }
        if (typeof renderOnlineProductsPage === 'function' && typeof window.renderOnlineProductsPage !== 'function') {
          window.renderOnlineProductsPage = renderOnlineProductsPage;
        }
      })();
    `)
  } catch (error) {
    console.warn('[legacy] 编辑器入口桥接失败:', error)
  }
}

export function loadLegacyCollect(): Promise<void> {
  const w = window as any
  if (w[LOADED_FLAG] && w.renderCollectPage) return Promise.resolve()
  if (loadPromise) return loadPromise

  ensureToast()
  ensureRouter()
  ensureApi()

  loadPromise = (async () => {
    // 顺序与老版 index.html 一致：lucide → store → modal → product-mapping → collect
    await injectScript(`${LEGACY_BASE}/lucide.min.js`)
    await injectScript(`${LEGACY_BASE}/store.js`)
    await injectScript(`${LEGACY_BASE}/modal.js`)
    ensureModalAlert()
    await injectScript(`${LEGACY_BASE}/product-mapping.js`)
    // 定价配置要在 product-mapping 被使用前就位（老版在 app.js 启动时加载）
    await loadPricingConfig()
    await injectScriptCny(`${LEGACY_BASE}/collect.js`)
    // collect.js 的顶层函数声明不会成为 window 属性，必须显式桥接，
    // 否则在线商品页的「编辑」按钮永远拿到 undefined。
    exposeLegacyEditor()
    w[LOADED_FLAG] = true
  })().catch((error) => {
    loadPromise = null
    throw error
  })

  return loadPromise
}

export function isLegacyCollectLoaded(): boolean {
  const w = window as any
  return Boolean(w[LOADED_FLAG] && w.renderCollectPage)
}
