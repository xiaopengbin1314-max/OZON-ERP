/**
 * 老版采集页 API 适配层。
 *
 * 老版 collect.js（8949 行，含完整商品编辑器）原样搬运，本文件只把它的
 * `Api.*` 调用接到新 FastAPI 后端（5001），并把裸 JSON 包装回老合同
 * {code, msg, data}。业务代码零改动。
 */
import { http } from '@/shared/api/http'

type AnyFn = (...args: any[]) => any

/** 把新后端响应包装成老前端合同 {code,msg,data}；axios 响应先取 .data。 */
function wrap(result: unknown): { code: number; msg: string; data: any } {
  const raw = result as any
  // http.ts 用 axios，成功时返回整个响应对象，业务体在 .data
  const body = raw && typeof raw === 'object' && 'data' in raw && 'status' in raw ? raw.data : raw
  if (body && typeof body === 'object' && 'code' in body) return body as any
  return { code: 200, msg: (body?.message as string) || '操作成功', data: body }
}

function fail(error: unknown, data: any = null) {
  return { code: -1, msg: (error as Error).message, data }
}

/**
 * 单个属性的字典值。
 * 老版语义：data 即字典值数组；syncing 在顶层、为 true 时每 2 秒轮询重试
 * （字典值由后端异步从 Ozon 同步，首次拉取通常为空）。
 */
function getAttributeValuesLegacy(
  descriptionCategoryId: number,
  typeId: number,
  attributeId: number,
  lang = 'ZH_HANS',
  maxRetries = 15,
): Promise<any> {
  return http
    .get('/api/categories/attribute-values', {
      params: {
        description_category_id: descriptionCategoryId,
        type_id: typeId,
        attribute_id: attributeId,
        lang,
      },
    })
    .then((res): any => {
      const body = (res as any).data ?? {}
      const values = body.list ?? []
      if (body.syncing && maxRetries > 0) {
        return new Promise((resolve) =>
          setTimeout(
            () =>
              resolve(
                getAttributeValuesLegacy(
                  descriptionCategoryId,
                  typeId,
                  attributeId,
                  lang,
                  maxRetries - 1,
                ),
              ),
            2000,
          ),
        )
      }
      return {
        code: 200,
        msg: body.message || '操作成功',
        data: values,
        syncing: Boolean(body.syncing),
      }
    })
    .catch((e) => fail(e, []))
}

/**
 * 归一化商品对象里的列表字段。
 *
 * 老编辑器模板用 `product.sourceLinks || [{remark:'',url:''}]` 兜底空值，但
 * 空数组 `[]` 在 JS 里是 truthy，兜底不触发 → 货源链接区渲染 0 行（老后端
 * 返回 undefined 时才会显示占位行）。老版设计契约是至少保留一行
 * （removeSourceLinkRow 有 `rows.length <= 1` 保护），故在此把空数组补一行。
 */
function normalizeProduct(product: any): any {
  if (!product || typeof product !== 'object') return product
  const links = product.sourceLinks
  if (!Array.isArray(links) || links.length === 0) {
    product.sourceLinks = [{ remark: '', url: '' }]
  }
  return product
}

function normalizeProductList(data: any): any {
  if (data && Array.isArray(data.list)) data.list.forEach(normalizeProduct)
  return data
}

/**
 * 在线商品：老版 `_row_to_dict` 把 id 转成字符串后再下发，页面里所有行操作都用
 * `allOnlineProducts.find(x => x.id === id)` 严格比较，且 id 是拼进 onclick 的
 * 字符串。新后端返回整型 id 会让每个按钮都找不到商品，这里按老合同转回字符串。
 */
function normalizeOnlineProduct(item: any): any {
  if (item && typeof item === 'object' && item.id != null) item.id = String(item.id)
  return item
}

function normalizeOnlinePayload(body: any): any {
  if (!body || typeof body !== 'object') return body
  if (Array.isArray(body.list)) body.list.forEach(normalizeOnlineProduct)
  else if (body.id != null) normalizeOnlineProduct(body)
  return body
}

export function buildLegacyApi(): Record<string, AnyFn> {
  return {
    // ===== 商品池 =====
    // 老采集页写死 pageSize:200 且没有分页控件，商品池超过 200 条时后面的商品
    // 在新版会直接看不到（老版同样如此）。这里把请求量抬到 2000：界面不变，
    // 但列表和"共 N 条数据"不再静默截断。
    getProducts: (params: any = {}) =>
      http
        .get('/api/products', {
          params: {
            page: params.page || 1,
            pageSize: Math.max(Number(params.pageSize) || 0, 2000),
            status: params.status || '',
            // 顶栏全局搜索：老版采集页没有搜索框，关键词经全局变量传入
            keyword: params.keyword || (window as any).__geekozonCollectKeyword || '',
            group: params.group || '',
          },
        })
        .then((res) => wrap(normalizeProductList((res as any).data)))
        .catch((e) => fail(e, { list: [], total: 0 })),
    getProductStats: () =>
      http.get('/api/products/stats').then(wrap).catch((e) => fail(e, { stats: {} })),
    getProduct: (id: string) =>
      http
        .get(`/api/products/${id}`)
        .then((res) => wrap(normalizeProduct((res as any).data)))
        .catch((e) => fail(e)),
    collectProduct: (data: any) =>
      http
        .post('/api/products/collect', data, { timeout: 90000 })
        .then((res) => wrap(normalizeProduct((res as any).data)))
        .catch((e) => fail(e)),
    updateProduct: (id: string, data: any) =>
      http.put(`/api/products/${id}`, data).then(wrap).catch((e) => fail(e)),
    deleteProduct: (id: string) =>
      http.delete(`/api/products/${id}`).then(wrap).catch((e) => fail(e)),
    batchDeleteProducts: (ids: string[]) =>
      http.post('/api/products/batch/delete', { ids }).then(wrap).catch((e) => fail(e)),
    batchUpdateProducts: (ids: string[], updates: any) =>
      http.post('/api/products/batch/update', { ids, updates }).then(wrap).catch((e) => fail(e)),
    prefillAttributes: (id: string) =>
      http.post(`/api/products/${id}/prefill-attributes`, {}).then(wrap).catch((e) => fail(e)),

    // ===== 类目与属性 =====
    // 注意：老 Api 全部用位置参数（见 frontend/js/api.js），这里必须保持同签名
    getCategories: (refresh = false) =>
      http
        .get('/api/categories', { params: refresh ? { refresh: '1' } : {} })
        .then((res) => {
          const body = (res as any).data ?? {}
          // 老前端把 res.data 当类目树数组（tree.map）
          return {
            code: 200,
            msg: body.message || '操作成功',
            data: body.tree ?? body.list ?? [],
          }
        })
        .catch((e) => fail(e, { tree: [] })),
    matchCategory: (category: string, platform = 'ozon', title = '') =>
      http
        .post('/api/categories/match', { category, platform, title })
        .then(wrap)
        .catch((e) => fail(e)),
    aiMatchCategory: (category: string, title = '', description = '') =>
      http
        .post('/api/categories/ai-match', { category, title, description }, { timeout: 90000 })
        .then(wrap)
        .catch((e) => fail(e)),
    getCategoryAttributes: (
      descriptionCategoryId: number,
      typeId: number,
      // 老签名第 3 位是语言；新后端属性接口按库内双语返回，无需下传
      _lang = 'ZH_HANS',
      refresh = false,
    ) =>
      http
        .get('/api/categories/attributes', {
          params: {
            description_category_id: descriptionCategoryId,
            type_id: typeId,
            refresh: refresh ? '1' : '0',
          },
          timeout: 90000,
        })
        .then((res) => {
          const body = (res as any).data ?? {}
          // 老前端把 res.data 当属性数组用（res.data.length），新后端是 {list,total}
          return {
            code: 200,
            msg: body.message || '操作成功',
            data: body.list ?? [],
          }
        })
        .catch((e) => fail(e, { list: [] })),
    getAttributeValues: (
      descriptionCategoryId: number,
      typeId: number,
      attributeId: number,
      lang = 'ZH_HANS',
      maxRetries = 15,
    ) => getAttributeValuesLegacy(descriptionCategoryId, typeId, attributeId, lang, maxRetries),
    searchAttributeValues: (
      descriptionCategoryId: number,
      typeId: number,
      attributeId: number,
      query: string,
      lang = 'ZH_HANS',
    ) =>
      http
        .get('/api/categories/attribute-values/search', {
          params: {
            description_category_id: descriptionCategoryId,
            type_id: typeId,
            attribute_id: attributeId,
            query,
            lang,
          },
        })
        .then((res) => {
          const body = (res as any).data ?? {}
          // 老前端把 res.data 当字典值数组（res.data.length / res.data[0]）
          return {
            code: 200,
            msg: body.message || '操作成功',
            data: body.list ?? [],
          }
        })
        .catch((e) => fail(e, [])),
    batchGetAttributeValues: (
      descriptionCategoryId: number,
      typeId: number,
      attributeIds: number[],
      lang = 'ZH_HANS',
      _maxRetries = 15,
    ) =>
      http
        .post('/api/categories/attribute-values/batch', {
          description_category_id: descriptionCategoryId,
          type_id: typeId,
          attribute_ids: attributeIds,
          lang,
        })
        .then((res) => {
          const body = (res as any).data ?? {}
          // 老前端的轮询重试读顶层 res.syncing；新后端把它放在响应体里，
          // 且字典值键为 values（老版为 data）。这里对齐回老合同。
          return {
            code: 200,
            msg: body.message || '操作成功',
            data: body.values ?? body.data ?? {},
            syncing: Boolean(body.syncing),
          }
        })
        .catch((e) => fail(e, {})),
    searchCategories: (keyword: string, limit = 20) =>
      http
        .get('/api/categories/search', { params: { keyword, limit } })
        .then(wrap)
        .catch((e) => fail(e, { list: [] })),
    getCategoryCommission: (categoryId: number, typeId?: number) =>
      http
        .get(`/api/pricing/categories/${categoryId}/commission`, {
          params: typeId ? { typeId } : {},
        })
        .then(wrap)
        .catch((e) => fail(e)),
    syncSingleCategoryAttrs: (descriptionCategoryId: number, typeId: number, force = false) =>
      http
        .post(
          '/api/categories/attributes/sync/single',
          { description_category_id: descriptionCategoryId, type_id: typeId, force },
          { timeout: 120000 },
        )
        .then(wrap)
        .catch((e) => fail(e)),

    // ===== 图片托管（发布前转存为公网可访问 URL）=====
    uploadImage: (fileOrBase64: any) => {
      if (typeof File !== 'undefined' && fileOrBase64 instanceof File) {
        const form = new FormData()
        form.append('file', fileOrBase64)
        return fetch('/api/media/images/upload', { method: 'POST', body: form })
          .then((r) => r.json())
          .then(wrap)
          .catch(() => ({ code: -2, msg: '后端未连接', data: null }))
      }
      return http
        .post('/api/media/images/upload', { image: fileOrBase64 }, { timeout: 30000 })
        .then(wrap)
        .catch((e) => fail(e))
    },
    transferImages: (images: string[]) =>
      http
        .post('/api/media/images/transfer', { images }, { timeout: 180000 })
        .then(wrap)
        .catch((e) => fail(e)),

    // ===== 定价 =====
    getPricingConfig: () =>
      http.get('/api/pricing/config').then(wrap).catch((e) => fail(e, {})),
    updatePricingConfig: (data: any) =>
      http.put('/api/pricing/config', data).then(wrap).catch((e) => fail(e)),

    // ===== 店铺与发布 =====
    getStores: (params: any = {}) =>
      http
        .get('/api/stores', {
          params: { page: params.page || 1, pageSize: params.pageSize || 100, ...params },
        })
        .then(wrap)
        .catch((e) => fail(e, { list: [] })),
    submitPublish: (data: any) =>
      http.post('/api/publish', data, { timeout: 30000 }).then(wrap).catch((e) => fail(e)),
    getPublishWarehouses: (storeId: any) =>
      http
        .get('/api/publish/warehouses', { params: { storeId } })
        .then(wrap)
        .catch((e) => fail(e, { warehouses: [] })),
    getPublishLimits: (storeId: any) =>
      http.get('/api/publish/limits', { params: { storeId } }).then(wrap).catch((e) => fail(e)),
    getPublishStatus: (taskId: string) =>
      http.get(`/api/publish/${taskId}/status`).then(wrap).catch((e) => fail(e)),
    retryPublishTask: (taskId: string) =>
      http.post(`/api/publish/${taskId}/retry`, {}).then(wrap).catch((e) => fail(e)),

    // ===== 在线商品（老 online-products.js 原样搬运，签名保持一致）=====
    // 老页面一次拉 1000 条并按本地过滤（online-products.js:117），没有分页控件；
    // 这里同样抬到 2000 避免大店商品被静默截断。
    getOnlineProducts: (params: any = {}) =>
      http
        .get('/api/online-products', {
          params: {
            page: params.page || 1,
            pageSize: Math.max(Number(params.pageSize) || 0, 2000),
            status: params.status || '',
            group: params.group || '',
            rating: params.rating || '',
            store: params.store || '',
            storeId: params.storeId || '',
            keyword: params.keyword || '',
          },
        })
        .then((res) => wrap(normalizeOnlinePayload((res as any).data)))
        .catch((e) => fail(e, { list: [], total: 0 })),
    getOnlineProductStats: () =>
      http.get('/api/online-products/stats').then(wrap).catch((e) => fail(e, { stats: {} })),
    getOnlineProduct: (id: string | number) =>
      http
        .get(`/api/online-products/${id}`)
        .then((res) => wrap(normalizeOnlineProduct((res as any).data)))
        .catch((e) => fail(e)),
    getOnlineProductEditData: (id: string | number) =>
      http
        .get(`/api/online-products/${id}/edit-data`, { timeout: 60_000 })
        .then(wrap)
        .catch((e) => fail(e)),
    saveOnlineProductEditData: (id: string | number, data: any) =>
      http
        .put(`/api/online-products/${id}/edit-data`, data, { timeout: 180_000 })
        .then(wrap)
        .catch((e) => fail(e)),
    syncOnlineProducts: (data: any = {}) =>
      http
        .post('/api/online-products/sync', data, { timeout: 180_000 })
        .then(wrap)
        .catch((e) => fail(e, {})),
    syncOnlineProduct: (id: string | number) =>
      http
        .post(`/api/online-products/${id}/sync`, {}, { timeout: 30_000 })
        .then((res) => wrap(normalizeOnlineProduct((res as any).data)))
        .catch((e) => fail(e)),
    syncOnlineProductContentScores: () =>
      http
        .post('/api/online-products/sync-content-scores', {}, { timeout: 180_000 })
        .then(wrap)
        .catch((e) => fail(e, {})),
    updateOnlineProduct: (id: string | number, data: any) =>
      http
        .put(`/api/online-products/${id}`, data)
        .then((res) => wrap(normalizeOnlineProduct((res as any).data)))
        .catch((e) => fail(e)),
    updateOnlineProductPrice: (id: string | number, data: any) =>
      http
        .put(`/api/online-products/${id}/price`, data, { timeout: 30_000 })
        .then((res) => wrap(normalizeOnlineProduct((res as any).data)))
        .catch((e) => fail(e)),
    updateOnlineProductStock: (id: string | number, data: any) =>
      http
        .put(`/api/online-products/${id}/stock`, data, { timeout: 30_000 })
        .then((res) => wrap(normalizeOnlineProduct((res as any).data)))
        .catch((e) => fail(e)),
    // 老前端读 res.data.affected / res.data.deleted，新后端返回同名字段
    batchUpdateOnlineProducts: (ids: (string | number)[], updates: any) =>
      http
        .post('/api/online-products/batch/update', { ids, updates })
        .then(wrap)
        .catch((e) => fail(e, { affected: 0 })),
    batchDeleteOnlineProducts: (ids: (string | number)[]) =>
      http
        .post('/api/online-products/batch/delete', { ids })
        .then(wrap)
        .catch((e) => fail(e, { deleted: 0 })),
    deleteOnlineProduct: (id: string | number) =>
      http.delete(`/api/online-products/${id}`).then(wrap).catch((e) => fail(e)),

    // ===== 图库（AI 生图页使用，老路径 /api/gallery* → 新 /api/media/gallery*）=====
    getGallery: (params: any = {}) => {
      const query: Record<string, string> = {}
      for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null && value !== '') query[key] = String(value)
      }
      return http
        .get('/api/media/gallery', { params: query })
        .then(wrap)
        .catch((e) => fail(e, { list: [] }))
    },
    updateGalleryAsset: (id: number, data: any) =>
      http.put(`/api/media/gallery/${id}`, data).then(wrap).catch((e) => fail(e)),
    deleteGalleryAsset: (id: number) =>
      http.delete(`/api/media/gallery/${id}`).then(wrap).catch((e) => fail(e)),
    generateAIImages: (data: any) =>
      http
        .post('/api/media/ai/images/generate', data, { timeout: 240000 })
        .then(wrap)
        .catch((e) => fail(e)),
    getAIModelsStatus: () =>
      http.get('/api/ai/models/status').then(wrap).catch((e) => fail(e, {})),

    // ===== AI =====
    // 老版 aiGenerate 传 {prompt}、读 res.data.text（collect.js:1398）；
    // 新后端收 content/text、返回 {result}。在此双向对齐。
    aiGenerate: (params: any = {}) =>
      http
        .post(
          '/api/ai/generate',
          {
            content: params.prompt || params.content || params.text || '',
            type: params.type || 'description',
            params: params.params || {},
          },
          { timeout: 90000 },
        )
        .then((res) => {
          const body = (res as any).data ?? {}
          return { code: 200, msg: '操作成功', data: { text: body.result ?? '' } }
        })
        .catch((e) => fail(e, { text: '' })),
    aiGenerateDescription: (data: any) =>
      http
        .post('/api/ai/generate-description', data, { timeout: 90000 })
        .then(wrap)
        .catch((e) => fail(e)),

    /** 通用请求兜底：老代码里零散的自定义调用走这里。 */
    request: (endpoint: string, options: any = {}) => {
      const method = (options.method || 'GET').toUpperCase()
      let body: any
      try {
        body = options.body ? JSON.parse(options.body) : undefined
      } catch {
        body = options.body
      }
      const config = { timeout: options.timeout || 60000 }
      const call =
        method === 'GET'
          ? http.get(endpoint, config)
          : method === 'POST'
            ? http.post(endpoint, body, config)
            : method === 'PUT'
              ? http.put(endpoint, body, config)
              : method === 'DELETE'
                ? http.delete(endpoint, config)
                : http.get(endpoint, config)
      return call.then(wrap).catch((e) => fail(e))
    },
  }
}

let installed = false

/** 注入 Api 全局（幂等）。必须在老 collect.js 执行前调用。 */
export function installLegacyApi(): void {
  if (installed) return
  ;(window as any).Api = buildLegacyApi()
  installed = true
}
